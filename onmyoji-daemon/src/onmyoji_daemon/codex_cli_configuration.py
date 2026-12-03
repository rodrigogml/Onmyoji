"""Descoberta local do Codex CLI e catálogo para os padrões de conversas."""
from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypedDict

from .codex_model_catalog import model_identifier, preferred_reasoning_effort, reasoning_efforts_for_model, service_tiers_for_model
from .setup_codex_install import managed_codex_executables
from .setup_initial import codex_setup_directory, fetch_codex_model_catalog


_VERSION = re.compile(r"codex-cli ([0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-[\w.-]{1,96})?(?:\+[\w.-]{1,96})?)", re.ASCII)
_SIGNATURE_TIMEOUT = 8.0
_VERSION_TIMEOUT = 5.0
_CATALOG_TIMEOUT = 12.0
_EFFORT_LABELS = {
    "none": "Nenhum",
    "minimal": "Mínimo",
    "low": "Baixo",
    "medium": "Médio",
    "high": "Alto",
    "xhigh": "Muito alto",
    "max": "Máximo",
    "ultra": "Ultra",
}
_WINDOWS_SIGNATURE_PROBE = """
Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
$signature = Get-AuthenticodeSignature -LiteralPath $env:ONMYOJI_CODEX_SIGNATURE_PATH -ErrorAction Stop
if ($signature.Status -eq 'Valid' -and
    $signature.SignerCertificate.GetNameInfo(
        [System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false
    ) -eq 'OpenAI OpCo, LLC') { exit 0 }
exit 1
"""


class CodexCliConfigurationError(RuntimeError):
    """Falha operacional com código estável para a página Codex CLI."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class CodexExecutable(TypedDict):
    path: str
    version: str


class _Effort(TypedDict):
    id: str
    label: str


class CodexModelOption(TypedDict):
    id: str
    label: str
    efforts: list[_Effort]
    default_effort: str
    is_default: bool
    service_tiers: list[dict[str, str]]


def _fixed_drive(path: Path) -> bool:
    from ctypes import windll

    return bool(re.fullmatch(r"[a-zA-Z]:", path.drive)) and windll.kernel32.GetDriveTypeW(path.anchor) == 3


def _local_path(path: Path) -> bool:
    return path.is_absolute() and (os.name != "nt" or _fixed_drive(path))


def _path_directories() -> Iterator[Path]:
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(entry.strip('"'))
        if _local_path(directory):
            yield directory


def _existing_executable(path: Path) -> Path | None:
    if not _local_path(path):
        return None
    try:
        resolved = path.resolve(strict=True)
        if _local_path(resolved) and resolved.is_file() and os.access(resolved, os.X_OK):
            return resolved
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _resolve_executable(executable: str) -> Path | None:
    path = Path(executable)
    if not executable or path.is_absolute() or path.name != executable:
        return _existing_executable(path)
    names = [executable]
    if os.name == "nt" and not path.suffix:
        names.extend(executable + suffix for suffix in (".exe", ".cmd", ".bat"))
    for directory in _path_directories():
        for name in names:
            if found := _existing_executable(directory / name):
                return found
    return None


def _windows_signed_by_openai(path: Path, timeout: float) -> bool:
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = windows / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not _local_path(powershell):
        return False
    try:
        with path.open("rb") as binary:
            if binary.read(2) != b"MZ":
                return False
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SIGNATURE_PROBE],
            env={**os.environ, "ONMYOJI_CODEX_SIGNATURE_PATH": str(path)}, timeout=timeout,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _trusted_executable(path: Path, configured: list[Path], timeout: float) -> bool:
    if path in configured:
        return True
    if os.name == "nt":
        return _windows_signed_by_openai(path, timeout)
    try:
        chain = (path, *path.parents)
        return all(info.st_uid == 0 and not info.st_mode & 0o022 for info in (entry.stat() for entry in chain))
    except OSError:
        return False


def _probe_version(root: Path, path: Path, timeout: float) -> CodexExecutable:
    try:
        work = codex_setup_directory(root)
        result = subprocess.run(
            [str(path), "--version"], cwd=work, env={**os.environ, "CODEX_HOME": str(work)},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise CodexCliConfigurationError("invalid_executable", "Não foi possível consultar a versão do executável.") from error
    version = _VERSION.fullmatch(result.stdout.strip()) if not result.returncode else None
    if version is None:
        raise CodexCliConfigurationError("invalid_executable", "O executável não confirmou uma versão do Codex CLI.")
    return {"path": str(path), "version": version[1]}


def _trusted_paths(root: Path, active: str) -> list[Path]:
    paths = managed_codex_executables(root)
    if current := _resolve_executable(active):
        paths.insert(0, current)
    return paths


def probe_executable(root: Path, executable: str, *, active: str = "") -> CodexExecutable:
    """Confirma o caminho e a versão, ou lança CodexCliConfigurationError.

    O executável configurado e os pacotes gerenciados são reconhecidos pela
    instância. Os demais precisam de uma assinatura OpenAI válida no Windows
    ou estar protegidos por permissões de sistema no Unix.
    """
    path = _resolve_executable(executable)
    if path is None:
        raise CodexCliConfigurationError("invalid_executable", "O executável não está disponível nesta instância.")
    if not _trusted_executable(path, _trusted_paths(root, active), _SIGNATURE_TIMEOUT):
        raise CodexCliConfigurationError("invalid_executable", "A origem do executável do Codex CLI não foi confirmada.")
    return _probe_version(root, path, _VERSION_TIMEOUT)


def _windows_drive_paths(name: str, cancelled: Callable[[], bool]) -> Iterator[Path]:
    from ctypes import windll
    from string import ascii_uppercase

    drives = windll.kernel32.GetLogicalDrives()
    pending = [Path(f"{letter}:\\") for index, letter in enumerate(ascii_uppercase) if drives & (1 << index)]
    pending = [path for path in reversed(pending) if _fixed_drive(path)]
    while pending and not cancelled():
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if cancelled():
                        return
                    try:
                        if entry.name.casefold() == name and entry.is_file(follow_symlinks=False):
                            yield Path(entry.path)
                        elif entry.is_dir(follow_symlinks=False):
                            attributes = entry.stat(follow_symlinks=False).st_file_attributes
                            if not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                                pending.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue


def _discovery_paths(configured: list[Path], cancelled: Callable[[], bool]) -> Iterator[Path]:
    yield from configured
    name = "codex.exe" if os.name == "nt" else "codex"
    for directory in _path_directories():
        yield directory / name
    if os.name == "nt":
        if local := os.environ.get("LOCALAPPDATA"):
            base = Path(local)
            if _local_path(base):
                yield base / "Programs" / "OpenAI" / "Codex" / "bin" / name
                yield from (base / "OpenAI" / "Codex" / "bin").glob(f"*/{name}")
        yield from _windows_drive_paths(name, cancelled)
    else:
        for directory in ("/usr/local/bin", "/usr/bin", "/bin", "/opt/codex"):
            yield Path(directory) / name


def discover_executables(
    root: Path, active: str, *, cancelled: Callable[[], bool] | None = None,
    on_found: Callable[[CodexExecutable], None] | None = None,
) -> list[CodexExecutable]:
    """Encontra cópias verificadas e publica cada resultado conforme a busca avança."""
    stop = cancelled or (lambda: False)
    if stop():
        return []
    configured = _trusted_paths(root, active)
    found: list[CodexExecutable] = []
    visited: set[Path] = set()
    for candidate in _discovery_paths(configured, stop):
        if stop():
            break
        path = _existing_executable(candidate)
        if path is None or path in visited:
            continue
        visited.add(path)
        if not _trusted_executable(path, configured, _SIGNATURE_TIMEOUT):
            continue
        if stop():
            break
        try:
            executable = _probe_version(root, path, _VERSION_TIMEOUT)
        except CodexCliConfigurationError:
            continue
        found.append(executable)
        if on_found is not None:
            on_found(executable)
    return found


def cli_model_catalog(root: Path, binary: CodexExecutable) -> list[CodexModelOption]:
    """Consulta modelos e esforços a partir de um executável já verificado."""
    models, _ = fetch_codex_model_catalog(root, binary["path"], timeout=_CATALOG_TIMEOUT, configurable_only=False)
    if not models:
        raise CodexCliConfigurationError("catalog_unavailable", "Não foi possível consultar os modelos do Codex CLI.")
    options: list[CodexModelOption] = []
    for model in models:
        identifier = model_identifier(model)
        name = model.get("displayName")
        options.append({
            "id": identifier,
            "label": name.strip() if isinstance(name, str) and name.strip() else identifier,
            "efforts": [{"id": effort, "label": _EFFORT_LABELS.get(effort, effort)} for effort in reasoning_efforts_for_model(model)],
            "default_effort": preferred_reasoning_effort(model),
            "is_default": model.get("isDefault") is True,
            "service_tiers": service_tiers_for_model(model),
        })
    return options


def compatible_defaults(models: list[CodexModelOption], model: str, effort: str) -> tuple[str, str]:
    """Preserva escolhas compatíveis e resolve as demais pelos padrões do catálogo."""
    if not models:
        raise CodexCliConfigurationError("catalog_unavailable", "O Codex CLI não retornou modelos para configuração.")
    preferred = next((option for option in models if option["is_default"]), models[0])
    selected = next((option for option in models if option["id"] == model), preferred)
    efforts = {option["id"] for option in selected["efforts"]}
    if selected["id"] != model or effort not in efforts:
        effort = selected["default_effort"]
    return selected["id"], effort


def compatible_service_tier(models: list[CodexModelOption], model: str, service_tier: str) -> str:
    """Conserva a velocidade anunciada pelo modelo, com fallback para o padrão."""
    selected = next((option for option in models if option["id"] == model), None)
    if selected and any(tier["id"] == service_tier for tier in selected.get("service_tiers", [])):
        return service_tier
    return ""
