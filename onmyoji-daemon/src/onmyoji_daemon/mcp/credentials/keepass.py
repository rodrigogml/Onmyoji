"""Acessa segredos de integrações MCP por perfis locais do KeePassXC.

O resolvedor lê somente ``configs/mcp/credentials.toml``. Integrações internas
recebem os campos necessários, nunca publicados como ferramentas MCP. A senha
mestra vem do provedor do sistema operacional; consultas usam stdin do
``keepassxc-cli``. O setup grava credenciais e o cliente OAuth pode atualizar
notes diretamente no KDBX criptografado, sem tokens na linha de comando.
"""
from __future__ import annotations

import ctypes
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tomllib
from typing import Any
import xml.etree.ElementTree as ET

from ...config_publication import apply_shared_file_mode


KEEPASS_FIELDS = {"username": "UserName", "password": "Password", "url": "URL", "notes": "Notes"}


class CredentialError(ValueError):
    """Erro sanitizado de resolução de credencial, sem dados sensíveis."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, repr=False)
class KeePassLogin:
    """Retrato interno do usuário e da senha em um destino do KeePass."""

    database: Path
    exists: bool
    username: str = ""
    password: str = ""


@dataclass(frozen=True)
class KeePassEntryRemoval:
    """Localiza a entrada exata em uma versão do KDBX criptografado."""

    database: Path
    entry_path: str
    fingerprint: bytes


def mcp_credentials_path(onmyoji_root: Path) -> Path:
    """Retorna o único local da configuração privada de credenciais MCP."""
    return onmyoji_root.resolve() / "configs" / "mcp" / "credentials.toml"


def _platform_name() -> str:
    return "windows" if os.name == "nt" else "linux"


def _normalize_entry_path(value: str) -> str:
    return value.replace("\\", "/").strip("/")


def _is_allowed_entry(entry_path: str, roots: list[str], *, literal: bool = False) -> bool:
    if not roots:
        return True
    entry = entry_path.strip("/") if literal else _normalize_entry_path(entry_path)
    return any(entry == _normalize_entry_path(root) or entry.startswith(_normalize_entry_path(root) + "/") for root in roots)


def _require_string(value: Any, code: str, message: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CredentialError(code, message)
    return value.strip()


class KeePassCredentialResolver:
    """Resolve segredos de perfis MCP sem expor o cofre à superfície MCP.

    Cada perfil limita as raízes de entradas que os módulos podem consultar. A
    classe aceita somente o modo de autenticação configurado: modos interativos
    e senhas recebidas por stdin não pertencem a um processo MCP por stdio.
    """

    def __init__(self, onmyoji_root: Path):
        self.root = onmyoji_root.resolve()
        self.path = mcp_credentials_path(self.root)

    def resolve(self, profile_name: str, entry_path: str, field: str = "password", *, diagnose_missing_entry: bool = False) -> str:
        """Retorna um campo secreto permitido de uma entrada KeePass.

        Com ``diagnose_missing_entry``, consulta o inventário após uma recusa
        de leitura. Um cofre acessível distingue ``entry_not_found`` de
        ``entry_read_failed``. Um campo vazio continua com ``secret_not_found``.

        Raises:
            CredentialError: Quando a configuração, o perfil, o provedor local
                ou o KeePassXC não puderem atender à consulta.
        """
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        if field not in {"username", "password", "url", "notes", "totp"}:
            raise CredentialError("invalid_field", "Campo de credencial não permitido.")

        defaults, profile, vault = self._settings(profile_id)
        roots = profile.get("allowed_entry_roots", [])
        if not isinstance(roots, list) or not all(isinstance(item, str) and item.strip() for item in roots):
            raise CredentialError("invalid_config", "Raízes permitidas do perfil são inválidas.")
        if not _is_allowed_entry(requested_entry, roots):
            raise CredentialError("entry_denied", "Entrada de credencial não permitida para este perfil.")

        password = self._master_password(profile)
        try:
            return self._read_secret(vault, defaults, requested_entry, field, password)
        except CredentialError as error:
            if not diagnose_missing_entry or error.code != "keepass_error":
                raise
            paths = self._entry_paths(vault, defaults, password)
            if not self._matching_entry_paths(paths, requested_entry):
                raise CredentialError("entry_not_found", "A entrada KeePass não foi encontrada neste perfil.") from None
            raise CredentialError("entry_read_failed", "O cofre abriu, mas o KeePassXC não leu o campo da entrada.") from None
        finally:
            # Reduz a vida da referência; Python não garante limpeza de memória.
            del password

    def list_totp(self, profile_name: str) -> list[str]:
        """Lista somente os caminhos permitidos que possuem TOTP configurado."""
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        defaults, profile, vault = self._settings(profile_id)
        roots = profile.get("allowed_entry_roots", [])
        if not isinstance(roots, list) or not all(isinstance(item, str) and item.strip() for item in roots):
            raise CredentialError("invalid_config", "Raízes permitidas do perfil são inválidas.")
        password = self._master_password(profile)
        try:
            return [entry for entry in self._list_totp(vault, defaults, password) if _is_allowed_entry(entry, roots)]
        finally:
            del password

    def test_profile_access(self, profile_name: str, *, timeout_seconds: float | None = None) -> None:
        """Confirma que o perfil abre seu KDBX sem consultar uma entrada secreta.

        Quando informado, ``timeout_seconds`` limita cada subprocesso usado
        para obter a senha e abrir o KDBX. Um limite inválido lança
        ``CredentialError`` com código ``invalid_config``.
        """
        if timeout_seconds is not None and (not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds < float("inf")):
            raise CredentialError("invalid_config", "Timeout do cofre inválido.")
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        defaults, profile, vault = self._settings(profile_id)
        password = self._master_password(profile, timeout_seconds=timeout_seconds)
        try:
            self.validate_vault_access(vault, defaults, password, max_timeout_seconds=timeout_seconds)
        finally:
            del password

    def entry_exists(self, profile_name: str, entry_path: str) -> bool:
        """Informa se uma entrada permitida já existe no cofre.

        A verificação lista apenas os caminhos. Ela não lê nem devolve campos
        da entrada, para que o setup consiga decidir se deve reutilizar ou
        substituir uma credencial sem revelar seu conteúdo.
        """
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        password = self._master_password(profile)
        try:
            return self._entry_exists(vault, defaults, requested_entry, password)
        finally:
            del password

    def password_exists(self, profile_name: str, entry_path: str) -> bool:
        """Informa se uma entrada possui uma senha protegida não vazia.

        O valor é lido apenas para validar sua presença e é descartado antes
        de retornar. Assim o configurador pode oferecer reutilização somente
        quando há de fato uma chave salva.
        """
        return self.field_exists(profile_name, entry_path, "password")

    def field_exists(self, profile_name: str, entry_path: str, field: str) -> bool:
        """Informa se uma entrada possui um campo secreto não vazio."""
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        if field not in {"username", "password", "url", "notes"}:
            raise CredentialError("invalid_field", "Campo de credencial não permitido para gravação.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        password = self._master_password(profile)
        try:
            try:
                value = self._read_secret(vault, defaults, requested_entry, field, password)
            except CredentialError as error:
                if error.code == "secret_not_found":
                    return False
                raise
            del value
            return True
        finally:
            del password

    def save_password(self, profile_name: str, entry_path: str, password_value: str, *, replace: bool = True) -> bool:
        """Cria ou substitui a senha protegida de uma entrada permitida.

        Com ``replace=False``, uma senha já gravada lança ``secret_already_exists``.

        Returns:
            ``True`` quando a entrada foi criada; ``False`` quando uma entrada
            existente recebeu a nova senha.

        Raises:
            CredentialError: Quando não for possível ler ou gravar o cofre.
        """
        return self.save_field(profile_name, entry_path, "password", password_value, replace=replace)

    def check_password_destination(self, profile_name: str, entry_path: str, username: str, token: str) -> None:
        """Confirma que a entrada aceita uma senha nova e o usuário informado."""
        self._check_password_destination(self.read_login(profile_name, entry_path), username, token)

    def read_login(self, profile_name: str, entry_path: str) -> KeePassLogin:
        """Lê o par e distingue uma entrada ausente de uma entrada vazia.

        O retorno é exclusivo para validação interna. Falhas de acesso,
        incluindo raízes proibidas, lançam ``CredentialError``.
        """
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        _, database, _ = self._command_settings(vault, defaults)
        password = self._master_password(profile)
        try:
            return self._login(vault, defaults, requested_entry, password, Path(database).resolve())
        finally:
            del password

    def database_path(self, profile_name: str) -> Path:
        """Identifica o KDBX compartilhado por perfis sem abrir suas credenciais."""
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        defaults, _, vault = self._settings(profile_id)
        _, database, _ = self._command_settings(vault, defaults)
        return Path(database).resolve()

    def prepare_entry_removal(self, profile_name: str, entry_path: str) -> KeePassEntryRemoval:
        """Resolve a entrada para exclusão, recusando título ambíguo ou cofre alterado."""
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested, literal=True)
        _, path, _ = self._command_settings(vault, defaults)
        database = Path(path).resolve()
        fingerprint = self._database_fingerprint(database)
        password = self._master_password(profile)
        try:
            paths = self._entry_paths(vault, defaults, password)
        finally:
            del password
        if self._database_fingerprint(database) != fingerprint:
            raise CredentialError("entry_changed", "O cofre KeePass mudou desde a validação.")
        matches = self._matching_entry_paths(paths, requested)
        if len(matches) > 1:
            raise CredentialError("entry_not_unique", "Mais de uma entrada KeePass corresponde ao caminho informado.")
        selected = "/" + matches[0] if matches else ""
        if selected:
            self._require_allowed_entry(profile, selected, literal=True)
        return KeePassEntryRemoval(database, selected, fingerprint)

    def remove_entry(self, profile_name: str, expected: KeePassEntryRemoval) -> bool:
        """Remove a entrada preparada sob o lock do cofre, sem alterar outra versão do KDBX."""
        from .encrypted import database_lock

        if not expected.entry_path:
            return False
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, expected.entry_path, literal=True)
        _, path, _ = self._command_settings(vault, defaults)
        database = Path(path).resolve()
        if database != expected.database:
            raise CredentialError("entry_changed", "O cofre KeePass mudou desde a validação.")
        password = self._master_password(profile)
        try:
            with database_lock(database):
                if self._database_fingerprint(database) != expected.fingerprint:
                    raise CredentialError("entry_changed", "O cofre KeePass mudou desde a validação.")
                self._run_write_command(vault, defaults, ["rm", "-q", "--", "__DATABASE__", expected.entry_path],
                                        password, modified_database=True)
            return True
        except OSError as error:
            raise CredentialError("vault_write_failed", "Não foi possível bloquear o cofre para excluir a entrada.") from error
        finally:
            del password

    @staticmethod
    def _database_fingerprint(database: Path) -> bytes:
        try:
            with database.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").digest()
        except FileNotFoundError as error:
            raise CredentialError("vault_not_found", "O cofre KeePass não foi encontrado.") from error
        except OSError as error:
            raise CredentialError("vault_unavailable", "Não foi possível consultar o arquivo do cofre KeePass.") from error

    def save_password_with_username(self, profile_name: str, entry_path: str, username: str, token: str, *,
                                    expected: KeePassLogin | None = None, replace: bool = False) -> None:
        """Grava usuário e senha juntos e revalida o destino sob o lock do cofre.

        Um par idêntico admite nova tentativa sem escrita. A substituição de
        valores exige o retrato autorizado em ``expected`` e ``replace=True``.
        Um retrato divergente lança ``entry_changed``. Sem autorização, um
        usuário ou senha diferente lança ``username_conflict`` ou
        ``secret_already_exists``.
        """
        from .encrypted import database_lock

        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        user = _require_string(username, "invalid_username", "O usuário da credencial é obrigatório.")
        secret = _require_string(token, "invalid_secret", "A chave de autenticação é obrigatória.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        _, database, _ = self._command_settings(vault, defaults)
        database = Path(database).resolve()
        password = self._master_password(profile)
        try:
            with database_lock(database):
                current = self._login(vault, defaults, requested_entry, password, database)
                if expected is not None and current != expected:
                    raise CredentialError("entry_changed", "A entrada KeePass mudou desde a validação.")
                if expected is not None and replace:
                    unchanged = self._same_login(current, user, secret)
                else:
                    unchanged = self._check_password_destination(current, user, secret)
                if unchanged:
                    return
                if not current.exists:
                    self._ensure_parent_groups(vault, defaults, requested_entry, password)
                action = "edit" if current.exists else "add"
                self._run_write_command(vault, defaults, [action, "-q", "__DATABASE__", requested_entry, "--username", user, "--password-prompt"],
                                        password, secret + "\n", modified_database=True)
        except OSError as error:
            raise CredentialError("vault_write_failed", "Não foi possível bloquear o cofre para gravar a credencial.") from error
        finally:
            del password
            del secret

    def _login(self, vault: dict[str, Any], defaults: dict[str, Any], entry_path: str, password: str,
               database: Path) -> KeePassLogin:
        if not self._entry_exists(vault, defaults, entry_path, password):
            return KeePassLogin(database, False)

        def optional_field(field: str) -> str:
            try:
                return self._read_secret(vault, defaults, entry_path, field, password)
            except CredentialError as error:
                if error.code != "secret_not_found":
                    raise
                return ""

        return KeePassLogin(database, True, optional_field("username"), optional_field("password"))

    @staticmethod
    def _same_login(current: KeePassLogin, username: str, token: str) -> bool:
        return current.username == username and hmac.compare_digest(current.password.encode("utf-8"), token.encode("utf-8"))

    def _check_password_destination(self, current: KeePassLogin, username: str, token: str) -> bool:
        if current.username and current.username.casefold() != username.casefold():
            raise CredentialError("username_conflict", "A entrada KeePass tem um usuário diferente do informado.")
        if current.password:
            if self._same_login(current, username, token):
                return True
            raise CredentialError("secret_already_exists", "A entrada KeePass já contém uma credencial.")
        return False

    def save_field(self, profile_name: str, entry_path: str, field: str, value: str, *, replace: bool = True) -> bool:
        """Cria ou substitui um campo padrão de uma entrada permitida."""
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        if field not in {"username", "password", "url", "notes"}:
            raise CredentialError("invalid_field", "Campo de credencial não permitido para gravação.")
        secret = _require_string(value, "invalid_secret", "A chave de autenticação é obrigatória.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        password = self._master_password(profile)
        try:
            exists = self._entry_exists(vault, defaults, requested_entry, password)
            if exists:
                if not replace:
                    try:
                        self._read_secret(vault, defaults, requested_entry, field, password)
                    except CredentialError as error:
                        if error.code != "secret_not_found":
                            raise
                    else:
                        raise CredentialError("secret_already_exists", "A entrada KeePass já contém uma credencial.")
                self._edit_field(vault, defaults, requested_entry, password, field, secret)
            else:
                self._ensure_parent_groups(vault, defaults, requested_entry, password)
                self._add_field(vault, defaults, requested_entry, password, field, secret)
            return not exists
        finally:
            del password
            del secret

    def read_totp_uri(self, profile_name: str, entry_path: str) -> str:
        """Lê internamente a URI TOTP protegida, sem publicá-la como ferramenta."""
        return self.read_protected_field(profile_name, entry_path, "otp")

    def read_protected_field(self, profile_name: str, entry_path: str, field: str) -> str:
        """Lê pelo nome um atributo de entrada permitido pelo perfil, sem exportar o cofre."""
        from .encrypted import read_protected_field
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        attribute = _require_string(field, "invalid_field", "Campo protegido do KeePass inválido.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        _, database, _ = self._command_settings(vault, defaults)
        password = self._master_password(profile)
        try:
            return read_protected_field(Path(database), password, requested_entry, attribute)
        finally:
            del password

    def inspect_managed_field(self, profile_name: str, entry_path: str, field: str) -> tuple[bool, str, str]:
        """Consulta um campo editável autorizado e retorna a revisão para eventual gravação."""
        exists, values, revision = self.inspect_managed_fields(profile_name, entry_path, (field,))
        return exists, values[field], revision

    def inspect_managed_fields(self, profile_name: str, entry_path: str, fields: tuple[str, ...]) -> tuple[bool, dict[str, str], str]:
        """Consulta os campos autorizados com uma revisão única para a entrada."""
        from .encrypted import inspect_protected_fields

        if not fields:
            raise CredentialError("invalid_field", "Informe ao menos um campo KeePass.")
        attributes = {field: self._managed_attribute(field) for field in fields}
        database, password, entry, _ = self._managed_field(profile_name, entry_path, fields[0])
        try:
            exists, snapshot, revision = inspect_protected_fields(database, password, entry, tuple(attributes.values()))
            return exists, {field: snapshot[attribute] for field, attribute in attributes.items()}, revision
        finally:
            del password

    def save_managed_field(self, profile_name: str, entry_path: str, field: str, value: str, *, expected_revision: str) -> None:
        """Grava somente o campo autorizado na revisão consultada, criando a entrada se necessário."""
        from .encrypted import save_protected_field

        if not isinstance(value, str) or not value:
            raise CredentialError("invalid_secret", "O valor da credencial é obrigatório.")
        secret = value
        database, password, entry, attribute = self._managed_field(profile_name, entry_path, field)
        try:
            save_protected_field(database, password, entry, attribute, secret, expected_revision=expected_revision, create_entry=True)
        finally:
            del password, secret

    @contextmanager
    def managed_fields_update(self, profile_name: str, entry_path: str, values: dict[str, str], *,
                              expected_revision: str, replace: bool):
        """Publica os campos juntos e os restaura se a gravação do perfil falhar."""
        from ..artifacts import reject_links
        from .encrypted import protected_fields_update
        from .profile_lock import vault_profile_lock

        if not values:
            raise CredentialError("invalid_field", "Informe ao menos um campo KeePass.")
        attributes = {self._managed_attribute(field): value for field, value in values.items()}
        with vault_profile_lock(self.root):
            database, password, entry, _ = self._managed_field(profile_name, entry_path, next(iter(values)))
            database = database.resolve()
            staging = self.root / "tmp"
            reject_links(staging)
            staging.mkdir(exist_ok=True)
            if staging.stat().st_dev != database.stat().st_dev:
                if database.is_relative_to(self.root):
                    raise CredentialError("vault_volume_mismatch", "O cofre local deve estar no mesmo volume de tmp/.")
                staging = database.parent
            with protected_fields_update(database, password, entry, attributes, expected_revision=expected_revision,
                                         create_entry=True, replace=replace, staging=staging):
                yield

    def _managed_field(self, profile_name: str, entry_path: str, field: str) -> tuple[Path, str, str, str]:
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        entry = _normalize_entry_path(_require_string(entry_path, "invalid_entry", "Entrada de credencial inválida."))
        attribute = self._managed_attribute(field)
        if any(not part.strip() or part in {".", ".."} for part in entry.split("/")):
            raise CredentialError("invalid_entry", "Informe o caminho completo da entrada do KeePass.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, entry, literal=True)
        _, database, _ = self._command_settings(vault, defaults)
        return Path(database), self._master_password(profile), entry, attribute

    @staticmethod
    def _managed_attribute(field: str) -> str:
        attribute = _require_string(field, "invalid_field", "Campo protegido do KeePass inválido.")
        if attribute.casefold() in {"title", "otp"}:
            raise CredentialError("invalid_field", "Escolha um campo KeePass reservado à credencial da integração.")
        return "Password" if attribute == "password" else attribute

    def save_totp_uri(self, profile_name: str, entry_path: str, uri: str) -> None:
        """Grava atomicamente uma URI TOTP protegida em entrada existente."""
        from .encrypted import save_protected_field
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        secret = _require_string(uri, "invalid_secret", "URI TOTP inválida.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        _, database, _ = self._command_settings(vault, defaults)
        password = self._master_password(profile)
        try:
            save_protected_field(Path(database), password, requested_entry, "otp", secret)
        finally:
            del password, secret

    def export_attachment(self, profile_name: str, entry_path: str, attachment_name: str, destination: Path) -> None:
        """Exporta um anexo permitido para um destino temporário controlado pelo chamador."""
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        name = _require_string(attachment_name, "invalid_attachment", "Nome do anexo inválido.")
        if Path(name).name != name:
            raise CredentialError("invalid_attachment", "Nome do anexo não pode conter um caminho.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        target = destination.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        password = self._master_password(profile)
        try:
            self._run_write_command(vault, defaults, ["attachment-export", "-q", "__DATABASE__", requested_entry, name, str(target)], password)
        finally:
            del password
        if not target.is_file():
            raise CredentialError("attachment_export_failed", "KeePassXC não exportou o anexo solicitado.")
        try:
            target.chmod(0o600)
        except OSError:
            target.unlink(missing_ok=True)
            raise CredentialError("attachment_permissions", "Não foi possível restringir a chave temporária.") from None

    def _settings(self, profile_name: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise CredentialError("config_not_found", "Configuração de credenciais MCP não encontrada.") from error
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise CredentialError("invalid_config", "Configuração de credenciais MCP inválida.") from error
        if data.get("schema_version") != 1:
            raise CredentialError("unsupported_config", "Versão da configuração de credenciais não suportada.")
        profile = data.get("profiles", {}).get(profile_name)
        if not isinstance(profile, dict):
            raise CredentialError("profile_not_found", "Perfil de credencial não encontrado.")
        vault_name = profile.get("vault")
        vault = data.get("vaults", {}).get(vault_name)
        if not isinstance(vault, dict):
            raise CredentialError("vault_not_found", "Cofre do perfil de credencial não encontrado.")
        defaults = data.get("defaults", {})
        if not isinstance(defaults, dict):
            raise CredentialError("invalid_config", "Configuração padrão de credenciais inválida.")
        return defaults, profile, vault

    def save_oauth_state(self, profile_name: str, entry_path: str, state: dict[str, Any]) -> None:
        """Atualiza notes em entrada existente, sem tokens em argv ou arquivos claros."""
        from .encrypted import save_notes
        profile_id = _require_string(profile_name, "invalid_profile", "Perfil de credencial inválido.")
        requested_entry = _require_string(entry_path, "invalid_entry", "Entrada de credencial inválida.")
        if not isinstance(state, dict):
            raise CredentialError("invalid_auth_state", "Estado OAuth deve ser um objeto JSON.")
        defaults, profile, vault = self._settings(profile_id)
        self._require_allowed_entry(profile, requested_entry)
        if importlib.util.find_spec("pykeepass") is None:
            self._save_oauth_via_runtime(profile_id, requested_entry, state)
            return
        _, database, _ = self._command_settings(vault, defaults)
        password = self._master_password(profile)
        try:
            save_notes(Path(database), password, requested_entry, state)
        finally:
            del password

    def _save_oauth_via_runtime(self, profile: str, entry: str, state: dict[str, Any]) -> None:
        from ..runtime import mcp_runtime_python
        executable = mcp_runtime_python(self.root)
        environment = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[3]), "PYTHONUTF8": "1"}
        try:
            result = subprocess.run([str(executable), "-m", "onmyoji_daemon.mcp.credentials.oauth_writer", "--onmyoji-root", str(self.root)], input=json.dumps({"profile": profile, "entry": entry, "state": state}, ensure_ascii=False, allow_nan=False), text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=120, env=environment)
            response = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise CredentialError("vault_write_failed", "Prepare o runtime MCP para persistir o consentimento OAuth.") from error
        if result.returncode != 0 or not isinstance(response, dict) or response.get("ok") is not True:
            raise CredentialError("vault_write_failed", "Não foi possível persistir o consentimento no runtime MCP.")

    @staticmethod
    def _require_allowed_entry(profile: dict[str, Any], entry_path: str, *, literal: bool = False) -> None:
        roots = profile.get("allowed_entry_roots", [])
        if not isinstance(roots, list) or not all(isinstance(item, str) and item.strip() for item in roots):
            raise CredentialError("invalid_config", "Raízes permitidas do perfil são inválidas.")
        if not _is_allowed_entry(entry_path, roots, literal=literal):
            raise CredentialError("entry_denied", "Entrada de credencial não permitida para este perfil.")

    def _master_password(self, profile: dict[str, Any], *, timeout_seconds: float | None = None) -> str:
        auth = profile.get("auth", {})
        platform = _platform_name()
        configured = auth.get(platform, {}) if isinstance(auth, dict) else {}
        if not isinstance(configured, dict):
            raise CredentialError("invalid_config", "Autenticação do perfil de credencial inválida.")
        mode = configured.get("mode")
        if mode == "windows_credential_manager" and platform == "windows":
            return self._windows_credential(_require_string(configured.get("target"), "invalid_config", "Destino da credencial Windows não configurado."))
        if mode == "command" and platform == "linux":
            command = configured.get("command")
            if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
                raise CredentialError("invalid_config", "Comando de credencial Linux inválido.")
            timeout = 15 if timeout_seconds is None else min(15, timeout_seconds)
            try:
                result = subprocess.run(command, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout, check=True)
            except (OSError, subprocess.SubprocessError) as error:
                raise CredentialError("auth_unavailable", "Não foi possível obter a senha no provedor do sistema operacional.") from error
            password = result.stdout.rstrip("\r\n")
            if not password:
                raise CredentialError("auth_unavailable", "O provedor do sistema operacional não retornou uma senha.")
            return password
        if mode == "protected_file" and platform == "linux":
            configured_path = Path(_require_string(configured.get("path"), "invalid_config", "Arquivo protegido da credencial Linux não configurado."))
            allowed_root = (self.root / "configs" / "mcp" / "secrets").resolve()
            try:
                path = configured_path.resolve(strict=True)
                path.relative_to(allowed_root)
                if path.stat().st_mode & 0o007:
                    raise CredentialError("auth_unavailable", "O arquivo da senha mestra está acessível a outros usuários.")
                password = path.read_text(encoding="utf-8")
            except CredentialError:
                raise
            except (OSError, ValueError) as error:
                raise CredentialError("auth_unavailable", "Não foi possível ler o arquivo protegido da senha mestra.") from error
            if not password:
                raise CredentialError("auth_unavailable", "O arquivo protegido da senha mestra está vazio.")
            return password
        raise CredentialError("auth_unavailable", "Autenticação configurada indisponível nesta plataforma.")

    @staticmethod
    def _windows_credential(target: str) -> str:
        class Credential(ctypes.Structure):
            _fields_ = [("Flags", ctypes.c_ulong), ("Type", ctypes.c_ulong), ("TargetName", ctypes.c_wchar_p), ("Comment", ctypes.c_wchar_p), ("LastWritten", ctypes.c_byte * 8), ("CredentialBlobSize", ctypes.c_ulong), ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)), ("Persist", ctypes.c_ulong), ("AttributeCount", ctypes.c_ulong), ("Attributes", ctypes.c_void_p), ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p)]

        pointer = ctypes.POINTER(Credential)()
        if not ctypes.windll.advapi32.CredReadW(target, 1, 0, ctypes.byref(pointer)):
            raise CredentialError("auth_unavailable", "Credencial do Windows não encontrada.")
        try:
            value = ctypes.string_at(pointer.contents.CredentialBlob, pointer.contents.CredentialBlobSize).decode("utf-16-le").rstrip("\x00")
            if not value:
                raise CredentialError("auth_unavailable", "Credencial do Windows está vazia.")
            return value
        finally:
            ctypes.windll.advapi32.CredFree(pointer)

    @staticmethod
    def _read_secret(vault: dict[str, Any], defaults: dict[str, Any], entry_path: str, field: str, password: str) -> str:
        platform = _platform_name()
        database = vault.get("database", {})
        if not isinstance(database, dict):
            raise CredentialError("invalid_config", "Banco de dados do cofre inválido.")
        database_path = _require_string(database.get(platform), "invalid_config", "Caminho do cofre não configurado para esta plataforma.")
        command = vault.get("cli_command", ["keepassxc-cli"])
        if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            raise CredentialError("invalid_config", "Comando KeePassXC inválido.")
        try:
            timeout = float(defaults.get("timeout_seconds", 30))
        except (TypeError, ValueError) as error:
            raise CredentialError("invalid_config", "Timeout do cofre inválido.") from error
        if timeout <= 0:
            raise CredentialError("invalid_config", "Timeout do cofre inválido.")
        arguments = [*command, "show", "-q"]
        if field == "totp":
            arguments += ["--totp", database_path, entry_path]
        else:
            attribute = KEEPASS_FIELDS[field]
            arguments += ["--show-protected", "-a", attribute, database_path, entry_path]
        try:
            result = subprocess.run(arguments, input=password + "\n", text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
        except FileNotFoundError as error:
            raise CredentialError("cli_not_found", "keepassxc-cli não encontrado.") from error
        except subprocess.TimeoutExpired as error:
            raise CredentialError("timeout", "Tempo limite ao acessar o cofre.") from error
        except OSError as error:
            raise CredentialError("vault_unavailable", "Não foi possível iniciar o KeePassXC.") from error
        if result.returncode:
            raise CredentialError("keepass_error", "KeePassXC recusou a consulta de credencial.")
        value = result.stdout.rstrip("\r\n")
        if not value:
            raise CredentialError("secret_not_found", "A entrada KeePass não contém o campo solicitado.")
        return value

    @staticmethod
    def _command_settings(vault: dict[str, Any], defaults: dict[str, Any]) -> tuple[list[str], str, float]:
        platform = _platform_name()
        database = vault.get("database", {})
        database_path = _require_string(database.get(platform) if isinstance(database, dict) else None, "invalid_config", "Caminho do cofre não configurado para esta plataforma.")
        command = vault.get("cli_command", ["keepassxc-cli"])
        if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            raise CredentialError("invalid_config", "Comando KeePassXC inválido.")
        try:
            timeout = float(defaults.get("timeout_seconds", 30))
        except (TypeError, ValueError) as error:
            raise CredentialError("invalid_config", "Timeout do cofre inválido.") from error
        if timeout <= 0:
            raise CredentialError("invalid_config", "Timeout do cofre inválido.")
        return command, database_path, timeout

    @classmethod
    def _run_write_command(cls, vault: dict[str, Any], defaults: dict[str, Any], arguments: list[str], password: str, extra_input: str = "", *, modified_database: bool = False) -> str:
        command, database_path, timeout = cls._command_settings(vault, defaults)
        try:
            resolved_arguments = [database_path if argument == "__DATABASE__" else argument for argument in arguments]
            result = subprocess.run([*command, *resolved_arguments], input=password + "\n" + extra_input, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
        except FileNotFoundError as error:
            raise CredentialError("cli_not_found", "keepassxc-cli não encontrado.") from error
        except subprocess.TimeoutExpired as error:
            raise CredentialError("timeout", "Tempo limite ao acessar o cofre.") from error
        except OSError as error:
            raise CredentialError("vault_unavailable", "Não foi possível iniciar o KeePassXC.") from error
        if result.returncode:
            raise CredentialError("keepass_error", "KeePassXC recusou a alteração no cofre.")
        if modified_database:
            try:
                apply_shared_file_mode(Path(database_path))
            except OSError as error:
                raise CredentialError("vault_permissions", "Não foi possível ajustar as permissões do cofre KeePass após a gravação.") from error
        return result.stdout.rstrip("\r\n")

    @classmethod
    def _entry_exists(cls, vault: dict[str, Any], defaults: dict[str, Any], entry_path: str, password: str) -> bool:
        normalized = _normalize_entry_path(entry_path)
        return any(_normalize_entry_path(path) == normalized for path in cls._entry_paths(vault, defaults, password))

    @classmethod
    def _entry_paths(cls, vault: dict[str, Any], defaults: dict[str, Any], password: str) -> list[str]:
        output = cls._run_write_command(vault, defaults, ["ls", "-q", "-R", "-f", "__DATABASE__"], password)
        return [line for line in output.splitlines() if line and not line.endswith("/")]

    @staticmethod
    def _matching_entry_paths(paths: list[str], requested: str) -> list[str]:
        # O KeePassXC busca títulos sem barras em qualquer grupo e trata barras invertidas como literais.
        if "/" not in requested:
            return [path for path in paths if path.rpartition("/")[2] == requested]
        absolute = requested.removeprefix("/")
        return [path for path in paths if path == absolute]

    @classmethod
    def _list_totp(cls, vault: dict[str, Any], defaults: dict[str, Any], password: str) -> list[str]:
        """Lista caminhos TOTP sem o grupo raiz técnico do banco KeePassXC."""
        xml = cls._run_write_command(vault, defaults, ["export", "-q", "--format", "xml", "__DATABASE__"], password)
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as error:
            raise CredentialError("keepass_error", "Exportação XML do KeePassXC inválida.") from error
        entries: list[str] = []
        def walk(group: ET.Element, prefix: str, include_group: bool = True) -> None:
            current = "/".join(item for item in (prefix, group.findtext("Name", "")) if item) if include_group else prefix
            for entry in group.findall("Entry"):
                values = {item.findtext("Key", ""): item.findtext("Value", "") for item in entry.findall("String")}
                if values.get("Title") and values.get("otp"):
                    entries.append("/".join((current, values["Title"])))
            for child in group.findall("Group"):
                walk(child, current)
        for group in root.findall(".//Root/Group"):
            walk(group, "", include_group=False)
        return entries

    @classmethod
    def _ensure_parent_groups(cls, vault: dict[str, Any], defaults: dict[str, Any], entry_path: str, password: str) -> None:
        parents = [part for part in _normalize_entry_path(entry_path).split("/")[:-1] if part]
        if not parents:
            return
        output = cls._run_write_command(vault, defaults, ["ls", "-q", "-R", "-f", "__DATABASE__"], password)
        groups = {_normalize_entry_path(line.rstrip("/")) for line in output.splitlines() if line.endswith("/")}
        current: list[str] = []
        for parent in parents:
            current.append(parent)
            group = "/".join(current)
            if group not in groups:
                cls._run_write_command(vault, defaults, ["mkdir", "-q", "__DATABASE__", group], password, modified_database=True)
                groups.add(group)

    @classmethod
    def _add_field(cls, vault: dict[str, Any], defaults: dict[str, Any], entry_path: str, password: str, field: str, secret: str) -> None:
        if field == "password":
            arguments, extra = ["add", "-q", "__DATABASE__", entry_path, "--password-prompt"], secret + "\n"
        else:
            flag = {"username": "--username", "url": "--url", "notes": "--notes"}[field]
            arguments, extra = ["add", "-q", "__DATABASE__", entry_path, flag, secret], ""
        cls._run_write_command(vault, defaults, arguments, password, extra, modified_database=True)

    @classmethod
    def _edit_field(cls, vault: dict[str, Any], defaults: dict[str, Any], entry_path: str, password: str, field: str, secret: str) -> None:
        if field == "password":
            arguments, extra = ["edit", "-q", "__DATABASE__", entry_path, "--password-prompt"], secret + "\n"
        else:
            flag = {"username": "--username", "url": "--url", "notes": "--notes"}[field]
            arguments, extra = ["edit", "-q", "__DATABASE__", entry_path, flag, secret], ""
        cls._run_write_command(vault, defaults, arguments, password, extra, modified_database=True)

    @staticmethod
    def validate_vault_access(vault: dict[str, Any], defaults: dict[str, Any], password: str, *, max_timeout_seconds: float | None = None) -> None:
        """Valida a abertura de um KDBX com a senha informada.

        A validação não exige um perfil já persistido e não consulta entradas
        do cofre. ``max_timeout_seconds``, quando informado, limita o timeout
        configurado. Erros de configuração, execução do KeePassXC ou senha
        incorreta são relatados como :class:`CredentialError`.
        """
        platform = _platform_name()
        database = vault.get("database", {})
        database_path = _require_string(database.get(platform) if isinstance(database, dict) else None, "invalid_config", "Caminho do cofre não configurado para esta plataforma.")
        command = vault.get("cli_command", ["keepassxc-cli"])
        if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            raise CredentialError("invalid_config", "Comando KeePassXC inválido.")
        try:
            timeout = float(defaults.get("timeout_seconds", 30))
            if max_timeout_seconds is not None:
                timeout = min(timeout, max_timeout_seconds)
            if timeout <= 0: raise ValueError
        except (TypeError, ValueError) as error:
            raise CredentialError("invalid_config", "Timeout do cofre inválido.") from error
        try:
            result = subprocess.run([*command, "ls", "-q", database_path], input=password + "\n", text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CredentialError("vault_unavailable", "Não foi possível acessar o KeePassXC.") from error
        if result.returncode:
            raise CredentialError("keepass_error", "KeePassXC recusou o acesso ao cofre.")
