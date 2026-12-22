"""Configuração local e transacional de perfis das integrações MCP."""
from __future__ import annotations

import copy
from contextlib import nullcontext
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
import re
import secrets
import tempfile
import tomllib
from typing import Any, Callable, ContextManager

from ..config_publication import publish_instance_file
from .credentials import mcp_credentials_path
from .reconciliation import McpReconciliation, McpReconciliationError
from .todoist import todoist_config_path
from .btg.configuration import BtgConfigurationError, configuration_lock as btg_configuration_lock, empty_configuration as empty_btg, render_configuration as render_btg, validate_configuration as validate_btg
from .google.configuration import empty_configuration as empty_google, render_configuration as render_google, validate_configuration as validate_google
from .spotify.configuration import empty_configuration as empty_spotify, render_configuration as render_spotify, validate_configuration as validate_spotify
from .ssh.service import KnownHostsUpdate, SshError
from .email.configuration import empty_configuration as empty_email, render_configuration as render_email, validate_configuration as validate_email, validate_roots as validate_email_roots
from .mercado.configuration import empty_configuration as empty_mercado, enabled_profiles as enabled_mercado, load_configuration as load_mercado, render_configuration as render_mercado, validate_configuration as validate_mercado
from .eccovox.service import valid_base_url
from .vintem import configuration as vintem_config
from .vintem.errors import VintemError


def omie_config_path(onmyoji_root: Path) -> Path:
    """Retorna a configuração privada da integração Omie para o MCP."""
    return onmyoji_root.resolve() / "configs" / "mcp" / "omie.toml"


class McpConfigurationError(ValueError):
    """Informa um erro seguro de configuração que pode ser exibido ao operador."""


class MemoryConfigurationConflict(McpConfigurationError):
    """A configuração da memória mudou desde que foi consultada."""


class ProfileCatalogConflict(McpConfigurationError):
    """O catálogo de perfis mudou desde que foi consultado."""


class ProfileCatalogError(ValueError):
    """Falha operacional do catálogo com mensagem segura para o painel."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def empty_credentials() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"timeout_seconds": 30}, "vaults": {}, "profiles": {}}


def empty_todoist() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"api_base": "https://api.todoist.com/api/v1", "timeout_seconds": 30, "max_retries": 2}, "profiles": {}}


def profile_catalog_revision(document: dict[str, Any]) -> str:
    """Identifica a revisão do catálogo observada antes de uma edição."""
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def empty_omie() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"timeout_seconds": 30, "max_retries": 2}, "profiles": {}}


def empty_forward_email() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"api_base": "https://api.forwardemail.net/v1", "timeout_seconds": 30, "max_retries": 2}, "profiles": {}}


def empty_notion() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"api_base": "https://api.notion.com", "notion_version": "2026-03-11", "timeout_seconds": 30, "max_retries": 2, "page_size": 100}, "profiles": {}}


def empty_aws() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"timeout_seconds": 30, "max_attempts": 3}, "profiles": {}}


def empty_mysql() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"executable": "mysql", "port": 3306, "connect_timeout": 10, "timeout_seconds": 120}, "profiles": {}}


def empty_ssh() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"timeout_seconds": 30}, "profiles": {}}


def ssh_revision(document: dict[str, Any]) -> str:
    """Identifica o catálogo SSH lido pelo portal ou pelo setup."""
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def empty_bis2cmd() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"java_path": "java", "timeout_seconds": 180, "encoding": "utf-8"}, "profiles": {}}


def empty_bis10cmd() -> dict[str, Any]:
    return {"schema_version": 1, "defaults": {"java_path": "java", "timeout_seconds": 180, "encoding": "utf-8"}, "profiles": {}}


def _validate_bis_installations(data: dict[str, Any]) -> None:
    installations = data.get("web_installations", [])
    if not isinstance(installations, list) or any(
        not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key].strip()
                                              for key in ("jar_path", "working_dir"))
        for item in installations
    ):
        raise McpConfigurationError("Lista de instalações Java da WebUI inválida.")


def _bis_header(data: dict[str, Any]) -> list[str]:
    defaults = data["defaults"]
    lines = ["schema_version = 1", "", "[defaults]", f"java_path = {_quote(defaults['java_path'])}",
             f"timeout_seconds = {defaults['timeout_seconds']}", f"encoding = {_quote(defaults['encoding'])}"]
    for item in data.get("web_installations", []):
        lines.extend(["", "[[web_installations]]", f"jar_path = {_quote(item['jar_path'])}",
                      f"working_dir = {_quote(item['working_dir'])}"])
    return lines


def empty_eccovox() -> dict[str, Any]:
    """Modelo da integração local de voz, sem segredos."""
    return {"schema_version": 1, "defaults": {"request_timeout_seconds": 120, "max_audio_bytes": 10485760, "max_text_characters": 4000}, "profiles": {}}


def empty_memory() -> dict[str, Any]:
    """Configuração de disponibilidade e consulta do MCP de memória."""
    return {"schema_version": 1, "enabled": False, "max_results": 50}


def memory_configuration_revision(document: dict[str, Any]) -> str:
    """Identifica os controles vigentes da memória para uma gravação condicional."""
    values = [document[key] for key in empty_memory()] + [document.get("learning_epoch", ""), document.get("hybrid", False)]
    return hashlib.sha256(json.dumps(values, default=str).encode("utf-8")).hexdigest()


def empty_data_tables() -> dict[str, Any]:
    """Estado local dos schemas declarados pelas skills do Shikigami."""
    return {"schema_version": 1, "schema_authoring_enabled": False, "schemas": {}}


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _array(values: list[str]) -> str:
    return json.dumps(values, ensure_ascii=False)


def _profile_name(value: str) -> str:
    if not isinstance(value, str) or not value or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in value):
        raise McpConfigurationError("O nome do perfil deve usar apenas letras, números, hífen ou sublinhado.")
    return value


class McpConfiguration:
    """Lê, valida e grava os arquivos em ``configs/mcp``.

    Cofres são manipulados somente como parte de um perfil de vault. O registro
    interno ``vaults`` existe para descrever o KDBX, mas cada perfil criado pelo
    setup recebe seu próprio identificador de vault e somente um cofre associado.
    """

    def __init__(self, onmyoji_root: Path):
        self.root = onmyoji_root.resolve()

    @property
    def credentials_path(self) -> Path:
        return mcp_credentials_path(self.root)

    @property
    def todoist_path(self) -> Path:
        return todoist_config_path(self.root)

    @property
    def omie_path(self) -> Path:
        return omie_config_path(self.root)

    @property
    def forward_email_path(self) -> Path:
        return self.root / "configs" / "mcp" / "forward-email.toml"

    @property
    def notion_path(self) -> Path:
        return self.root / "configs" / "mcp" / "notion.toml"

    @property
    def aws_path(self) -> Path:
        return self.root / "configs" / "mcp" / "aws.toml"

    @property
    def mysql_path(self) -> Path:
        return self.root / "configs" / "mcp" / "mysql.toml"

    @property
    def ssh_path(self) -> Path:
        return self.root / "configs" / "mcp" / "ssh.toml"

    @property
    def bis2cmd_path(self) -> Path:
        return self.root / "configs" / "mcp" / "bis2cmd.toml"

    @property
    def bis10cmd_path(self) -> Path:
        return self.root / "configs" / "mcp" / "bis10cmd.toml"

    @property
    def google_path(self) -> Path:
        return self.root / "configs" / "mcp" / "google.toml"

    @property
    def spotify_path(self) -> Path:
        return self.root / "configs" / "mcp" / "spotify.toml"

    @property
    def btg_path(self) -> Path:
        return self.root / "configs" / "mcp" / "btg-empresas.toml"

    @property
    def eccovox_path(self) -> Path:
        return self.root / "configs" / "mcp" / "eccovox.toml"

    @property
    def memory_path(self) -> Path:
        return self.root / "configs" / "mcp" / "memory.toml"

    @property
    def data_tables_path(self) -> Path:
        return self.root / "configs" / "mcp" / "data-tables.toml"

    @property
    def mercado_path(self) -> Path:
        return self.root / "configs" / "mcp" / "mercado.toml"

    def credentials(self) -> dict[str, Any]:
        return self._load(self.credentials_path, empty_credentials())

    @property
    def email_path(self) -> Path:
        return self.root / "configs" / "mcp" / "email.toml"

    def email(self) -> dict[str, Any]:
        return self._load(self.email_path, empty_email())

    @property
    def vintem_path(self) -> Path:
        return self.root / "configs" / "mcp" / "vintem.toml"

    def vintem(self) -> dict[str, Any]:
        return vintem_config.normalize_configuration(self._load(self.vintem_path, vintem_config.empty_configuration()))

    def enabled_vintem_profiles(self) -> dict[str, Any]:
        profiles = self.vintem()["profiles"]
        if not profiles:
            return {}
        vaults = self.vault_profile_names()
        return {name: profile for name, profile in profiles.items()
                if profile["enabled"] and profile["credential_profile"] in vaults}

    def save_vintem(self, document: dict[str, Any], *, expected_revision: str) -> None:
        """Publica a configuração somente se a revisão do portal ainda for vigente."""
        vintem_config.validate_configuration(document)
        with McpReconciliation(self.root).configuration_update() as mark_pending:
            if vintem_config.revision(self.vintem()) != expected_revision:
                raise VintemError("stale_revision", "Os perfis Vintém mudaram. Reabra a página e revise a configuração.")
            mark_pending()
            self._save(self.vintem_path, vintem_config.render_configuration(document))

    def pdf(self) -> dict[str, Any]:
        from .document_processing.configuration import load_configuration
        return load_configuration(self.root, "pdf")

    def ocr(self) -> dict[str, Any]:
        from .document_processing.configuration import load_configuration
        return load_configuration(self.root, "ocr")

    def excel(self) -> dict[str, Any]:
        from .excel.config.configuration import load_configuration
        return load_configuration(self.root)

    def save_excel(self, data: dict, *, expected_revision: str | None = None, prepare_profile: str | None = None) -> None:
        """Publica perfis e limites do Excel sem iniciar o Office."""
        from .excel.config.configuration import render_configuration, validate_configuration
        try:
            validate_configuration(self.root, data)
        except ValueError as error:
            raise McpConfigurationError(str(error)) from error
        self._publish_documents("excel", data, render_configuration(data), expected_revision, prepare_profile)

    def enabled_excel_profiles(self) -> list[dict]:
        return [{"name": name, **profile} for name, profile in sorted(self.excel()["profiles"].items()) if profile["enabled"]]

    def save_document_profiles(self, namespace: str, data: dict, *, expected_revision: str | None = None,
                               prepare_profile: str | None = None) -> None:
        """Valida o catálogo PDF ou OCR e publica apenas a revisão ainda vigente."""
        from .document_processing.configuration import validate_configuration, render_configuration
        try:
            validate_configuration(self.root, namespace, data)
        except ValueError as error:
            raise McpConfigurationError(str(error)) from error
        self._publish_documents(namespace, data, render_configuration(data), expected_revision, prepare_profile)

    def _publish_documents(self, namespace: str, data: dict, content: str, expected_revision: str | None,
                           prepare_profile: str | None) -> None:
        """Só prepara o perfil indicado se outra edição não tiver alterado o catálogo."""
        from .document_processing.configuration import prepare_profile_directories

        def prepare() -> None:
            if prepare_profile is not None:
                prepare_profile_directories(self.root, data, prepare_profile)

        self._save_profile_catalog(self.root / "configs" / "mcp" / f"{namespace}.toml", getattr(self, namespace),
                                   content, expected_revision, None, prepare=prepare)

    def save_pdf(self, data: dict, *, expected_revision: str | None = None, prepare_profile: str | None = None) -> None:
        self.save_document_profiles("pdf", data, expected_revision=expected_revision, prepare_profile=prepare_profile)

    def save_ocr(self, data: dict, *, expected_revision: str | None = None, prepare_profile: str | None = None) -> None:
        self.save_document_profiles("ocr", data, expected_revision=expected_revision, prepare_profile=prepare_profile)

    def enabled_document_profiles(self, namespace: str) -> list[dict]:
        from .document_processing.configuration import load_configuration
        return [{"name": name, **profile} for name, profile in sorted(load_configuration(self.root, namespace)["profiles"].items()) if profile["enabled"]]

    def save_email(self, data: dict[str, Any], *, expected_revision: str | None = None) -> None:
        """Publica contas e agendamentos sob a mesma trava entre portal e setup."""
        from ..setup_initial import InitialSetupError, initial_installation_lock
        try:
            with initial_installation_lock(self.root, filename="mcp-email.lock"):
                self._save_email(data, expected_revision)
        except InitialSetupError as error:
            from .email.contracts import EmailError
            raise EmailError("email_busy", "Outra configuração de e-mail está em andamento. Tente novamente.") from error

    def _save_email(self, data: dict[str, Any], expected_revision: str | None) -> None:
        from datetime import datetime, timezone
        from .email.contracts import digest, require
        from .email.scheduling import prepare_monitoring, preflight_email_schedules, reconcile_email_schedules
        previous = self.email()
        require(expected_revision is None or expected_revision == digest(previous), "stale_revision",
                "As contas mudaram em outra sessão. Reabra E-mail e confira a edição antes de salvar.")
        candidate = prepare_monitoring(previous, data, datetime.now(timezone.utc))
        try:
            validate_email(candidate)
            validate_email_roots(self.root, candidate)
            preflight_email_schedules(self.root, candidate)
        except ValueError as error:
            raise McpConfigurationError(str(error)) from error
        with McpReconciliation(self.root).configuration_update() as mark_pending:
            self._save(self.email_path, render_email(candidate))
            try:
                reconcile_email_schedules(self.root, previous, candidate)
                mark_pending()
            except (OSError, ValueError, McpReconciliationError) as error:
                try:
                    self._save(self.email_path, render_email(previous))
                    reconcile_email_schedules(self.root, candidate, previous)
                except (OSError, ValueError) as rollback_error:
                    raise McpConfigurationError(
                        "A atualização de e-mail falhou e a configuração anterior não pôde ser restaurada."
                    ) from rollback_error
                raise McpConfigurationError(
                    "A atualização de e-mail falhou; a configuração anterior foi restaurada."
                ) from error
        data.clear(); data.update(copy.deepcopy(candidate))

    def enabled_email_accounts(self) -> list[dict[str, Any]]:
        document = self.email()
        validate_email(document)
        vaults = self.credentials()["profiles"]
        return [{"name": name, **account} for name, account in sorted(document["accounts"].items())
                if account["enabled"] and all(endpoint["auth"]["credential_profile"] in vaults
                                             for endpoint in (account.get("incoming"), account.get("smtp")) if endpoint)]

    def todoist(self) -> dict[str, Any]:
        return self._load(self.todoist_path, empty_todoist())

    def omie(self) -> dict[str, Any]:
        return self._load(self.omie_path, empty_omie())

    def forward_email(self) -> dict[str, Any]:
        return self._load(self.forward_email_path, empty_forward_email())

    def notion(self) -> dict[str, Any]:
        return self._load(self.notion_path, empty_notion())

    def aws(self) -> dict[str, Any]:
        return self._load(self.aws_path, empty_aws())

    def mysql(self) -> dict[str, Any]:
        return self._load(self.mysql_path, empty_mysql())

    def ssh(self) -> dict[str, Any]:
        return self._load(self.ssh_path, empty_ssh())

    def bis2cmd(self) -> dict[str, Any]:
        return self._load(self.bis2cmd_path, empty_bis2cmd())

    def bis10cmd(self) -> dict[str, Any]:
        return self._load(self.bis10cmd_path, empty_bis10cmd())

    def google(self) -> dict[str, Any]:
        return self._load(self.google_path, empty_google())

    def spotify(self) -> dict[str, Any]:
        return self._load(self.spotify_path, empty_spotify())

    def btg(self) -> dict[str, Any]:
        return self._load(self.btg_path, empty_btg())

    def eccovox(self) -> dict[str, Any]:
        return self._load(self.eccovox_path, empty_eccovox())

    def memory(self) -> dict[str, Any]:
        return self._load(self.memory_path, empty_memory())

    def data_tables(self) -> dict[str, Any]:
        data = self._load(self.data_tables_path, empty_data_tables())
        self._validate_data_tables(data)
        return data

    def mercado(self) -> dict[str, Any]:
        return load_mercado(self.root)

    def save_credentials(self, data: dict[str, Any]) -> None:
        self._validate_credentials(data)
        self._save(self.credentials_path, self._render_credentials(data))
        McpReconciliation(self.root).mark_pending()

    def save_todoist(self, data: dict[str, Any], *, expected_revision: str | None = None,
                     credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo Todoist com sua revisão e atualização opcional da credencial."""
        self.validate_todoist(data)
        self._save_profile_catalog(self.todoist_path, self.todoist, self._render_todoist(data), expected_revision, credential_update)

    def save_omie(self, data: dict[str, Any], *, expected_revision: str | None = None,
                  credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo Omie e coordena a entrega do par de credenciais."""
        self.validate_omie(data)
        self._save_profile_catalog(self.omie_path, self.omie, self._render_omie(data), expected_revision, credential_update)

    def save_forward_email(self, data: dict[str, Any], *, expected_revision: str | None = None,
                           credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo Forward Email e coordena a gravação do token."""
        self.validate_forward_email(data)
        self._save_profile_catalog(self.forward_email_path, self.forward_email, self._render_forward_email(data),
                                   expected_revision, credential_update)

    def save_notion(self, data: dict[str, Any], *, expected_revision: str | None = None,
                    credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo Notion e coordena a gravação do token."""
        self.validate_notion(data)
        self._save_profile_catalog(self.notion_path, self.notion, self._render_notion(data), expected_revision, credential_update)

    def _save_profile_catalog(self, path: Path, load: Callable[[], dict[str, Any]], content: str,
                              expected_revision: str | None, credential_update: ContextManager | None,
                              *, prepare: Callable[[], None] | None = None) -> None:
        with McpReconciliation(self.root).configuration_update() as mark_pending:
            if expected_revision is not None and profile_catalog_revision(load()) != expected_revision:
                raise ProfileCatalogConflict("O catálogo de perfis mudou. Reabra a lista e revise a configuração.")
            if prepare is not None:
                prepare()
            mark_pending()
            with credential_update if credential_update is not None else nullcontext():
                self._save(path, content)

    def save_aws(self, data: dict[str, Any], *, expected_revision: str | None = None,
                 credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo AWS com verificação de revisão e atualização opcional do KeePass."""
        self.validate_aws(data)
        self._save_profile_catalog(self.aws_path, self.aws, self._render_aws(data), expected_revision, credential_update)

    def save_mysql(self, data: dict[str, Any], *, expected_revision: str | None = None,
                   credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo MySQL com verificação de revisão e atualização opcional do KeePass."""
        self.validate_mysql(data)
        self._save_profile_catalog(self.mysql_path, self.mysql, self._render_mysql(data), expected_revision, credential_update)

    def save_ssh(self, data: dict[str, Any], *, expected_revision: str | None = None,
                 host_key: KnownHostsUpdate | None = None, credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo SSH e, quando fornecida, a confiança aprovada para o servidor."""
        self.validate_ssh(data)
        with McpReconciliation(self.root).configuration_update() as mark_pending:
            if expected_revision is not None and ssh_revision(self.ssh()) != expected_revision:
                raise SshError("stale_revision", "Os perfis SSH mudaram. Reabra a lista e revise as alterações.")
            mark_pending()
            with credential_update if credential_update is not None else nullcontext():
                if host_key is not None:
                    host_key.publish(self.root)
                try:
                    self._save(self.ssh_path, self._render_ssh(data))
                except Exception:
                    if host_key is not None:
                        host_key.restore(self.root)
                    raise

    def save_bis2cmd(self, data: dict[str, Any], *, expected_revision: str | None = None) -> None:
        self.validate_bis2cmd(data)
        self._save_profile_catalog(self.bis2cmd_path, self.bis2cmd, self._render_bis2cmd(data), expected_revision, None)

    def save_bis10cmd(self, data: dict[str, Any], *, expected_revision: str | None = None) -> None:
        self.validate_bis10cmd(data)
        self._save_profile_catalog(self.bis10cmd_path, self.bis10cmd, self._render_bis10cmd(data), expected_revision, None)

    def validate_google(self, data: dict[str, Any]) -> None:
        try:
            validate_google(data)
        except ValueError as error:
            raise McpConfigurationError(str(error)) from error

    def save_google(self, data: dict[str, Any], *, expected_revision: str | None = None,
                    credential_update: ContextManager | None = None) -> None:
        """Publica as referências Google e as credenciais do cliente na mesma revisão."""
        self.validate_google(data)
        self._save_profile_catalog(self.google_path, self.google, render_google(data), expected_revision, credential_update)

    def validate_spotify(self, data: dict[str, Any]) -> None:
        try:
            validate_spotify(data)
        except ValueError as error:
            raise McpConfigurationError(str(error)) from error

    def save_spotify(self, data: dict[str, Any], *, expected_revision: str | None = None,
                     credential_update: ContextManager | None = None) -> None:
        """Publica o catálogo Spotify e o Client ID sem gravar o token no TOML."""
        self.validate_spotify(data)
        self._save_profile_catalog(self.spotify_path, self.spotify, render_spotify(data), expected_revision, credential_update)

    def save_mercado(self, data: dict[str, Any]) -> None:
        try:
            validate_mercado(data, set(self.credentials()["profiles"]))
        except ValueError as error:
            raise McpConfigurationError(str(error)) from error
        self._save(self.mercado_path, render_mercado(data))
        McpReconciliation(self.root).mark_pending()

    def enabled_mercado_profiles(self) -> list[dict[str, Any]]:
        return enabled_mercado(self.mercado())

    def save_btg(self, data: dict[str, Any]) -> None:
        try:
            validate_btg(data)
            with btg_configuration_lock(self.root):
                previous = self.btg()["profiles"]
                candidate = copy.deepcopy(data)
                for name, incoming in candidate["profiles"].items():
                    existing = previous.get(name, {})
                    if existing.get("account_id"):
                        if any(existing.get(key) != incoming.get(key) for key in ("environment", "company_id")):
                            raise BtgConfigurationError("Use outro perfil para mudar empresa ou ambiente de uma conta descoberta.")
                        for key in ("account_id", "account_number", "branch_code"):
                            if incoming.get(key) and incoming[key] != existing[key]:
                                raise BtgConfigurationError("A conta foi descoberta enquanto o perfil era editado; reabra o perfil.")
                            incoming[key] = existing[key]
                validate_btg(candidate)
                self._save(self.btg_path, render_btg(candidate))
        except BtgConfigurationError as error:
            raise McpConfigurationError(str(error)) from error
        McpReconciliation(self.root).mark_pending()

    def save_eccovox(self, data: dict[str, Any], *, expected_revision: str | None = None) -> None:
        """Publica os limites e perfis EccoVox em uma única revisão."""
        self.validate_eccovox(data)
        self._save_profile_catalog(
            self.eccovox_path, self.eccovox, self._render_eccovox(data), expected_revision, None,
        )

    def save_memory(self, data: dict[str, Any], *, expected_revision: str | None = None) -> None:
        self.validate_memory(data)
        with McpReconciliation(self.root).configuration_update() as mark_pending:
            current = self.memory()
            if expected_revision is not None and memory_configuration_revision(current) != expected_revision:
                raise MemoryConfigurationConflict("As configurações da memória mudaram. Consulte os valores atuais antes de salvar.")
            if "hybrid" not in data and current.get("hybrid") is True:
                data["hybrid"] = True
            epoch = current.get("learning_epoch")
            if current["enabled"] and not data["enabled"]:
                epoch = secrets.token_hex(16)
            if epoch:
                data["learning_epoch"] = epoch
            mark_pending()
            self._save(self.memory_path, self._render_memory(data))

    def save_data_tables(self, data: dict[str, Any], *, expected_revision: str | None = None,
                         check_plan: Callable[[], None] | None = None) -> None:
        """Confere a revisão e o plano de ativação sob a mesma trava do setup e do painel."""
        data = copy.deepcopy(data)
        data.setdefault("schema_authoring_enabled", False)
        self._validate_data_tables(data)
        with McpReconciliation(self.root).configuration_update() as mark_pending:
            if expected_revision is not None and profile_catalog_revision(self.data_tables()) != expected_revision:
                raise ProfileCatalogConflict("As configurações das tabelas mudaram. Reabra o catálogo antes de continuar.")
            if check_plan is not None:
                check_plan()
            mark_pending()
            self._save(self.data_tables_path, self._render_data_tables(data))

    def update_btg_profile(self, name: str, updater) -> None:
        """Atualiza um perfil sob a mesma trava usada pelo menu e pelo callback."""
        with btg_configuration_lock(self.root):
            data = self.btg()
            if name not in data["profiles"]:
                raise McpConfigurationError("Perfil BTG não encontrado.")
            updater(data["profiles"][name])
            validate_btg(data)
            self._save(self.btg_path, render_btg(data))
        McpReconciliation(self.root).mark_pending()

    def vault_profile_names(self) -> list[str]:
        return sorted(self.credentials()["profiles"])

    def todoist_tool_available(self) -> bool:
        """Indica se ao menos um perfil Todoist habilitado tem vault válido."""
        try:
            vault_profiles = self.credentials()["profiles"]
            for profile in self.todoist()["profiles"].values():
                if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles:
                    return True
        except (KeyError, McpConfigurationError):
            return False
        return False

    def omie_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.omie()["profiles"].values())
        except (KeyError, McpConfigurationError):
            return False

    def forward_email_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.forward_email()["profiles"].values())
        except (KeyError, McpConfigurationError):
            return False

    def notion_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.notion()["profiles"].values())
        except (KeyError, McpConfigurationError):
            return False

    def aws_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.aws()["profiles"].values())
        except (KeyError, McpConfigurationError):
            return False

    def mysql_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.mysql()["profiles"].values())
        except (KeyError, McpConfigurationError):
            return False

    def ssh_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.ssh()["profiles"].values())
        except (KeyError, McpConfigurationError):
            return False

    def bis2cmd_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.bis2cmd()["profiles"].values())
        except (KeyError, McpConfigurationError): return False

    def bis10cmd_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("jndi_credential_profile") in vault_profiles and profile.get("bis_credential_profile") in vault_profiles for profile in self.bis10cmd()["profiles"].values())
        except (KeyError, McpConfigurationError): return False

    def google_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.google()["profiles"].values())
        except (KeyError, McpConfigurationError): return False

    def spotify_tool_available(self) -> bool:
        try:
            vault_profiles = self.credentials()["profiles"]
            return any(profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles for profile in self.spotify()["profiles"].values())
        except (KeyError, McpConfigurationError): return False

    def memory_tool_available(self) -> bool:
        if os.environ.get("ONMYOJI_MEMORY_SESSION") == "isolated":
            return False
        try: return self.memory().get("enabled") is True
        except McpConfigurationError: return False

    def data_tables_tool_available(self) -> bool:
        try: return any(state.get("enabled") is True for state in self.data_tables()["schemas"].values())
        except (KeyError, McpConfigurationError): return False

    def data_tables_schema_authoring_available(self) -> bool:
        """Indica se o workflow de autoria do serviço Data Tables está publicado."""
        try: return self.data_tables().get("schema_authoring_enabled") is True
        except McpConfigurationError: return False

    def enabled_todoist_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.todoist()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_omie_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.omie()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_forward_email_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.forward_email()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_notion_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.notion()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_aws_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.aws()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_mysql_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.mysql()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_ssh_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.ssh()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_bis2cmd_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.bis2cmd()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_bis10cmd_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.bis10cmd()["profiles"].items()) if profile.get("enabled") is True and profile.get("jndi_credential_profile") in vault_profiles and profile.get("bis_credential_profile") in vault_profiles]

    def enabled_google_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.google()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_spotify_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.spotify()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_btg_profiles(self) -> list[dict[str, str]]:
        vault_profiles = self.credentials()["profiles"]
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.btg()["profiles"].items()) if profile.get("enabled") is True and profile.get("credential_profile") in vault_profiles]

    def enabled_eccovox_profiles(self) -> list[dict[str, str]]:
        return [{"name": name, "description": profile["description"]} for name, profile in sorted(self.eccovox()["profiles"].items()) if profile.get("enabled") is True]

    @staticmethod
    def _load(path: Path, empty: dict[str, Any]) -> dict[str, Any]:
        if not path.exists():
            return empty
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except PermissionError as error:
            raise McpConfigurationError(
                "Sem permissão para ler a configuração MCP. No Linux com conta dedicada, use "
                "Daemon > Processo/Serviço do Daemon > Serviço do sistema operacional > Reparar permissões."
            ) from error
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise McpConfigurationError("Não foi possível ler a configuração MCP.") from error
        if not isinstance(data, dict):
            raise McpConfigurationError("Configuração MCP inválida.")
        # TOML não materializa tabelas vazias. Após remover o último perfil,
        # o arquivo salvo não possui uma seção ``profiles``; complete-a com o
        # modelo para que o menu continue navegável.
        merged = copy.deepcopy(empty)
        merged.update(data)
        return merged

    def _save(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent, text=True)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as target:
                target.write(content)
            tomllib.loads(Path(temporary).read_text(encoding="utf-8"))
            publish_instance_file(self.root, Path(temporary), path)
        except Exception:
            Path(temporary).unlink(missing_ok=True)
            raise

    @staticmethod
    def _validate_credentials(data: dict[str, Any]) -> None:
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("vaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis de vault inválida.")
        timeout = data["defaults"].get("timeout_seconds")
        if not isinstance(timeout, int) or timeout <= 0:
            raise McpConfigurationError("Timeout do cofre inválido.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or profile.get("vault") not in data["vaults"]:
                raise McpConfigurationError("Perfil de vault referencia um cofre inexistente.")
            vault = data["vaults"][profile["vault"]]
            if not isinstance(vault, dict) or not isinstance(vault.get("cli_command"), list) or not vault["cli_command"] or not all(isinstance(value, str) and value for value in vault["cli_command"]):
                raise McpConfigurationError("Executável KeePassXC inválido.")
            database = vault.get("database")
            if not isinstance(database, dict) or not all(isinstance(database.get(platform), str) for platform in ("windows", "linux")):
                raise McpConfigurationError("Caminhos do cofre inválidos.")
            roots = profile.get("allowed_entry_roots")
            if not isinstance(roots, list) or not all(isinstance(value, str) for value in roots):
                raise McpConfigurationError("Raízes permitidas do perfil de vault inválidas.")
            auth = profile.get("auth")
            if not isinstance(auth, dict) or not isinstance(auth.get("windows"), dict) or not isinstance(auth.get("linux"), dict):
                raise McpConfigurationError("Autenticação do perfil de vault incompleta.")
            linux_auth = auth["linux"]
            linux_mode = linux_auth.get("mode")
            if linux_mode == "command":
                command = linux_auth.get("command")
                if not isinstance(command, list) or not command or not all(isinstance(value, str) and value for value in command):
                    raise McpConfigurationError("Comando de autenticação Linux inválido.")
            elif linux_mode == "protected_file":
                if not isinstance(linux_auth.get("path"), str) or not linux_auth["path"]:
                    raise McpConfigurationError("Arquivo protegido da autenticação Linux não configurado.")

    def validate_todoist(self, data: dict[str, Any]) -> None:
        """Valida os perfis e as referências KeePass antes da publicação."""
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis Todoist inválida.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool:
                raise McpConfigurationError("Estado do perfil Todoist inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Descrição do perfil Todoist é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("credential_profile", "credential_entry_path", "credential_field")):
                raise McpConfigurationError("Referência de vault do perfil Todoist incompleta.")
            if profile["credential_field"] not in {"password", "notes"}:
                raise McpConfigurationError("Campo KeePass do perfil Todoist inválido.")
            # Configurações anteriores podem conter allowed_operations. O
            # campo deixou de controlar a publicação: um perfil habilitado
            # expõe toda a superfície Todoist do MCP.
            allowed = profile.get("allowed_operations")
            if allowed is not None and (not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed)):
                raise McpConfigurationError("Operações Todoist legadas inválidas.")

    def validate_omie(self, data: dict[str, Any]) -> None:
        """Recusa limites Omie inválidos antes de publicar a configuração.

        As opções de consumo e cache são opcionais; sua ausência conserva os
        padrões do serviço. Valores booleanos não substituem números. Lança
        ``McpConfigurationError`` com o campo inválido, sem expor credenciais.
        """
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis Omie inválida.")
        defaults = data["defaults"]
        if type(defaults.get("timeout_seconds")) is not int or not 1 <= defaults["timeout_seconds"] <= 3500:
            raise McpConfigurationError("defaults.timeout_seconds Omie deve ser um inteiro de 1 a 3500.")
        if type(defaults.get("max_retries")) is not int or defaults["max_retries"] < 0:
            raise McpConfigurationError("defaults.max_retries Omie deve ser um inteiro maior ou igual a zero.")
        for field, maximum in (("method_requests_per_minute", 240), ("process_requests_per_minute", 960), ("app_requests_per_minute", 960)):
            if field in defaults and (type(defaults[field]) is not int or not 1 <= defaults[field] <= maximum):
                raise McpConfigurationError(f"defaults.{field} Omie deve ser um inteiro de 1 a {maximum}.")
        if "app_requests_per_day" in defaults and (type(defaults["app_requests_per_day"]) is not int or defaults["app_requests_per_day"] < 1):
            raise McpConfigurationError("defaults.app_requests_per_day Omie deve ser um inteiro positivo.")
        if "min_request_interval_seconds" in defaults:
            interval = defaults["min_request_interval_seconds"]
            if type(interval) not in (int, float) or (isinstance(interval, float) and not isfinite(interval)) or interval < 0:
                raise McpConfigurationError("defaults.min_request_interval_seconds Omie deve ser um número finito maior ou igual a zero.")
        if "cache_ttl_seconds" in defaults:
            ttl = defaults["cache_ttl_seconds"]
            if type(ttl) not in (int, float) or (isinstance(ttl, float) and not isfinite(ttl)) or not 61 <= ttl <= 300:
                raise McpConfigurationError("defaults.cache_ttl_seconds Omie deve ser um número finito de 61 a 300.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool:
                raise McpConfigurationError("Estado do perfil Omie inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Descrição do perfil Omie é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("credential_profile", "credential_entry_path", "app_key_field", "app_secret_field")):
                raise McpConfigurationError("Referência de vault do perfil Omie incompleta.")
            if profile["app_key_field"] not in {"username", "password", "url", "notes"} or profile["app_secret_field"] not in {"username", "password", "url", "notes"}:
                raise McpConfigurationError("Campos KeePass do perfil Omie inválidos.")

    def validate_forward_email(self, data: dict[str, Any]) -> None:
        """Valida o catálogo local Forward Email e o endpoint do serviço."""
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis Forward Email inválida.")
        defaults = data["defaults"]
        api_base = defaults.get("api_base")
        if not isinstance(api_base, str) or api_base.rstrip("/") != "https://api.forwardemail.net/v1":
            raise McpConfigurationError("Endpoint Forward Email deve usar a API oficial v1.")
        if not isinstance(defaults.get("timeout_seconds"), int) or defaults["timeout_seconds"] <= 0 or not isinstance(defaults.get("max_retries"), int) or defaults["max_retries"] < 0:
            raise McpConfigurationError("Timeout ou tentativas Forward Email inválidos.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool:
                raise McpConfigurationError("Estado do perfil Forward Email inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Descrição do perfil Forward Email é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("credential_profile", "credential_entry_path", "credential_field")):
                raise McpConfigurationError("Referência de vault do perfil Forward Email incompleta.")
            if profile["credential_field"] not in {"password", "notes"}:
                raise McpConfigurationError("Campo KeePass do perfil Forward Email inválido.")
            if not isinstance(profile.get("domain", ""), str):
                raise McpConfigurationError("Domínio do perfil Forward Email inválido.")

    def validate_notion(self, data: dict[str, Any]) -> None:
        """Valida o catálogo Notion, a versão da API e as raízes de upload."""
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis Notion inválida.")
        defaults = data["defaults"]
        if defaults.get("api_base") != "https://api.notion.com" or defaults.get("notion_version") != "2026-03-11":
            raise McpConfigurationError("Endpoint ou versão Notion não suportados.")
        if not isinstance(defaults.get("timeout_seconds"), int) or defaults["timeout_seconds"] <= 0 or not isinstance(defaults.get("max_retries"), int) or defaults["max_retries"] < 0 or not isinstance(defaults.get("page_size"), int) or not 1 <= defaults["page_size"] <= 100:
            raise McpConfigurationError("Timeout, tentativas ou paginação Notion inválidos.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool:
                raise McpConfigurationError("Estado do perfil Notion inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Descrição do perfil Notion é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("credential_profile", "credential_entry_path", "credential_field")):
                raise McpConfigurationError("Referência de vault do perfil Notion incompleta.")
            if profile["credential_field"] not in {"password", "notes"}:
                raise McpConfigurationError("Campo KeePass do perfil Notion inválido.")
            roots = profile.get("readable_roots")
            if not isinstance(roots, list) or not all(isinstance(value, str) and value.strip() for value in roots):
                raise McpConfigurationError("Raízes de leitura do perfil Notion inválidas.")

    def validate_aws(self, data: dict[str, Any]) -> None:
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis AWS inválida.")
        defaults = data["defaults"]
        if not isinstance(defaults.get("timeout_seconds"), int) or defaults["timeout_seconds"] <= 0 or not isinstance(defaults.get("max_attempts"), int) or defaults["max_attempts"] <= 0:
            raise McpConfigurationError("Timeout ou tentativas AWS inválidos.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool:
                raise McpConfigurationError("Estado do perfil AWS inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Descrição do perfil AWS é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("credential_profile", "credential_entry_path", "access_key_id_field", "secret_access_key_field", "cli_path")):
                raise McpConfigurationError("Credencial ou executável do perfil AWS incompleto.")
            if profile["access_key_id_field"] not in {"username", "password", "url", "notes"} or profile["secret_access_key_field"] not in {"username", "password", "url", "notes"}:
                raise McpConfigurationError("Campos KeePass do perfil AWS inválidos.")
            region = profile.get("region", "")
            account = profile.get("expected_account_id", "")
            if not isinstance(region, str) or not isinstance(account, str) or account and (len(account) != 12 or not account.isascii() or not account.isdigit()):
                raise McpConfigurationError("Região ou conta esperada do perfil AWS inválida.")
            for key in ("readable_roots", "writable_roots"):
                roots = profile.get(key)
                if not isinstance(roots, list) or not all(isinstance(value, str) and value.strip() for value in roots):
                    raise McpConfigurationError("Raízes de arquivos do perfil AWS inválidas.")

    def validate_mysql(self, data: dict[str, Any]) -> None:
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict): raise McpConfigurationError("Estrutura de perfis MySQL inválida.")
        defaults = data["defaults"]
        if not isinstance(defaults.get("executable"), str) or not defaults["executable"] or not isinstance(defaults.get("port"), int) or not 1 <= defaults["port"] <= 65535 or not isinstance(defaults.get("connect_timeout"), int) or defaults["connect_timeout"] <= 0 or not isinstance(defaults.get("timeout_seconds"), int) or defaults["timeout_seconds"] <= 0: raise McpConfigurationError("Configuração operacional MySQL inválida.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool: raise McpConfigurationError("Estado do perfil MySQL inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240: raise McpConfigurationError("Descrição do perfil MySQL é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("host", "credential_profile", "credential_entry_path", "username_field", "password_field")): raise McpConfigurationError("Conexão ou credencial MySQL incompleta.")
            if profile["username_field"] not in {"username", "password", "url", "notes"} or profile["password_field"] not in {"username", "password", "url", "notes"}: raise McpConfigurationError("Campos KeePass do perfil MySQL inválidos.")
            if not isinstance(profile.get("database", ""), str) or not isinstance(profile.get("socket", ""), str) or type(profile.get("allow_client_commands")) is not bool: raise McpConfigurationError("Opções do perfil MySQL inválidas.")
            roots = profile.get("readable_roots")
            if not isinstance(roots, list) or not all(isinstance(value, str) and value.strip() for value in roots): raise McpConfigurationError("Raízes de scripts MySQL inválidas.")

    def validate_ssh(self, data: dict[str, Any]) -> None:
        """Valida um catálogo SSH antes de iniciar operações de conexão ou gravação."""
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict): raise McpConfigurationError("Estrutura de perfis SSH inválida.")
        timeout = data["defaults"].get("timeout_seconds")
        if not isinstance(timeout, int) or timeout <= 0: raise McpConfigurationError("Timeout SSH inválido.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool: raise McpConfigurationError("Estado do perfil SSH inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240: raise McpConfigurationError("Descrição do perfil SSH é obrigatória e deve ter até 240 caracteres.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("host", "username", "auth_mode", "credential_profile", "credential_entry_path", "known_hosts")): raise McpConfigurationError("Conexão ou credencial SSH incompleta.")
            if not isinstance(profile.get("port"), int) or not 1 <= profile["port"] <= 65535 or profile["auth_mode"] not in {"password", "key"}: raise McpConfigurationError("Porta ou modo de autenticação SSH inválido.")
            if profile["auth_mode"] == "password" and profile.get("password_field") not in {"username", "password", "url", "notes"}: raise McpConfigurationError("Campo de senha SSH inválido.")
            if profile["auth_mode"] == "key" and (not isinstance(profile.get("key_attachment"), str) or not profile["key_attachment"] or profile.get("passphrase_field", "") not in {"", "username", "password", "url", "notes"}): raise McpConfigurationError("Anexo ou campo da chave SSH inválido.")
            certificate = profile.get("certificate_attachment", "")
            if not isinstance(certificate, str) or (certificate and (
                profile["auth_mode"] != "key" or certificate == profile.get("key_attachment")
                or any(character in certificate for character in "/\\\x00\r\n") or not certificate.strip()
            )):
                raise McpConfigurationError("Informe o nome de um anexo separado para o certificado OpenSSH.")
            for key in ("readable_roots", "writable_roots"):
                roots = profile.get(key)
                if not isinstance(roots, list) or not all(isinstance(value, str) and value.strip() for value in roots): raise McpConfigurationError("Raízes de arquivos SSH inválidas.")

    def validate_bis2cmd(self, data: dict[str, Any]) -> None:
        _validate_bis_installations(data)
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict): raise McpConfigurationError("Estrutura de perfis BIS2CMD inválida.")
        defaults = data["defaults"]
        if not isinstance(defaults.get("java_path"), str) or not defaults["java_path"] or not isinstance(defaults.get("timeout_seconds"), int) or defaults["timeout_seconds"] <= 0 or not isinstance(defaults.get("encoding"), str) or not defaults["encoding"]: raise McpConfigurationError("Configuração operacional BIS2CMD inválida.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool or not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240: raise McpConfigurationError("Estado ou descrição do perfil BIS2CMD inválido.")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in ("jar_path", "working_dir", "host", "credential_profile", "credential_entry_path", "username_field", "password_field")) or not isinstance(profile.get("java_options", ""), str): raise McpConfigurationError("Execução ou credencial BIS2CMD incompleta.")
            if not isinstance(profile.get("port"), int) or not 1 <= profile["port"] <= 65535 or profile["username_field"] not in {"username", "password", "url", "notes"} or profile["password_field"] not in {"username", "password", "url", "notes"}: raise McpConfigurationError("Porta ou campos KeePass BIS2CMD inválidos.")
            for key in ("readable_roots", "writable_roots"):
                roots = profile.get(key)
                if not isinstance(roots, list) or not all(isinstance(value, str) and value.strip() for value in roots): raise McpConfigurationError("Raízes de arquivos BIS2CMD inválidas.")

    def validate_bis10cmd(self, data: dict[str, Any]) -> None:
        _validate_bis_installations(data)
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis BIS10CMD inválida.")
        defaults = data["defaults"]
        if not isinstance(defaults.get("java_path"), str) or not defaults["java_path"] or not isinstance(defaults.get("timeout_seconds"), int) or defaults["timeout_seconds"] <= 0 or not isinstance(defaults.get("encoding"), str) or not defaults["encoding"]:
            raise McpConfigurationError("Configuração operacional BIS10CMD inválida.")
        credential_fields = {"username", "password", "url", "notes"}
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool or not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Estado ou descrição do perfil BIS10CMD inválido.")
            required = ("jar_path", "working_dir", "host", "locale", "jndi_credential_profile", "jndi_credential_entry_path", "jndi_username_field", "jndi_password_field", "bis_credential_profile", "bis_credential_entry_path", "bis_username_field", "bis_password_field")
            if not all(isinstance(profile.get(key), str) and profile[key] for key in required):
                raise McpConfigurationError("Execução ou credenciais BIS10CMD incompletas.")
            if not isinstance(profile.get("port"), int) or not 1 <= profile["port"] <= 65535:
                raise McpConfigurationError("Porta BIS10CMD inválida.")
            for key in ("jndi_username_field", "jndi_password_field", "bis_username_field", "bis_password_field"):
                if profile[key] not in credential_fields:
                    raise McpConfigurationError("Campo KeePass BIS10CMD inválido.")

    def validate_eccovox(self, data: dict[str, Any]) -> None:
        if data.get("schema_version") != 1 or not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis EccoVox inválida.")
        defaults = data["defaults"]
        for key, maximum in (("request_timeout_seconds", 300), ("max_audio_bytes", 104857600), ("max_text_characters", 100000)):
            value = defaults.get(key)
            if type(value) is not int or not 1 <= value <= maximum:
                raise McpConfigurationError("Limites padrão EccoVox inválidos.")
        for name, profile in data["profiles"].items():
            _profile_name(name)
            if not isinstance(profile, dict) or type(profile.get("enabled")) is not bool:
                raise McpConfigurationError("Estado do perfil EccoVox inválido.")
            if not isinstance(profile.get("description"), str) or not 1 <= len(profile["description"].strip()) <= 240:
                raise McpConfigurationError("Descrição do perfil EccoVox é obrigatória e deve ter até 240 caracteres.")
            base_url = profile.get("base_url")
            allow_private_network = profile.get("allow_private_network", False)
            if type(allow_private_network) is not bool or not valid_base_url(base_url, allow_private_network=allow_private_network):
                raise McpConfigurationError("Endpoint EccoVox inválido.")
            if not isinstance(profile.get("voice", ""), str) or len(str(profile.get("voice", ""))) > 120:
                raise McpConfigurationError("Voz padrão do perfil EccoVox inválida.")
            if not isinstance(profile.get("language", ""), str) or len(str(profile.get("language", ""))) > 40:
                raise McpConfigurationError("Idioma padrão do perfil EccoVox inválido.")
            if not isinstance(profile.get("default_output_directory", ""), str):
                raise McpConfigurationError("Pasta padrão de saída do perfil EccoVox inválida.")
            for key in ("readable_roots", "writable_roots"):
                roots = profile.get(key)
                if not isinstance(roots, list) or not all(isinstance(value, str) and value.strip() for value in roots):
                    raise McpConfigurationError("Raízes de arquivos EccoVox inválidas.")

    @staticmethod
    def validate_memory(data: dict[str, Any]) -> None:
        if type(data.get("schema_version")) is not int or data["schema_version"] != 1 or type(data.get("enabled")) is not bool:
            raise McpConfigurationError("Configuração da memória MCP inválida.")
        if type(data.get("hybrid", False)) is not bool:
            raise McpConfigurationError("A opção de busca híbrida deve ser booleana.")
        if "learning_epoch" in data and (not isinstance(data["learning_epoch"], str)
                                          or not re.fullmatch("[a-f0-9]{32}", data["learning_epoch"])):
            raise McpConfigurationError("Geração de memória inválida.")
        if type(data.get("max_results")) is not int or not 1 <= data["max_results"] <= 50:
            raise McpConfigurationError("O limite de resultados da memória deve estar entre 1 e 50.")

    @staticmethod
    def _validate_data_tables(data: dict[str, Any]) -> None:
        if data.get("schema_version") != 1 or type(data.get("schema_authoring_enabled")) is not bool or not isinstance(data.get("schemas"), dict):
            raise McpConfigurationError("Configuração de tabelas de dados inválida.")
        for identifier, state in data["schemas"].items():
            _profile_name(identifier)
            if not isinstance(state, dict) or type(state.get("enabled")) is not bool:
                raise McpConfigurationError("Estado de schema inválido.")

    @staticmethod
    def _render_credentials(data: dict[str, Any]) -> str:
        lines = ["schema_version = 1", "", "[defaults]", f"timeout_seconds = {data['defaults']['timeout_seconds']}"]
        for name, vault in sorted(data["vaults"].items()):
            lines += ["", f"[vaults.{name}]", f"cli_command = {_array(vault['cli_command'])}", "", f"[vaults.{name}.database]", f"windows = {_quote(vault['database']['windows'])}", f"linux = {_quote(vault['database']['linux'])}"]
        for name, profile in sorted(data["profiles"].items()):
            auth = profile["auth"]
            linux_auth = auth["linux"]
            lines += ["", f"[profiles.{name}]", f"vault = {_quote(profile['vault'])}", f"allowed_entry_roots = {_array(profile['allowed_entry_roots'])}", "", f"[profiles.{name}.auth.windows]", f"mode = {_quote(auth['windows']['mode'])}", f"target = {_quote(auth['windows'].get('target', ''))}", "", f"[profiles.{name}.auth.linux]", f"mode = {_quote(linux_auth['mode'])}"]
            if linux_auth["mode"] == "protected_file":
                lines.append(f"path = {_quote(linux_auth['path'])}")
            else:
                lines.append(f"command = {_array(linux_auth.get('command', []))}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_todoist(data: dict[str, Any]) -> str:
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"api_base = {_quote(defaults['api_base'])}", f"timeout_seconds = {defaults['timeout_seconds']}", f"max_retries = {defaults['max_retries']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"credential_field = {_quote(profile['credential_field'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_omie(data: dict[str, Any]) -> str:
        """Preserva limites e cache informados sem materializar opções ausentes."""
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"timeout_seconds = {defaults['timeout_seconds']}", f"max_retries = {defaults['max_retries']}"]
        for field in ("min_request_interval_seconds", "method_requests_per_minute", "process_requests_per_minute", "app_requests_per_minute", "app_requests_per_day", "cache_ttl_seconds"):
            if field in defaults:
                lines.append(f"{field} = {defaults[field]}")
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"app_key_field = {_quote(profile['app_key_field'])}", f"app_secret_field = {_quote(profile['app_secret_field'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_forward_email(data: dict[str, Any]) -> str:
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"api_base = {_quote(defaults['api_base'])}", f"timeout_seconds = {defaults['timeout_seconds']}", f"max_retries = {defaults['max_retries']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"credential_field = {_quote(profile['credential_field'])}", f"domain = {_quote(profile.get('domain', ''))}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_notion(data: dict[str, Any]) -> str:
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"api_base = {_quote(defaults['api_base'])}", f"notion_version = {_quote(defaults['notion_version'])}", f"timeout_seconds = {defaults['timeout_seconds']}", f"max_retries = {defaults['max_retries']}", f"page_size = {defaults['page_size']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"credential_field = {_quote(profile['credential_field'])}", f"readable_roots = {_array(profile['readable_roots'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_aws(data: dict[str, Any]) -> str:
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"timeout_seconds = {defaults['timeout_seconds']}", f"max_attempts = {defaults['max_attempts']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"access_key_id_field = {_quote(profile['access_key_id_field'])}", f"secret_access_key_field = {_quote(profile['secret_access_key_field'])}", f"cli_path = {_quote(profile['cli_path'])}", f"region = {_quote(profile.get('region', ''))}", f"expected_account_id = {_quote(profile.get('expected_account_id', ''))}", f"readable_roots = {_array(profile['readable_roots'])}", f"writable_roots = {_array(profile['writable_roots'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_mysql(data: dict[str, Any]) -> str:
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"executable = {_quote(defaults['executable'])}", f"port = {defaults['port']}", f"connect_timeout = {defaults['connect_timeout']}", f"timeout_seconds = {defaults['timeout_seconds']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"host = {_quote(profile['host'])}", f"database = {_quote(profile.get('database', ''))}", f"socket = {_quote(profile.get('socket', ''))}", f"allow_client_commands = {'true' if profile['allow_client_commands'] else 'false'}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"username_field = {_quote(profile['username_field'])}", f"password_field = {_quote(profile['password_field'])}", f"readable_roots = {_array(profile['readable_roots'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_ssh(data: dict[str, Any]) -> str:
        lines = ["schema_version = 1", "", "[defaults]", f"timeout_seconds = {data['defaults']['timeout_seconds']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"host = {_quote(profile['host'])}", f"port = {profile['port']}", f"username = {_quote(profile['username'])}", f"auth_mode = {_quote(profile['auth_mode'])}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"password_field = {_quote(profile.get('password_field', 'password'))}", f"key_attachment = {_quote(profile.get('key_attachment', ''))}", f"passphrase_field = {_quote(profile.get('passphrase_field', ''))}", f"known_hosts = {_quote(profile['known_hosts'])}", f"readable_roots = {_array(profile['readable_roots'])}", f"writable_roots = {_array(profile['writable_roots'])}"]
            if profile.get("certificate_attachment"):
                lines.append(f"certificate_attachment = {_quote(profile['certificate_attachment'])}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_bis2cmd(data: dict[str, Any]) -> str:
        lines = _bis_header(data)
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"jar_path = {_quote(profile['jar_path'])}", f"working_dir = {_quote(profile['working_dir'])}", f"host = {_quote(profile['host'])}", f"port = {profile['port']}", f"java_options = {_quote(profile.get('java_options', ''))}", f"credential_profile = {_quote(profile['credential_profile'])}", f"credential_entry_path = {_quote(profile['credential_entry_path'])}", f"username_field = {_quote(profile['username_field'])}", f"password_field = {_quote(profile['password_field'])}", f"readable_roots = {_array(profile['readable_roots'])}", f"writable_roots = {_array(profile['writable_roots'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_bis10cmd(data: dict[str, Any]) -> str:
        lines = _bis_header(data)
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"jar_path = {_quote(profile['jar_path'])}", f"working_dir = {_quote(profile['working_dir'])}", f"host = {_quote(profile['host'])}", f"port = {profile['port']}", f"locale = {_quote(profile['locale'])}", f"jndi_credential_profile = {_quote(profile['jndi_credential_profile'])}", f"jndi_credential_entry_path = {_quote(profile['jndi_credential_entry_path'])}", f"jndi_username_field = {_quote(profile['jndi_username_field'])}", f"jndi_password_field = {_quote(profile['jndi_password_field'])}", f"bis_credential_profile = {_quote(profile['bis_credential_profile'])}", f"bis_credential_entry_path = {_quote(profile['bis_credential_entry_path'])}", f"bis_username_field = {_quote(profile['bis_username_field'])}", f"bis_password_field = {_quote(profile['bis_password_field'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_eccovox(data: dict[str, Any]) -> str:
        defaults = data["defaults"]
        lines = ["schema_version = 1", "", "[defaults]", f"request_timeout_seconds = {defaults['request_timeout_seconds']}", f"max_audio_bytes = {defaults['max_audio_bytes']}", f"max_text_characters = {defaults['max_text_characters']}"]
        for name, profile in sorted(data["profiles"].items()):
            lines += ["", f"[profiles.{name}]", f"enabled = {'true' if profile['enabled'] else 'false'}", f"description = {_quote(profile['description'])}", f"base_url = {_quote(profile['base_url'])}", f"allow_private_network = {'true' if profile.get('allow_private_network', False) else 'false'}", f"voice = {_quote(profile.get('voice', ''))}", f"language = {_quote(profile.get('language', ''))}", f"default_output_directory = {_quote(profile.get('default_output_directory', ''))}", f"readable_roots = {_array(profile['readable_roots'])}", f"writable_roots = {_array(profile['writable_roots'])}"]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_memory(data: dict[str, Any]) -> str:
        lines = ["schema_version = 1", f"enabled = {'true' if data['enabled'] else 'false'}", f"max_results = {data['max_results']}"]
        if data.get("hybrid"):
            lines.append("hybrid = true")
        if "learning_epoch" in data:
            lines.append(f"learning_epoch = {json.dumps(data['learning_epoch'])}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_data_tables(data: dict[str, Any]) -> str:
        lines = ["schema_version = 1", f"schema_authoring_enabled = {'true' if data.get('schema_authoring_enabled', False) else 'false'}"]
        for identifier, state in sorted(data["schemas"].items()):
            lines += ["", f"[schemas.{identifier}]", f"enabled = {'true' if state['enabled'] else 'false'}"]
        return "\n".join(lines) + "\n"
