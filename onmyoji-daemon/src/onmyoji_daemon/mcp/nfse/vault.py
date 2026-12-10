"""Cadastro de certificados A1 mantidos no KeePass para o ADN de Contribuintes."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import re

from pykeepass import PyKeePass
from pykeepass.entry import Entry

from ...instance import identity
from ..artifacts import reject_links
from ..credentials.encrypted import (
    _create_protected_entry, _protected_entry, database_lock, publish_database_snapshot,
)
from ..credentials.keepass import CredentialError, KeePassCredentialResolver
from ..credentials.profile_lock import vault_profile_lock
from .certificate import load_a1
from .client import test_connection


MAX_PFX_BYTES = 64 * 1024
_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_VAULT_PROFILE = re.compile(r"[A-Za-z0-9_-]{1,1024}")
_ENTRY_TITLE = re.compile(rf"NFSe:({_PROFILE.pattern}):CertificadoA1")
_ATTACHMENT = "certificado.p12"
_PROPERTY = "OnmyojiNfseProfile"
_METADATA_FIELDS = {"profile", "vault_profile", "cnpj", "subject", "expires_at"}


def _identifier(value: object, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise CredentialError("invalid_request", "Identificador de perfil inválido.")
    return value


def _decode_pfx(pfx: object, password: object) -> bytes:
    if (not isinstance(pfx, str) or len(pfx) > ((MAX_PFX_BYTES + 2) // 3) * 4
            or not isinstance(password, str) or "\x00" in password):
        raise CredentialError("invalid_request", "Arquivo ou senha do A1 fora dos limites aceitos.")
    try:
        if len(password.encode("utf-8")) > 256:
            raise ValueError
        data = base64.b64decode(pfx, validate=True)
    except ValueError:
        raise CredentialError("invalid_request", "O arquivo do A1 está em formato inválido.") from None
    if not 0 < len(data) <= MAX_PFX_BYTES:
        raise CredentialError("invalid_request", "O arquivo A1 deve ter até 64 KiB.")
    return data


def _metadata(entry: Entry, profile: str, vault_profile: str) -> dict | None:
    try:
        values = json.loads(entry.get_custom_property(_PROPERTY) or "null")
    except ValueError:
        return None
    if (not isinstance(values, dict) or values.keys() != _METADATA_FIELDS
            or any(not isinstance(value, str) for value in values.values())
            or values["profile"] != profile or values["vault_profile"] != vault_profile):
        return None
    return values


def _attachment(entry: Entry) -> bytes:
    matches = [item for item in entry.attachments if item.filename == _ATTACHMENT]
    if len(matches) != 1:
        raise CredentialError("vault_read_failed", "O perfil deve conter um único anexo de certificado A1.")
    data = matches[0].data
    if not 0 < len(data) <= MAX_PFX_BYTES:
        raise CredentialError("vault_read_failed", "O anexo A1 está fora dos limites aceitos.")
    return data


class NfseVault:
    """Gerencia os perfis de Produção Restrita sem exportar credenciais do KDBX.

    Cada perfil é uma entrada que reúne metadados, senha protegida e anexo. O
    catálogo KeePass governa a seleção do cofre e a autorização do caminho.
    """

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.resolver = KeePassCredentialResolver(self.root)
        name = identity(self.root)
        if name in {".", ".."} or any(separator in name for separator in "/\\"):
            raise CredentialError("invalid_config", "A identidade da instância não forma um grupo KeePass válido.")
        self.group = (name, "MCP")

    def _entry_path(self, profile: str) -> str:
        return "/".join((*self.group, f"NFSe:{profile}:CertificadoA1"))

    @contextmanager
    def _vault(self, vault_profile: str, entry_path: str | None = None):
        _identifier(vault_profile, _VAULT_PROFILE)
        with vault_profile_lock(self.root):
            defaults, settings, vault = self.resolver._settings(vault_profile)
            if entry_path is not None:
                self.resolver._require_allowed_entry(settings, entry_path, literal=True)
            _, path, _ = self.resolver._command_settings(vault, defaults)
            database = (self.root / path).resolve(strict=True)
            password = self.resolver._master_password(settings)
            yield database, password, settings

    @staticmethod
    def _open(data: Path | io.BytesIO, password: str) -> PyKeePass:
        try:
            return PyKeePass(data, password=password)
        except Exception:
            raise CredentialError("vault_unavailable", "Não foi possível abrir o cofre KeePass.") from None

    def list_profiles(self, vault_profile: str) -> list[dict]:
        """Retorna somente metadados de entradas gerenciadas e permitidas."""
        with self._vault(vault_profile) as (database, password, settings):
            vault = self._open(database, password)
            profiles = {}
            for entry in vault.entries:
                parents = tuple(entry.path[:-1])
                match = _ENTRY_TITLE.fullmatch(entry.title or "")
                if parents != self.group or match is None:
                    continue
                profile = match[1]
                try:
                    self.resolver._require_allowed_entry(settings, self._entry_path(profile), literal=True)
                except CredentialError as error:
                    if error.code == "entry_denied":
                        continue
                    raise
                if profile in profiles:
                    raise CredentialError("entry_not_unique", "Há entradas duplicadas para o perfil NFS-e.")
                profiles[profile] = _metadata(entry, profile, vault_profile)
            return [values for _, values in sorted(profiles.items()) if values is not None]

    def save(self, profile: str, cnpj: str, vault_profile: str, pfx: str, password: str) -> dict:
        """Cria um perfil após validar o certificado. Uma entrada existente é preservada."""
        entry_path = self._entry_path(_identifier(profile, _PROFILE))
        pfx_data = _decode_pfx(pfx, password)
        certificate = load_a1(pfx_data, password or None, cnpj)
        metadata = {**certificate.metadata(), "profile": profile, "vault_profile": vault_profile}
        with self._vault(vault_profile, entry_path) as (database, master_password, _):
            with database_lock(database):
                self._save_entry(database, master_password, entry_path, pfx_data, password, metadata)
        return metadata

    def _save_entry(self, database: Path, master_password: str, entry_path: str, pfx: bytes,
                    password: str, metadata: dict) -> None:
        try:
            original = database.read_bytes()
            vault = self._open(io.BytesIO(original), master_password)
            if _protected_entry(vault, entry_path) is not None:
                raise CredentialError("profile_exists", "Já existe uma entrada para esse perfil NFS-e no cofre.")
            entry = _create_protected_entry(vault, entry_path)
            entry._set_string_field("Password", password, True)
            entry.set_custom_property(_PROPERTY, json.dumps(metadata, ensure_ascii=False))
            entry.add_attachment(vault.add_binary(pfx), _ATTACHMENT)
            encrypted = io.BytesIO()
            vault.save(encrypted)
            updated = encrypted.getvalue()
            verified = self._open(io.BytesIO(updated), master_password)
            checked = _protected_entry(verified, entry_path)
            if (checked is None or (checked.password or "") != password or _attachment(checked) != pfx
                    or _metadata(checked, metadata["profile"], metadata["vault_profile"]) != metadata):
                raise CredentialError("vault_write_failed", "Não foi possível verificar a entrada criada no cofre.")
            staging = self.root / "tmp"
            reject_links(staging)
            staging.mkdir(exist_ok=True)
            if staging.stat().st_dev != database.stat().st_dev:
                raise CredentialError("vault_volume_mismatch", "O cofre deve ficar no volume dos temporários da instância.")
            publish_database_snapshot(database, updated, hashlib.sha256(original).digest(), staging=staging)
        except CredentialError:
            raise
        except Exception:
            raise CredentialError("vault_write_failed", "Não foi possível gravar o certificado no cofre KeePass.") from None

    def test(self, profile: str, vault_profile: str) -> dict:
        """Testa o A1 persistido com a identidade fiscal do perfil e a URL de Produção Restrita."""
        entry_path = self._entry_path(_identifier(profile, _PROFILE))
        with self._vault(vault_profile, entry_path) as (database, master_password, _):
            vault = self._open(database, master_password)
            entry = _protected_entry(vault, entry_path)
            metadata = _metadata(entry, profile, vault_profile) if entry is not None else None
            if metadata is None:
                raise CredentialError("profile_not_found", "Perfil NFS-e não encontrado no cofre selecionado.")
            certificate = load_a1(_attachment(entry), entry.password or None, metadata["cnpj"])
        return test_connection(certificate, self.root)
