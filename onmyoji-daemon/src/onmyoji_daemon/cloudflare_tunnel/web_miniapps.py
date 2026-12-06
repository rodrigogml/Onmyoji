"""Integra o catálogo Cloudflare com a publicação administrada das Mini Apps."""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from .configuration import TunnelDefinition
from .exception import TunnelError
from .management.catalog import CloudflareManagementCatalog, alias, dns_name, field, within_zone, zone_credential_reference

if TYPE_CHECKING:
    from .web import CloudflareWebSetup


def miniapps_status(setup: CloudflareWebSetup) -> dict[str, Any]:
    """Exibe a associação e os hostnames elegíveis sem ler segredos do Vault."""
    return setup.status()


def publication_choices(setup: CloudflareWebSetup, result: dict[str, Any]) -> dict[str, Any]:
    """Acrescenta os domínios e hostnames elegíveis à gestão de túneis."""
    settings = setup.configuration.settings() if not result.get("configuration_issue") else {}
    result["settings"]["catalog_zone_alias"] = settings.get("catalog_zone_alias", "")
    try:
        catalog = CloudflareManagementCatalog(setup.root).read()
    except TunnelError as error:
        result["catalog_issue"] = {"code": error.code, "message": str(error)}
        return result
    result["miniapps_zones"] = [
        {key: zone[key] for key in ("alias", "domain", "account")}
        for _, zone in sorted(catalog["zones"].items())
    ]
    reserved = {item.get("hostname") for item in catalog["tunnels"].values()}
    result["miniapps_hostnames"] = [
        {key: item[key] for key in ("hostname", "zone")}
        for name, item in sorted(catalog["hostnames"].items())
        if name not in catalog["routes"] and name not in reserved
    ]
    return result


def miniapps_bind(setup: CloudflareWebSetup, payload: dict[str, Any]) -> dict[str, Any]:
    """Vincula uma publicação autorizada sem substituir a identidade em uso."""
    if payload.get("confirm") is not True:
        raise TunnelError("confirmation_required", "Confirme o vínculo do hostname das Mini Apps.")
    zone_alias = alias(payload, "zone_alias")
    hostname = dns_name(field(payload, "hostname", 254))
    revision = field(payload, "revision", 64)
    catalog = CloudflareManagementCatalog(setup.root)
    state = catalog.read()
    zone = catalog.require(state, "zones", zone_alias)
    account = catalog.require(state, "accounts", zone["account"])
    current = setup.configuration.settings()
    if not within_zone(hostname, zone["domain"]):
        raise TunnelError("zone_mismatch", "O hostname não pertence ao domínio da zona selecionada.")
    if hostname in state["routes"]:
        raise TunnelError("hostname_in_use", "O hostname já pertence a uma rota externa do catálogo.")
    catalog.assert_tunnel_hostname_available(state, hostname)
    publication_exists = bool(current.get("tunnel_id"))
    identity = {"account_id": account["account_id"], "zone_id": zone["zone_id"], "hostname": hostname}
    if publication_exists and any(current.get(key) != value for key, value in identity.items()):
        raise TunnelError("publication_migration_required", "O endereço atual ainda atende links ou callbacks. Para manter a publicação, vincule o hostname, a zona e a conta já em uso.")
    registered = state["hostnames"].get(hostname)
    register = not registered and current.get("hostname") != hostname and payload.get("register_hostname") is True
    if (registered and registered["zone"] != zone_alias) or (not registered and current.get("hostname") != hostname and not register):
        raise TunnelError("hostname_not_registered", "Cadastre este hostname na zona selecionada em Cloudflare antes de vinculá-lo.")
    TunnelDefinition(**identity).validate()
    scope = current.get("publication_scope", "gateway") if publication_exists else "mini-apps"
    dns_reference = zone_credential_reference(zone, account)
    values = {
        **identity,
        "credential_profile": account["credential_profile"],
        "credential_entry_path": account["credential_entry_path"],
        "dns_credential_profile": dns_reference["credential_profile"],
        "dns_credential_entry_path": dns_reference["credential_entry_path"],
        "catalog_zone_alias": zone_alias,
        "publication_scope": scope,
    }
    if register:
        return setup._save_configuration(values, revision, register_hostname=True)
    return setup._save_configuration(values, revision)
