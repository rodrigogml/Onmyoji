"""Leitura local das rotas Cloudflare para o catálogo de hosts."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..cloudflare_tunnel.exception import TunnelError
from ..cloudflare_tunnel.management.catalog import ALIAS, CloudflareManagementCatalog, dns_name
from .exception import PublicHostError


def tunnel_route_name(hostname: str) -> str:
    """Normaliza o hostname de uma rota Cloudflare existente."""
    try:
        return dns_name(hostname)
    except (AttributeError, TunnelError) as error:
        raise PublicHostError("invalid_tunnel_route", "Informe o hostname DNS da rota do túnel.") from error


@dataclass(frozen=True)
class TunnelRoute:
    tunnel_alias: str
    hostname: str
    enabled: bool
    provisioned: bool
    points_to_web_ui: bool
    mini_app: str | None = None
    name: str = ""

    @property
    def origin(self) -> str:
        return "https://" + self.hostname


@dataclass(frozen=True)
class TunnelInventory:
    revision: int
    aliases: frozenset[str]
    routes: tuple[TunnelRoute, ...]

    def select(self, tunnel_alias: str, hostname: str | None = None) -> TunnelRoute:
        """Resolve uma rota única pelo alias e, quando informada, pela autoridade DNS."""
        if tunnel_alias not in self.aliases:
            raise PublicHostError("tunnel_not_found", "O túnel indicado não está cadastrado.")
        if hostname is not None:
            hostname = tunnel_route_name(hostname)
        routes = [route for route in self.routes if route.tunnel_alias == tunnel_alias]
        matches = [route for route in routes if hostname is None or route.hostname == hostname]
        if not matches:
            if routes:
                raise PublicHostError("tunnel_route_changed", "O túnel já não oferece o hostname vinculado.")
            raise PublicHostError("tunnel_route_missing", "O túnel ainda não possui uma rota cadastrada.")
        if len(matches) != 1:
            raise PublicHostError("ambiguous_tunnel_route", "Selecione o hostname da rota do túnel.")
        return matches[0]


def _route(alias: str, hostname: object, entry: dict, *, published: bool, panel: bool = False,
           mini_app: str | None = None) -> TunnelRoute | None:
    if not isinstance(hostname, str):
        return None
    try:
        hostname = tunnel_route_name(hostname)
    except PublicHostError:
        return None
    return TunnelRoute(alias, hostname, entry.get("enabled") is True,
                       bool(entry.get("tunnel_id")) and published, panel, mini_app, entry.get("name", alias))


def read_tunnel_inventory(root: Path) -> TunnelInventory:
    """Projeta rotas cadastradas sem consultar a Cloudflare nem o cofre."""
    try:
        state = CloudflareManagementCatalog(root).read()
    except TunnelError as error:
        raise PublicHostError("tunnel_catalog_unavailable", "O catálogo de túneis está indisponível.") from error
    tunnels = {alias: entry for alias, entry in state["tunnels"].items() if ALIAS.fullmatch(alias)}
    routes = {}
    for hostname, entry in state["routes"].items():
        alias = entry.get("tunnel")
        if isinstance(alias, str) and alias in tunnels:
            route = _route(alias, hostname, tunnels[alias], published=True)
            if route is not None:
                routes[alias, route.hostname] = route
    for alias, entry in tunnels.items():
        destination = entry.get("destination_type")
        if destination in ("instance", "forward", "mini-app"):
            slug = entry.get("mini_app")
            mini_app = (slug if isinstance(slug, str) else "") if destination == "mini-app" else None
            route = _route(alias, entry.get("hostname"), entry, published=entry.get("configuration_pending") is False,
                           panel=destination == "instance", mini_app=mini_app)
            if route is not None:
                routes[alias, route.hostname] = route
    return TunnelInventory(state["revision"], frozenset(tunnels), tuple(routes[key] for key in sorted(routes)))
