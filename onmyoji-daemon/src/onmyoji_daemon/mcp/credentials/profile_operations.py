"""Operações locais compartilhadas pelos configuradores de perfis KeePass."""
from __future__ import annotations

from collections.abc import Callable
import copy
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from uuid import uuid4

from ...config_publication import apply_shared_file_mode, operational_file_mode
from ...instance import identity as instance_identity
from ..configuration import McpConfiguration, McpConfigurationError
from ..reconciliation import McpReconciliationError
from .keepass import CredentialError, KeePassCredentialResolver


class ProfileOperationError(CredentialError):
    """Falha de configuração que pode ser apresentada ao operador."""


def store_windows_password(target: str, password: str) -> None:
    """Grava a senha no Credential Manager da identidade que executa a operação."""
    class Credential(ctypes.Structure):
        _fields_ = [
            ("Flags", ctypes.c_ulong), ("Type", ctypes.c_ulong), ("TargetName", ctypes.c_wchar_p),
            ("Comment", ctypes.c_wchar_p), ("LastWritten", ctypes.c_byte * 8),
            ("CredentialBlobSize", ctypes.c_ulong), ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
            ("Persist", ctypes.c_ulong), ("AttributeCount", ctypes.c_ulong), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p),
        ]

    encoded = password.encode("utf-16-le")
    blob = ctypes.create_string_buffer(encoded)
    credential = Credential(0, 1, target, None, (ctypes.c_byte * 8)(), len(encoded), ctypes.cast(blob, ctypes.POINTER(ctypes.c_byte)), 2, 0, None, None, None)
    if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(credential), 0):
        raise OSError("Não foi possível salvar a credencial Windows.")


def protected_password_auth(name: str, root: Path, *, identity: str | None = None) -> dict[str, str]:
    """Retorna o destino privado da senha mestra, estável por instância e perfil."""
    identity = instance_identity(root) if identity is None else identity
    filename = hashlib.sha256(f"{identity}\0{name}".encode("utf-8")).hexdigest() + ".secret"
    return {"mode": "protected_file", "path": str(root.resolve() / "configs" / "mcp" / "secrets" / filename)}


def _secret_service_lookup(identity: str, name: str) -> list[str]:
    return ["secret-tool", "lookup", "service", "shikigami-mcp", "shikigami", identity, "profile", name]


def default_profile_auth(
    name: str, root: Path, *, windows_target: str | None = None, platform: str | None = None, identity: str | None = None,
) -> dict:
    """Seleciona a autenticação operacional e registra o destino da outra plataforma.

    Novos perfis Linux usam arquivo protegido para permitir que o daemon leia a
    senha também fora da sessão gráfica. Perfis existentes mantêm seu provedor
    até o operador reconfigurá-lo.
    """
    identity = instance_identity(root) if identity is None else identity
    platform = os.name if platform is None else platform
    target = f"{identity}/MCP/KeePass/{name}" if windows_target is None else windows_target
    linux = (
        {"mode": "command", "command": _secret_service_lookup(identity, name)}
        if platform == "nt" else protected_password_auth(name, root, identity=identity)
    )
    return {"windows": {"mode": "windows_credential_manager", "target": target}, "linux": linux}


def store_protected_password(
    path: Path, password: str, root: Path, *, operating_system=os, file_stat=stat, file_mode=operational_file_mode,
) -> None:
    """Publica a senha local sem alterar o segredo anterior em uma falha de gravação.

    O destino precisa estar em ``configs/mcp/secrets`` da instância, sem links.
    A política operacional define acesso exclusivo ou pelo grupo compartilhado.
    O staging permanece em ``tmp`` até a troca atômica.

    Raises:
        OSError: Se o destino for inseguro, as permissões não puderem ser aplicadas
            ou a publicação falhar. O arquivo anterior permanece intacto.
    """
    root = root.resolve()
    allowed = root / "configs" / "mcp" / "secrets"
    expanded = path.expanduser()
    destination = Path(operating_system.path.abspath(expanded if expanded.is_absolute() else root / expanded))
    try:
        relative = destination.relative_to(allowed)
    except ValueError as error:
        raise OSError("O arquivo da senha precisa pertencer à pasta de segredos da instância.") from error
    if not relative.parts:
        raise OSError("Informe um arquivo dentro da pasta de segredos da instância.")
    for directory in reversed(destination.parents):
        if directory != root and directory.is_relative_to(root) and directory.is_symlink():
            raise OSError("A pasta de segredos não pode conter links simbólicos.")

    def validate_destination() -> None:
        try:
            current = destination.lstat()
        except FileNotFoundError:
            return
        if not file_stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
            raise OSError("O arquivo da senha precisa ser regular e não pode possuir links.")

    validate_destination()
    shared = file_mode(root) == 0o660
    permission = 0o660 if shared else 0o600
    directory_mode = 0o2770 if shared else 0o700
    destination.parent.mkdir(parents=True, exist_ok=True)
    for directory in (allowed, *(allowed.joinpath(*relative.parts[:index]) for index in range(1, len(relative.parts)))):
        if file_stat.S_IMODE(directory.stat().st_mode) != directory_mode:
            directory.chmod(directory_mode)
    parent_group = destination.parent.stat().st_gid
    temporary_root = root / "tmp"
    if temporary_root.is_symlink():
        raise OSError("A pasta temporária da instância não pode ser um link simbólico.")
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="keepass-password-", dir=temporary_root) as temporary:
        descriptor, temporary_name = tempfile.mkstemp(prefix="password-", dir=temporary)
        staging = Path(temporary_name)
        try:
            if operating_system.name == "posix":
                if operating_system.fstat(descriptor).st_gid != parent_group:
                    operating_system.fchown(descriptor, -1, parent_group)
                operating_system.fchmod(descriptor, permission)
            with operating_system.fdopen(descriptor, "wb") as output:
                descriptor = None
                output.write(password.encode("utf-8"))
                output.flush()
                operating_system.fsync(output.fileno())
            validate_destination()
            operating_system.replace(staging, destination)
        finally:
            if descriptor is not None:
                operating_system.close(descriptor)


def _password_storage_error(error: OSError | subprocess.SubprocessError) -> str:
    if isinstance(error, subprocess.TimeoutExpired):
        return "tempo limite excedido"
    if isinstance(error, PermissionError):
        return "permissão negada; confira a conta proprietária e as permissões da instância"
    if isinstance(error, FileNotFoundError):
        return "ferramenta ou caminho indisponível"
    if isinstance(error, subprocess.CalledProcessError):
        return f"o serviço não aceitou a gravação (código {error.returncode}); verifique se está disponível e desbloqueado nesta conta"
    return "falha de acesso ao provedor" + (f" (erro {error.errno})" if isinstance(error, OSError) and error.errno is not None else "")


def store_profile_password(
    name: str, auth: dict, root: Path, password: str, *, platform: str | None = None, identity: str | None = None,
    protected_store: Callable = store_protected_password, windows_store: Callable = store_windows_password,
) -> str:
    """Armazena a senha pelo provedor atual e retorna seu nome para diagnóstico.

    Raises:
        ProfileOperationError: ``invalid_password`` para senha vazia e
            ``password_storage_failed`` ou ``secret_service_failed`` se o
            provedor recusar a gravação. A autenticação não é modificada.
    """
    if not password:
        raise ProfileOperationError("invalid_password", "Informe a senha mestra.")
    platform = os.name if platform is None else platform
    linux = auth.get("linux", {})
    provider = "Windows Credential Manager" if platform == "nt" else "arquivo protegido" if linux.get("mode") == "protected_file" else "Secret Service"
    try:
        if platform == "nt":
            windows_store(auth["windows"]["target"], password)
        elif provider == "arquivo protegido":
            protected_store(Path(linux["path"]), password, root=root)
        else:
            identity = instance_identity(root) if identity is None else identity
            lookup = linux.get("command", [])
            if not (len(lookup) >= 2 and Path(lookup[0]).name == "secret-tool" and lookup[1] == "lookup"):
                lookup = _secret_service_lookup(identity, name)
            subprocess.run(["secret-tool", "store", f"--label={identity} MCP KeePass {name}", *lookup[2:]],
                           input=password + "\n", encoding="utf-8", check=True, timeout=20, capture_output=True)
    except (OSError, subprocess.SubprocessError) as error:
        code = "secret_service_failed" if provider == "Secret Service" else "password_storage_failed"
        raise ProfileOperationError(code, f"Não foi possível salvar a senha mestra em {provider}: {_password_storage_error(error)}.") from error
    return provider


def keepassxc_command_available(command: list[str]) -> bool:
    """Confirma que o comando selecionado inicia o CLI sem depender do cofre."""
    if not command:
        return False
    executable = command[0]
    if not (shutil.which(executable) or Path(executable).expanduser().is_file()):
        return False
    try:
        checked = subprocess.run([*command, "--version"], encoding="utf-8", errors="replace", capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return checked.returncode == 0


def discover_keepassxc_command(*, platform: str | None = None, available: Callable = keepassxc_command_available) -> list[str] | None:
    """Procura uma instalação nativa e, no Linux, o KeePassXC do Flatpak."""
    platform = os.name if platform is None else platform
    if executable := shutil.which("keepassxc-cli"):
        command = [executable]
        if available(command):
            return command
    if platform == "nt" or not shutil.which("flatpak"):
        return None
    command = ["flatpak", "run", "--command=keepassxc-cli", "org.keepassxc.KeePassXC"]
    return command if available(command) else None


def scope_flatpak_to_database(command: list[str], database: str) -> list[str]:
    """Concede ao Flatpak acesso de escrita à pasta do KDBX selecionado."""
    if "org.keepassxc.KeePassXC" not in command or Path(command[0]).name != "flatpak":
        return command
    permission = f"--filesystem={Path(database).expanduser().resolve().parent}"
    options = [option for option in command[2:] if not option.startswith("--filesystem=")]
    return [command[0], "run", permission, *options]


def keepassxc_creation_error(completed: subprocess.CompletedProcess[str]) -> str:
    """Resume a falha do CLI sem repetir seus prompts de senha."""
    detail = (completed.stderr or completed.stdout or "").strip()
    lines = []
    for line in detail.splitlines():
        normalized = " ".join(line.split())
        if normalized and not normalized.casefold().startswith(("enter password", "repeat password")):
            lines.append(normalized)
    summary = " ".join(lines)[:500]
    return f"KeePassXC não criou o cofre: {summary}" if summary else f"KeePassXC não criou o cofre (código {completed.returncode})."


def local_vault_path(root: Path, name: str) -> Path:
    """Valida o nome antes de usá-lo no destino interno do KDBX."""
    if not name or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in name):
        raise ProfileOperationError("invalid_profile_name", "O nome do perfil deve usar apenas letras, números, hífen ou sublinhado.")
    return root.resolve() / "configs" / "mcp" / "vaults" / f"{name}.kdbx"


def _platform_database(platform: str | None) -> str:
    return "windows" if (os.name if platform is None else platform) == "nt" else "linux"


def _create_database(command: list[str], database: Path, password: str, *, detailed_errors: bool) -> None:
    try:
        made = subprocess.run([*command, "db-create", "--set-password", str(database)],
                              input=password + "\n" + password + "\n", encoding="utf-8", errors="replace", timeout=60, capture_output=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise ProfileOperationError("vault_creation_failed", "Não foi possível criar o cofre.") from error
    if made.returncode:
        message = keepassxc_creation_error(made).replace(password, "[redigido]") if detailed_errors else f"KeePassXC não criou o cofre (código {made.returncode})."
        raise ProfileOperationError("vault_creation_failed", message)
    if not database.is_file():
        raise ProfileOperationError("vault_creation_failed", "KeePassXC informou sucesso, mas o arquivo do cofre não foi criado.")


def create_local_vault(
    root: Path, vault: dict, password: str, *, platform: str | None = None, detailed_errors: bool = False,
    apply_mode: Callable = apply_shared_file_mode,
) -> None:
    """Cria um KDBX interno e recusa destinos fora da pasta de cofres.

    Raises:
        ProfileOperationError: ``vault_exists`` se o destino estiver ocupado,
            ``invalid_local_vault`` se o caminho sair da pasta de cofres ou
            ``vault_creation_failed`` se a criação falhar.
    """
    database = Path(vault["database"][_platform_database(platform)])
    allowed = root.resolve() / "configs" / "mcp" / "vaults"
    if database.resolve().parent != allowed or database.is_symlink():
        raise ProfileOperationError("invalid_local_vault", "O novo cofre deve ficar na pasta de cofres da instância.")
    if database.exists():
        raise ProfileOperationError("vault_exists", f"Já existe um arquivo em {database}. Associe esse KDBX como cofre existente ou escolha outro nome de perfil.")
    try:
        database.parent.mkdir(parents=True, exist_ok=True)
        _create_database(vault["cli_command"], database, password, detailed_errors=detailed_errors)
        apply_mode(database)
    except OSError as error:
        raise ProfileOperationError("vault_creation_failed", "Não foi possível criar o cofre.") from error


def _regular_database(database: Path) -> os.stat_result:
    try:
        result = database.lstat()
    except OSError as error:
        raise ProfileOperationError("invalid_local_vault", "O KDBX local não está disponível para recriação.") from error
    if not stat.S_ISREG(result.st_mode) or result.st_nlink != 1:
        raise ProfileOperationError("invalid_local_vault", "A recriação exige um arquivo KDBX regular, sem links.")
    return result


def validate_local_vault_recreation(root: Path, current_data: dict, database: Path, *, platform: str | None = None) -> os.stat_result:
    """Retorna a identidade do KDBX local elegível para recriação."""
    allowed = root.resolve() / "configs" / "mcp" / "vaults"
    resolved = database.resolve()
    if resolved.parent != allowed:
        raise ProfileOperationError("invalid_local_vault", "A recriação exige um arquivo KDBX regular dentro da pasta de cofres da instância.")
    identity = _regular_database(database)
    for vault in current_data["vaults"].values():
        selected = vault.get("database", {}).get(_platform_database(platform))
        if selected and (root / Path(selected).expanduser()).resolve() == resolved:
            raise ProfileOperationError("vault_in_use", "Esse cofre já está configurado na instância. Gerencie os perfis existentes antes de recriá-lo.")
    return identity


def recreation_auth(name: str, root: Path, auth: dict, *, identity: str | None = None) -> tuple[str, dict]:
    """Separa a nova senha do provedor anterior durante a recriação do cofre."""
    identity = instance_identity(root) if identity is None else identity
    storage_name = f"{name}-recreated-{uuid4().hex}"
    selected = copy.deepcopy(auth)
    selected["windows"]["target"] = str(selected["windows"].get("target", name)) + "/" + storage_name
    if selected["linux"].get("mode") == "protected_file":
        selected["linux"] = protected_password_auth(storage_name, root, identity=identity)
    else:
        selected["linux"]["command"] = _secret_service_lookup(identity, storage_name)
    return storage_name, selected


def discard_recreated_password(auth: dict) -> None:
    """Remove somente o destino exclusivo de uma recriação que não foi publicada."""
    if os.name == "nt":
        ctypes.windll.advapi32.CredDeleteW(auth["windows"]["target"], 1, 0)
    elif auth["linux"].get("mode") == "protected_file":
        Path(auth["linux"]["path"]).unlink(missing_ok=True)
    else:
        subprocess.run(["secret-tool", "clear", *auth["linux"]["command"][2:]], capture_output=True, timeout=20, check=False)


def _database_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def recreate_local_vault(
    config: McpConfiguration, data: dict, name: str, password: str, *,
    expected_database: os.stat_result | None = None,
    operating_system=os, file_mode=operational_file_mode, detailed_errors: bool = False,
    make_auth: Callable = recreation_auth, store_password: Callable = store_profile_password,
    discard_password: Callable = discard_recreated_password, warn: Callable[[str], None] | None = None,
) -> None:
    """Valida KDBX e senha novos antes de substituir o cofre local confirmado.

    A chamada pressupõe uma confirmação para apagar as entradas e um perfil
    candidato em ``data``. O KDBX precisa coincidir com ``expected_database``,
    quando informado. Se a troca falhar, a configuração e o KDBX originais
    são restaurados. Se a restauração falhar, preserva os backups.

    Raises:
        ProfileOperationError: Código ``vault_recreation_failed`` se a troca
            falhar e ``vault_recovery_required`` se a restauração falhar.
            Falhas anteriores à troca informam o erro específico.
    """
    platform = _platform_database(operating_system.name)
    database = Path(data["vaults"][name]["database"][platform])
    validate_local_vault_recreation(config.root, config.credentials(), database, platform=operating_system.name)
    temporary = None
    replaced = False
    storage_attempted = False
    committed = False
    configuration_attempted = False
    keep_backup = False
    backup = None
    credentials_backup = None
    credentials_existed = config.credentials_path.exists()
    storage_name, auth = make_auth(name, config.root, data["profiles"][name]["auth"])
    try:
        original = _regular_database(database)
        if expected_database is not None and _database_identity(original) != _database_identity(expected_database):
            raise ProfileOperationError("vault_changed", "O cofre mudou desde a confirmação da recriação. Confira o arquivo e tente novamente.")
        temporary_root = config.root / "tmp"
        if temporary_root.is_symlink():
            raise OSError("A pasta temporária não pode ser um link simbólico.")
        temporary_root.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix="keepass-recreate-", dir=temporary_root))
        candidate = temporary / "new.kdbx"
        backup = temporary / "previous.kdbx"
        if credentials_existed:
            credentials_backup = temporary / "credentials.toml"
            shutil.copy2(config.credentials_path, credentials_backup)
            if operating_system.name == "posix" and credentials_backup.stat().st_gid != config.credentials_path.stat().st_gid:
                operating_system.chown(credentials_backup, -1, config.credentials_path.stat().st_gid)
        command = scope_flatpak_to_database(data["vaults"][name]["cli_command"], str(candidate))
        _create_database(command, candidate, password, detailed_errors=detailed_errors)
        candidate_vault = copy.deepcopy(data["vaults"][name])
        candidate_vault["cli_command"] = command
        candidate_vault["database"][platform] = str(candidate)
        KeePassCredentialResolver.validate_vault_access(candidate_vault, data.get("defaults", {}), password)
        with candidate.open("r+b") as prepared:
            operating_system.fsync(prepared.fileno())
        if operating_system.name == "posix":
            group = database.parent.stat().st_gid
            if candidate.stat().st_gid != group:
                operating_system.chown(candidate, -1, group)
            candidate.chmod(file_mode(config.root) or 0o600)
        storage_attempted = True
        if store_password(storage_name, auth, config.root, password) is False:
            raise ProfileOperationError("password_storage_failed", "A senha mestra não foi salva; o cofre anterior foi preservado.")
        if _database_identity(_regular_database(database)) != _database_identity(original):
            raise ProfileOperationError("vault_changed", "O cofre foi alterado durante a recriação e foi preservado.")
        shutil.copy2(database, backup)
        if operating_system.name == "posix" and backup.stat().st_gid != original.st_gid:
            operating_system.chown(backup, -1, original.st_gid)
        operating_system.replace(candidate, database)
        replaced = True
        configuration_attempted = True
        updated = copy.deepcopy(data)
        updated["profiles"][name]["auth"] = auth
        config.save_credentials(updated)
        data["profiles"][name]["auth"] = auth
        committed = True
    except (OSError, subprocess.SubprocessError, CredentialError, McpConfigurationError, McpReconciliationError) as error:
        try:
            if replaced:
                operating_system.replace(backup, database)
            if configuration_attempted and credentials_backup is not None and credentials_backup.is_file():
                operating_system.replace(credentials_backup, config.credentials_path)
            elif configuration_attempted and not credentials_existed:
                config.credentials_path.unlink(missing_ok=True)
        except OSError:
            keep_backup = True
            raise ProfileOperationError("vault_recovery_required", f"A recriação falhou e a restauração precisa ser concluída a partir do backup em {temporary}.") from None
        if isinstance(error, ProfileOperationError):
            raise
        raise ProfileOperationError("vault_recreation_failed", "Não foi possível concluir a recriação; o cofre anterior foi preservado.") from error
    finally:
        if storage_attempted and not committed and not keep_backup:
            try:
                discard_password(auth)
            except (OSError, subprocess.SubprocessError, AttributeError):
                if warn is not None:
                    warn("A senha da tentativa interrompida permanece no provedor; o perfil anterior continua vigente.")
        if temporary is not None and not keep_backup:
            try:
                shutil.rmtree(temporary)
            except OSError:
                if warn is not None:
                    warn(f"Os arquivos temporários da tentativa permanecem em {temporary}; remova-os após conferir o resultado.")
