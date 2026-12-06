"""Reconhece atualizadores de instalações externas pelo executável selecionado."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

from .codex_cli_configuration import CodexCliConfigurationError
from .setup_codex_jobs import kill_worker


_COMMAND_TIMEOUT = 600


@dataclass(frozen=True)
class ExternalCodexUpdater:
    """Receita conhecida para atualizar uma instalação e reencontrar seu executável."""

    executable: str
    command: tuple[str, ...]
    environment: tuple[tuple[str, str], ...] = ()

    def run(self, root: Path, cancelled: Callable[[], bool]) -> None:
        """Executa o atualizador da instalação sob a mesma conta do Gateway."""
        try:
            temporary = root / "tmp"
            if temporary.resolve() != temporary:
                raise ValueError
            temporary.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="codex-update-", dir=temporary) as work:
                environment = {**os.environ, **dict(self.environment), "CODEX_NON_INTERACTIVE": "1"}
                with subprocess.Popen(
                    self.command, cwd=work, env=environment, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}),
                ) as process:
                    deadline = time.monotonic() + _COMMAND_TIMEOUT
                    try:
                        while process.poll() is None:
                            if cancelled() or time.monotonic() >= deadline:
                                raise CodexCliConfigurationError("update_interrupted", "A atualização do Codex CLI foi interrompida.")
                            try:
                                process.wait(timeout=0.25)
                            except subprocess.TimeoutExpired:
                                continue
                    finally:
                        if process.poll() is None:
                            kill_worker(process)
                    if process.returncode != 0:
                        raise CodexCliConfigurationError(
                            "update_failed", "O instalador não conseguiu atualizar a instalação ativa do Codex CLI.",
                        )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise CodexCliConfigurationError("update_failed", "Não foi possível executar o atualizador do Codex CLI.") from error


def _npm_manifest(modules: Path) -> bool:
    try:
        with (modules / "@openai" / "codex" / "package.json").open("rb") as file:
            manifest = json.loads(file.read(65536))
        return isinstance(manifest, dict) and manifest.get("name") == "@openai/codex"
    except (OSError, ValueError):
        return False


def _windows_npm_shim(prefix: Path) -> bool:
    if not _npm_manifest(prefix / "node_modules"):
        return False
    try:
        with (prefix / "codex.cmd").open("rb") as file:
            shim = file.read(16384).lower().replace(b"\\", b"/")
        return b"/node_modules/@openai/codex/bin/codex.js" in shim
    except OSError:
        return False


def _npm_prefix(active: Path) -> Path | None:
    for namespace in active.parents:
        if namespace.name != "@openai" or namespace.parent.name != "node_modules":
            continue
        package = active.relative_to(namespace).parts[0]
        if package != "codex" and not package.startswith("codex-"):
            continue
        modules = namespace.parent
        if os.name == "nt":
            if _windows_npm_shim(modules.parent):
                return modules.parent
        elif modules.parent.name == "lib" and _npm_manifest(modules):
            prefix = modules.parent.parent
            shim = (modules / "@openai" / "codex" / "bin" / "codex.js").resolve()
            if (prefix / "bin" / "codex").resolve() == shim:
                return prefix
    if os.name == "nt" and active.name.lower() in {"codex.cmd", "codex.ps1"} and _windows_npm_shim(active.parent):
        return active.parent
    return None


def _npm_command() -> tuple[str, ...] | None:
    npm = shutil.which("npm")
    if not npm or not Path(npm).is_absolute():
        return None
    if os.name != "nt":
        return (npm,)
    # Executa o entrypoint do npm com Node para preservar argumentos literais no Windows.
    directory = Path(npm).parent
    node = directory / "node.exe"
    entrypoint = directory / "node_modules" / "npm" / "bin" / "npm-cli.js"
    if node.is_file() and entrypoint.is_file():
        return str(node), str(entrypoint)
    return None


def _standalone_launcher(path: Path, current: Path, active: Path) -> bool:
    """Confirma que o instalador pode renovar o launcher visível da seleção atual."""
    if (not path.is_absolute() or os.path.normcase(path.name) != os.path.normcase(current.name)
            or path.is_relative_to(current.parents[1])):
        return False
    link, expected = (path.parent, current.parent) if os.name == "nt" else (path, current)
    try:
        if os.name == "nt" and link.lstat().st_reparse_tag != stat.IO_REPARSE_TAG_MOUNT_POINT:
            return False
        destination = link.readlink()
        if os.name == "nt":
            destination = Path(str(destination).removeprefix("\\\\?\\"))
        return Path(os.path.abspath(link.parent / destination)) == expected and path.resolve(strict=True) == active
    except (OSError, RuntimeError, ValueError):
        return False


def _standalone_update(configured: str, active: Path, version: str) -> ExternalCodexUpdater | None:
    package = active.parent.parent
    releases = package.parent
    standalone = releases.parent
    if active.parent.name != "bin" or releases.name != "releases" or standalone.name != "standalone" or standalone.parent.name != "packages":
        return None
    if not (package / "codex-package.json").is_file():
        return None
    home = standalone.parent.parent
    current = standalone / "current" / "bin" / active.name
    if current.resolve() != active:
        return None
    selected = Path(configured)
    if not selected.is_absolute() and selected.name == configured:
        selected = Path(shutil.which(configured) or "")
    launchers = [selected, home / "bin" / active.name, home.parent / ".local" / "bin" / active.name]
    if local := os.environ.get("LOCALAPPDATA"):
        launchers.append(Path(local) / "Programs" / "OpenAI" / "Codex" / "bin" / active.name)
    launcher = next((path for path in launchers if _standalone_launcher(path, current, active)), None)
    if launcher is None:
        return None
    if selected == current or selected == launcher:
        executable = configured
    elif selected == active:
        # Um caminho de release não acompanha a seleção atual do mesmo instalador.
        executable = str(current)
    else:
        return None
    environment = (("CODEX_HOME", str(home)), ("CODEX_INSTALL_DIR", str(launcher.parent)), ("CODEX_RELEASE", version),
                   ("CODEX_INSTALL_DAEMON_ONLY", "0"), ("CODEX_INSTALL_DEFER_SELECTION", "0"))
    return ExternalCodexUpdater(executable, (str(active), "update"), environment)


def external_codex_updater(configured: str, active: Path, version: str) -> ExternalCodexUpdater | None:
    """Resolve o gerenciador e o destino da instalação ativa a partir do layout local."""
    try:
        prefix = _npm_prefix(active)
        if prefix is not None:
            npm = _npm_command()
            if npm is None:
                raise CodexCliConfigurationError("update_provider_unavailable", "O npm desta instalação do Codex CLI está indisponível.")
            return ExternalCodexUpdater(configured, (
                *npm, "install", "--global", "--prefix", str(prefix), "--registry=https://registry.npmjs.org/",
                f"@openai/codex@{version}",
            ))
        return _standalone_update(configured, active, version)
    except (OSError, ValueError) as error:
        raise CodexCliConfigurationError("update_provider_unavailable", "Não foi possível identificar o instalador do Codex CLI.") from error
