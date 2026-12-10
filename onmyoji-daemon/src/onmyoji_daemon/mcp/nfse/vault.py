"""Cadastro de certificados A1 mantidos no KeePass para o ADN de Contribuintes."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import re
from typing import Iterator

from pykeepass import PyKeePass
from pykeepass.entry import Entry

from ...instance import identity
from ..artifacts import reject_links
from ..credentials.encrypted import (
    _create_protected_entry, _protected_entry, database_lock, publish_database_snapshot,
)
from ..credentials.keepass import CredentialError, KeePassCredentialResolver
from ..credentials.profile_lock import vault_profile_lock
from ..credentials.vault_browser import _canonical_segment
from .certificate import A1Certificate, load_a1
from .client import test_connection


MAX_PFX_BYTES = 64 * 1024
_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_VAULT_PROFILE = re.compile(r"[A-Za-z0-9_-]{1,1024}")
_ATTACHMENT = "certificado.p12"
_PROPERTY = "OnmyojiNfseProfile"
_METADATA_FIELDS = {"profile", "vault_profile", "cnpj", "subject", "expires_at"}
_BOUND_METADATA_FIELDS = _METADATA_FIELDS | {"instance"}
_MAX_ENTRY_PATH = 512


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


def _metadata(entry: Entry) -> dict | None:
    try:
        values = json.loads(entry.get_custom_property(_PROPERTY) or "null")
    except (ValueError, RecursionError):
        return None
    if (not isinstance(values, dict) or values.keys() not in (_METADATA_FIELDS, _BOUND_METADATA_FIELDS)
            or any(not isinstance(value, str) for value in values.values())
            or not _PROFILE.fullmatch(values["profile"])):
        return None
    return values


def _profile_view(metadata: dict[str, str], path: str) -> dict[str, str]:
    return {**{key: metadata[key] for key in _METADATA_FIELDS}, "entry_path": path}


def _recyclebin_path(vault: PyKeePass) -> tuple[str, ...]:
    group = vault.recyclebin_group if vault.tree.find("./Meta/RecycleBinUUID") is not None else None
    return tuple(group.path) if group is not None else ()


def _attachment(entry: Entry) -> bytes:
    matches = [item for item in entry.attachments if item.filename == _ATTACHMENT]
    if len(matches) != 1:
        raise CredentialError("vault_read_failed", "O perfil deve conter um único anexo de certificado A1.")
    data = matches[0].data
    if not 0 < len(data) <= MAX_PFX_BYTES:
        raise CredentialError("vault_read_failed", "O anexo A1 está fora dos limites aceitos.")
    return data


class NfseVault:
    """Gerencia os perfis do ADN sem exportar credenciais do KDBX.

    Cada perfil é uma entrada que reúne metadados, senha protegida e anexo. O
    catálogo KeePass governa a seleção do cofre e a autorização do caminho.
    """

    entry_suffix = ":CertificadoA1"

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.resolver = KeePassCredentialResolver(self.root)
        name = identity(self.root)
        if not _canonical_segment(name):
            raise CredentialError("invalid_config", "A identidade da instância não forma um grupo KeePass válido.")
        self.instance = name
        self.entry_prefix = f"{name}/MCP/NFSe:"

    def _entry_path(self, profile: str) -> str:
        return f"{self.entry_prefix}{profile}{self.entry_suffix}"

    def _managed_profiles(self, vault: PyKeePass, vault_profile: str) -> Iterator[dict[str, str]]:
        recyclebin = _recyclebin_path(vault)
        for entry in vault.entries:
            parts = tuple(entry.path)
            if (not parts or not all(_canonical_segment(part) for part in parts)
                    or recyclebin and parts[:len(recyclebin)] == recyclebin):
                continue
            metadata = _metadata(entry)
            if metadata is None or metadata["vault_profile"] != vault_profile:
                continue
            path = "/".join(parts)
            owner = metadata.get("instance")
            if owner != self.instance and (owner is not None or path != self._entry_path(metadata["profile"])):
                continue
            yield _profile_view(metadata, path)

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
            for metadata in self._managed_profiles(vault, vault_profile):
                try:
                    self.resolver._require_allowed_entry(settings, metadata["entry_path"], literal=True)
                except CredentialError as error:
                    if error.code == "entry_denied":
                        continue
                    raise
                profile = metadata["profile"]
                if profile in profiles:
                    raise CredentialError("entry_not_unique", "Há entradas duplicadas para o perfil NFS-e.")
                profiles[profile] = metadata
            return [profiles[profile] for profile in sorted(profiles)]

    def save(self, profile: str, cnpj: str, vault_profile: str, pfx: str, password: str,
             *, entry_path: str | None = None) -> dict:
        """Cria um perfil no caminho padrão ou personalizado, sem substituir entradas existentes."""
        default_path = self._entry_path(_identifier(profile, _PROFILE))
        if entry_path is None:
            entry_path = default_path
        elif (not isinstance(entry_path, str) or len(entry_path) > _MAX_ENTRY_PATH
              or not all(_canonical_segment(part) for part in entry_path.split("/"))):
            raise CredentialError("invalid_entry", "Informe o caminho completo da entrada no KeePass.")
        pfx_data = _decode_pfx(pfx, password)
        certificate = load_a1(pfx_data, password or None, cnpj)
        metadata = {**certificate.metadata(), "profile": profile, "vault_profile": vault_profile, "instance": self.instance}
        with self._vault(vault_profile, entry_path) as (database, master_password, _):
            with database_lock(database):
                self._save_entry(database, master_password, entry_path, pfx_data, password, metadata)
        return _profile_view(metadata, entry_path)

    def _save_entry(self, database: Path, master_password: str, entry_path: str, pfx: bytes,
                    password: str, metadata: dict) -> None:
        try:
            original = database.read_bytes()
            vault = self._open(io.BytesIO(original), master_password)
            if any(item["profile"] == metadata["profile"] for item in self._managed_profiles(vault, metadata["vault_profile"])):
                raise CredentialError("profile_exists", "Já existe um perfil NFS-e com esse nome no cofre.")
            if _protected_entry(vault, entry_path) is not None:
                raise CredentialError("entry_occupied", "O caminho escolhido já contém uma entrada KeePass.")
            recyclebin = _recyclebin_path(vault)
            if recyclebin and tuple(entry_path.split("/")[:len(recyclebin)]) == recyclebin:
                raise CredentialError("invalid_entry", "A entrada KeePass do perfil não pode ficar na lixeira.")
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
                    or _metadata(checked) != metadata):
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

    def certificate(self, profile: str, vault_profile: str) -> A1Certificate:
        """Carrega em memória o A1 do perfil, respeitando as permissões do KeePass."""
        _identifier(profile, _PROFILE)
        with self._vault(vault_profile) as (database, master_password, settings):
            vault = self._open(database, master_password)
            matches = [metadata for metadata in self._managed_profiles(vault, vault_profile) if metadata["profile"] == profile]
            if not matches:
                self.resolver._require_allowed_entry(settings, self._entry_path(profile), literal=True)
                raise CredentialError("profile_not_found", "Perfil NFS-e não encontrado no cofre selecionado.")
            if len(matches) != 1:
                raise CredentialError("entry_not_unique", "Há entradas duplicadas para o perfil NFS-e.")
            metadata = matches[0]
            path = metadata["entry_path"]
            self.resolver._require_allowed_entry(settings, path, literal=True)
            entry = _protected_entry(vault, path)
            return load_a1(_attachment(entry), entry.password or None, metadata["cnpj"])

    def test(self, profile: str, vault_profile: str) -> dict:
        """Testa a comunicação com o ADN de Produção usando o A1 cadastrado."""
        return test_connection(self.certificate(profile, vault_profile), self.root)
