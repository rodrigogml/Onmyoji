"""Instala e atualiza o cloudflared com releases oficiais verificadas."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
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
import time
from typing import Any, Callable, Iterator
import urllib.request

from ..rpc import RpcError
from ..state_layout import cloudflared_bin_path
from .configuration import CloudflaredConfiguration
from .exception import TunnelError
from .installation_paths import ensure_cloudflared_outside_configs, managed_cloudflared_directory, validate_managed_cloudflared_path


RELEASE_URL = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"
MAX_BINARY_SIZE = 256 * 1024 * 1024


@dataclass(frozen=True)
class _OfficialRelease:
    version: str
    asset_name: str
    url: str
    size: int
    digest: str


@contextmanager
def managed_cloudflared_removal_lock(root: Path, *, timeout: float = 0) -> Iterator[None]:
    """Serializa alterações no executável com a partida dos conectores locais."""
    from ..setup_initial import InitialSetupError, initial_installation_lock

    deadline = time.monotonic() + timeout
    with ExitStack() as lock:
        while True:
            try:
                lock.enter_context(initial_installation_lock(root, filename="cloudflared-removal.lock"))
                break
            except InitialSetupError as error:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TunnelError("executable_busy", "Outra operação com o executável está em andamento. Tente novamente.") from error
                time.sleep(min(0.05, remaining))
        yield


def is_managed_cloudflared_path(root: Path, executable: str) -> bool:
    """Reconhece referências às releases gerenciadas, inclusive caminhos ausentes."""
    if not executable or not (path := Path(executable)).is_absolute():
        return False
    versions = cloudflared_bin_path(root) / "versions"
    try:
        names = ("cloudflared", "cloudflared.exe", asset_name())
        return any(candidate.parent.parent == versions and re.fullmatch(r"v?\d{4}\.\d+\.\d+", candidate.parent.name)
                   and candidate.name.casefold() in names for candidate in (path, path.resolve()))
    except (OSError, RuntimeError, TunnelError):
        return False


def managed_cloudflared_binaries(root: Path) -> list[Path]:
    """Enumera arquivos regulares nos diretórios das releases gerenciadas."""
    versions = managed_cloudflared_directory(root) / "versions"
    validate_managed_cloudflared_path(root, versions)
    binaries = []
    if not versions.is_dir():
        return binaries
    names = ("cloudflared", "cloudflared.exe", asset_name())
    for folder in versions.iterdir():
        if not re.fullmatch(r"v?\d{4}\.\d+\.\d+", folder.name):
            continue
        for name in names:
            candidate = folder / name
            try:
                validate_managed_cloudflared_path(root, candidate)
                if stat.S_ISREG(candidate.lstat().st_mode):
                    binaries.append(candidate)
            except (FileNotFoundError, TunnelError):
                continue
    return binaries


def managed_cloudflared_connector_in_use(root: Path, call_status: Callable[[], Any]) -> bool:
    """Consulta os conectores do catálogo antes de remover uma release gerenciada."""
    try:
        status = call_status()
        if not isinstance(status, dict) or not isinstance(status.get("tunnels"), list):
            raise ValueError("tunnels")
        return any(item.get("running") is True and is_managed_cloudflared_path(root, str(item.get("executable") or ""))
                   for item in status["tunnels"])
    except (RpcError, TunnelError, OSError, TypeError, ValueError, AttributeError) as error:
        if isinstance(error, RpcError) and error.code in {"service_not_registered", "service_unavailable"}:
            return False
        raise TunnelError("executable_status_unavailable", "Não foi possível verificar os conectores locais. Tente novamente.") from error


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


def system_cloudflared_paths(*, root: Path | None = None) -> list[str]:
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
                if root is not None:
                    ensure_cloudflared_outside_configs(root, candidate)
                # /bin may be the root-owned alias for /usr/bin on usr-merged Linux.
                if os.name != "nt" and folder == Path("/bin") and folder.is_symlink() and folder.resolve() == Path("/usr/bin"):
                    candidate = Path("/usr/bin") / name
                key = os.path.normcase(str(candidate))
                if key not in paths and candidate.is_file() and not candidate.is_symlink():
                    paths.add(key)
                    result.append(str(candidate))
            except (OSError, TunnelError):
                continue
    return result


def runtime_cloudflared_path(executable: str, *, root: Path | None = None) -> str:
    """Resolve a seleção no ambiente do processo e retorna só caminho absoluto."""
    found = shutil.which(executable)
    if not found and Path(executable).is_absolute() and Path(executable).is_file() and os.access(executable, os.X_OK):
        found = executable
    if not found or not Path(found).is_absolute():
        return ""
    path = Path(found)
    if root is not None:
        try:
            if path.is_relative_to(cloudflared_bin_path(root)):
                validate_managed_cloudflared_path(root, path)
            return str(ensure_cloudflared_outside_configs(root, path))
        except TunnelError:
            return ""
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


def probe_cloudflared(
    path: str | Path, *, root: Path | None = None, timeout: float = 10, env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Valida um arquivo regular sem links e identifica a versão dentro do prazo.

    Quando informado, env substitui o ambiente herdado pelo processo da sonda.
    """
    if root is not None:
        ensure_cloudflared_outside_configs(root, path)
    candidate = _local_executable(path)
    try:
        checked = subprocess.run([str(candidate), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False, env=env,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise TunnelError("invalid_executable", f"Não foi possível validar o cloudflared existente ({_system_error_detail(error)}).") from error
    version = re.search(r"\bcloudflared version v?(\d{4}\.\d+\.\d+)\b", checked.stdout or "", re.IGNORECASE)
    if checked.returncode or version is None:
        raise TunnelError("invalid_executable", f"O executável não confirmou uma versão válida do cloudflared (código {checked.returncode}).")
    return {"executable": str(candidate), "version": version[1]}


class CloudflaredInstaller:
    def __init__(self, configuration: CloudflaredConfiguration):
        self.configuration = configuration

    def _previous_selection(self, settings: dict[str, Any]) -> dict[str, str]:
        path = str(settings.get("cloudflared_executable") or "cloudflared")
        if path != "cloudflared":
            try:
                ensure_cloudflared_outside_configs(self.configuration.root, path)
            except TunnelError:
                return {"previous_executable": "", "previous_version": "", "previous_digest": ""}
        return {"previous_executable": path, "previous_version": str(settings.get("managed_version") or ""),
                "previous_digest": str(settings.get("managed_digest") or "")}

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

    def _official_asset(self, selected_version: str | None = None) -> _OfficialRelease:
        release = self._release(selected_version)
        if release.get("draft") or release.get("prerelease"):
            raise TunnelError("invalid_release", "Selecione uma versão oficial estável do cloudflared.")
        version = str(release.get("tag_name", ""))
        if not re.fullmatch(r"v?\d{4}\.\d+\.\d+", version):
            raise TunnelError("invalid_release", "Identificador da versão oficial inválido.")
        if selected_version is not None and version != selected_version:
            raise TunnelError("invalid_release", "A fonte oficial não confirmou a versão selecionada.")
        name = asset_name()
        assets = release.get("assets")
        matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name] if isinstance(assets, list) else []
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
        size = asset.get("size")
        if type(size) is not int or not 0 < size <= MAX_BINARY_SIZE:
            raise TunnelError("invalid_release", "O tamanho declarado do binário oficial é inválido.")
        return _OfficialRelease(version, name, url, size, digest.lower())

    def _staging_root(self) -> Path:
        root = self.configuration.root
        temporary_root = root / "tmp"
        validate_managed_cloudflared_path(root, temporary_root)
        temporary_root.mkdir(parents=True, exist_ok=True)
        return temporary_root

    @staticmethod
    def _matches_release(path: Path, release: _OfficialRelease) -> bool:
        with path.open("rb") as stream:
            return (os.fstat(stream.fileno()).st_size == release.size
                    and "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() == release.digest)

    def _stage_release(self, path: Path, release: _OfficialRelease, report: Callable[[str], None]) -> None:
        report("baixando binário oficial")
        try:
            with urllib.request.urlopen(release.url, timeout=60) as response, path.open("wb") as output:
                remaining = release.size + 1
                while remaining and (chunk := response.read(min(remaining, 1024 * 1024))):
                    output.write(chunk)
                    remaining -= len(chunk)
        except OSError as error:
            raise TunnelError("download_failed", f"Não foi possível baixar cloudflared oficial ({_system_error_detail(error)}).") from error
        report("verificando tamanho e SHA-256 do download")
        if not self._matches_release(path, release):
            raise TunnelError("checksum_mismatch", "SHA-256 ou tamanho do binário não corresponde à versão oficial.")
        if os.name != "nt":
            path.chmod(path.stat().st_mode | 0o111)
        report("validando executável")
        if probe_cloudflared(path)["version"] != release.version.removeprefix("v"):
            raise TunnelError("invalid_executable", "O executável baixado não confirmou a versão esperada.")

    def install(self, confirm: bool, install_directory: str | None = None, adopt: bool = False, progress: Callable[[str], None] | None = None, version: str | None = None) -> dict[str, Any]:
        """Verifica SHA-256 e --version antes de trocar apenas a referência ativa."""
        if confirm is not True:
            raise TunnelError("confirmation_required", "Instalação de cloudflared exige confirm=true.")
        report = progress or (lambda _value: None)
        settings = self.configuration.settings()
        before = self._previous_selection(settings)
        previous = before["previous_executable"]
        managed = str(settings.get("managed_version", ""))
        if previous and previous != "cloudflared" and not managed and not adopt:
            raise TunnelError("adoption_required", "Executável externo configurado; use adopt=true para selecionar uma instalação gerenciada preservando o arquivo externo.")
        base = managed_cloudflared_directory(self.configuration.root, install_directory)
        validate_managed_cloudflared_path(self.configuration.root, base / "versions")
        report("consultando versão oficial")
        release = self._official_asset(version)
        version = release.version
        destination = base / "versions" / version / ("cloudflared.exe" if release.asset_name.endswith(".exe") else "cloudflared")
        validate_managed_cloudflared_path(self.configuration.root, destination)
        if (previous == str(destination) and managed == version and settings.get("managed_digest") == release.digest
                and destination.is_file()):
            try:
                if self._matches_release(destination, release):
                    return {"status": "already_current", "version": version, "digest": release.digest, "executable": previous,
                            "previous_executable": str(settings.get("previous_executable") or "")}
            except OSError as error:
                raise TunnelError("invalid_executable", f"Não foi possível verificar a versão instalada ({_system_error_detail(error)}).") from error
        try:
            base.mkdir(parents=True, exist_ok=True)
            if not os.access(base, os.W_OK):
                raise TunnelError("install_permission_denied", "O diretório de instalação não permite gravação.")
            if shutil.disk_usage(base).free < release.size * 2:
                raise TunnelError("insufficient_space", "Não há espaço suficiente no diretório de instalação.")
        except OSError as error:
            raise TunnelError("install_permission_denied", f"Não foi possível criar ou acessar o diretório de instalação ({_system_error_detail(error)}).") from error
        temporary_root = self._staging_root()
        created = False
        try:
            with tempfile.TemporaryDirectory(prefix="cloudflared-install-", dir=temporary_root) as directory:
                staged = Path(directory) / destination.name
                self._stage_release(staged, release, report)
                validate_managed_cloudflared_path(self.configuration.root, destination)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    if not self._matches_release(destination, release):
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
                if previous == str(destination):
                    before = {key: settings[key] for key in before if key in settings}
                self.configuration.configure_executable({"cloudflared_executable": str(destination), "install_directory": str(base), "managed_version": version, "managed_digest": release.digest, **before})
        except OSError as error:
            if created:
                destination.unlink(missing_ok=True)
            raise TunnelError("install_permission_denied", f"Não foi possível gravar o executável no diretório de instalação ({_system_error_detail(error)}).") from error
        except BaseException:
            if created:
                destination.unlink(missing_ok=True)
            raise
        return {"version": version, "digest": release.digest, "executable": str(destination), "previous_executable": before.get("previous_executable", "")}

    def _external_candidate(self, executable: str | Path) -> tuple[Path, os.stat_result]:
        root = self.configuration.root
        ensure_cloudflared_outside_configs(root, executable)
        candidate = _local_executable(executable)
        native_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
        if candidate.name.casefold() not in {native_name, asset_name()} or candidate.is_relative_to(cloudflared_bin_path(root)):
            raise TunnelError("invalid_executable", "Selecione um executável cloudflared externo desta plataforma.")
        if os.name == "nt":
            from ctypes import windll

            if not re.fullmatch(r"[A-Za-z]:", candidate.drive) or windll.kernel32.GetDriveTypeW(candidate.anchor) not in {2, 3, 6}:
                raise TunnelError("invalid_executable", "O executável do cloudflared deve estar em um disco local.")
        info = candidate.lstat()
        if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BINARY_SIZE
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise TunnelError("invalid_executable", "O executável precisa ser um arquivo regular de até 256 MiB.")
        return candidate, info

    @staticmethod
    def _file_revision(info: os.stat_result) -> tuple[int, ...]:
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)

    def _check_external_candidate(self, executable: str | Path, destination: Path, original: os.stat_result) -> None:
        try:
            path, info = self._external_candidate(executable)
            if path == destination and self._file_revision(info) == self._file_revision(original):
                return
        except (OSError, TunnelError) as error:
            raise TunnelError("stale_executable", "O executável selecionado mudou durante a atualização. Confira a seleção e tente novamente.") from error
        raise TunnelError("stale_executable", "O executável selecionado mudou durante a atualização. Confira a seleção e tente novamente.")

    @staticmethod
    def _replace_external_file(staged: Path, destination: Path, backup: Path) -> None:
        if os.name != "nt":
            staged.replace(destination)
            return
        from ctypes import get_last_error, WinDLL, WinError, wintypes

        replace_file = WinDLL("kernel32", use_last_error=True).ReplaceFileW
        replace_file.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID)
        replace_file.restype = wintypes.BOOL
        # ReplaceFileW mantém a DACL do destino e fornece backup na mesma unidade.
        if not replace_file(str(destination), str(staged), str(backup), 0, None, None):
            raise WinError(get_last_error())

    def _publish_external_replacement(
        self, executable: str | Path, destination: Path, original: os.stat_result, staged: Path, backup: Path,
        stage_revision: tuple[int, ...],
    ) -> None:
        for attempt in range(4):
            self._check_external_candidate(executable, destination, original)
            if self._file_revision(staged.lstat()) != stage_revision:
                raise TunnelError("checksum_mismatch", "A cópia verificada mudou durante a atualização.")
            try:
                self._replace_external_file(staged, destination, backup)
                return
            except OSError as error:
                if getattr(error, "winerror", None) not in {32, 33} or backup.exists() or attempt == 3:
                    raise
                time.sleep((attempt + 1) / 100)

    def _external_update_result(self, status: str, destination: Path, release: _OfficialRelease) -> dict[str, str]:
        result = {"status": status, "version": release.version, "digest": release.digest, "executable": str(destination)}
        try:
            if status == "updated" and not self._matches_release(destination, release):
                return {"status": status, "executable": str(destination),
                        "message": "O executável mudou após a troca. Confira a versão atual no painel Cloudflare."}
            self.configuration.record_verified_external(destination, release.version, release.digest)
        except (OSError, TunnelError):
            result["message"] = "Não foi possível registrar a versão verificada para exibição no painel Cloudflare."
        return result

    def update_external(
        self, confirm: bool, executable: str | Path, progress: Callable[[str], None] | None = None, *,
        before_replace: Callable[[], None] | None = None,
    ) -> dict[str, str]:
        """Atualiza a seleção externa já resolvida pelo chamador, sem reconfigurá-la.

        before_replace só roda quando a release oficial já passou por todas as verificações.
        confirmation_required exige confirmação, stale_executable indica alteração
        concorrente e downgrade_refused protege uma versão local mais recente.
        external_update_permission_denied preserva o erro operacional sanitizado.
        external_update_recovery_required mantém o backup para recuperação manual.
        """
        if confirm is not True:
            raise TunnelError("confirmation_required", "Atualizar cloudflared exige confirm=true.")
        report = progress or (lambda _value: None)
        directories = []
        recovery_dir = None
        try:
            destination, original = self._external_candidate(executable)
            report("consultando versão oficial")
            release = self._official_asset()
            if self._matches_release(destination, release):
                self._check_external_candidate(executable, destination, original)
                return self._external_update_result("already_current", destination, release)
            self._check_external_candidate(executable, destination, original)
            environment = {key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR"}}
            try:
                current_version = probe_cloudflared(destination, timeout=2, env=environment)["version"]
            except TunnelError:
                current_version = None
            if current_version and tuple(map(int, current_version.split("."))) > tuple(map(int, release.version.removeprefix("v").split("."))):
                raise TunnelError("downgrade_refused", "O executável selecionado é mais recente que a versão oficial estável.")
            stage = Path(tempfile.mkdtemp(prefix="cloudflared-update-", dir=self._staging_root()))
            directories.append(stage)
            staged = stage / destination.name
            self._stage_release(staged, release, report)
            replacement_dir = stage
            if stage.stat().st_dev != original.st_dev:
                if destination.is_relative_to(self.configuration.root):
                    raise TunnelError("external_update_cross_volume", "Não foi possível preparar a troca atômica deste executável dentro da instância.")
                # O download fica em tmp/. A troca precisa de uma cópia na unidade do destino.
                replacement_dir = Path(tempfile.mkdtemp(prefix=".cloudflared-update-", dir=destination.parent))
                directories.append(replacement_dir)
                prepared = replacement_dir / destination.name
                shutil.copyfile(staged, prepared)
                staged = prepared
                if not self._matches_release(staged, release):
                    raise TunnelError("checksum_mismatch", "A cópia para a unidade do executável mudou durante a atualização.")
            with staged.open("r+b") as output:
                if os.name != "nt":
                    owner = os.fstat(output.fileno())
                    if (owner.st_uid, owner.st_gid) != (original.st_uid, original.st_gid):
                        os.fchown(output.fileno(), original.st_uid, original.st_gid)
                    shutil.copystat(destination, staged)
                os.fsync(output.fileno())
            stage_revision = self._file_revision(staged.lstat())
            backup = replacement_dir / "previous-cloudflared.exe"
            report("atualizando o executável selecionado no mesmo caminho")
            self._check_external_candidate(executable, destination, original)
            if before_replace is not None:
                before_replace()
            try:
                self._publish_external_replacement(executable, destination, original, staged, backup, stage_revision)
            except OSError:
                if backup.exists():
                    try:
                        if destination.exists():
                            raise FileExistsError
                        backup.replace(destination)
                    except OSError as error:
                        recovery_dir = replacement_dir
                        raise TunnelError("external_update_recovery_required",
                                          f"Não foi possível restaurar o executável. A cópia anterior foi preservada em {backup}.") from error
                raise
            return self._external_update_result("updated", destination, release)
        except OSError as error:
            raise TunnelError("external_update_permission_denied",
                              f"Não foi possível atualizar o executável no caminho selecionado ({_system_error_detail(error)}).") from error
        finally:
            for directory in directories:
                if directory != recovery_dir:
                    shutil.rmtree(directory, ignore_errors=True)

    def uninstall(self, confirm: bool) -> dict[str, str]:
        """Remove releases gerenciadas e libera suas referências no arquivo de configuração.

        confirmation_required exige confirmação explícita. uninstall_permission_denied
        informa falhas de acesso. uninstall_recovery_required informa falhas ao
        restaurar arquivos após uma remoção interrompida.
        """
        if confirm is not True:
            raise TunnelError("confirmation_required", "Desinstalar cloudflared exige confirm=true.")
        root = self.configuration.root
        try:
            binaries = managed_cloudflared_binaries(root)
            settings = self.configuration.settings()
            current = str(settings.get("cloudflared_executable") or "cloudflared")
            previous = str(settings.get("previous_executable") or "")
            changes = {}
            if is_managed_cloudflared_path(root, current):
                fallback = ""
                if not is_managed_cloudflared_path(root, previous):
                    fallback = runtime_cloudflared_path(previous, root=root) if previous else ""
                    if is_managed_cloudflared_path(root, fallback):
                        fallback = ""
                changes.update(cloudflared_executable=fallback or "cloudflared", managed_version="", managed_digest="",
                               previous_executable="", previous_version="", previous_digest="")
            elif is_managed_cloudflared_path(root, previous):
                changes.update(previous_executable="", previous_version="", previous_digest="")
            if settings.get("install_directory"):
                changes["install_directory"] = ""
            self._remove_versions(binaries, changes)
        except OSError as error:
            raise TunnelError("uninstall_permission_denied", f"Não foi possível remover a instalação gerenciada ({_system_error_detail(error)}).") from error
        return {"status": "uninstalled"}

    def _remove_versions(self, binaries: list[Path], changes: dict[str, str]) -> None:
        if not binaries:
            if changes:
                self.configuration.configure_executable(changes)
            return
        root = self.configuration.root
        temporary_root = root / "tmp"
        validate_managed_cloudflared_path(root, temporary_root)
        temporary_root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix="cloudflared-uninstall-", dir=temporary_root))
        moved = []
        try:
            for binary in binaries:
                validate_managed_cloudflared_path(root, binary)
                staged = binary.replace(stage / (binary.parent.name + "-" + binary.name))
                moved.append((binary, staged))
            if changes:
                self.configuration.configure_executable(changes)
        except BaseException:
            try:
                for original, staged in reversed(moved):
                    staged.replace(original)
            except OSError as error:
                raise TunnelError("uninstall_recovery_required", f"Não foi possível restaurar uma versão. Os arquivos restantes estão em {stage}.") from error
            shutil.rmtree(stage, ignore_errors=True)
            raise
        shutil.rmtree(stage, ignore_errors=True)

    def use_existing(self, confirm: bool, path: str | Path, *, expected_version: str | None = None,
                     expected_digest: str | None = None, managed_directory: str | None = None) -> dict[str, str]:
        """Seleciona um binário local validado sem download, cópia ou acesso ao cofre.

        Uma instalação externa não ganha a marca de release oficial gerenciada.
        Repetir a seleção atual conserva seus metadados e o rollback anterior.
        """
        if confirm is not True:
            raise TunnelError("confirmation_required", "Selecionar cloudflared existente exige confirm=true.")
        ensure_cloudflared_outside_configs(self.configuration.root, path)
        base = managed_cloudflared_directory(self.configuration.root, managed_directory) if managed_directory is not None else None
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
        if base is not None:
            selected_path = Path(selected["executable"])
            if (expected_version is None or selected_path.parent.parent != base / "versions"
                    or selected_path.parent.name.removeprefix("v") != expected_version.removeprefix("v")):
                raise TunnelError("invalid_install_directory", "O arquivo não pertence ao diretório da versão gerenciada selecionada.")
            registration = {"managed_version": expected_version, "managed_digest": expected_digest}
        if not unchanged:
            self.configuration.configure_executable({"cloudflared_executable": selected["executable"],
                                                     "install_directory": str(base) if base else "",
                                                     **registration, **self._previous_selection(settings)})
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
        executable = runtime_cloudflared_path(previous, root=self.configuration.root) if previous else ""
        if not executable:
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
                                                 **self._previous_selection(settings)})
        return {"executable": executable, "version": version}


def inspect_cloudflared_directory(destination: str | Path, configured_executable: str = "", progress: Callable[[str], None] | None = None,
                                *, root: Path | None = None) -> dict[str, Any]:
    """Localiza binários locais e compara suas versões à release oficial, sem escrita.

    Uma falha de rede ou de versão em um candidato não apaga os demais resultados.
    ``latest_error`` informa quando a atualidade da versão não foi confirmada.
    """
    if not isinstance(destination, (str, Path)) or not Path(destination).is_absolute():
        raise TunnelError("invalid_install_directory", "Informe um diretório ou executável absoluto do cloudflared.")
    directory = Path(destination)
    if root is not None:
        ensure_cloudflared_outside_configs(root, directory)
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
            candidates.append(probe_cloudflared(path, root=root))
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
