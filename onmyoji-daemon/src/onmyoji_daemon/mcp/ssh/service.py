"""Sessões SSH com host pinning, cofre interno e arquivos locais confinados."""
from __future__ import annotations

import base64
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import tempfile
import tomllib
from typing import Any, Mapping
import uuid

from ..credentials import CredentialError, KeePassCredentialResolver
from ...config_publication import write_instance_bytes


OPERATIONS = {"exec", "upload", "download"}
CERTIFICATE_SUFFIX = "-cert.pub"


class SshError(ValueError):
    def __init__(self, code: str, message: str): super().__init__(message); self.code = code


def host_key_name(host: str, port: int) -> str:
    return host if port == 22 else f"[{host}]:{port}"


def fetch_host_key(host: str, port: int, timeout: float = 12) -> tuple[Any, str]:
    """Obtém a chave apresentada e sua impressão SHA256, sem confiar nela."""
    try:
        import paramiko
        transport = paramiko.Transport((host, port))
        try: transport.start_client(timeout=timeout); key = transport.get_remote_server_key()
        finally: transport.close()
        return key, host_key_fingerprint(key)
    except Exception as error:
        raise SshError("host_key_unavailable", "Não foi possível obter a chave pública do servidor SSH.") from error


def host_key_fingerprint(key: Any) -> str:
    fingerprint = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
    return f"SHA256:{fingerprint}"


@dataclass(frozen=True)
class KnownHostsUpdate:
    path: Path
    original: bytes | None
    updated: bytes

    def publish(self, root: Path) -> None:
        """Aplica somente à cópia sobre a qual a chave foi preparada."""
        if read_known_hosts(self.path) != self.original:
            raise SshError("stale_revision", "As chaves SSH registradas mudaram. Consulte a chave novamente.")
        if self.updated != self.original:
            write_instance_bytes(root, self.path, self.updated)

    def restore(self, root: Path) -> None:
        if self.updated != self.original and read_known_hosts(self.path) == self.updated:
            if self.original is None:
                self.path.unlink(missing_ok=True)
            else:
                write_instance_bytes(root, self.path, self.original)


def read_known_hosts(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def prepare_host_key(path: Path, host: str, port: int, key: Any) -> KnownHostsUpdate:
    """Prepara uma cópia com a chave observada e preserva outras entradas do arquivo."""
    import paramiko
    target = path.expanduser().resolve()
    try:
        original = read_known_hosts(target)
        existing = original or b""
        keys = paramiko.HostKeys()
        for line in existing.decode("utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                entry = paramiko.hostkeys.HostKeyEntry.from_line(line.strip())
            except paramiko.SSHException:
                continue
            if entry is not None:
                for hostname in entry.hostnames:
                    keys.add(hostname, entry.key.get_name(), entry.key)
    except (OSError, UnicodeError, ValueError) as error:
        raise SshError("known_hosts_unavailable", "Não foi possível ler o arquivo known_hosts.") from error
    name = host_key_name(host, port)
    known = keys.lookup(name)
    if known:
        if not keys.check(name, key):
            raise SshError("host_key_changed", "A chave apresentada difere da chave já registrada.")
        return KnownHostsUpdate(target, original, existing)
    separator = b"\n" if existing and not existing.endswith(b"\n") else b""
    line = f"{name} {key.get_name()} {key.get_base64()}\n".encode("utf-8")
    return KnownHostsUpdate(target, original, existing + separator + line)


def save_host_key(path: Path, host: str, port: int, key: Any) -> None:
    """Grava uma chave confirmada e recusa qualquer divergência registrada."""
    update = prepare_host_key(path, host, port, key)
    try:
        update.publish(update.path.parent)
    except OSError as error:
        raise SshError("known_hosts_write_failed", "Não foi possível gravar o arquivo known_hosts.") from error


class SshService:
    """Executa comandos e transferências sem expor senha, chave ou passphrase."""

    def __init__(self, onmyoji_root: Path, credentials: KeePassCredentialResolver | None = None):
        self.root = onmyoji_root.resolve(); self.path = self.root / "configs" / "mcp" / "ssh.toml"; self.credentials = credentials or KeePassCredentialResolver(self.root)

    def test_connection(self, profile_name: str) -> dict[str, Any]:
        profile, defaults = self._profile(profile_name, allow_disabled=True)
        self.test_profile(profile, defaults)
        return {"profile": profile_name, "authenticated": True, "host": profile["host"], "port": profile["port"]}

    def test_profile(self, profile: Mapping[str, Any], defaults: Mapping[str, Any], *,
                     host_key: KnownHostsUpdate | None = None, password: str | None = None) -> None:
        """Autentica um perfil em edição ou salvo e encerra a sessão."""
        with ExitStack() as cleanup:
            if host_key is not None:
                candidate = Path(cleanup.enter_context(self._temporary_directory())) / "known_hosts"
                candidate.write_bytes(host_key.updated)
                profile = {**profile, "known_hosts": str(candidate)}
            cleanup.enter_context(self._session(profile, defaults, password=password))

    def invoke(self, profile_name: str, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if operation not in OPERATIONS: raise SshError("unsupported_operation", "Operação SSH não suportada.")
        if arguments.get("confirm") is not True: raise SshError("confirmation_required", "Operações SSH exigem confirm=true.")
        profile, defaults = self._profile(profile_name)
        if operation == "exec":
            command = arguments.get("command")
            if not isinstance(command, str) or not command.strip(): raise SshError("invalid_request", "command é obrigatório.")
            try:
                with self._session(profile, defaults) as client:
                    _stdin, stdout, stderr = client.exec_command(command, timeout=defaults["timeout_seconds"])
                    return {"stdout": stdout.read().decode("utf-8", "replace"), "stderr": stderr.read().decode("utf-8", "replace"), "exit_code": stdout.channel.recv_exit_status()}
            except SshError: raise
            except Exception as error: raise SshError("ssh_command_failed", "O comando remoto SSH falhou.") from error
        source, destination = arguments.get("source"), arguments.get("destination")
        if not isinstance(source, str) or not source.strip() or not isinstance(destination, str) or not destination.strip(): raise SshError("invalid_request", "source e destination são obrigatórios.")
        local = self._allowed(profile, source if operation == "upload" else destination, "readable_roots" if operation == "upload" else "writable_roots", operation == "upload")
        if operation == "upload" and not local.is_file(): raise SshError("file_not_found", "A origem local não é um arquivo.")
        if operation == "download" and local.exists() and arguments.get("overwrite") is not True: raise SshError("destination_exists", "O destino local existe; use overwrite=true.")
        try:
            with self._session(profile, defaults) as client:
                sftp = client.open_sftp()
                try:
                    if operation == "upload":
                        sftp.put(str(local), destination)
                    else:
                        local.parent.mkdir(parents=True, exist_ok=True); partial = local.with_name(local.name + ".onmyoji-part-" + uuid.uuid4().hex)
                        try: sftp.get(source, str(partial)); os.replace(partial, local)
                        finally: partial.unlink(missing_ok=True)
                finally: sftp.close()
        except SshError: raise
        except Exception as error: raise SshError("sftp_failed", "A transferência SFTP falhou.") from error
        return {"operation": operation, "completed": True}

    def _profile(self, name: str, *, allow_disabled: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        try: document = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError as error: raise SshError("config_not_found", "Configuração SSH MCP não encontrada.") from error
        except (OSError, tomllib.TOMLDecodeError) as error: raise SshError("invalid_config", "Configuração SSH MCP inválida.") from error
        profile, defaults = document.get("profiles", {}).get(name), document.get("defaults", {})
        if document.get("schema_version") != 1 or not isinstance(profile, dict) or not isinstance(defaults, dict): raise SshError("profile_not_found", "Perfil SSH não encontrado.")
        if not allow_disabled and profile.get("enabled") is not True: raise SshError("profile_disabled", "Perfil SSH está desabilitado.")
        timeout = defaults.get("timeout_seconds")
        if not isinstance(timeout, int) or timeout <= 0 or not isinstance(profile.get("port"), int) or not 1 <= profile["port"] <= 65535 or profile.get("auth_mode") not in {"password", "key"}:
            raise SshError("invalid_config", "Configuração operacional SSH inválida.")
        known_hosts = Path(profile.get("known_hosts", "")).expanduser()
        if not known_hosts.is_file(): raise SshError("known_hosts_missing", "O arquivo known_hosts do perfil SSH não existe.")
        return profile, defaults

    def _connect(self, profile: Mapping[str, Any], defaults: Mapping[str, Any], key_path: Path | None, *,
                 password: str | None = None):
        import paramiko
        known_hosts = Path(profile["known_hosts"]).expanduser().resolve()
        if not known_hosts.is_file():
            raise SshError("known_hosts_missing", "O arquivo known_hosts do perfil SSH não existe.")
        client = paramiko.SSHClient()
        try:
            client.load_host_keys(str(known_hosts)); client.set_missing_host_key_policy(paramiko.RejectPolicy())
            options: dict[str, Any] = {"hostname": profile["host"], "port": profile["port"], "username": profile["username"], "timeout": defaults["timeout_seconds"], "allow_agent": False, "look_for_keys": False}
            if profile["auth_mode"] == "password":
                options["password"] = self._secret(profile, profile["password_field"]) if password is None else password
            else:
                options["key_filename"] = str(key_path)
                if profile.get("passphrase_field"): options["passphrase"] = self._secret(profile, profile["passphrase_field"])
            client.connect(**options); return client
        except paramiko.BadHostKeyException as error: client.close(); raise SshError("host_key_changed", "A chave apresentada difere da chave já registrada.") from error
        except paramiko.PasswordRequiredException as error: client.close(); raise SshError("key_passphrase_required", "A chave privada é protegida. Configure o campo da passphrase no KeePass.") from error
        except paramiko.AuthenticationException as error: client.close(); raise SshError("ssh_authentication", "O servidor SSH recusou a autenticação.") from error
        except (paramiko.SSHException, OSError, ValueError) as error: client.close(); raise SshError("ssh_connection", "Não foi possível conectar ao servidor SSH.") from error

    def _temporary_directory(self):
        path = self.root / "tmp"
        path.mkdir(exist_ok=True)
        return tempfile.TemporaryDirectory(prefix="onmyoji-ssh-", dir=path)

    @contextmanager
    def _session(self, profile: Mapping[str, Any], defaults: Mapping[str, Any], *, password: str | None = None):
        with ExitStack() as cleanup:
            key_path = None
            if profile["auth_mode"] == "key":
                directory = Path(cleanup.enter_context(self._temporary_directory()))
                key_path = directory / "private-key"
                reference = (profile["credential_profile"], profile["credential_entry_path"])
                try:
                    self.credentials.export_attachment(*reference, profile["key_attachment"], key_path)
                    certificate = profile.get("certificate_attachment")
                    if certificate:
                        certificate_path = directory / (key_path.name + CERTIFICATE_SUFFIX)
                        self.credentials.export_attachment(*reference, certificate, certificate_path)
                        from paramiko.pkey import PublicBlob
                        blob = PublicBlob.from_file(str(certificate_path))
                        if not blob.key_type.endswith("-cert-v01@openssh.com"):
                            raise ValueError("invalid certificate type")
                except CredentialError as error:
                    raise SshError("credential_" + error.code, "Não foi possível obter os anexos SSH no KeePass.") from error
                except (OSError, ValueError) as error:
                    raise SshError("invalid_certificate", "O anexo não contém um certificado de usuário OpenSSH válido.") from error
            client = (self._connect(profile, defaults, key_path) if password is None
                      else self._connect(profile, defaults, key_path, password=password))
            cleanup.callback(client.close)
            yield client

    def _secret(self, profile: Mapping[str, Any], field: str) -> str:
        try: return self.credentials.resolve(profile["credential_profile"], profile["credential_entry_path"], field)
        except CredentialError as error: raise SshError("credential_" + error.code, "Não foi possível obter a credencial SSH.") from error

    @staticmethod
    def _allowed(profile: Mapping[str, Any], value: str, roots_key: str, must_exist: bool) -> Path:
        try: candidate = Path(value).expanduser().resolve(strict=must_exist)
        except OSError as error: raise SshError("file_not_found", "O caminho local não existe.") from error
        for configured in profile.get(roots_key, []):
            try: root = Path(configured).expanduser().resolve(strict=True)
            except OSError: continue
            if root.is_dir() and (candidate == root or root in candidate.parents): return candidate
        raise SshError("file_denied", "O caminho local está fora das raízes permitidas do perfil SSH.")
