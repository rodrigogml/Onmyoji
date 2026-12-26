"""Descoberta e seleção do Python pelo painel. O cliente só recebe candidatos validados pelo servidor."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

from . import runtime
from .config_publication import write_instance_text
from .mcp.configuration import profile_catalog_revision
from .mcp.document_processing import installation
from .mcp.document_processing.contracts import DocumentError, require
from .mcp.document_processing.paths import reject_links
from .mcp.reconciliation import McpReconciliation
from .setup_initial import current_account


def probe(executable: Path | None, requirements=(), *, timeout=8) -> dict | None:
    try:
        if not executable or not executable.is_absolute() or not executable.is_file():
            return None
        result = subprocess.run(
            [str(executable), "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("python_probe.py"))],
            input=json.dumps(requirements), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=runtime._environment(), check=False)
        if result.returncode or len(result.stdout) > 2_000_000:
            return None
        details = json.loads(result.stdout)
        if isinstance(details, dict) and re.fullmatch(r"\d+\.\d+\.\d+", str(details.get("version", ""))):
            return details
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def operation_allowed(root: Path) -> bool:
    if os.name != "posix":
        return True
    from .linux_service import load_execution_profile

    profile = load_execution_profile(root)
    return (profile.get("mode") != "dedicated"
            or (profile.get("validated") is True and profile.get("account") == current_account()))


@dataclass(frozen=True)
class Selection:
    root: Path
    contents: str
    config: dict[str, str]
    revision: str

    @property
    def isolated(self) -> bool:
        return self.config["mode"] == "isolated"

    @property
    def configured(self) -> str:
        return self.config["base_python" if self.isolated else "executable"]

    @property
    def executable(self) -> Path | None:
        if self.isolated:
            return runtime.venv_path(self.root) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        return Path(self.configured).expanduser() if self.configured else None

    def check(self, revision: str) -> None:
        require(revision == self.revision, "revision_conflict",
                "A configuração mudou. Atualize o painel e confira o ambiente antes de continuar.")
        require(operation_allowed(self.root), "account_mismatch",
                "O painel precisa usar a conta operacional configurada para esta instância.")


def selection(root: Path) -> Selection:
    path = runtime.system_path(root)
    reject_links(path)
    raw = path.read_bytes() if path.exists() else b""
    text = raw.decode("utf-8")
    data = tomllib.loads(text)
    if data.get("schema_version", 1) not in (1, 2) or not isinstance(data.get("python", {}), dict):
        raise ValueError
    config = runtime.configuration(root)
    if (path.read_bytes() if path.exists() else b"") != raw:
        raise DocumentError("revision_conflict", "A configuração mudou. Atualize o painel.")
    revision = hashlib.sha256(raw + profile_catalog_revision(config).encode()).hexdigest()
    return Selection(root, text, config, revision)


def _windows_installations():
    import winreg

    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Python\PythonCore") as key:
                for index in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        name = winreg.EnumKey(key, index)
                        with winreg.OpenKey(key, name + r"\InstallPath") as location:
                            yield Path(winreg.QueryValue(location, None)) / "python.exe"
                    except (OSError, TypeError):
                        continue
        except OSError:
            continue


def _locations(settings: Selection):
    if settings.configured:
        yield Path(settings.configured).expanduser()
    yield Path(getattr(sys, "_base_executable", None) or sys.executable)
    for name in ("python3", "python"):
        candidate = shutil.which(name)
        if candidate:
            yield Path(candidate)
    if os.name == "nt":
        yield from _windows_installations()
    else:
        for folder in (Path("/usr/bin"), Path("/usr/local/bin"), Path("/opt/homebrew/bin")):
            yield from sorted(folder.glob("python3.*"))


def candidates(settings: Selection):
    # Nunca executar um caminho fornecido pelo navegador ou um binário enviado para a instância.
    found = {}
    for path in _locations(settings):
        try:
            if not path.is_absolute() or not re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", path.name, re.I):
                continue
            if os.name == "nt" and ("windowsapps" in str(path).lower() or path.drive.startswith("\\\\")):
                continue
            if (path.parent.parent / "pyvenv.cfg").is_file():
                continue
            path = path.resolve(strict=True)
            if not path.is_file() or path.is_relative_to(settings.root) or not os.access(path, os.X_OK):
                continue
            if not re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", path.name, re.I):
                continue
            info = path.stat()
            identity = f"{path}:{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"
            found[hashlib.sha256(identity.encode()).hexdigest()] = path
        except (OSError, RuntimeError, ValueError):
            continue
    return found


def discover(settings: Selection) -> list[dict]:
    result = []
    for key, path in candidates(settings).items():
        details = probe(path, timeout=3)
        if details and details["supported"] and not details["virtual"]:
            result.append({"id": key, "path": str(path), "version": details["version"],
                           "venv": details["venv"] and details["ensurepip"], "pip": details["pip"]})
    return result


def _render(text: str, values: dict[str, str]) -> str:
    """Muda apenas os três campos gerenciados e recusa qualquer perda de dados do TOML."""
    expected = tomllib.loads(text)
    expected.setdefault("python", {}).update(values)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    section = next((i for i, line in enumerate(lines) if re.match(r"^\s*\[python\]\s*(?:#.*)?$", line)), None)
    if section is None:
        if not text:
            lines.append("schema_version = 2" + newline)
            expected["schema_version"] = 2
        if text and not text.endswith("\n"):
            lines.append(newline)
        lines.append(newline + "[python]" + newline)
        section = len(lines) - 1
    remaining = values.copy()
    for i in range(section + 1, len(lines)):
        if lines[i].lstrip().startswith("["):
            break
        match = re.match(r"^\s*(mode|base_python|executable)\s*=", lines[i])
        if match:
            key = match[1]
            lines[i] = f"{key} = {json.dumps(remaining.pop(key), ensure_ascii=False)}" + newline
    if remaining:
        if not lines[section].endswith("\n"):
            lines[section] += newline
        lines[section + 1:section + 1] = [
            f"{key} = {json.dumps(value, ensure_ascii=False)}" + newline for key, value in remaining.items()]
    rendered = "".join(lines)
    if tomllib.loads(rendered) != expected:
        raise ValueError
    return rendered


def configure(root: Path, revision: str, mode: str, candidate: str) -> None:
    require(mode in ("isolated", "global"), "invalid_request", "Modo do Python inválido.")
    settings = selection(root)
    settings.check(revision)
    path = candidates(settings).get(candidate)
    details = probe(path)
    require(bool(details and details["supported"] and not details["virtual"]), "invalid_candidate",
            "Selecione uma instalação disponível do Python 3.11 ou superior.")
    if mode == "isolated":
        require(details["venv"] and details["ensurepip"], "invalid_candidate",
                "Escolha um Python com os módulos venv e ensurepip para criar o ambiente.")
    values = {"mode": mode, "base_python": str(path) if mode == "isolated" else "",
              "executable": str(path) if mode == "global" else ""}
    with installation.exclusive(root), McpReconciliation(root).configuration_update() as mark_pending:
        current = selection(root)
        current.check(revision)
        require(candidates(current).get(candidate) == path, "revision_conflict",
                "O executável mudou. Procure novamente as instalações.")
        if current.config == values and "[python]" in current.contents:
            return
        updated = _render(current.contents, values)
        mark_pending()
        write_instance_text(root, runtime.system_path(root), updated)
