"""Instala o pacote nativo oficial do Codex CLI para a instância."""

from __future__ import annotations

import errno
import hashlib
import http.client
import json
import os
import platform
import re
import stat
import subprocess
import tarfile
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config_publication import write_instance_text
from .state_layout import StateLayoutError, _move_private_directory, codex_bin_path, legacy_codex_bin_path

OPENAI_RELEASES = "https://releases.openai.com/codex"
GITHUB_RELEASES = "https://github.com/openai/codex/releases"
GITHUB_LATEST = "https://api.github.com/repos/openai/codex/releases/latest"
VERSION = r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}"
_PACKAGE_DIRECTORY = re.compile(f"({VERSION})-((?:x86_64|aarch64)-(?:pc-windows-msvc|unknown-linux-musl))")
_EXECUTABLE_VALUE = re.compile(
    r"""(?m)^[ \t]*(?:executable|"executable"|'executable')[ \t]*=[ \t]*"""
    r"""("(?:[^"\\\r\n]|\\[^\r\n])*"|'[^'\r\n]*')[ \t]*(?:#[^\r\n]*)?(?=\r?$)""",
)
MIB = 1024 * 1024
MAX_METADATA = 2 * MIB
MAX_DOWNLOAD = 512 * MIB
MAX_UNPACKED = 1536 * MIB
WINDOWS_DEVICE_NAMES = {
    "AUX", "CON", "NUL", "PRN",
    *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)),
}


class CodexInstallError(RuntimeError):
    """Expõe um código operacional e uma mensagem sanitizada para o assistente."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CodexRelease:
    """Pacote estável publicado para a plataforma da instância."""

    version: str
    target: str
    sha256: str
    size: int | None
    urls: tuple[str, ...]


class _OfficialRedirects(HTTPRedirectHandler):
    """Mantém os redirecionamentos nos serviços HTTPS de distribuição oficiais."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        hosts = {
            "releases.openai.com", "api.github.com", "github.com",
            "release-assets.githubusercontent.com", "objects.githubusercontent.com",
            "github-releases.githubusercontent.com",
        }
        if url.scheme != "https" or url.netloc.lower() not in hosts:
            raise CodexInstallError("invalid_release_source", "O download foi redirecionado para uma origem não reconhecida.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    request = Request(url, headers={"User-Agent": "Onmyoji-Setup"})
    return build_opener(_OfficialRedirects()).open(request, timeout=15)


def _target() -> str:
    architecture = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(platform.machine().lower())
    product = {"Windows": "pc-windows-msvc", "Linux": "unknown-linux-musl"}.get(platform.system())
    if not architecture or not product:
        raise CodexInstallError("unsupported_platform", "A instalação do Codex CLI oferece pacotes para Windows e Linux x64 ou ARM64.")
    return f"{architecture}-{product}"


def codex_install_supported() -> bool:
    """Indica se a plataforma atual tem um pacote nativo correspondente."""
    try:
        _target()
    except CodexInstallError:
        return False
    return True


def _check_cancelled(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise CodexInstallError("cancelled", "Instalação do Codex CLI cancelada.")


def _release_metadata(url: str, target: str, *, standalone: bool = False) -> CodexRelease:
    try:
        with _open(url) as response:
            raw = response.read(MAX_METADATA + 1)
        if len(raw) > MAX_METADATA:
            raise ValueError
        metadata = json.loads(raw)
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise CodexInstallError("release_unavailable", "Não foi possível consultar a distribuição oficial do Codex CLI.") from error

    version = re.fullmatch(f"(?:rust-v)?({VERSION})", str(metadata.get("tag_name", ""))) if isinstance(metadata, dict) else None
    if version is None or metadata.get("draft") or metadata.get("prerelease"):
        raise CodexInstallError("invalid_release", "A distribuição oficial não informou uma versão estável do Codex CLI.")
    version = version[1]
    if standalone:
        suffix = ".exe" if "-windows-" in target else ""
        name = f"codex-{target}{suffix}.tar.gz"
    else:
        name = f"codex-package-{target}.tar.gz"
    assets = metadata.get("assets")
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name] if isinstance(assets, list) else []
    if len(matches) != 1:
        raise CodexInstallError("asset_unavailable", "A versão oficial não oferece um pacote do Codex CLI para esta plataforma.")
    asset = matches[0]
    digest = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", str(asset.get("digest", "")))
    size = asset.get("size")
    if not digest or (size is not None and (type(size) is not int or not 0 < size <= MAX_DOWNLOAD)):
        raise CodexInstallError("invalid_release", "A versão oficial não fornece uma identificação válida para o pacote.")

    # O endereço é derivado dos nomes conhecidos, sem confiar no campo de URL da resposta.
    github_url = f"{GITHUB_RELEASES}/download/rust-v{version}/{name}"
    urls = (github_url,) if url == GITHUB_LATEST else (f"{OPENAI_RELEASES}/releases/{version}/{name}", github_url)
    return CodexRelease(version, target, digest[1].lower(), size, urls)


def latest_codex_release(
    cancelled: Callable[[], bool], *, target: str | None = None, standalone: bool = False,
) -> CodexRelease:
    """Consulta os metadados oficiais para confirmar a versão antes de instalar."""
    _check_cancelled(cancelled)
    target = _target() if target is None else target
    if re.fullmatch(r"(?:x86_64|aarch64)-(?:pc-windows-msvc|unknown-linux-musl)", target) is None:
        raise CodexInstallError("unsupported_platform", "A instalação do Codex CLI exige um destino oficial compatível.")
    try:
        return _release_metadata(f"{OPENAI_RELEASES}/channels/latest", target, standalone=standalone)
    except CodexInstallError as error:
        if error.code == "invalid_release_source":
            raise
        _check_cancelled(cancelled)
        return _release_metadata(GITHUB_LATEST, target, standalone=standalone)


def _download(release: CodexRelease, destination: Path, report: Callable[[dict], None], cancelled: Callable[[], bool]) -> None:
    last_error = None
    for url in release.urls:
        _check_cancelled(cancelled)
        hashed = hashlib.sha256()
        received = 0
        last_report = time.monotonic()
        with destination.open("wb") as output:
            try:
                with _open(url) as response:
                    while chunk := response.read(MIB):
                        _check_cancelled(cancelled)
                        received += len(chunk)
                        if received > (release.size or MAX_DOWNLOAD):
                            raise CodexInstallError("invalid_download", "O pacote recebido excede o tamanho permitido.")
                        hashed.update(chunk)
                        output.write(chunk)
                        if time.monotonic() - last_report >= 1:
                            report({"message": f"Baixando o pacote oficial do Codex CLI ({received // MIB} MiB recebidos)."})
                            last_report = time.monotonic()
            except (OSError, http.client.HTTPException) as error:
                if isinstance(error, OSError) and error.errno in {errno.EACCES, errno.ENOSPC}:
                    raise
                last_error = error
                continue
        if (release.size is not None and received != release.size) or hashed.hexdigest() != release.sha256:
            raise CodexInstallError("checksum_mismatch", "Os bytes recebidos não correspondem ao SHA-256 publicado para o pacote oficial.")
        return
    raise CodexInstallError("download_failed", "Não foi possível baixar o pacote oficial do Codex CLI.") from last_error


def _member_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or any(
        not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", part)
        or part.endswith(".") or part.partition(".")[0].upper() in WINDOWS_DEVICE_NAMES
        for part in path.parts
    ):
        raise CodexInstallError("invalid_package", "O pacote contém um caminho inesperado.")
    return path


def _unpack(archive: Path, package: Path, cancelled: Callable[[], bool]) -> None:
    package.mkdir(mode=0o700)
    seen: set[str] = set()
    unpacked = 0
    try:
        with tarfile.open(archive, "r|gz") as compressed:
            for member in compressed:
                _check_cancelled(cancelled)
                relative = _member_path(member.name)
                key = relative.as_posix().casefold()
                unpacked += member.size
                if key in seen or len(seen) >= 1024 or not 0 <= unpacked <= MAX_UNPACKED:
                    raise CodexInstallError("invalid_package", "O pacote excede os limites de extração ou contém entradas duplicadas.")
                seen.add(key)
                destination = package.joinpath(*relative.parts)
                if member.isdir():
                    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                    continue
                if not relative.parts or member.type not in {tarfile.REGTYPE, tarfile.AREGTYPE}:
                    raise CodexInstallError("invalid_package", "O pacote deve conter somente arquivos regulares e diretórios.")
                source = compressed.extractfile(member)
                if source is None:
                    raise CodexInstallError("invalid_package", "Não foi possível ler uma entrada do pacote.")
                destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with source, destination.open("xb") as output:
                    while chunk := source.read(MIB):
                        _check_cancelled(cancelled)
                        output.write(chunk)
                if os.name != "nt":
                    destination.chmod(0o700 if member.mode & stat.S_IXUSR else 0o600)
    except (tarfile.TarError, EOFError) as error:
        raise CodexInstallError("invalid_package", "O arquivo compactado não contém um pacote íntegro do Codex CLI.") from error


def _regular_file(path: Path) -> bool:
    return path.resolve() == path and path.is_file()


def _package_executable(package: Path, version: str, target: str) -> Path | None:
    suffix = ".exe" if "-windows-" in target else ""
    entrypoint = f"bin/codex{suffix}"
    metadata = package / "codex-package.json"
    required = [entrypoint, f"bin/codex-code-mode-host{suffix}", f"codex-path/rg{suffix}"]
    if suffix:
        required.extend(("codex-resources/codex-command-runner.exe", "codex-resources/codex-windows-sandbox-setup.exe"))
    else:
        required.append("codex-resources/bwrap")
    try:
        if not _regular_file(metadata) or metadata.stat().st_size > MAX_METADATA:
            return None
        manifest = json.loads(metadata.read_text(encoding="utf-8"))
        expected = {"version": version, "target": target, "variant": "codex", "entrypoint": entrypoint}
        if not isinstance(manifest, dict) or any(manifest.get(key) != value for key, value in expected.items()):
            return None
        if "execServer" in manifest:
            executor = f"bin/codex-exec-server{suffix}"
            if manifest["execServer"] != executor:
                return None
            required.append(executor)
        if not all(_regular_file(package / name) and os.access(package / name, os.X_OK) for name in required):
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return package / entrypoint


def managed_codex_executables(root: Path) -> list[Path]:
    """Lista pacotes locais completos em ordem de versão, sem buscar na rede."""
    try:
        target = _target()
        base = codex_bin_path(root)
        packages = list(base.iterdir()) if base.resolve() == base else []
    except (CodexInstallError, OSError, RuntimeError):
        return []
    found = []
    for package in packages:
        match = re.fullmatch(f"({VERSION})-{re.escape(target)}", package.name)
        if match and (path := _package_executable(package, match[1], target)):
            found.append((tuple(map(int, match[1].split("."))), path))
    return [path for _, path in sorted(found, key=lambda pair: pair[0], reverse=True)]


def _private_directory(path: Path) -> None:
    if path.resolve() != path:
        raise CodexInstallError("unsafe_install_directory", "O diretório do instalador deve permanecer dentro da instância.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def _keep_managed_files_untracked(base: Path) -> None:
    # Instâncias antigas podem ter regras locais que liberam a árvore de estado.
    ignore = base / ".gitignore"
    if ignore.resolve() != ignore or (ignore.exists() and not ignore.is_file()):
        raise CodexInstallError("unsafe_install_directory", "A proteção local do diretório do Codex CLI deve ser um arquivo regular.")
    with ignore.open("a+b") as stream:
        stream.seek(0)
        previous = stream.read()
        if previous.splitlines()[-1:] == [b"/*"]:
            return
        newline = b"\r\n" if b"\r\n" in previous else b"\n"
        if previous and not previous.endswith(b"\n"):
            stream.write(newline)
        stream.write(b"/*" + newline)


def _probe(executable: Path, expected_version: str, work: Path) -> None:
    try:
        completed = subprocess.run(
            [str(executable), "--version"], cwd=str(work), stdin=subprocess.DEVNULL, capture_output=True,
            env={**os.environ, "CODEX_HOME": str(work / "codex-home")}, encoding="utf-8", errors="replace",
            timeout=15, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise CodexInstallError("invalid_executable", "O Codex CLI baixado não pôde ser executado nesta plataforma.") from error
    if completed.returncode or completed.stdout.strip() != f"codex-cli {expected_version}":
        raise CodexInstallError("invalid_executable", "O binário baixado não confirmou a versão esperada do Codex CLI.")


def _publish_package(
    package: Path, destination: Path, version: str, target: str, work: Path, cancelled: Callable[[], bool],
) -> None:
    # No Windows, um verificador de arquivos pode deixar o executável temporariamente aberto.
    attempts = 6
    for attempt in range(attempts):
        _check_cancelled(cancelled)
        try:
            package.rename(destination)
            return
        except OSError as error:
            existing = _package_executable(destination, version, target)
            if existing is not None:
                _probe(existing, version, work)
                return
            if getattr(error, "winerror", None) not in {5, 32, 33} or attempt + 1 == attempts:
                raise
            time.sleep(0.15)


def managed_codex_release_executable(root: Path, release: CodexRelease) -> Path:
    """Retorna o caminho que o instalador reservará para este pacote oficial."""
    suffix = ".exe" if "-windows-" in release.target else ""
    return codex_bin_path(root) / f"{release.version}-{release.target}" / "bin" / f"codex{suffix}"


def install_codex(
    root: Path, report: Callable[[dict], None], cancelled: Callable[[], bool], *, release: CodexRelease | None = None,
) -> Path:
    """Instala a versão oficial estável e verifica o executável antes de publicá-lo.

    Usa apenas Python e rede HTTPS sob a conta atual. Preserva pacotes
    anteriores. Lança CodexInstallError em falhas operacionais ou cancelamento.
    """
    _check_cancelled(cancelled)
    root = root.resolve()
    if release is None:
        report({"message": "Consultando a distribuição oficial do Codex CLI."})
        release = latest_codex_release(cancelled)
    elif release.target != _target():
        raise CodexInstallError("unsupported_platform", "O pacote selecionado não corresponde à plataforma da instância.")
    target = release.target
    _check_cancelled(cancelled)
    base = codex_bin_path(root)
    destination = managed_codex_release_executable(root, release).parents[1]
    temporary = root / "tmp"
    try:
        _private_directory(temporary)
        _private_directory(base)
        _keep_managed_files_untracked(base)
        with tempfile.TemporaryDirectory(prefix="codex-install-", dir=temporary) as directory:
            work = Path(directory)
            existing = _package_executable(destination, release.version, target)
            if existing is not None:
                _probe(existing, release.version, work)
                _check_cancelled(cancelled)
                report({"message": "O pacote oficial do Codex CLI já está disponível na instância."})
                return existing
            if destination.exists() or destination.is_symlink():
                raise CodexInstallError("install_conflict", "O destino do Codex CLI já existe e não contém um pacote completo.")

            archive = work / "codex.tar.gz"
            report({"message": "Baixando o pacote oficial do Codex CLI."})
            _download(release, archive, report, cancelled)
            report({"message": "Extraindo e validando o pacote do Codex CLI."})
            package = work / "package"
            _unpack(archive, package, cancelled)
            executable = _package_executable(package, release.version, target)
            if executable is None:
                raise CodexInstallError("invalid_package", "O pacote não contém os componentes esperados do Codex CLI.")
            _probe(executable, release.version, work)
            relative_executable = executable.relative_to(package)
            _publish_package(package, destination, release.version, target, work, cancelled)
            report({"message": "Codex CLI instalado e validado na instância."})
            return destination / relative_executable
    except CodexInstallError:
        raise
    except (OSError, RuntimeError) as error:
        raise CodexInstallError("install_location_unavailable", "Não foi possível gravar o Codex CLI no estado da instância.") from error


def _relocated_configuration(root: Path, legacy: Path, destination: Path) -> tuple[Path, bytes, str, Path, str] | None:
    """Prepara a gravação de uma referência a um pacote completo movido ou ainda legado."""
    system = root / "configs" / "onmyoji-system.toml"
    if not os.path.lexists(system):
        return None
    if not _regular_file(system):
        raise StateLayoutError("A migração do Codex CLI exige uma configuração de instância regular.")
    previous = system.read_bytes()
    content = previous.decode("utf-8")
    document = tomllib.loads(content)
    options = document.get("codex")
    executable = options.get("executable") if isinstance(options, dict) else None
    if not isinstance(executable, str) or not executable:
        return None
    path = Path(executable)
    if not path.is_absolute():
        return None
    try:
        relative = path.relative_to(legacy)
    except ValueError:
        return None
    if len(relative.parts) != 3 or (package := _PACKAGE_DIRECTORY.fullmatch(relative.parts[0])) is None:
        return None
    source = legacy / relative.parts[0]
    target = destination / relative.parts[0]
    # Quando a operação anterior parou entre mover e salvar a configuração,
    # o pacote completo já está em state e a mesma referência pode ser reparada.
    present = source if os.path.lexists(source) else target
    version, platform_target = package.groups()
    if _package_executable(present, version, platform_target) != present / Path(*relative.parts[1:]):
        return None
    relocated = destination / relative
    options["executable"] = str(relocated)
    for match in _EXECUTABLE_VALUE.finditer(content):
        start, end = match.span(1)
        updated = content[:start] + json.dumps(str(relocated), ensure_ascii=False) + content[end:]
        if tomllib.loads(updated) == document:
            return system, previous, updated, relocated, version
    raise StateLayoutError("A referência legada ao Codex CLI não pôde ser atualizada sem alterar a configuração da instância.")


def migrate_managed_codex_packages(root: Path) -> list[str]:
    """Move pacotes nativos completos e preserva a seleção da instância.

    A migração é chamada com o daemon parado. Um conflito ou erro de
    validação impede a alteração da seleção e reverte os pacotes movidos
    nesta tentativa. Caminhos sem pacote reconhecido permanecem locais.
    """
    root = root.resolve()
    legacy, destination = legacy_codex_bin_path(root), codex_bin_path(root)
    if not os.path.lexists(legacy) and not os.path.lexists(destination):
        return []
    try:
        if legacy.resolve() != legacy or destination.resolve() != destination:
            raise StateLayoutError("A migração do Codex CLI exige diretórios sem redirecionamentos.")
        packages = []
        if legacy.is_dir():
            for package in sorted(legacy.iterdir()):
                version_target = _PACKAGE_DIRECTORY.fullmatch(package.name)
                if version_target and _package_executable(package, *version_target.groups()) is not None:
                    target = destination / package.name
                    if os.path.lexists(target):
                        raise StateLayoutError(f"A migração preservou os dois pacotes do Codex CLI em {package} e {target}.")
                    packages.append((package, target))
        reference = _relocated_configuration(root, legacy, destination)
        if not packages and reference is None:
            return []
        _private_directory(destination)
        _keep_managed_files_untracked(destination)
    except (CodexInstallError, OSError, ValueError) as error:
        raise StateLayoutError("Não foi possível preparar a migração dos pacotes do Codex CLI.") from error

    moved = []
    try:
        for source, target in packages:
            if _move_private_directory(source, target, "pacotes do Codex CLI", atomic=True):
                moved.append((source, target))
        if reference is not None:
            system, previous, updated, executable, version = reference
            temporary = root / "tmp"
            _private_directory(temporary)
            with tempfile.TemporaryDirectory(prefix="codex-migrate-", dir=temporary) as work:
                _probe(executable, version, Path(work))
            if system.read_bytes() != previous:
                raise StateLayoutError("A configuração do Codex CLI mudou durante a migração.")
            write_instance_text(root, system, updated)
    except (CodexInstallError, OSError, StateLayoutError) as error:
        for source, target in reversed(moved):
            _move_private_directory(target, source, "pacotes do Codex CLI", atomic=True)
        raise StateLayoutError("Não foi possível concluir a migração dos pacotes do Codex CLI.") from error
    return [str(source.relative_to(root)) for source, _ in moved]
