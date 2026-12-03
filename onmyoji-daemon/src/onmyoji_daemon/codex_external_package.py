"""Atualização de instalações nativas avulsas no caminho selecionado."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from .setup_codex_install import (
    CodexInstallError, CodexRelease, _check_cancelled, _download, _package_executable,
    _private_directory, _probe, _unpack, latest_codex_release,
)


_MANAGED_PARTS = frozenset({
    ".nix-profile", "caskroom", "cellar", "chocolatey", "codex.app", "dist-packages", "flatpak",
    "node_modules", "scoop", "site-packages", "snap", "windowsapps", "winget",
})
_SYSTEM_BIN = frozenset({"/bin", "/sbin", "/usr/bin", "/usr/sbin", "/nix/store"})
_BUNDLE_MARKERS = ("codex-package.json", "codex-path", "codex-resources")
_HELPER_NAMES = ("codex-code-mode-host", "codex-exec-server", "codex-command-runner", "codex-windows-sandbox-setup")
_STAGE_PREFIX = ".onmyoji-codex-update-"
_BUNDLE_RECEIPT = "codex-external-bundle-rollback.json"


@dataclass(frozen=True)
class ExternalCodexPackage:
    """Vincula o binário à disposição de arquivos e à arquitetura instalada."""

    executable: Path
    location: Path
    version: str
    target: str

    @property
    def standalone(self) -> bool:
        return self.executable == self.location


def _native_target(path: Path) -> str | None:
    """Distingue binários PE/ELF reconhecidos de launchers e scripts."""
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64:
            return None
        if header.startswith(b"MZ"):
            offset = int.from_bytes(header[60:64], "little")
            stream.seek(offset)
            signature = stream.read(6)
            if signature.startswith(b"PE\x00\x00"):
                machine = int.from_bytes(signature[4:6], "little")
                architecture = {0x8664: "x86_64", 0xAA64: "aarch64"}.get(machine)
                return f"{architecture}-pc-windows-msvc" if architecture else None
        if header.startswith(b"\x7fELF\x02\x01"):
            machine = int.from_bytes(header[18:20], "little")
            architecture = {62: "x86_64", 183: "aarch64"}.get(machine)
            return f"{architecture}-unknown-linux-musl" if architecture else None
    return None


def _manager_owned(path: Path) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    if _MANAGED_PARTS.intersection(parts):
        return True
    if any(parts[index:index + 2] in {("packages", "standalone"), ("packages", "app-server-daemon")}
           for index in range(len(parts) - 1)):
        return True
    if any((parent / marker).is_file() for parent in list(path.parents)[:4]
           for marker in ("AppxManifest.xml", "app.asar", "app-update.yml")):
        return True
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data and path.is_relative_to(Path(local_app_data) / "OpenAI" / "Codex" / "bin"):
        return True
    if any(parts[index:index + 5] == ("appdata", "local", "openai", "codex", "bin")
           for index in range(len(parts) - 4)):
        return True
    if os.name != "posix":
        return False
    if any(parent.as_posix() in _SYSTEM_BIN for parent in path.parents):
        return True
    for program, argument in (("dpkg-query", "--search"), ("rpm", "-qf"), ("pacman", "-Qo")):
        manager = Path("/usr/bin") / program
        if manager.is_file():
            try:
                result = subprocess.run(
                    [str(manager), argument, str(path)], cwd="/usr/bin", timeout=3,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                return True
            if result.returncode == 0:
                return True
    return False


def _safe_node(path: Path) -> os.stat_result:
    info = path.lstat()
    if path.resolve(strict=True) != path or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("caminho redirecionado")
    if stat.S_ISDIR(info.st_mode):
        return info
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_mode & (stat.S_ISUID | stat.S_ISGID)):
        raise ValueError("arquivo compartilhado ou privilegiado")
    return info


def _tree(path: Path) -> dict[Path, os.stat_result]:
    entries = {Path("."): _safe_node(path)}
    pending = [path] if stat.S_ISDIR(entries[Path(".")].st_mode) else []
    while pending:
        for child in pending.pop().iterdir():
            if len(entries) >= 1024:
                raise ValueError("pacote contém arquivos demais")
            info = entries[child.relative_to(path)] = _safe_node(child)
            if stat.S_ISDIR(info.st_mode):
                pending.append(child)
    return entries


def external_codex_package(active: Path, version: str) -> ExternalCodexPackage | None:
    """Reconhece um pacote completo ou binário independente com caminho exato."""
    try:
        if not active.is_absolute() or not stat.S_ISREG(_safe_node(active).st_mode) or _manager_owned(active):
            return None
        target = _native_target(active)
        if target is None or ("-windows-" in target) != (os.name == "nt"):
            return None
        extension = ".exe" if "-windows-" in target else ""
        if active.name.casefold() not in {f"codex{extension}", f"codex-{target}{extension}"}:
            return None
        if active.parent.name == "bin":
            location = active.parent.parent
            if _package_executable(location, version, target) == active:
                _tree(location)
                return ExternalCodexPackage(active, location, version, target)
            if any(os.path.lexists(location / marker) for marker in _BUNDLE_MARKERS):
                return None
        # Recursos adjacentes indicam pacote parcial ou de disposição diferente.
        if (any(os.path.lexists(active.parent / name) for name in _BUNDLE_MARKERS)
                or any(child.name.casefold().startswith(_HELPER_NAMES) for child in active.parent.iterdir())):
            return None
        return ExternalCodexPackage(active, active, version, target)
    except (OSError, RuntimeError, ValueError):
        return None


def latest_external_codex_release(package: ExternalCodexPackage, cancelled: Callable[[], bool]) -> CodexRelease:
    """Seleciona o ativo oficial com a mesma arquitetura e disposição do destino."""
    return latest_codex_release(cancelled, target=package.target, standalone=package.standalone)


def _windows_permissions(source: Path, destination: Path) -> None:
    import ctypes
    from ctypes import wintypes

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    read, write = security.GetFileSecurityW, security.SetFileSecurityW
    read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    write.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID]
    def descriptor_for(path):
        length = wintypes.DWORD()
        read(str(path), 7, None, 0, ctypes.byref(length))
        if not length.value:
            raise ctypes.WinError(ctypes.get_last_error())
        descriptor = ctypes.create_string_buffer(length.value)
        if not read(str(path), 7, descriptor, length, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        return descriptor

    source_descriptor = descriptor_for(source)
    destination_descriptor = descriptor_for(destination)
    allowed = 4  # DACL_SECURITY_INFORMATION
    for flag, identity in ((1, security.GetSecurityDescriptorOwner), (2, security.GetSecurityDescriptorGroup)):
        identity.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.BOOL)]
        source_sid, destination_sid = wintypes.LPVOID(), wintypes.LPVOID()
        defaulted = wintypes.BOOL()
        if (not identity(source_descriptor, ctypes.byref(source_sid), ctypes.byref(defaulted))
                or not identity(destination_descriptor, ctypes.byref(destination_sid), ctypes.byref(defaulted))):
            raise ctypes.WinError(ctypes.get_last_error())
        if source_sid and (not destination_sid or not security.EqualSid(source_sid, destination_sid)):
            allowed |= flag
    if not write(str(destination), allowed, source_descriptor):
        raise ctypes.WinError(ctypes.get_last_error())


def _preserve_permissions(source: Path, destination: Path, info: os.stat_result) -> None:
    if os.name == "nt":
        _windows_permissions(source, destination)
    else:
        dest = destination.stat()
        if (dest.st_uid, dest.st_gid) != (info.st_uid, info.st_gid):
            os.chown(destination, info.st_uid, info.st_gid)
        if hasattr(os, "listxattr"):
            names = os.listxattr(source)
            if "security.capability" in names:
                raise PermissionError("executável com capacidades do sistema")
            for name in ("system.posix_acl_access", "system.posix_acl_default"):
                if name in names:
                    os.setxattr(destination, name, os.getxattr(source, name))
    shutil.copymode(source, destination)


def _record_bundle_rollback(receipt: Path, package: ExternalCodexPackage, backup: Path) -> None:
    file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=receipt.parent, delete=False)
    staging = Path(file.name)
    try:
        with file:
            json.dump({
                "executable": str(package.executable), "backup": str(backup),
                "version": package.version, "target": package.target,
            }, file)
            file.flush()
            os.fsync(file.fileno())
        staging.replace(receipt)
    finally:
        staging.unlink(missing_ok=True)


def recover_external_codex_package(root: Path, executable: str) -> bool:
    """Restaura o pacote anterior se uma interrupção deixou o caminho sem destino."""
    root = root.resolve()
    temporary = root / "tmp"
    receipt = temporary / _BUNDLE_RECEIPT
    try:
        if not receipt.is_file() or _safe_node(receipt).st_size > 16384:
            return False
        with receipt.open("r", encoding="utf-8") as file:
            fields = json.loads(file.read(16385))
        chosen = Path(executable)
        if not chosen.is_absolute() or not isinstance(fields, dict) or any(
            not isinstance(fields.get(key), str) or not fields[key]
            for key in ("executable", "backup", "version", "target")
        ):
            return False
        active = chosen.resolve()
        location = active.parent.parent
        if active != Path(fields["executable"]) or active.parent.name != "bin" or os.path.lexists(location):
            return False
        backup = Path(fields["backup"])
        stage = backup.parent
        if backup.name != "previous" or not stage.name.startswith(_STAGE_PREFIX) or (
            stage.parent != temporary and
            (stage.parent != location.parent or stage.parent.is_relative_to(root))
        ):
            return False
        _safe_node(backup)
        original = _package_executable(backup, fields["version"], fields["target"])
        if original is None or original.relative_to(backup) != active.relative_to(location):
            return False
        _tree(backup)
        if _native_target(original) != fields["target"] or os.path.lexists(location):
            return False
        backup.rename(location)
    except (OSError, RuntimeError, ValueError):
        return False
    try:
        receipt.unlink(missing_ok=True)
    except OSError:
        pass
    return True


@dataclass
class PreparedExternalCodexPackage:
    """Mantém uma cópia restaurável no mesmo volume do caminho ativo."""

    package: ExternalCodexPackage
    stage: Path
    replacement: Path
    receipt: Path
    preserve_backup: bool = False

    @contextmanager
    def replace(self) -> Iterator[Path]:
        """Publica no caminho original; reverte se a validação do chamador falhar."""
        location = self.package.location
        backup = self.stage / "previous"
        failed = self.stage / "failed"
        if external_codex_package(self.package.executable, self.package.version) != self.package:
            raise CodexInstallError("update_plan_expired", "A instalação externa mudou. Consulte a atualização novamente.")
        original_offline = False
        replacement_live = False
        receipt_written = False
        try:
            original = _tree(location)
            pending = _tree(self.replacement)
            if any(relative not in pending or stat.S_IFMT(info.st_mode) != stat.S_IFMT(pending[relative].st_mode)
                   for relative, info in original.items()):
                raise CodexInstallError("update_layout_unsupported", "A instalação externa contém arquivos que o pacote oficial não pode substituir.")
            for relative, info in reversed(tuple(original.items())):
                _preserve_permissions(location / relative, self.replacement / relative, info)
            if self.package.standalone:
                try:
                    os.link(location, backup)
                except OSError:
                    shutil.copy2(location, backup)
                    _preserve_permissions(location, backup, original[Path(".")])
            else:
                _record_bundle_rollback(self.receipt, self.package, backup)
                receipt_written = True
                location.rename(backup)
                original_offline = True
            self.replacement.replace(location)
            replacement_live = True
            yield self.package.executable
        except BaseException as error:
            try:
                if replacement_live and not self.package.standalone:
                    location.rename(failed)
                if replacement_live or original_offline:
                    backup.replace(location)
            except OSError as rollback_error:
                self.preserve_backup = True
                raise CodexInstallError(
                    "update_rollback_failed", f"Não foi possível restaurar a instalação do Codex. A cópia anterior está em {backup}.",
                ) from rollback_error
            if replacement_live:
                raise
            if getattr(error, "winerror", None) in (32, 33):
                raise CodexInstallError(
                    "update_executable_busy", "Outro programa ainda está usando os arquivos do Codex.",
                ) from error
            if isinstance(error, PermissionError) or getattr(error, "winerror", None) in (1307, 1314):
                raise CodexInstallError(
                    "update_permission_denied", "A conta do Gateway não conseguiu substituir os arquivos do Codex mantendo suas permissões.",
                ) from error
            if isinstance(error, OSError):
                raise CodexInstallError("update_failed", "Não foi possível substituir os arquivos da instalação do Codex.") from error
            raise
        finally:
            if receipt_written and not self.preserve_backup:
                try:
                    self.receipt.unlink(missing_ok=True)
                except OSError:
                    pass


@contextmanager
def prepare_external_codex_package(
    root: Path, package: ExternalCodexPackage, release: CodexRelease,
    report: Callable[[dict], None], cancelled: Callable[[], bool],
) -> Iterator[PreparedExternalCodexPackage]:
    """Baixa e verifica o release confirmado antes de interromper o processo ativo."""
    if release.target != package.target:
        raise CodexInstallError("invalid_release", "O pacote do Codex não corresponde à arquitetura instalada.")
    temporary = root.resolve() / "tmp"
    _private_directory(temporary)
    with tempfile.TemporaryDirectory(prefix="codex-external-", dir=temporary) as directory:
        work = Path(directory)
        archive, unpacked = work / "codex.tar.gz", work / "package"
        report({"message": "Baixando o pacote oficial do Codex CLI…"})
        _download(release, archive, report, cancelled)
        _unpack(archive, unpacked, cancelled)
        if package.standalone:
            suffix = ".exe" if "-windows-" in release.target else ""
            source = unpacked / f"codex-{release.target}{suffix}"
            if set(unpacked.iterdir()) != {source} or not source.is_file():
                raise CodexInstallError("invalid_package", "O arquivo oficial não contém o executável independente esperado.")
            executable = source
        else:
            source = unpacked
            executable = _package_executable(unpacked, release.version, release.target)
            if executable is None:
                raise CodexInstallError("invalid_package", "O pacote oficial do Codex está incompleto.")
        _probe(executable, release.version, work)
        _check_cancelled(cancelled)
        parent = package.location.parent
        _safe_node(parent)
        staging_directory = temporary
        if temporary.stat().st_dev != parent.stat().st_dev:
            if parent.is_relative_to(root.resolve()):
                raise CodexInstallError("update_location_unsupported", "Não há uma área temporária no mesmo volume da instalação.")
            staging_directory = parent
        try:
            stage = Path(tempfile.mkdtemp(prefix=_STAGE_PREFIX, dir=staging_directory))
        except PermissionError as error:
            raise CodexInstallError("update_permission_denied", "A conta do Gateway não tem permissão de gravação no local do Codex.") from error
        prepared = PreparedExternalCodexPackage(package, stage, stage / "replacement", temporary / _BUNDLE_RECEIPT)
        try:
            if package.standalone:
                shutil.copy2(source, prepared.replacement)
            else:
                shutil.copytree(source, prepared.replacement)
            _check_cancelled(cancelled)
            yield prepared
        finally:
            if not prepared.preserve_backup:
                shutil.rmtree(stage, ignore_errors=True)
