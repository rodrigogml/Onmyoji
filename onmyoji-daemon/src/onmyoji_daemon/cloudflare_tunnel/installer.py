"""Instala versões oficiais verificadas sem sobrescrever um executável anterior."""
from __future__ import annotations

import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Any, Callable
import urllib.request

from .configuration import TunnelConfiguration
from .exception import TunnelError


RELEASE_URL = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"


def windows_program_files() -> tuple[Path, ...]:
    """Obtém as raízes de programas instalados reconhecidas pelo Windows."""
    if os.name != "nt":
        return ()
    from ctypes import create_unicode_buffer, windll

    roots = []
    for folder in (0x26, 0x2a):  # CSIDL_PROGRAM_FILES e CSIDL_PROGRAM_FILESX86
        buffer = create_unicode_buffer(260)
        if windll.shell32.SHGetFolderPathW(None, folder, None, 0, buffer) == 0:
            root = Path(buffer.value)
            if root.is_absolute():
                roots.append(root)
    return tuple(dict.fromkeys(roots))


def system_cloudflared_paths() -> list[str]:
    """Localiza instalações no PATH do processo e nas pastas conhecidas, sem executar arquivos."""
    standard_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    names = (standard_name, asset_name())
    folders = [Path(entry.strip('"')) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry]
    if os.name == "nt":
        program_files = windows_program_files()
        folders.extend(base / folder for base in program_files for folder in ("cloudflared", "Cloudflare", "Cloudflare/Cloudflared"))
        package_roots = [base / "WinGet" / "Packages" for base in program_files]
        if local := os.environ.get("LOCALAPPDATA"):
            package_roots.append(Path(local) / "Microsoft" / "WinGet" / "Packages")
        for root in package_roots:
            if root.is_absolute() and root.is_dir() and not root.is_symlink():
                folders.extend(islice(root.glob("Cloudflare.cloudflared*"), 16))
    else:
        folders.extend(Path(value) for value in ("/usr/local/bin", "/usr/bin", "/bin", "/usr/local/sbin", "/usr/sbin", "/opt/cloudflared"))
    paths = set()
    result = []
    for folder in dict.fromkeys(folders):
        if not folder.is_absolute() or (os.name == "nt" and not re.fullmatch(r"[A-Za-z]:", folder.drive)):
            continue
        for name in names:
            candidate = folder / name
            try:
                # /bin may be the root-owned alias for /usr/bin on usr-merged Linux.
                if os.name != "nt" and folder == Path("/bin") and folder.is_symlink() and folder.resolve() == Path("/usr/bin"):
                    candidate = Path("/usr/bin") / name
                key = os.path.normcase(str(candidate))
                if key not in paths and candidate.is_file() and not candidate.is_symlink():
                    paths.add(key)
                    result.append(str(candidate))
            except OSError:
                continue
    return result


def runtime_cloudflared_path(executable: str) -> str:
    """Resolve a seleção no ambiente do processo e retorna só caminho absoluto."""
    found = shutil.which(executable)
    if not found and Path(executable).is_absolute() and Path(executable).is_file() and os.access(executable, os.X_OK):
        found = executable
    if not found or not Path(found).is_absolute():
        return ""
    path = Path(found)
    if os.name != "nt" and path.parent == Path("/bin") and path.parent.is_symlink() and path.parent.resolve() == Path("/usr/bin"):
        path = Path("/usr/bin") / path.name
    return str(path)


def _system_error_detail(error: BaseException) -> str:
    """Retorna classe e código operacional, sem caminhos ou saída de subprocessos."""
    code = getattr(error, "winerror", None)
    if code is not None:
        return f"{type(error).__name__}, WinError {code}"
    code = getattr(error, "errno", None)
    if code is not None:
        return f"{type(error).__name__}, errno {code}"
    if isinstance(error, subprocess.TimeoutExpired):
        return f"tempo limite de {error.timeout} segundos excedido"
    return type(error).__name__


def asset_name(system: str | None = None, machine: str | None = None) -> str:
    system, machine = (system or platform.system()).lower(), (machine or platform.machine()).lower()
    arch = "amd64" if machine in {"amd64", "x86_64"} else "arm64" if machine in {"arm64", "aarch64"} else ""
    if system == "windows" and arch == "amd64":
        return "cloudflared-windows-amd64.exe"
    if system == "linux" and arch:
        return f"cloudflared-linux-{arch}"
    raise TunnelError("unsupported_platform", "Instalação suporta Windows amd64 e Linux amd64/arm64.")


def _local_executable(path: str | Path) -> Path:
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise TunnelError("invalid_executable", "Informe o caminho absoluto do executável cloudflared.")
    candidate = Path(path)
    if not candidate.is_absolute():
        raise TunnelError("invalid_executable", "Informe o caminho absoluto do executável cloudflared.")
    try:
        for component in (candidate, *candidate.parents):
            if component.is_symlink() or (hasattr(component, "is_junction") and component.is_junction()):
                raise TunnelError("invalid_executable", "O executável cloudflared deve ser um arquivo regular, sem links ou junctions.")
        if not stat.S_ISREG(candidate.stat().st_mode):
            raise TunnelError("invalid_executable", "O caminho informado não é um arquivo regular do cloudflared.")
        return candidate.resolve()
    except (OSError, ValueError) as error:
        raise TunnelError("invalid_executable", f"Não foi possível validar o cloudflared existente ({_system_error_detail(error)}).") from error


def probe_cloudflared(path: str | Path) -> dict[str, str]:
    """Valida um arquivo regular sem links e identifica cloudflared em até dez segundos."""
    candidate = _local_executable(path)
    try:
        checked = subprocess.run([str(candidate), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, check=False,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise TunnelError("invalid_executable", f"Não foi possível validar o cloudflared existente ({_system_error_detail(error)}).") from error
    version = re.search(r"\bcloudflared version v?(\d{4}\.\d+\.\d+)\b", checked.stdout or "", re.IGNORECASE)
    if checked.returncode or version is None:
        raise TunnelError("invalid_executable", f"O executável não confirmou uma versão válida do cloudflared (código {checked.returncode}).")
    return {"executable": str(candidate), "version": version[1]}


class CloudflaredInstaller:
    def __init__(self, configuration: TunnelConfiguration):
        self.configuration = configuration

    @staticmethod
    def _release(version: str | None = None) -> dict[str, Any]:
        if version is not None and (not isinstance(version, str) or not re.fullmatch(r"v?\d{4}\.\d+\.\d+", version)):
            raise TunnelError("invalid_release", "Identificador da versão oficial inválido.")
        url = RELEASE_URL if version is None else RELEASE_URL.removesuffix("latest") + "tags/" + version
        request = urllib.request.Request(url, headers={"User-Agent": "Onmyoji-Daemon", "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                value = json.loads(response.read())
        except (OSError, ValueError) as error:
            raise TunnelError("release_unavailable", f"Não foi possível consultar a versão oficial do cloudflared ({_system_error_detail(error)}).") from error
        if not isinstance(value, dict):
            raise TunnelError("invalid_release", "Metadados da versão oficial inválidos.")
        return value

    def install(self, confirm: bool, install_directory: str | None = None, adopt: bool = False, progress: Callable[[str], None] | None = None, version: str | None = None) -> dict[str, Any]:
        """Verifica SHA-256 e --version antes de trocar apenas a referência ativa."""
        if confirm is not True:
            raise TunnelError("confirmation_required", "Instalação de cloudflared exige confirm=true.")
        report = progress or (lambda _value: None)
        settings = self.configuration.settings()
        previous = str(settings.get("cloudflared_executable", "cloudflared"))
        managed = str(settings.get("managed_version", ""))
        if previous != "cloudflared" and not managed and not adopt:
            raise TunnelError("adoption_required", "Executável externo configurado; use adopt=true para selecionar uma instalação gerenciada preservando o arquivo externo.")
        if install_directory is not None and (not isinstance(install_directory, str) or not Path(install_directory).is_absolute()):
            raise TunnelError("invalid_install_directory", "O diretório de instalação deve ser absoluto.")
        base = Path(install_directory or settings.get("install_directory") or self.configuration.path.parent / "bin").resolve()
        if base.is_relative_to(self.configuration.root) and not base.is_relative_to(self.configuration.path.parent.resolve()):
            raise TunnelError("invalid_install_directory", "A instalação dentro da instância deve permanecer no diretório do serviço.")
        report("consultando versão oficial")
        selected_version = version
        release = self._release(selected_version)
        if release.get("draft") or release.get("prerelease"):
            raise TunnelError("invalid_release", "Selecione uma versão oficial estável do cloudflared.")
        version = str(release.get("tag_name", ""))
        if not re.fullmatch(r"v?\d{4}\.\d+\.\d+", version):
            raise TunnelError("invalid_release", "Identificador da versão oficial inválido.")
        if selected_version is not None and version != selected_version:
            raise TunnelError("invalid_release", "A fonte oficial não confirmou a versão selecionada.")
        name = asset_name()
        matches = [asset for asset in release.get("assets", []) if asset.get("name") == name]
        if len(matches) != 1:
            raise TunnelError("asset_unavailable", "A versão oficial não oferece o binário desta plataforma.")
        asset = matches[0]
        digest = str(asset.get("digest", ""))
        if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
            raise TunnelError("release_digest_missing", "A versão oficial não fornece SHA-256 verificável para este binário.")
        url = str(asset.get("browser_download_url", ""))
        expected_url = f"https://github.com/cloudflare/cloudflared/releases/download/{version}/{name}"
        if url != expected_url:
            raise TunnelError("invalid_release", "Origem de download diferente do repositório oficial.")
        destination = base / "versions" / version / ("cloudflared.exe" if name.endswith(".exe") else "cloudflared")
        size = asset.get("size")
        if type(size) is not int or not 0 < size <= 256 * 1024 * 1024:
            raise TunnelError("invalid_release", "O tamanho declarado do binário oficial é inválido.")
        try:
            base.mkdir(parents=True, exist_ok=True)
            if not os.access(base, os.W_OK):
                raise TunnelError("install_permission_denied", "O diretório de instalação não permite gravação.")
            if shutil.disk_usage(base).free < size * 2:
                raise TunnelError("insufficient_space", "Não há espaço suficiente no diretório de instalação.")
        except OSError as error:
            raise TunnelError("install_permission_denied", f"Não foi possível criar ou acessar o diretório de instalação ({_system_error_detail(error)}).") from error
        temporary_root = self.configuration.root / "tmp"
        temporary_root.mkdir(parents=True, exist_ok=True)
        created = False
        try:
            with tempfile.TemporaryDirectory(prefix="cloudflared-install-", dir=temporary_root) as directory:
                staged = Path(directory) / destination.name
                report("baixando binário oficial")
                try:
                    with urllib.request.urlopen(url, timeout=60) as response, staged.open("wb") as output:
                        shutil.copyfileobj(response, output)
                except OSError as error:
                    raise TunnelError("download_failed", f"Não foi possível baixar cloudflared oficial ({_system_error_detail(error)}).") from error
                report("verificando tamanho e SHA-256 do download")
                actual = hashlib.sha256(staged.read_bytes()).hexdigest()
                if staged.stat().st_size != size or actual != digest.split(":", 1)[1].lower():
                    raise TunnelError("checksum_mismatch", "SHA-256 do binário não corresponde à versão oficial.")
                if os.name != "nt":
                    staged.chmod(staged.stat().st_mode | 0o111)
                report("validando executável")
                try:
                    checked = subprocess.run([str(staged), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, check=False)
                except (OSError, subprocess.SubprocessError) as error:
                    raise TunnelError("invalid_executable", f"Não foi possível validar o executável baixado ({_system_error_detail(error)}).") from error
                if checked.returncode or version.lstrip("v") not in checked.stdout:
                    raise TunnelError("invalid_executable", "O executável baixado não confirmou a versão esperada.")
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    if hashlib.sha256(destination.read_bytes()).hexdigest() != actual:
                        raise TunnelError("version_conflict", "O diretório desta versão contém outro binário; nenhum arquivo foi substituído.")
                else:
                    # O arquivo final é exclusivo: uma falha de cópia deve limpar
                    # também os bytes parciais, sem tocar numa versão preexistente.
                    with destination.open("xb") as output:
                        created = True
                        with staged.open("rb") as source:
                            shutil.copyfileobj(source, output)
                        output.flush()
                        os.fsync(output.fileno())
                    shutil.copystat(staged, destination)
                report("ativando referência da versão")
                before = {"previous_executable": previous, "previous_version": settings.get("managed_version", ""), "previous_digest": settings.get("managed_digest", "")}
                if previous == str(destination):
                    before = {key: settings.get(key, "") for key in before}
                self.configuration.configure_executable({"cloudflared_executable": str(destination), "install_directory": str(base), "managed_version": version, "managed_digest": digest.lower(), **before})
        except OSError as error:
            if created:
                destination.unlink(missing_ok=True)
            raise TunnelError("install_permission_denied", f"Não foi possível gravar o executável no diretório de instalação ({_system_error_detail(error)}).") from error
        except BaseException:
            if created:
                destination.unlink(missing_ok=True)
            raise
        return {"version": version, "digest": digest.lower(), "executable": str(destination), "previous_executable": before["previous_executable"]}

    def use_existing(self, confirm: bool, path: str | Path, *, expected_version: str | None = None,
                     expected_digest: str | None = None, managed_directory: str | None = None) -> dict[str, str]:
        """Seleciona um binário local validado sem download, cópia ou acesso ao cofre.

        Uma instalação externa não ganha a marca de release oficial gerenciada.
        Repetir a seleção atual conserva seus metadados e o rollback anterior.
        """
        if confirm is not True:
            raise TunnelError("confirmation_required", "Selecionar cloudflared existente exige confirm=true.")
        if expected_digest is not None:
            if not isinstance(expected_digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest):
                raise TunnelError("invalid_digest", "SHA-256 inválido para selecionar o executável.")
            try:
                candidate = _local_executable(path)
                if not 0 < candidate.stat().st_size <= 256 * 1024 * 1024:
                    raise TunnelError("invalid_executable", "O tamanho do executável selecionado é inválido.")
                with candidate.open("rb") as stream:
                    observed = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
            except (OSError, TypeError) as error:
                raise TunnelError("invalid_executable", "Não foi possível verificar os bytes do executável selecionado.") from error
            if observed != expected_digest:
                raise TunnelError("checksum_mismatch", "O executável selecionado mudou após a verificação.")
        elif expected_version is not None or managed_directory is not None:
            raise TunnelError("invalid_digest", "O SHA-256 é necessário para confirmar a versão gerenciada selecionada.")
        if expected_version is not None and (not isinstance(expected_version, str) or not re.fullmatch(r"v?\d{4}\.\d+\.\d+", expected_version)):
            raise TunnelError("invalid_release", "Versão esperada inválida para o executável selecionado.")
        if managed_directory is not None and (not isinstance(managed_directory, str) or not Path(managed_directory).is_absolute()):
            raise TunnelError("invalid_install_directory", "O diretório gerenciado precisa ser um caminho absoluto.")
        selected = probe_cloudflared(path)
        if expected_version is not None and selected["version"] != expected_version.removeprefix("v"):
            raise TunnelError("invalid_executable", "O executável não confirmou a versão selecionada.")
        settings = self.configuration.settings()
        previous = str(settings.get("cloudflared_executable") or "cloudflared")
        try:
            unchanged = Path(previous).is_absolute() and Path(previous).resolve() == Path(selected["executable"])
        except OSError:
            unchanged = False
        registration = {"managed_version": "", "managed_digest": ""}
        if managed_directory is not None:
            base = Path(managed_directory)
            selected_path = Path(selected["executable"])
            if (expected_version is None or not base.is_absolute() or selected_path.parent.parent != base / "versions"
                    or selected_path.parent.name.removeprefix("v") != expected_version.removeprefix("v")):
                raise TunnelError("invalid_install_directory", "O arquivo não pertence ao diretório da versão gerenciada selecionada.")
            registration = {"managed_version": expected_version, "managed_digest": expected_digest}
        if not unchanged:
            self.configuration.configure_executable({"cloudflared_executable": selected["executable"],
                                                     "install_directory": managed_directory or settings.get("install_directory") or str(Path(selected["executable"]).parent),
                                                     **registration, "previous_executable": previous,
                                                     "previous_version": str(settings.get("managed_version") or ""), "previous_digest": str(settings.get("managed_digest") or "")})
        elif managed_directory is not None:
            self.configuration.configure_executable({"install_directory": managed_directory, **registration})
        elif settings.get("managed_version") or settings.get("managed_digest"):
            # Uma execução válida não comprova que os bytes ainda sejam os da
            # release gerenciada; uma substituição externa remove essa marca.
            try:
                expected = "sha256:" + hashlib.sha256(Path(selected["executable"]).read_bytes()).hexdigest()
            except OSError as error:
                raise TunnelError("invalid_executable", f"Não foi possível verificar o binário gerenciado ({_system_error_detail(error)}).") from error
            if str(settings.get("managed_version") or "").removeprefix("v") != selected["version"] or settings.get("managed_digest") != expected:
                self.configuration.configure_executable({"managed_version": "", "managed_digest": ""})
        return {**selected, "previous_executable": previous}

    def rollback(self, confirm: bool) -> dict[str, Any]:
        """Restaura a referência anterior após validar sua execução, sem apagar versões."""
        if confirm is not True:
            raise TunnelError("confirmation_required", "Rollback de cloudflared exige confirm=true.")
        settings = self.configuration.settings()
        previous = str(settings.get("previous_executable", ""))
        executable = shutil.which(previous) or previous
        if not previous or not Path(executable).is_file():
            raise TunnelError("rollback_unavailable", "O executável anterior não está disponível para rollback.")
        digest = str(settings.get("previous_digest", ""))
        try:
            if digest and hashlib.sha256(Path(executable).read_bytes()).hexdigest() != digest.removeprefix("sha256:"):
                raise TunnelError("checksum_mismatch", "O executável anterior foi alterado desde a instalação.")
        except OSError as error:
            raise TunnelError("invalid_executable", f"Não foi possível verificar o executável anterior ({_system_error_detail(error)}).") from error
        try:
            checked = subprocess.run([executable, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise TunnelError("invalid_executable", f"Não foi possível validar o executável anterior ({_system_error_detail(error)}).") from error
        if checked.returncode or "cloudflared" not in checked.stdout.lower():
            raise TunnelError("invalid_executable", "O executável anterior não confirmou cloudflared.")
        version = str(settings.get("previous_version", ""))
        if version and version.lstrip("v") not in checked.stdout:
            raise TunnelError("invalid_executable", "O executável anterior não confirmou a versão registrada.")
        self.configuration.configure_executable({"cloudflared_executable": executable, "managed_version": version, "managed_digest": digest,
                                      "previous_executable": settings["cloudflared_executable"], "previous_version": settings.get("managed_version", ""),
                                      "previous_digest": settings.get("managed_digest", "")})
        return {"executable": executable, "version": version}


def inspect_cloudflared_directory(destination: str | Path, configured_executable: str = "", progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Localiza binários locais e compara suas versões à release oficial, sem escrita.

    Uma falha de rede ou de versão em um candidato não apaga os demais resultados.
    ``latest_error`` informa quando a atualidade da versão não foi confirmada.
    """
    if not isinstance(destination, (str, Path)) or not Path(destination).is_absolute():
        raise TunnelError("invalid_install_directory", "Informe um diretório ou executável absoluto do cloudflared.")
    directory = Path(destination)
    paths: list[Path] = []
    if directory.is_file() or directory.is_symlink():
        paths.append(directory)
    else:
        for folder in (directory, directory / "bin"):
            for name in ("cloudflared.exe", "cloudflared-windows-amd64.exe", "cloudflared"):
                candidate = folder / name
                if candidate.exists() or candidate.is_symlink():
                    paths.append(candidate)
        configured = Path(configured_executable) if configured_executable else None
        if configured is not None and configured.is_absolute() and configured.is_relative_to(directory):
            paths.append(configured)
    report = progress or (lambda _value: None)
    candidates, errors = [], []
    seen: set[str] = set()
    for path in paths:
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        report(f"validando executável local: {path}")
        try:
            candidates.append(probe_cloudflared(path))
        except TunnelError as error:
            errors.append({"executable": str(path), "code": error.code, "message": str(error)})
    report("consultando versão oficial mais recente do cloudflared")
    latest, latest_error = None, None
    try:
        release = CloudflaredInstaller._release()
        tag = str(release.get("tag_name") or "")
        if release.get("draft") or release.get("prerelease") or not re.fullmatch(r"v?\d{4}\.\d+\.\d+", tag):
            raise TunnelError("invalid_release", "A fonte oficial não confirmou uma versão estável válida do cloudflared.")
        latest = tag.removeprefix("v")
    except TunnelError as error:
        latest_error = str(error)
    update_available = any(tuple(map(int, item["version"].split("."))) < tuple(map(int, latest.split("."))) for item in candidates) if latest and candidates else None
    return {"candidates": candidates, "errors": errors, "latest_version": latest, "latest_error": latest_error, "update_available": update_available}
