"""Administra pelo portal os catálogos de perfis autenticados pelo KeePass."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
from hmac import compare_digest
import json
from pathlib import Path
import re
import sys
from typing import Callable

from ..instance import identity
from .aws import AwsError, AwsService
from .configuration import McpConfiguration, McpConfigurationError, ProfileCatalogConflict, ProfileCatalogError, profile_catalog_revision
from .credentials import CredentialError, KeePassCredentialResolver
from .credentials.keepass import KEEPASS_FIELDS
from .forward_email import ForwardEmailError, ForwardEmailService
from .google import GoogleError, GoogleService
from .mysql import MySQLError, MySQLService
from .notion import NotionError, NotionService
from .omie import OmieError, OmieService
from .reconciliation import McpReconciliationError
from .spotify import SpotifyError, SpotifyService
from .todoist import TodoistError, TodoistService
from .web_bis_profiles import BIS_CATALOGS, BisCatalog, bis_action, bis_status


ACTIONS = ("status", "inspect", "create", "edit", "test", "enable", "disable", "remove")
REFERENCE_FIELDS = ("credential_profile", "credential_entry_path")


@dataclass(frozen=True)
class CredentialField:
    name: str
    setting: str
    label: str
    default: str
    options: tuple[str, ...]
    writable: tuple[str, ...]


@dataclass(frozen=True)
class ProfileCatalog:
    label: str
    entry_title: str
    entry_suffix: str
    load: Callable
    validate: Callable
    save: Callable
    service: type
    fields: tuple[CredentialField, ...]
    settings: tuple[str, ...] = ()
    connection_settings: tuple[str, ...] = ()
    oauth: str = ""

    def entry_prefix(self, root: Path) -> str:
        return f"{identity(root)}/MCP/{self.entry_title}:"


TOKEN = (CredentialField("token", "credential_field", "Token de API", "password", ("password", "notes"), ("password",)),)
OMIE_FIELDS = (
    CredentialField("app_key", "app_key_field", "Chave do aplicativo (App Key)", "username", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
    CredentialField("app_secret", "app_secret_field", "Segredo do aplicativo (App Secret)", "password", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
)
MYSQL_FIELDS = (
    CredentialField("db_username", "username_field", "Usuário MySQL", "username", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
    CredentialField("db_password", "password_field", "Senha MySQL", "password", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
)
AWS_FIELDS = (
    CredentialField("access_key_id", "access_key_id_field", "Access Key ID", "username", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
    CredentialField("secret_access_key", "secret_access_key_field", "Secret Access Key", "password", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
)
GOOGLE_CLIENT_FIELDS = ("username", "password", "url")  # Notes contém o mapa de tokens por conta.
GOOGLE_FIELDS = (
    CredentialField("client_id", "client_id_field", "Client ID", "username", GOOGLE_CLIENT_FIELDS, GOOGLE_CLIENT_FIELDS),
    CredentialField("client_secret", "client_secret_field", "Client Secret", "password", GOOGLE_CLIENT_FIELDS, GOOGLE_CLIENT_FIELDS),
)
SPOTIFY_FIELDS = (
    CredentialField("client_id", "client_id_field", "Client ID", "username", tuple(KEEPASS_FIELDS), tuple(KEEPASS_FIELDS)),
)
CATALOGS = {
    **BIS_CATALOGS,
    "todoist": ProfileCatalog("Todoist", "Todoist", ":Token", McpConfiguration.todoist, McpConfiguration.validate_todoist,
                              McpConfiguration.save_todoist, TodoistService, TOKEN),
    "forward-email": ProfileCatalog("Forward Email", "ForwardEmail", ":Token", McpConfiguration.forward_email,
                                    McpConfiguration.validate_forward_email, McpConfiguration.save_forward_email,
                                    ForwardEmailService, TOKEN, settings=("domain",)),
    "omie": ProfileCatalog("Omie", "Omie", ":Credenciais", McpConfiguration.omie, McpConfiguration.validate_omie,
                           McpConfiguration.save_omie, OmieService, OMIE_FIELDS),
    "notion": ProfileCatalog("Notion", "Notion", ":Token", McpConfiguration.notion, McpConfiguration.validate_notion,
                             McpConfiguration.save_notion, NotionService, TOKEN, settings=("readable_roots",)),
    "mysql": ProfileCatalog("MySQL", "MySQL", ":Credentials", McpConfiguration.mysql, McpConfiguration.validate_mysql,
                            McpConfiguration.save_mysql, MySQLService, MYSQL_FIELDS,
                            settings=("host", "database", "socket", "readable_roots", "allow_client_commands"),
                            connection_settings=("host", "database", "socket")),
    "aws": ProfileCatalog("AWS", "AWS", ":Credentials", McpConfiguration.aws, McpConfiguration.validate_aws,
                          McpConfiguration.save_aws, AwsService, AWS_FIELDS,
                          settings=("cli_path", "region", "expected_account_id", "readable_roots", "writable_roots"),
                          connection_settings=("cli_path", "region", "expected_account_id")),
    "google": ProfileCatalog("Google", "Google", ":OAuth", McpConfiguration.google, McpConfiguration.validate_google,
                             McpConfiguration.save_google, GoogleService, GOOGLE_FIELDS,
                             settings=("oauth_profile", "user_id", "readable_roots", "writable_roots"),
                             connection_settings=("oauth_profile", "user_id"), oauth="google"),
    "spotify": ProfileCatalog("Spotify", "Spotify", ":OAuth", McpConfiguration.spotify, McpConfiguration.validate_spotify,
                              McpConfiguration.save_spotify, SpotifyService, SPOTIFY_FIELDS,
                              settings=("refresh_token_field", "callback_port"),
                              connection_settings=("refresh_token_field",), oauth="spotify"),
}


class InspectedCredentials:
    """Fornece ao teste remoto os valores candidatos sem publicá-los no cofre."""

    def __init__(self, vault: str, entry: str, values: dict[str, str]):
        self.reference = (vault, entry)
        self.values = values

    def resolve(self, vault: str, entry: str, field: str) -> str:
        if (vault, entry) != self.reference or field not in self.values:
            raise CredentialError("invalid_reference", "A referência da credencial mudou durante o teste.")
        return self.values[field].strip()


class OAuthConnectionCredentials(InspectedCredentials):
    """Mantém o token fora do formulário e persiste uma eventual rotação do Spotify.

    A troca do token no provedor já ocorreu quando save_field é chamado.
    A credencial nova deve sobreviver mesmo se a consulta da conta falhar.
    """

    def __init__(self, resolver: KeePassCredentialResolver, vault: str, entry: str, values: dict[str, str],
                 revision: str, token_field: str):
        super().__init__(vault, entry, values)
        self.resolver = resolver
        self.revision = revision
        self.token_field = token_field

    def save_field(self, vault: str, entry: str, field: str, value: str) -> None:
        if (vault, entry) != self.reference or field != self.token_field:
            raise CredentialError("invalid_reference", "O destino do token OAuth mudou durante o teste.")
        with self.resolver.managed_fields_update(vault, entry, {KEEPASS_FIELDS[field]: value},
                                                 expected_revision=self.revision, replace=True):
            self.values[field] = value
        expected = {KEEPASS_FIELDS[key]: secret for key, secret in self.values.items()}
        _, current, self.revision = self.resolver.inspect_managed_fields(vault, entry, tuple(expected))
        if current != expected:
            raise CredentialError("vault_changed", "A entrada KeePass mudou durante a renovação do token.")


def _form_profile(catalog: ProfileCatalog, root: Path, name: str, form: dict, previous: dict | None, *, editing: bool) -> dict:
    profile = {**(previous or {}), "enabled": bool(previous and previous["enabled"]),
               "description": form.get("description", "").strip(), "credential_profile": form.get("credential_profile", "")}
    entry = catalog.entry_prefix(root) + name + catalog.entry_suffix
    if form.get("customize_credential_entry_path") == "1":
        entry = form.get("credential_entry_path", "").replace("\\", "/").strip("/")
        if any(not part.strip() or part in {".", ".."} for part in entry.split("/")):
            raise ProfileCatalogError("invalid_entry", "Informe o caminho completo da entrada KeePass.")
    profile["credential_entry_path"] = entry
    for credential in catalog.fields:
        field = form.get(credential.setting, (previous or {}).get(credential.setting, credential.default))
        if field not in credential.options:
            raise ProfileCatalogError("invalid_field", "Selecione um campo KeePass válido para cada credencial.")
        profile[credential.setting] = field
    if catalog.oauth == "spotify":
        token_field = form.get("refresh_token_field", (previous or {}).get("refresh_token_field", "password"))
        if token_field not in KEEPASS_FIELDS or token_field == profile["client_id_field"]:
            raise ProfileCatalogError("invalid_field", "Escolha campos distintos para o Client ID e o refresh token do Spotify.")
        profile["refresh_token_field"] = token_field
    if editing:
        defaults = {"cli_path": "aws", "oauth_profile": name, "user_id": "me", "callback_port": "8888"}
        for setting in catalog.settings:
            if setting == "refresh_token_field":
                continue
            default = str((previous or {}).get(setting, defaults[setting])) if setting in defaults else ""
            value = form.get(setting, default).strip()
            if setting in {"readable_roots", "writable_roots"}:
                if setting in form or setting not in profile:
                    profile[setting] = [line.strip() for line in value.splitlines() if line.strip()]
            elif setting == "allow_client_commands":
                profile[setting] = value == "1"
            elif setting == "callback_port":
                if not re.fullmatch(r"[0-9]{4,5}", value) or not 1024 <= int(value) <= 65535:
                    raise ProfileCatalogError("invalid_port", "Informe uma porta de callback local entre 1024 e 65535.")
                profile[setting] = int(value)
            elif setting == "oauth_profile":
                profile[setting] = value or default
            else:
                profile[setting] = value
        if "cli_path" in catalog.settings and profile["cli_path"] not in ("aws", (previous or {}).get("cli_path")):
            raise ProfileCatalogError("invalid_cli_path", "Selecione o AWS CLI padrão ou mantenha o executável definido no setup.")
    return profile


def _reference(catalog: ProfileCatalog, profile: dict) -> tuple[str, ...]:
    return tuple(profile[key] for key in (*REFERENCE_FIELDS, *(field.setting for field in catalog.fields)))


def _check_oauth_fields(config: McpConfiguration, catalog: ProfileCatalog, profiles: dict, profile: dict) -> None:
    """Mantém valores reservados a segredos fora do Client ID, visível no link do provedor."""
    secret = "client_secret_field" if catalog.oauth == "google" else "refresh_token_field"
    client_id = profile["client_id_field"]
    if client_id == profile[secret] or (catalog.oauth == "google" and "notes" in (client_id, profile[secret])):
        raise ProfileCatalogError("invalid_field", "Escolha campos KeePass distintos e disponíveis para as credenciais OAuth.")
    vaults = config.credentials()["profiles"]
    database = vaults.get(profile["credential_profile"], {}).get("vault")
    path = profile["credential_entry_path"].replace("\\", "/").strip("/")
    for stored in profiles.values():
        if (vaults.get(stored["credential_profile"], {}).get("vault") == database
                and stored["credential_entry_path"].replace("\\", "/").strip("/") == path
                and (stored[secret] == client_id or stored["client_id_field"] == profile[secret])):
            raise ProfileCatalogError("credential_conflict", "O Client ID e o segredo OAuth não podem trocar de campo na mesma entrada. Escolha outra entrada KeePass.")


def _shared_profiles(config: McpConfiguration, catalog: ProfileCatalog, profiles: dict, name: str,
                     reference: tuple[str, ...]) -> list[str]:
    vault_profiles = config.credentials()["profiles"]
    vault, entry, *fields = reference
    database = vault_profiles[vault]["vault"]
    return sorted(other for other, profile in profiles.items() if other != name
                  and vault_profiles.get(profile["credential_profile"], {}).get("vault") == database
                  and profile["credential_entry_path"].replace("\\", "/").strip("/") == entry.replace("\\", "/").strip("/")
                  and any(profile[field.setting] in fields for field in catalog.fields))


def _status(config: McpConfiguration, catalog: ProfileCatalog, profiles: dict, revision: str, vaults: list[str]) -> dict:
    keys = (*REFERENCE_FIELDS, *(field.setting for field in catalog.fields))
    return {"revision": revision, "vaults": vaults, "entry_prefix": catalog.entry_prefix(config.root),
            "entry_suffix": catalog.entry_suffix, "suggested_name": "default" if "default" not in profiles else "",
            "credential_fields": [asdict(field) for field in catalog.fields],
            "profiles": [{"name": name, "enabled": profile["enabled"], "description": profile["description"],
                          "vault_missing": profile["credential_profile"] not in vaults,
                          **{key: profile[key] for key in keys},
                          **{key: profile.get(key, "") for key in catalog.settings}}
                         for name, profile in sorted(profiles.items())]}


def _credential_candidates(catalog: ProfileCatalog, profile: dict, form: dict, unchanged: bool) -> dict[str, str]:
    values = {}
    for credential in catalog.fields:
        candidate = form.get(credential.name, "").strip()
        if not candidate:
            continue
        field = profile[credential.setting]
        if field not in credential.writable:
            raise ProfileCatalogError("invalid_field", "Selecione Senha para gravar um novo token no KeePass.")
        if any(ord(character) < 32 or ord(character) == 127 for character in candidate):
            raise ProfileCatalogError("invalid_secret", "Informe cada credencial em uma única linha.")
        values[field] = candidate
    fields = [profile[credential.setting] for credential in catalog.fields]
    if len(set(fields)) != len(fields) and (values or not unchanged):
        raise ProfileCatalogError("duplicate_fields", "Escolha um campo KeePass diferente para cada credencial.")
    return values


def _actions(catalog: ProfileCatalog | BisCatalog) -> tuple[str, ...]:
    return (*ACTIONS, "rename") if catalog is CATALOGS["bis2cmd"] else ACTIONS


def dispatch(config: McpConfiguration, catalog: ProfileCatalog | BisCatalog, action: str, form: dict) -> dict:
    """Aplica as operações administrativas à revisão vigente, inclusive para perfis inativos."""
    if action not in _actions(catalog) or not isinstance(form, dict) or any(not isinstance(value, str) for value in form.values()):
        raise ProfileCatalogError("invalid_form", "Operação de perfil MCP inválida.")
    document = catalog.load(config)
    catalog.validate(config, document)
    profiles = document["profiles"]
    revision = profile_catalog_revision(document)
    if action == "status":
        if isinstance(catalog, BisCatalog):
            return bis_status(config, catalog, document, revision)
        result = _status(config, catalog, profiles, revision, config.vault_profile_names())
        if catalog.oauth:
            from .web_oauth import callback_url

            result.update(scopes=document["defaults"]["scopes"], oauth_callback=callback_url(config.root, catalog.oauth))
        return result
    if form.get("revision") != revision:
        raise ProfileCatalogConflict("O catálogo de perfis mudou. Reabra a página e revise a configuração.")
    name = form.get("name", "")
    previous = profiles.get(name)
    creating = action == "create" or (action == "inspect" and form.get("editor_action") == "create")
    if creating:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise ProfileCatalogError("invalid_name", "Informe um nome interno de até 64 letras, números, hífens ou sublinhados.")
        if previous is not None:
            raise ProfileCatalogError("profile_exists", f"Já existe um perfil {catalog.label} com esse nome.")
    elif previous is None:
        raise ProfileCatalogError("profile_unavailable", "O perfil deixou de estar disponível. Atualize a página.")
    if isinstance(catalog, BisCatalog):
        return bis_action(config, catalog, document, revision, action, name, form)
    if action == "remove":
        if form.get("confirm") != "1":
            raise ProfileCatalogError("confirmation_required", "Confirme a remoção do perfil.")
        del profiles[name]
        catalog.save(config, document, expected_revision=revision)
        return {"message": "Perfil removido. A entrada KeePass foi preservada."}
    if action == "disable":
        previous["enabled"] = False
        catalog.save(config, document, expected_revision=revision)
        return {"message": f"Perfil {catalog.label} inativado."}

    editing = action in {"create", "edit"}
    profile = _form_profile(catalog, config.root, name, form, previous, editing=editing) if editing or action == "inspect" else previous
    if catalog.oauth:
        _check_oauth_fields(config, catalog, profiles, profile)
    reference = _reference(catalog, profile)
    unchanged = previous is not None and _reference(catalog, previous) == reference
    candidates = _credential_candidates(catalog, profile, form, unchanged) if editing else {}
    if editing:
        profiles[name] = profile
        catalog.validate(config, document)
    connection_changed = bool(previous and any(profile.get(key, "") != previous.get(key, "") for key in catalog.connection_settings))
    if catalog.oauth and action == "edit" and profile["enabled"] and (not unchanged or connection_changed or candidates):
        raise ProfileCatalogError("profile_enabled", "Desative o perfil antes de trocar a conta ou as credenciais OAuth.")
    if action == "edit" and unchanged and not candidates and not (profile["enabled"] and connection_changed):
        catalog.save(config, document, expected_revision=revision)
        return {"message": f"Perfil {catalog.label} atualizado."}

    return _credential_action(config, catalog, document, revision, action, name, form, profile, reference, candidates)


def _credential_action(config: McpConfiguration, catalog: ProfileCatalog, document: dict, revision: str, action: str,
                       name: str, form: dict, profile: dict, reference: tuple[str, ...], candidates: dict[str, str]) -> dict:
    vault, entry, *fields = reference
    if vault not in config.vault_profile_names():
        raise ProfileCatalogError("credential_required", "Selecione um perfil KeePass disponível.")
    resolver = KeePassCredentialResolver(config.root)
    attributes = {field: KEEPASS_FIELDS[field] for field in fields}
    token_field = profile.get("refresh_token_field", "notes") if catalog.oauth and action in {"test", "enable"} else None
    requested = tuple(attributes.values())
    if token_field:
        requested += (KEEPASS_FIELDS[token_field],)
    exists, snapshot, vault_revision = resolver.inspect_managed_fields(vault, entry, requested)
    saved = {field: snapshot[attribute] for field, attribute in attributes.items()}
    ticket_reference = (*reference, profile["refresh_token_field"]) if catalog.oauth == "spotify" else reference
    ticket = hashlib.sha256(json.dumps([catalog.label, name, ticket_reference, revision, vault_revision]).encode("utf-8")).hexdigest()
    profiles = document["profiles"]
    shared = _shared_profiles(config, catalog, profiles, name, reference) if action == "inspect" or candidates else []
    if action == "inspect":
        present = [field for field, value in saved.items() if value.strip()]
        state = "saved" if len(present) == len(saved) else "partial" if present else "empty" if exists else "missing"
        return {"entry": {"state": state, "ticket": ticket, "shared": shared, "present": present}}
    supplied = form.get("credential_ticket", "")
    confirmed = bool(re.fullmatch(r"[a-f0-9]{64}", supplied) and compare_digest(supplied, ticket))
    if supplied and not confirmed:
        raise CredentialError("vault_changed", "A referência ou o cofre mudou. Confira a entrada KeePass novamente.")
    replacing = any(saved[field] and candidate != saved[field] for field, candidate in candidates.items())
    if replacing and (not confirmed or form.get("replace_credentials") != "1"):
        raise ProfileCatalogError("replacement_required", "Confira a entrada e confirme a substituição da credencial no KeePass.")
    values = {**saved, **candidates}
    if any(not value.strip() for value in values.values()):
        code = "token_required" if catalog.fields == TOKEN else "credentials_required"
        raise ProfileCatalogError(code, "Informe as credenciais ou selecione uma entrada KeePass com os campos preenchidos.")
    shared_active = any(profiles[other]["enabled"] for other in shared)
    if catalog.oauth and shared_active and values != saved:
        raise ProfileCatalogError("credential_in_use", "Desative os outros perfis ativos que utilizam a mesma credencial antes de substituí-la.")
    if token_field:
        credentials = OAuthConnectionCredentials(resolver, vault, entry,
                                                  {**values, token_field: snapshot[KEEPASS_FIELDS[token_field]]},
                                                  vault_revision, token_field)
        catalog.service(config.root, credentials).check_profile_connection(profile, document["defaults"])
        vault_revision = credentials.revision
    elif not catalog.oauth and (action in {"test", "enable"} or profile["enabled"] or shared_active):
        service = catalog.service(config.root, InspectedCredentials(vault, entry, values))
        if isinstance(service, OmieService):
            service.check_profile_connection(profile, document["defaults"], credential_revision=ticket if values == saved else None)
        else:
            service.check_profile_connection(profile, document["defaults"])
    if action == "test":
        return {"message": f"Conexão autenticada com {catalog.label}."}
    if action == "enable":
        profile["enabled"] = True
    update = resolver.managed_fields_update(vault, entry, {attributes[field]: value for field, value in values.items()},
                                            expected_revision=vault_revision, replace=replacing)
    catalog.save(config, document, expected_revision=revision, credential_update=update)
    message = {"create": "cadastrado como inativo", "edit": "atualizado", "enable": "ativado"}[action]
    return {"message": f"Perfil {catalog.label} {message}."}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("operation", choices=[f"{key}:{action}" for key, catalog in CATALOGS.items() for action in _actions(catalog)])
    arguments = parser.parse_args()
    key, action = arguments.operation.split(":")
    catalog = CATALOGS[key]
    try:
        result = {"ok": True, "data": dispatch(McpConfiguration(arguments.home), catalog, action, json.load(sys.stdin))}
    except (ProfileCatalogError, CredentialError, TodoistError, ForwardEmailError, OmieError, NotionError, MySQLError,
            AwsError, GoogleError, SpotifyError) as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except ProfileCatalogConflict as error:
        result = {"ok": False, "error": {"code": "stale_revision", "message": str(error)}}
    except McpConfigurationError as error:
        result = {"ok": False, "error": {"code": "invalid_config", "message": str(error)}}
    except (McpReconciliationError, OSError, ImportError, ValueError, KeyError, TypeError):
        result = {"ok": False, "error": {"code": "config_unavailable", "message": f"Não foi possível acessar ou gravar a configuração {catalog.label}."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
