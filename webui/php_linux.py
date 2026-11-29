"""Instalação do PHP CLI pelos repositórios já configurados no Linux."""
from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

SYSTEM_BINARIES = (Path("/usr/bin"), Path("/bin"), Path("/usr/sbin"), Path("/sbin"))
PHP_BINARIES = SYSTEM_BINARIES[:2]
MINIMUM_PHP = (8, 1)
PACKAGE_TIMEOUT = 600
PROGRESS_INTERVAL = 15


class LinuxPhpError(RuntimeError):
    """Falha operacional sanitizada na preparação do PHP pelo gerenciador."""


@dataclass(frozen=True)
class LinuxPhpPlan:
    """Pacotes exatos e comando do sistema a apresentar antes da instalação."""

    manager: Path
    packages: tuple[str, ...]
    arguments: tuple[str, ...]
    refresh: tuple[str, ...] = ()

    @property
    def description(self) -> str:
        packages = ", ".join(self.packages)
        preparation = " após atualizar seus índices" if self.refresh else ""
        return f"{self.manager.name} instalará {packages} pelos repositórios do sistema{preparation}."


def _system_tool(name: str) -> Path | None:
    return next(
        (directory / name for directory in SYSTEM_BINARIES
         if (directory / name).is_file() and os.access(directory / name, os.X_OK)),
        None,
    )


def linux_php_candidates() -> list[Path]:
    """Encontra binários do sistema, inclusive nomes como php8.3 e php83."""
    if not sys.platform.startswith("linux"):
        return []
    candidates: dict[Path, Path] = {}
    for directory in PHP_BINARIES:
        for path in sorted(directory.glob("php*")):
            if not re.fullmatch(r"php(?:[0-9]+(?:\.[0-9]+)?)?", path.name):
                continue
            try:
                if path.is_file() and os.access(path, os.X_OK):
                    actual = path.resolve(strict=True)
                    if actual.parent in PHP_BINARIES:
                        candidates.setdefault(actual, path)
            except (OSError, RuntimeError):
                continue
    return list(candidates.values())


def _query(manager: Path, arguments: tuple[str, ...]) -> str:
    try:
        result = subprocess.run(
            [str(manager), *arguments], cwd="/", env={**os.environ, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=15, check=False, text=True, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _apt_candidate() -> tuple[int, int] | None:
    manager = _system_tool("apt-cache")
    if manager is None:
        return None
    version = re.search(
        r"(?m)^\s*Candidate:\s+(?:[0-9]+:)?([0-9]+)\.([0-9]+)",
        _query(manager, ("policy", "php-cli")),
    )
    return (int(version[1]), int(version[2])) if version else None


def _apt_plan(distribution: str, major: int | None) -> LinuxPhpPlan | None:
    manager = _system_tool("apt-get")
    if manager is None:
        return None
    candidate = _apt_candidate()
    default_is_old = major is not None and (
        (distribution == "debian" and major < 12) or (distribution == "ubuntu" and major < 22)
    )
    if (candidate is not None and candidate < MINIMUM_PHP) or (candidate is None and default_is_old):
        raise LinuxPhpError("Os repositórios atuais não oferecem PHP CLI 8.1 ou superior. Use uma versão da distribuição com PHP compatível ou continue pelo console.")
    # Em instalações enxutas a lista de pacotes pode ainda não existir.
    refresh = ("update",) if candidate is None else ()
    return LinuxPhpPlan(manager, ("php-cli",), ("-y", "--no-install-recommends", "--no-remove", "install"), refresh)


def _alpine_plan(manager: Path) -> LinuxPhpPlan | None:
    available = set()
    for entry in _query(manager, ("--no-cache", "search", "--quiet", "php")).splitlines():
        match = re.fullmatch(r"(php[0-9]{2,3}(?:-session)?)(?:-[0-9]\S*)?", entry.strip())
        if match:
            available.add(match[1])
    installed = {path.name for path in linux_php_candidates()}
    versions = []
    for package in available:
        if package.endswith("-session") or f"{package}-session" not in available:
            continue
        major, minor = int(package[3]), int(package[4:])
        if (major, minor) >= MINIMUM_PHP:
            versions.append((package in installed, major, minor, package))
    if not versions:
        return None
    package = max(versions)[-1]
    return LinuxPhpPlan(manager, (package, f"{package}-session"), ("--no-cache", "add"))


def linux_php_installation() -> LinuxPhpPlan | None:
    """Identifica um plano de instalação, sem executar operação administrativa."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    distribution = release.get("ID", "").casefold()
    family = {distribution, *release.get("ID_LIKE", "").casefold().split()}
    version = re.match(r"^[0-9]+", release.get("VERSION_ID", ""))
    major = int(version.group()) if version else None
    if family & {"debian", "ubuntu"}:
        return _apt_plan(distribution, major)
    if family & {"fedora", "rhel", "centos", "rocky", "almalinux", "ol"}:
        manager = _system_tool("dnf") or _system_tool("yum")
        if manager is None:
            return None
        enterprise = family & {"rhel", "centos", "rocky", "almalinux", "ol"}
        options = ("-y", "--setopt=install_weak_deps=False")
        if enterprise and major in {8, 9}:
            return LinuxPhpPlan(manager, ("php:8.2/minimal",), (*options, "module", "install"))
        if enterprise and (major is None or major < 10):
            return None
        return LinuxPhpPlan(manager, ("php-cli",), (*options, "install"))
    if family & {"suse", "opensuse", "opensuse-leap", "opensuse-tumbleweed", "sles"}:
        manager = _system_tool("zypper")
        return LinuxPhpPlan(manager, ("php8-cli",), ("--non-interactive", "install", "--no-recommends")) if manager else None
    if family & {"arch", "archlinux", "manjaro", "endeavouros"}:
        manager = _system_tool("pacman")
        # Não atualiza índices sem o upgrade completo exigido pelo Arch.
        return LinuxPhpPlan(manager, ("php",), ("--noconfirm", "--needed", "-S")) if manager else None
    if distribution == "alpine":
        manager = _system_tool("apk")
        return _alpine_plan(manager) if manager else None
    return None


def _run_installation(command: list[str], purpose: str, progress: Callable[[str], None]) -> None:
    finished = threading.Event()

    def report_wait() -> None:
        while not finished.wait(PROGRESS_INTERVAL):
            progress(f"Aguardando {purpose} pelo gerenciador de pacotes.")

    progress(f"Iniciando {purpose} pelo gerenciador de pacotes.")
    reporter = threading.Thread(target=report_wait, daemon=True)
    reporter.start()
    try:
        result = subprocess.run(
            command, cwd="/", env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=PACKAGE_TIMEOUT, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LinuxPhpError(f"Não foi possível concluir {purpose}. Verifique o gerenciador da distribuição antes de tentar novamente.") from error
    finally:
        finished.set()
        reporter.join()
    if result.returncode:
        raise LinuxPhpError(f"Não foi possível concluir {purpose}. Verifique a autorização administrativa e os repositórios configurados.")


def install_linux_php(plan: LinuxPhpPlan, *, progress: Callable[[str], None] | None = None) -> list[Path]:
    """Aplica um plano autorizado e devolve candidatos para o probe do launcher."""
    if not sys.platform.startswith("linux"):
        raise LinuxPhpError("A instalação por gerenciador de pacotes exige Linux.")
    if progress is None:
        progress = lambda message: print(message, flush=True)
    prefix: list[str] = []
    if os.geteuid() != 0:
        sudo = _system_tool("sudo")
        if sudo is None:
            raise LinuxPhpError("A instalação do PHP CLI exige privilégios administrativos e o sudo não está disponível.")
        # Com terminal, o sudo usa o próprio dispositivo para obter a senha se
        # necessário. Sem terminal, o modo não interativo usa somente credenciais
        # em cache ou autorização já configurada.
        prefix = [str(sudo), *(("-n",) if not sys.stdin.isatty() else ()), "--"]
    command = [*prefix, str(plan.manager)]
    if plan.refresh:
        _run_installation([*command, *plan.refresh], "a atualização dos índices de pacotes", progress)
        candidate = _apt_candidate()
        if candidate is not None and candidate < MINIMUM_PHP:
            raise LinuxPhpError("Os repositórios atuais oferecem apenas PHP CLI anterior a 8.1. Continue pelo console ou prepare um PHP compatível.")
    _run_installation([*command, *plan.arguments, *plan.packages], "a instalação do PHP CLI", progress)
    return linux_php_candidates()
