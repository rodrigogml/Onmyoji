"""Prévia e importação aditiva dos endereços declarados pela Web UI."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from ..cloudflare_tunnel.exception import TunnelError
from ..cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from ..web_panel_hosts import read_panel_hosts
from .catalog import PublicHostCatalog
from .cloudflare import read_tunnel_inventory
from .exception import PublicHostError
from .origin import https_origin


def _new_alias(origin: str, hosts: dict) -> str:
    label = re.sub(r"[^a-z0-9]+", "-", urlsplit(origin).hostname or "").strip("-")[:30]
    digest = sha256(origin.encode("ascii")).hexdigest()
    for length in (12, 24):
        alias = f"web-ui-{label}-{digest[:length]}"
        if alias not in hosts:
            return alias
    raise PublicHostError("import_alias_conflict", "Os aliases gerados já estão em uso. Cadastre o endereço antes de importar.")


def _plan(catalog: PublicHostCatalog, state: dict) -> tuple[dict, dict]:
    try:
        origins, selected = read_panel_hosts(catalog.root)
    except (OSError, ValueError, RecursionError) as error:
        raise PublicHostError("invalid_panel_hosts", "Revise a configuração de hosts da Web UI antes de importar.") from error
    warnings = []
    try:
        tunnels = read_tunnel_inventory(catalog.root)
    except PublicHostError as error:
        tunnels = None
        warnings.append({"code": error.code, "message": str(error)})
    try:
        gateway = CloudflareManagementCatalog(catalog.root).gateway().get("hostname")
        gateway_origin = https_origin("https://" + gateway) if gateway else None
    except (TunnelError, ValueError):
        gateway_origin = None
        warnings.append({"code": "legacy_gateway_unavailable", "message": "Não foi possível consultar o endereço do Gateway legado."})

    proposed = deepcopy(state)
    hosts = proposed["hosts"]
    bindings = proposed["bindings"]
    aliases = {entry["origin"]: alias for alias, entry in hosts.items()}
    candidates = []
    for origin in sorted(origins):
        matches = [route for route in tunnels.routes if route.points_to_web_ui and route.origin == origin] if tunnels else []
        alias = aliases.get(origin)
        existing = alias is not None
        if not existing:
            alias = aliases[origin] = _new_alias(origin, hosts)
            access = {"type": "direct"}
            if len(matches) == 1:
                access = {"type": "tunnel", "tunnel_alias": matches[0].tunnel_alias, "route": matches[0].hostname}
            hosts[alias] = {"origin": origin, "access": access}
        candidates.append({"alias": alias, **hosts[alias], "existing": existing,
                           "matching_tunnels": [route.tunnel_alias for route in matches]})
    if origins:
        web = bindings.setdefault("web-ui", {})
        web["hosts"] = list(dict.fromkeys([*web.get("hosts", []), *(aliases[origin] for origin in sorted(origins))]))
    if selected is None and len(origins) == 1:
        selected = next(iter(origins))
    if selected is not None:
        bindings.setdefault("callbacks", {}).setdefault("preferred_host", aliases[selected])
    elif len(origins) > 1 and not bindings.get("callbacks", {}).get("preferred_host"):
        warnings.append({"code": "oauth_host_ambiguous", "message": "Há várias origens da Web UI e nenhuma preferência de OAuth declarada."})

    preview = {
        "revision": state["revision"],
        "tunnel_revision": tunnels.revision if tunnels else None,
        "candidates": candidates,
        "legacy_gateway_origin": gateway_origin,
        "oauth_origin": selected,
        "bindings": {service: bindings[service] for service in ("web-ui", "callbacks") if service in bindings},
        "changed": state != proposed,
        "warnings": warnings,
    }
    fingerprint = json.dumps([state, preview], sort_keys=True, separators=(",", ":"))
    preview["preview_id"] = sha256(fingerprint.encode("utf-8")).hexdigest()
    return preview, proposed


def preview_import(catalog: PublicHostCatalog) -> dict:
    """Calcula a prévia sem gravar configuração ou iniciar serviços."""
    preview, _ = _plan(catalog, catalog.read())
    return preview


def apply_import(catalog: PublicHostCatalog, preview_id: str, *, confirm: bool = False) -> dict:
    """Aplica a prévia confirmada enquanto suas fontes e o destino coincidem."""
    if confirm is not True:
        raise PublicHostError("confirmation_required", "Confirme a importação dos hosts.")
    if not isinstance(preview_id, str) or not re.fullmatch(r"[a-f0-9]{64}", preview_id):
        raise PublicHostError("invalid_preview", "Informe o identificador da prévia de importação.")
    with catalog.transaction() as state:
        preview, proposed = _plan(catalog, state)
        if preview_id != preview["preview_id"]:
            raise PublicHostError("stale_preview", "Os dados mudaram desde a prévia. Revise a importação novamente.")
        state.update(proposed)
    return {"revision": state["revision"], "changed": preview["changed"], "candidates": preview["candidates"],
            "bindings": preview["bindings"], "warnings": preview["warnings"]}
