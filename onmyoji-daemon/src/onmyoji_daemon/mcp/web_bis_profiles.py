"""Perfis BIS da WebUI. O terminal controla as instalações Java e o painel só referencia o KeePass."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
from pathlib import Path
import re
from typing import Callable

from ..instance import identity
from .bis2cmd import Bis2CmdError, Bis2CmdService
from .bis10cmd import Bis10CmdError, Bis10CmdService
from .configuration import McpConfiguration, ProfileCatalogError, profile_catalog_revision
from .credentials import CredentialError, KeePassCredentialResolver
from .credentials.keepass import KEEPASS_FIELDS


@dataclass(frozen=True)
class BisReference:
    kind: str
    prefix: str
    suffix: str
    label: str

    def keys(self) -> tuple[str, ...]:
        return tuple(self.prefix + key for key in ("credential_profile", "credential_entry_path", "username_field", "password_field"))


@dataclass(frozen=True)
class BisCatalog:
    label: str
    load: Callable
    validate: Callable
    save: Callable
    service: type
    references: tuple[BisReference, ...]
    settings: tuple[str, ...]

    def entry_prefix(self, root: Path) -> str:
        return f"{identity(root)}/MCP/{self.label}:"


BIS_CATALOGS = {
    "bis2cmd": BisCatalog("BIS2CMD", McpConfiguration.bis2cmd, McpConfiguration.validate_bis2cmd,
                          McpConfiguration.save_bis2cmd, Bis2CmdService,
                          (BisReference("wildfly", "", ":Credentials", "WildFly"),),
                          ("readable_roots", "writable_roots")),
    "bis10cmd": BisCatalog("BIS10CMD", McpConfiguration.bis10cmd, McpConfiguration.validate_bis10cmd,
                           McpConfiguration.save_bis10cmd, Bis10CmdService,
                           (BisReference("jndi", "jndi_", ":JNDI", "JNDI / WildFly"),
                            BisReference("bis", "bis_", ":BIS10", "BIS10")), ("locale",)),
}


def _installation(profile: dict) -> dict:
    return {key: profile[key] for key in ("jar_path", "working_dir")}


def _installations(document: dict) -> dict[str, dict]:
    """Mantém JAR e diretório inseparáveis, inclusive para instalações anteriores à WebUI."""
    pairs = [_installation(item) for item in (*document.get("web_installations", []), *document["profiles"].values())]
    return {profile_catalog_revision(pair): pair for pair in pairs}


def bis_status(config: McpConfiguration, catalog: BisCatalog, document: dict, revision: str) -> dict:
    vaults = config.vault_profile_names()
    profiles = []
    for name, profile in sorted(document["profiles"].items()):
        item = {key: profile[key] for key in ("enabled", "description", "host", "port", *catalog.settings)}
        for ref in catalog.references:
            item.update({key: profile[key] for key in ref.keys()})
            item[ref.prefix + "vault_missing"] = profile[ref.prefix + "credential_profile"] not in vaults
        pair = _installation(profile)
        profiles.append(dict(item, name=name, installation_id=profile_catalog_revision(pair), **pair))
    return {
        "revision": revision, "vaults": vaults, "entry_prefix": catalog.entry_prefix(config.root),
        "suggested_name": "default" if "default" not in document["profiles"] else "",
        "installations": [{"id": key, **pair, "available": catalog.service.runtime_available(pair)}
                          for key, pair in _installations(document).items()],
        "profiles": profiles,
    }


def _reference(config: McpConfiguration, catalog: BisCatalog, ref: BisReference, form: dict) -> dict:
    vault, entry, user, password = ref.keys()
    if form.get(vault) not in config.vault_profile_names():
        raise ProfileCatalogError("credential_required", f"Selecione um perfil KeePass para {ref.label}.")
    path = catalog.entry_prefix(config.root) + form["name"] + ref.suffix
    if form.get(ref.prefix + "customize_credential_entry_path") == "1":
        path = form.get(entry, "").strip().replace("\\", "/").strip("/")
        if any(not part.strip() or part in {".", ".."} or any(c in part for c in "\r\n\x00") for part in path.split("/")):
            raise ProfileCatalogError("invalid_entry", f"Informe a entrada KeePass de {ref.label}.")
    fields = {user: form.get(user, "username"), password: form.get(password, "password")}
    if any(field not in KEEPASS_FIELDS for field in fields.values()) or fields[user] == fields[password]:
        raise ProfileCatalogError("invalid_field", f"Selecione campos KeePass distintos para usuário e senha de {ref.label}.")
    return {vault: form[vault], entry: path, **fields}


def _host(value: str) -> str:
    host = value.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        label = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
        if len(host) <= 253 and re.fullmatch(rf"{label}(?:\.{label})*\.?", host):
            return host
    else:
        if "%" not in host or re.fullmatch(r"[A-Za-z0-9_.-]+", host.partition("%")[2]):
            return str(address)
    raise ProfileCatalogError("invalid_host", "Informe o nome ou endereço IP do servidor WildFly.")


def _editor(config: McpConfiguration, catalog: BisCatalog, document: dict, form: dict, previous: dict) -> dict:
    pair = _installations(document).get(form.get("installation_id"))
    if not pair:
        raise ProfileCatalogError("invalid_installation", "Selecione uma instalação autorizada no setup local.")
    port = form.get("port", "")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ProfileCatalogError("invalid_port", "Informe uma porta WildFly de 1 a 65535.")
    profile = {**previous, **pair, "enabled": previous.get("enabled", False), "host": _host(form.get("host", "")),
               "port": int(port), "description": form.get("description", "").strip()}
    if "locale" in catalog.settings:
        locale = form.get("locale", "").strip()
        if not re.fullmatch(r"[a-zA-Z]{2,8}(?:[-_][a-zA-Z0-9]{1,8})*", locale) or len(locale) > 64:
            raise ProfileCatalogError("invalid_locale", "Informe um idioma e região válidos, como pt-BR.")
        profile["locale"] = locale
    else:
        for key in ("readable_roots", "writable_roots"):
            profile[key] = [line.strip() for line in form.get(key, "").splitlines() if line.strip()]
    for ref in catalog.references:
        profile.update(_reference(config, catalog, ref, form))
    return profile


def _read(resolver: KeePassCredentialResolver, ref: BisReference, profile: dict) -> tuple[bool, dict[str, str]]:
    vault, entry, *fields = (profile[key] for key in ref.keys())
    attributes = tuple(KEEPASS_FIELDS[field] for field in fields)
    exists, snapshot, _ = resolver.inspect_managed_fields(vault, entry, attributes)
    return exists, {field: snapshot[KEEPASS_FIELDS[field]].rstrip("\r\n") for field in fields}


def _inspect(config: McpConfiguration, catalog: BisCatalog, form: dict, profiles: dict) -> dict:
    ref = next((ref for ref in catalog.references if ref.kind == form.get("credential_kind")), None)
    if ref is None:
        raise ProfileCatalogError("invalid_reference", "Selecione uma referência KeePass da integração.")
    profile = _reference(config, catalog, ref, form)
    exists, values = _read(KeePassCredentialResolver(config.root), ref, profile)
    present = [field for field, value in values.items() if value.strip()]
    state = "saved" if len(present) == len(values) else "partial" if present else "empty" if exists else "missing"
    vault, entry, *_ = ref.keys()
    vaults = config.credentials()["profiles"]
    shared = []
    for name, other in profiles.items():
        if name == form["name"]:
            continue
        for other_ref in catalog.references:
            other_vault, other_entry, *_ = other_ref.keys()
            if (vaults.get(other[other_vault], {}).get("vault") == vaults[profile[vault]]["vault"]
                    and other[other_entry].replace("\\", "/").strip("/") == profile[entry]):
                shared.append(name)
                break
    return {"entry": {"state": state, "present": present, "shared": sorted(shared)}}


class _BisCredentials:
    """Lê cada par de campos em uma única consulta e mantém os valores só durante o teste."""

    def __init__(self, root: Path, catalog: BisCatalog, profile: dict):
        self._values = {}
        resolver = KeePassCredentialResolver(root)
        for ref in catalog.references:
            vault, entry, *_ = ref.keys()
            _, values = _read(resolver, ref, profile)
            if any(not value.strip() for value in values.values()):
                raise ProfileCatalogError("credentials_required", f"Verifique o usuário e a senha de {ref.label} no KeePass.")
            for field, value in values.items():
                self._values[profile[vault], profile[entry], field] = value

    def resolve(self, vault: str, entry: str, field: str) -> str:
        try:
            return self._values[vault, entry, field]
        except KeyError:
            raise CredentialError("invalid_reference", "A referência da credencial mudou durante o teste.") from None


def _check(config: McpConfiguration, catalog: BisCatalog, profile: dict, defaults: dict) -> None:
    if not catalog.service.runtime_available(profile):
        raise ProfileCatalogError("runtime_not_found", f"Verifique a instalação local do cliente {catalog.label}.")
    credentials = _BisCredentials(config.root, catalog, profile)
    try:
        catalog.service(config.root, credentials).check_profile_connection(profile, defaults)
    except (Bis2CmdError, Bis10CmdError) as error:
        raise ProfileCatalogError(error.code, str(error)) from None


def bis_action(config: McpConfiguration, catalog: BisCatalog, document: dict, revision: str, action: str,
               name: str, form: dict) -> dict:
    """Aplica a ação à revisão lida. O teste e a inspeção não alteram o catálogo nem o cofre."""
    profiles = document["profiles"]
    previous = profiles.get(name, {})
    if action == "inspect":
        return _inspect(config, catalog, form, profiles)
    if action == "remove":
        if form.get("confirm", "").casefold() != "remover":
            raise ProfileCatalogError("confirmation_required", "Digite REMOVER para confirmar a remoção do perfil.")
        del profiles[name]
        message = "Perfil removido. As credenciais no KeePass foram preservadas."
    elif action == "rename":
        replacement = form.get("new_name", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", replacement) or replacement in profiles:
            raise ProfileCatalogError("invalid_name", "Escolha um novo nome de perfil válido e disponível.")
        if form.get("confirm") != "1":
            raise ProfileCatalogError("confirmation_required", "Confirme a renomeação do perfil.")
        profiles[replacement] = profiles.pop(name)
        message = "Perfil renomeado. A entrada KeePass foi preservada."
    elif action == "disable":
        previous["enabled"] = False
        message = f"Perfil {catalog.label} inativado."
    elif action in {"test", "enable"}:
        _check(config, catalog, previous, document["defaults"])
        if action == "test":
            return {"message": f"Conexão autenticada com {catalog.label}."}
        previous["enabled"] = True
        message = f"Perfil {catalog.label} ativado."
    else:
        profile = _editor(config, catalog, document, form, previous)
        profiles[name] = profile
        catalog.validate(config, document)
        local_fields = {"description", "readable_roots", "writable_roots"}
        if profile["enabled"] and any(value != previous.get(key) for key, value in profile.items() if key not in local_fields):
            _check(config, catalog, profile, document["defaults"])
        message = f"Perfil {catalog.label} " + ("cadastrado como inativo." if action == "create" else "atualizado.")
    catalog.save(config, document, expected_revision=revision)
    return {"message": message}
