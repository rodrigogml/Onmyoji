"""Preserva referências KeePass e publica as credenciais de um perfil SSH."""
from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
import hashlib
import io
import os
from pathlib import Path

from ..artifacts import reject_links
from ..credentials import CredentialError, KeePassCredentialResolver
from ..credentials.encrypted import _create_protected_entry, _protected_entry, database_lock, publish_database_snapshot
from ..credentials.profile_lock import vault_profile_lock
from .service import SshError


UPLOAD_LIMIT = 32 * 1024
KEEPASS_FIELDS = {"username": "UserName", "password": "Password", "url": "URL", "notes": "Notes"}


def _decode_upload(encoded: str, *, certificate: bool = False) -> bytes:
    try:
        if len(encoded) > 4 * ((UPLOAD_LIMIT + 2) // 3):
            raise ValueError
        content = base64.b64decode(encoded, validate=True)
        if not content or len(content) > UPLOAD_LIMIT:
            raise ValueError
        if certificate:
            from paramiko.pkey import PublicBlob
            blob = PublicBlob.from_string(content.decode("ascii"))
            if not blob.key_type.endswith("-cert-v01@openssh.com"):
                raise ValueError
        elif content.splitlines()[0] not in {
            b"-----BEGIN OPENSSH PRIVATE KEY-----", b"-----BEGIN RSA PRIVATE KEY-----",
            b"-----BEGIN EC PRIVATE KEY-----", b"-----BEGIN DSA PRIVATE KEY-----",
        }:
            raise ValueError
        return content
    except (binascii.Error, UnicodeError, ValueError, IndexError) as error:
        label = "certificado de usuário OpenSSH" if certificate else "arquivo de chave privada OpenSSH ou PEM"
        raise SshError("invalid_upload", f"Envie um {label} válido com até 32 KiB.") from error


class SshCredentialUpdate:
    """Valida e aplica os campos e arquivos informados no próprio editor SSH."""

    def __init__(self, root: Path, profile: dict, form: dict):
        self.root, self.profile = root, profile
        self.replacement_allowed = form.get("replace_credentials") == "1"
        self.resolver = KeePassCredentialResolver(root)
        self.fields: dict[str, str] = {}
        self.attachments: dict[str, bytes] = {}
        mode = profile["auth_mode"]
        if mode == "password":
            password = form.get("password", "")
            if password:
                self.fields[profile["password_field"]] = password
        else:
            passphrase = form.get("passphrase", "")
            if passphrase:
                if not profile.get("passphrase_field"):
                    raise SshError("passphrase_field_required", "Selecione o campo KeePass da passphrase.")
                self.fields[profile["passphrase_field"]] = passphrase
            for upload, field in (("private_key_file", "key_attachment"), ("certificate_file", "certificate_attachment")):
                encoded = form.get(upload, "")
                if encoded:
                    name = profile.get(field)
                    if not name:
                        raise SshError("attachment_required", "Informe o nome do anexo no KeePass.")
                    self.attachments[name] = _decode_upload(encoded, certificate=upload == "certificate_file")
        if any("\n" in value or "\r" in value or "\x00" in value for value in self.fields.values()):
            raise SshError("invalid_secret", "Informe a senha ou passphrase em uma única linha.")

    def has_changes(self) -> bool:
        return bool(self.fields or self.attachments)

    def resolve(self, vault: str, entry: str, field: str) -> str:
        if field in self.fields:
            return self.fields[field]
        return self.resolver.resolve(vault, entry, field)

    def export_attachment(self, vault: str, entry: str, name: str, destination: Path) -> None:
        if name not in self.attachments:
            self.resolver.export_attachment(vault, entry, name, destination)
            return
        # O teste de conexão usa o mesmo diretório privado que a sessão MCP.
        with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
            output.write(self.attachments[name])

    def _validate_key(self, entry) -> None:
        if not self.attachments:
            return
        from cryptography.hazmat.primitives import serialization
        from paramiko.message import Message
        from paramiko.pkey import PublicBlob

        private_name = self.profile["key_attachment"]
        certificate_name = self.profile["certificate_attachment"]
        files = {file.filename: file.data for file in entry.attachments if file.filename in {private_name, certificate_name}}
        if private_name not in files:
            raise SshError("private_key_required", "Envie a chave privada correspondente ou indique um anexo existente no KeePass.")
        private = files[private_name]
        password_field = self.profile.get("passphrase_field")
        password = entry._get_string_field(KEEPASS_FIELDS[password_field]) if password_field else None
        loader = serialization.load_ssh_private_key if private.startswith(b"-----BEGIN OPENSSH") else serialization.load_pem_private_key
        try:
            try:
                key = loader(private, password.encode("utf-8") if password else None)
            except TypeError:
                if not password:
                    raise
                key = loader(private, None)
        except (TypeError, ValueError) as error:
            raise SshError("invalid_private_key", "Não foi possível abrir a chave privada. Confira o arquivo e a passphrase.") from error
        if certificate_name:
            try:
                if certificate_name not in files:
                    raise SshError("certificate_required", "Envie o certificado OpenSSH ou indique um anexo existente no KeePass.")
                certificate = PublicBlob.from_string(files[certificate_name].decode("ascii"))
                kind = certificate.key_type.removesuffix("-cert-v01@openssh.com")
                fields = {"ssh-ed25519": 1, "ssh-rsa": 2, "ssh-dss": 4, "ecdsa-sha2-nistp256": 2,
                          "ecdsa-sha2-nistp384": 2, "ecdsa-sha2-nistp521": 2}
                cert_message, public = Message(certificate.key_blob), Message()
                cert_message.get_text()
                cert_message.get_string()  # Nonce
                public.add_string(kind)
                for _ in range(fields[kind]):
                    public.add_string(cert_message.get_string())
                encoded = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
                cert_message.get_int64()
                if (cert_message.get_int() != 1 or certificate.key_type == kind
                        or base64.b64decode(encoded.split()[1]) != public.asbytes()):
                    raise ValueError
            except (ValueError, KeyError, IndexError) as error:
                raise SshError("certificate_key_mismatch", "O certificado OpenSSH precisa corresponder à chave privada.") from error

    @contextmanager
    def publish(self):
        """Aplica uma revisão do KDBX e restaura-a se a publicação do perfil falhar."""
        from pykeepass import PyKeePass

        with vault_profile_lock(self.root):
            database, master, path, _ = self.resolver._managed_field(
                self.profile["credential_profile"], self.profile["credential_entry_path"], "Password"
            )
            database = database.resolve()
            staging = self.root / "tmp"
            reject_links(staging)
            staging.mkdir(exist_ok=True)
            if staging.stat().st_dev != database.stat().st_dev:
                if database.is_relative_to(self.root):
                    raise CredentialError("vault_volume_mismatch", "O cofre local deve ficar no volume de tmp/ para gravação atômica.")
                staging = database.parent
            with database_lock(database):
                try:
                    original = database.read_bytes()
                    vault = PyKeePass(io.BytesIO(original), password=master)
                    entry = _protected_entry(vault, path)
                    if entry is None:
                        entry = _create_protected_entry(vault, path)
                    for field, value in self.fields.items():
                        attribute = KEEPASS_FIELDS[field]
                        current = entry._get_string_field(attribute)
                        if current and current != value and not self.replacement_allowed:
                            raise SshError("replacement_required", "Confirme a substituição da credencial existente no KeePass.")
                        entry._set_string_field(attribute, value, True)
                    for name, content in self.attachments.items():
                        matches = [item for item in entry.attachments if item.filename == name]
                        if len(matches) > 1:
                            raise SshError("attachment_not_unique", "Há anexos duplicados com este nome na entrada KeePass.")
                        if matches and matches[0].data == content:
                            continue
                        if matches and not self.replacement_allowed:
                            raise SshError("replacement_required", "Confirme a substituição do anexo existente no KeePass.")
                        if matches:
                            matches[0].delete()
                        entry.add_attachment(vault.add_binary(content), name)
                    self._validate_key(entry)
                    updated = io.BytesIO()
                    vault.save(updated)
                    encrypted = updated.getvalue()
                    verified = _protected_entry(PyKeePass(io.BytesIO(encrypted), password=master), path)
                    attachments = {item.filename: item.data for item in verified.attachments}
                    if any(verified._get_string_field(KEEPASS_FIELDS[field]) != value for field, value in self.fields.items()) or any(
                        attachments.get(name) != content for name, content in self.attachments.items()
                    ):
                        raise CredentialError("vault_write_failed", "Não foi possível validar a atualização da entrada no KeePass.")
                    publish_database_snapshot(database, encrypted, hashlib.sha256(original).digest(), staging=staging)
                except (CredentialError, SshError):
                    raise
                except Exception:
                    raise CredentialError("vault_write_failed", "Não foi possível gravar a credencial SSH no KeePass.") from None
                try:
                    yield
                except Exception:
                    publish_database_snapshot(database, original, hashlib.sha256(encrypted).digest(), staging=staging)
                    raise
