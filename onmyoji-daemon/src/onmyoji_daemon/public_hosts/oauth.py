"""Escolha do endereço HTTPS de Callbacks compartilhada pelo Supervisor e pela Web UI."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from ..rpc import RpcError, call
from ..web_panel_hosts import read_panel_hosts
from .catalog import PublicHostCatalog
from .cloudflare import TunnelInventory, read_tunnel_inventory
from .exception import PublicHostError
from .origin import https_origin
from .validation import HostValidation


class CallbackHosts:
    """Projeta os destinos da Web UI sem gravar túneis durante consultas e testes."""

    def __init__(self, state: dict, inventory: TunnelInventory | None):
        self.revision = state["revision"]
        self.options: dict[str, dict] = {}
        self.issue = None
        hosts = state["hosts"]
        aliases = {entry["origin"]: alias for alias, entry in hosts.items()}
        preferred = state["bindings"].get("callbacks", {}).get("preferred_host")
        self.preferred = hosts[preferred]["origin"] if preferred else None
        routes = inventory.routes if inventory else ()
        reserved = {route.hostname for route in routes}
        linked = {}
        for alias, entry in hosts.items():
            access = entry["access"]
            if access["type"] == "tunnel":
                linked[access["tunnel_alias"]] = alias
            elif "mini_app" not in entry and urlsplit(entry["origin"]).hostname not in reserved:
                self.options[entry["origin"]] = dict(entry, alias=alias, revision=self.revision, state="configured")
        for route in routes:
            if not (route.points_to_web_ui and route.enabled and route.provisioned):
                continue
            alias = linked.get(route.tunnel_alias, route.tunnel_alias)
            access = {"type": "tunnel", "tunnel_alias": route.tunnel_alias, "route": route.hostname}
            if ((alias in hosts and (hosts[alias]["access"] != access or hosts[alias]["origin"] != route.origin))
                    or aliases.get(route.origin, alias) != alias):
                self.issue = f"Revise o vínculo do alias {alias} antes de usar o túnel para OAuth."
                continue
            self.options[route.origin] = {"origin": route.origin, "access": access, "alias": alias,
                                          "revision": self.revision, "state": "configured",
                                          "tunnel_revision": inventory.revision}
        if self.preferred and self.preferred not in self.options:
            self.issue = "O host padrão está indisponível. Verifique o destino, a ativação e o provisionamento."

    def choose(self, root: Path) -> tuple[str | None, bool]:
        """Preserva a preferência mesmo indisponível e evita substituir uma origem legada."""
        if self.preferred:
            return self.preferred, False
        origins, selected = read_panel_hosts(root)
        if origins:
            return selected or (next(iter(origins)) if len(origins) == 1 else None), True
        if len(self.options) == 1 and not self.issue:
            return next(iter(self.options)), False
        return None, not self.options and not self.issue

    def require(self, origin: str) -> dict:
        if not isinstance(origin, str) or origin not in self.options:
            raise PublicHostError("invalid_callback_host", "Escolha um host HTTPS disponível da Web UI.")
        return self.options[origin]


def verified_callback(validation: HostValidation, host: dict) -> bool:
    """Uma prova local isolada não estabelece o alcance público da rota OAuth."""
    return any(item.get("service") == "callbacks" and item.get("origin") == host["origin"]
               and item.get("scope") in ("server_public_address", "external_browser")
               and item.get("code") == "verified" for item in validation.evidence(host))


def resolve_callback_host(catalog: PublicHostCatalog, validation: HostValidation) -> tuple[str | None, bool, bool]:
    """Retorna origem do catálogo, validade pública e permissão para consultar o painel legado."""
    state = catalog.read()
    hosts = CallbackHosts(state, read_tunnel_inventory(catalog.root))
    origin, legacy = hosts.choose(catalog.root)
    if legacy:
        return None, False, True
    host = hosts.options.get(origin)
    return origin, bool(host and verified_callback(validation, host)), False


def save_callback_host(catalog: PublicHostCatalog, revision: int, origin: str) -> None:
    """Grava o vínculo e eventual referência de túnel em uma única revisão."""
    if origin == "":
        catalog.bind("callbacks", revision, host=None)
        return
    with catalog.transaction(revision) as state:
        choice = CallbackHosts(state, read_tunnel_inventory(catalog.root)).require(origin)
        alias = choice["alias"]
        state["hosts"].setdefault(alias, {"origin": origin, "access": choice["access"]})
        state["bindings"].setdefault("callbacks", {})["preferred_host"] = alias


def callback_validation(catalog: PublicHostCatalog, origin: str) -> tuple[HostValidation, str]:
    """Reconfere a rota após a prova, inclusive para um túnel ainda sem vínculo salvo."""
    def current() -> dict:
        return CallbackHosts(catalog.read(), read_tunnel_inventory(catalog.root)).require(origin)

    def inspect(alias: str) -> dict:
        host = current()
        if host["alias"] != alias:
            raise PublicHostError("stale_probe", "O vínculo do host mudou. Inicie outra validação.")
        return host

    return HostValidation(catalog, inspect_host=inspect), current()["alias"]


def callback_status(root: Path) -> tuple[bool, str | None]:
    """Consulta apenas o listener e a origem efetiva, sem expor dados do RPC à Web UI."""
    from ..supervisor import endpoint

    try:
        status = call(*endpoint(root), "callbacks.status", {}, timeout=1)
        if not isinstance(status, dict) or status.get("http_ready") is not True:
            return False, None
        publication = status.get("publication")
        if isinstance(publication, dict):
            for ready, key in (("web_ready", "web_origin"), ("legacy_ready", "public_origin")):
                if publication.get(ready) is True:
                    return True, https_origin(publication.get(key))
        return True, None
    except (OSError, RpcError, ValueError):
        return False, None


def callback_origin(root: Path) -> str | None:
    """Fornece aos editores de perfis a origem atualmente aceita pelo serviço."""
    return callback_status(root)[1]
