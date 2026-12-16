"""Prepara um PHP CLI oficial privado para o assistente web no Windows."""

from __future__ import annotations

import hashlib
import http.client
import json
import platform
import re
import shutil
import stat
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


RELEASES_URL = "https://downloads.php.net/~windows/releases/"
VERSION_PATTERN = r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}"
MIB = 1024 * 1024
MAX_ZIP_BYTES = 128 * MIB
MAX_UNPACKED_BYTES = 512 * MIB
WINDOWS_DEVICE_NAMES = {
    "AUX", "CON", "NUL", "PRN", "CONIN$", "CONOUT$",
    *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "123456789¹²³"),
}


class WindowsPhpError(RuntimeError):
    """Indica falha operacional com código e mensagem para o instalador."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Package:
    version: str
    name: str
    sha256: str


class _OfficialRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc.lower() not in {"downloads.php.net", "windows.php.net", "www.php.net"}:
            raise WindowsPhpError("invalid_source", "O download do PHP foi redirecionado para uma origem não reconhecida.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    return build_opener(_OfficialRedirects()).open(Request(url, headers={"User-Agent": "Onmyoji-Setup"}), timeout=20)


def _architecture() -> str | None:
    if platform.system() != "Windows":
        return None
    machine = platform.machine().lower()
    if machine in {"amd64", "x86_64"}:
        return "x64"
    if machine in {"x86", "i386", "i686"}:
        return "x86"
    if machine in {"arm64", "aarch64"}:
        return "x64" if sys.getwindowsversion().build >= 22000 else "x86"
    return None


def _runtime_directory(root: Path) -> Path:
    return root / "state" / "web-runtime" / "php"


def windows_php_installation(root: Path) -> str | None:
    """Descreve a instalação opcional sem gravar arquivos nem consultar a rede."""
    arch = _architecture()
    if arch is None or not root.is_dir():
        return None
    return (
        f"Baixar o pacote oficial do PHP CLI ({arch}) e instalar em state/web-runtime/php sem alterar o PATH. "
        "O PHP requer o Microsoft Visual C++ Redistributable v14 correspondente."
    )


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _local_executable(path: Path) -> bool:
    try:
        return path.resolve() == path and path.is_file()
    except (OSError, RuntimeError):
        return False


def windows_php_candidates(root: Path) -> list[Path]:
    """Lista executáveis privados da instância, da versão mais recente à mais antiga."""
    arch = _architecture()
    if arch is None:
        return []
    candidates = []
    root = root.resolve()
    # O painel também é a entrada do atualizador que migra a instalação anterior.
    for base in (_runtime_directory(root), root / "configs/web-runtime/php"):
        try:
            if base.resolve() != base:
                continue
            for package in base.iterdir():
                version = re.fullmatch(f"({VERSION_PATTERN})-{arch}", package.name)
                executable = package / "php.exe"
                if version is not None and _local_executable(executable):
                    candidates.append((_version_key(version[1]), executable))
        except (OSError, RuntimeError):
            continue
    return [path for _, path in sorted(candidates, key=lambda item: item[0], reverse=True)]


def _latest_package(arch: str) -> _Package:
    try:
        with _open(RELEASES_URL + "releases.json") as response:
            raw = response.read(MIB + 1)
        if len(raw) > MIB:
            raise ValueError
        releases = json.loads(raw)
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise WindowsPhpError("release_unavailable", "Não foi possível consultar a distribuição oficial do PHP.") from error
    if not isinstance(releases, dict):
        raise WindowsPhpError("release_unavailable", "A distribuição oficial do PHP retornou dados inválidos.")

    packages = []
    for release in releases.values():
        if not isinstance(release, dict):
            continue
        version = release.get("version")
        if not isinstance(version, str) or not re.fullmatch(VERSION_PATTERN, version) or _version_key(version) < (8, 1, 0):
            continue
        for variant, details in release.items():
            compiler = re.fullmatch(rf"nts-((?:vs|vc)[0-9]{{1,3}})-{arch}", variant)
            if not compiler or not isinstance(details, dict) or not isinstance(details.get("zip"), dict):
                continue
            bundle = details["zip"]
            name = f"php-{version}-nts-Win32-{compiler[1]}-{arch}.zip"
            digest = bundle.get("sha256")
            if bundle.get("path") == name and isinstance(digest, str) and re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                packages.append((_version_key(version), int(compiler[1][2:]), _Package(version, name, digest.lower())))
    if not packages:
        raise WindowsPhpError("package_unavailable", f"A distribuição oficial não oferece um pacote verificável do PHP CLI para Windows {arch}.")
    return max(packages, key=lambda item: (item[0], item[1]))[2]


def _download(package: _Package, destination: Path, report: Callable[[str], None]) -> None:
    for location in (RELEASES_URL, RELEASES_URL + "archives/"):
        try:
            response = _open(location + package.name)
        except HTTPError as error:
            if error.code in {404, 410} and location == RELEASES_URL:
                error.close()
                continue
            raise WindowsPhpError("download_failed", "Não foi possível baixar o pacote oficial do PHP CLI.") from error
        except OSError as error:
            raise WindowsPhpError("download_failed", "Não foi possível baixar o pacote oficial do PHP CLI.") from error

        digest = hashlib.sha256()
        total = 0
        last_report = time.monotonic()
        with response, destination.open("xb") as output:
            while True:
                try:
                    chunk = response.read(MIB)
                except (OSError, http.client.HTTPException) as error:
                    raise WindowsPhpError("download_failed", "A transferência do pacote do PHP CLI foi interrompida.") from error
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ZIP_BYTES:
                    raise WindowsPhpError("invalid_package", "O pacote do PHP CLI excede o tamanho permitido.")
                digest.update(chunk)
                output.write(chunk)
                now = time.monotonic()
                if now - last_report >= 2:
                    report(f"Baixando o pacote oficial do PHP CLI ({total // MIB} MiB recebidos).")
                    last_report = now
        if digest.hexdigest() != package.sha256:
            raise WindowsPhpError("checksum_mismatch", "O SHA-256 do pacote do PHP CLI não corresponde ao publicado na distribuição oficial.")
        return


def _entry_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(
        part == ".." or part.endswith((".", " ")) or re.search(r'[\x00-\x1f\x7f<>:"\\|?*]', part)
        or part.partition(".")[0].rstrip().upper() in WINDOWS_DEVICE_NAMES
        for part in path.parts
    ):
        raise WindowsPhpError("invalid_package", "O pacote do PHP CLI contém um caminho inválido.")
    return path


def _extract(archive: Path, directory: Path) -> None:
    directory.mkdir()
    try:
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if len(entries) > 2048 or sum(info.file_size for info in entries) > MAX_UNPACKED_BYTES:
                raise WindowsPhpError("invalid_package", "O pacote do PHP CLI excede os limites de extração.")
            seen: set[str] = set()
            for entry in entries:
                relative = _entry_path(entry.orig_filename)
                key = relative.as_posix().casefold()
                mode = stat.S_IFMT(entry.external_attr >> 16)
                normal = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
                if key in seen or mode not in {0, normal}:
                    raise WindowsPhpError("invalid_package", "O pacote do PHP CLI contém links ou entradas duplicadas.")
                seen.add(key)
                target = directory.joinpath(*relative.parts)
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(entry) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output, length=MIB)
    except WindowsPhpError:
        raise
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
        raise WindowsPhpError("invalid_package", "O pacote do PHP CLI não pôde ser extraído.") from error


def _ensure_local_directory(path: Path) -> None:
    if path.resolve() != path:
        raise WindowsPhpError("unsafe_directory", "A pasta do PHP CLI deve permanecer dentro da instância.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def _ignore_packages(directory: Path) -> None:
    # Mantém a cópia privada também em instâncias com regras Git próprias.
    ignore = directory / ".gitignore"
    if ignore.resolve() != ignore or (ignore.exists() and not ignore.is_file()):
        raise WindowsPhpError("unsafe_directory", "A proteção Git da pasta do PHP CLI deve ser um arquivo regular.")
    with ignore.open("a+b") as stream:
        stream.seek(0)
        previous = stream.read()
        if previous.splitlines()[-1:] == [b"/*"]:
            return
        newline = b"\r\n" if b"\r\n" in previous else b"\n"
        if previous and not previous.endswith(b"\n"):
            stream.write(newline)
        stream.write(b"/*" + newline)


def _publish(package: Path, destination: Path, validate: Callable[[Path], bool]) -> Path:
    executable = destination / "php.exe"
    for attempt in range(6):
        try:
            package.rename(destination)
            return executable
        except OSError as error:
            if _local_executable(executable) and validate(executable):
                return executable
            if not isinstance(error, PermissionError) or attempt == 5:
                raise
            # O antivírus pode manter um executável recém-validado aberto no Windows.
            time.sleep(0.15)
    raise AssertionError("inaccessible publication state")


def install_windows_php(root: Path, validate: Callable[[Path], bool], *, report: Callable[[str], None] = print) -> Path:
    """Instala o ZIP oficial e devolve o caminho absoluto do PHP CLI validado.

    Deve ser chamada depois do consentimento. Valida o SHA-256 antes de extrair,
    testa o executável antes de publicá-lo e mantém versões existentes. Falhas
    operacionais são apresentadas como WindowsPhpError.
    """
    arch = _architecture()
    if arch is None:
        raise WindowsPhpError("unsupported_platform", "A instalação assistida do PHP não está disponível nesta arquitetura do Windows.")
    root = root.resolve()
    for candidate in windows_php_candidates(root):
        if validate(candidate):
            report("O PHP CLI da instância já está disponível.")
            return candidate

    report("Consultando a distribuição oficial do PHP CLI.")
    release = _latest_package(arch)
    base = _runtime_directory(root)
    temporary = root / "tmp"
    destination = base / f"{release.version}-{arch}"
    try:
        _ensure_local_directory(base)
        _ensure_local_directory(temporary)
        _ignore_packages(base)
        with tempfile.TemporaryDirectory(prefix="php-windows-", dir=temporary) as folder:
            if destination.exists() or destination.is_symlink():
                executable = destination / "php.exe"
                if _local_executable(executable) and validate(executable):
                    report("O PHP CLI da instância já está disponível.")
                    return executable
                raise WindowsPhpError("package_conflict", "A pasta desta versão do PHP CLI já existe e não contém um executável válido.")

            work = Path(folder)
            archive = work / "php.zip"
            report(f"Baixando o pacote oficial do PHP CLI {release.version} ({arch}).")
            _download(release, archive, report)
            report("Verificando os recursos do PHP CLI para o assistente web.")
            package = work / "package"
            _extract(archive, package)
            candidate = package / "php.exe"
            if not _local_executable(candidate) or not validate(candidate):
                raise WindowsPhpError(
                    "invalid_executable",
                    f"O PHP CLI baixado não iniciou com os recursos exigidos. Confira o Microsoft Visual C++ Redistributable v14 ({arch}) e tente novamente.",
                )
            executable = _publish(package, destination, validate)
            report("PHP CLI instalado e validado na instância.")
            return executable
    except WindowsPhpError:
        raise
    except (OSError, RuntimeError) as error:
        raise WindowsPhpError("installation_failed", "Não foi possível gravar o PHP CLI na área de runtime da instância.") from error
