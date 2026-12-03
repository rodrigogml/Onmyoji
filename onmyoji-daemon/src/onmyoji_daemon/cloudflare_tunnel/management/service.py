"""Serviço RPC para o catálogo e a operação local de Cloudflare."""
from __future__ import annotations

from pathlib import Path
import re
import threading
from typing import Any
from urllib.parse import urlsplit

from ...mcp.credentials import KeePassCredentialResolver
from ...state_layout import state_path
from ..exception import TunnelError
from ..operations import TunnelOperations
from .catalog import CF_ID, CloudflareManagementCatalog, alias, dns_name, field, within_zone, zone_credential_reference
from .connectors import Connectors, executable_status
from .health import check_http
from .registered import RegisteredTunnels
from .remote import ManagementCloudflareClient, credential_client, zone_api_token
from .routes import RouteOperations, provision_tunnel


ACTIONS = {
    "status": set(), "activate": {"administrative_ports"}, "diagnose": {"account", "zone"},
    "diagnose-route": {"hostname"},
    "import-gateway": {"confirm"},
    "list-tunnels": {"account"}, "operations.status": {"operation_id"},
    "preview-route": {"action", "hostname", "tunnel", "origin"},
    "apply-route": {"preview_id", "confirm"}, "rollback-route": {"preview_id", "confirm"},
    "start-connector": {"tunnel", "confirm"}, "stop-connector": {"tunnel", "confirm"},
    "restart-connector": {"tunnel", "confirm"},
    "update-registered-tunnel": {"alias", "revision", "confirm", "hostname_label", "zone", "destination_type", "destination_url"},
    "set-registered-tunnel-active": {"alias", "revision", "confirm", "active"},
    "delete-registered-tunnel": {"alias", "revision", "confirm"},
    "test-registered-tunnel": {"alias", "revision", "confirm"},
    "repair-registered-tunnel": {"alias", "revision", "repair_id", "confirm"},
}

REGISTERED_MUTATIONS = {"update-registered-tunnel", "set-registered-tunnel-active", "delete-registered-tunnel", "repair-registered-tunnel"}


class CloudflareManagementService:
    """Administra o catálogo e conectores externos, independentemente do Gateway."""

    def __init__(self, root: Path, credentials: KeePassCredentialResolver | None = None):
        self.catalog = CloudflareManagementCatalog(root)
        self.credentials = credentials or KeePassCredentialResolver(root)
        directory = state_path(root, "daemon", "services", "cloudflare-management")
        self.operations = TunnelOperations(root, directory)
        self.administrative_ports: set[int] = set()
        self.routes = RouteOperations(self.catalog, self.credentials, directory, self._assert_origin)
        self.stopped = threading.Event()
        self.connectors = Connectors(self.catalog, self.credentials, self.stopped)
        self.registered = RegisteredTunnels(self.catalog, self.routes, self.connectors, directory, self.stopped,
                                            busy=lambda: self.operations.busy)
        self.lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        state = self.catalog.status()
        tunnels = []
        for entry in state["tunnels"]:
            connector = self.connectors.status(entry["alias"])
            registered = self.registered.status(entry, connector) if entry.get("destination_type") else {}
            tunnels.append({**entry, **connector, **registered})
        state["tunnels"] = tunnels
        return {**state, **executable_status(self.catalog), "activated": self.connectors.activated.is_set()}

    def _diagnose(self, params, progress):
        state = self.catalog.read()
        zones = state["zones"]
        accounts = state["accounts"]
        if params.get("zone"):
            zone = self.catalog.require(state, "zones", alias(params, "zone"))
            zones = {zone["alias"]: zone}
            accounts = {zone["account"]: accounts[zone["account"]]}
        if params.get("account"):
            account = self.catalog.require(state, "accounts", alias(params, "account"))
            accounts = {account["alias"]: account}
            zones = {name: zone for name, zone in zones.items() if zone["account"] == account["alias"]}
        binary = executable_status(self.catalog)
        checks = [{"state": "ok" if binary["cloudflared_available"] else "pending", "label": "Executável cloudflared",
                   "detail": "Executável disponível." if binary["cloudflared_available"] else "Selecione ou instale um executável da instância."}]
        if not accounts:
            checks.append({"state": "pending", "label": "Contas Cloudflare", "detail": "Cadastre uma conta para consultar os Tunnels."})
        for account in accounts.values():
            label = f"Conta {account['alias']}"
            progress("consultando acesso às contas Cloudflare")
            try:
                client = credential_client(self.credentials, account)
                client.verify_token(account["account_id"])
                client.tunnels(account["account_id"])
                checks.append({"state": "ok", "label": label, "detail": "A leitura de Tunnels foi confirmada."})
            except TunnelError as error:
                checks.append({"state": "error", "label": label, "detail": str(error), "error_code": error.code})
        for zone in zones.values():
            label = f"Zona {zone['alias']}"
            progress("consultando a identificação e leitura de DNS das zonas")
            try:
                account = accounts[zone["account"]]
                token, source, fallback = zone_api_token(self.catalog.root, self.credentials, zone, account)
                client = ManagementCloudflareClient(token, timeout=8)
                account_id = account["account_id"]
                client.verify_token(account_id)
                client.check_zone(zone, account_id)
                client.check_zone_dns(zone["zone_id"])
                detail = "A identidade da zona e a leitura DNS foram confirmadas com o API Token da zona."
                if source == "account":
                    detail = "A identidade da zona e a leitura DNS foram confirmadas com o API Token da conta."
                if fallback:
                    detail += " A entrada padrão legada da zona não foi encontrada."
                checks.append({"state": "ok", "label": label, "detail": detail,
                               "credential_source": source, "credential_fallback": fallback})
            except TunnelError as error:
                checks.append({"state": "error", "label": label, "detail": str(error), "error_code": error.code})
        return {"checks": checks}

    def _list_tunnels(self, params, progress):
        state = self.catalog.read()
        account = self.catalog.require(state, "accounts", alias(params, "account"))
        progress("consultando Tunnels cadastrados na conta Cloudflare")
        result = credential_client(self.credentials, account).tunnels(account["account_id"])
        reserved = self.catalog.gateway().get("tunnel_id")
        return {"account": account["alias"], "tunnels": [{**item, "reserved": item["tunnel_id"] == reserved} for item in result]}

    def _import_gateway(self, progress):
        source = self.catalog.gateway_source()
        if not all(isinstance(source.get(key), str) and CF_ID.fullmatch(source[key]) for key in ("account_id", "zone_id")) or not source.get("hostname"):
            raise TunnelError("gateway_incomplete", "Configure conta, zona e hostname da publicação integrada antes de importar.")
        hostname = dns_name(source["hostname"])
        progress("consultando a identidade da zona da publicação integrada")
        if source.get("catalog_zone_alias"):
            zone, account = self.catalog.bound_zone(self.catalog.read(), source)
            account_reference = self.catalog.credential_reference(account)
            zone_reference = self.catalog.credential_reference(zone_credential_reference(zone, account))
            token, _, _ = zone_api_token(self.catalog.root, self.credentials, zone, account)
            client = ManagementCloudflareClient(token, timeout=8)
        else:
            account_reference = self.catalog.credential_reference(source)
            zone_reference = self.catalog.credential_reference({
                "credential_profile": source.get("dns_credential_profile") or source["credential_profile"],
                "credential_entry_path": source.get("dns_credential_entry_path") or source["credential_entry_path"],
            })
            client = credential_client(self.credentials, zone_reference)
        domain = client.zone_domain(source["zone_id"], source["account_id"])
        if not within_zone(hostname, domain):
            raise TunnelError("zone_mismatch", "O hostname integrado não pertence ao domínio confirmado na Cloudflare.")
        return self.catalog.import_gateway(source, domain, account_reference, zone_reference)

    def _change_connector(self, action, tunnel_alias, progress):
        tunnel = self.catalog.require_operational_tunnel(self.catalog.read(), tunnel_alias)
        if action == "stop-connector":
            progress("desabilitando a retomada local deste conector")
            with self.catalog.transaction() as state:
                state["tunnels"][tunnel_alias]["enabled"] = False
            self.connectors.stop(tunnel_alias)
            return {"tunnel": tunnel_alias, "tunnel_id": tunnel["tunnel_id"], "enabled": False}
        if not executable_status(self.catalog)["cloudflared_available"]:
            raise TunnelError("executable_missing", "Selecione ou instale cloudflared antes de iniciar o conector.")
        tunnel, revision = provision_tunnel(self.catalog, self.credentials, tunnel_alias, progress)
        progress("habilitando a retomada local deste conector")
        with self.catalog.transaction(revision) as state:
            state["tunnels"][tunnel_alias]["enabled"] = True
        if action == "restart-connector":
            self.connectors.stop(tunnel_alias)
        self.connectors.wake.set()
        return {"tunnel": tunnel_alias, "tunnel_id": tunnel["tunnel_id"], "enabled": True}

    def _assert_origin(self, url: str) -> None:
        try:
            parsed = urlsplit(url)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError as error:
            raise TunnelError("invalid_origin", "Informe uma origem HTTP ou HTTPS válida.") from error
        if port in self.administrative_ports:
            raise TunnelError("invalid_origin", "A porta escolhida pertence aos serviços privados da instância.")

    def _diagnose_route(self, hostname, progress):
        route = self.catalog.require(self.catalog.read(), "routes", hostname)
        progress("verificando ingress, DNS e conector local")
        try:
            self.routes.diagnose(hostname)
            checks = [{"state": "ok", "label": "Rota Cloudflare", "detail": "Ingress e CNAME correspondem à publicação confirmada."}]
        except TunnelError as error:
            checks = [{"state": "error", "label": "Rota Cloudflare", "detail": str(error), "error_code": error.code}]
        connector = self.connectors.status(route["tunnel"])
        checks.append({"state": "ok" if connector["connected"] else "pending", "label": "Conector local",
                       "detail": "Conector conectado à Cloudflare." if connector["connected"] else "A conexão do conector local ainda não foi confirmada."})
        self._assert_origin(route["origin_url"])
        progress("sondando a origem autorizada e o endereço HTTPS público")
        checks.append(check_http(route["origin_url"], "Origem HTTP(S)"))
        checks.append(check_http("https://" + hostname, "HTTPS público", public=True))
        return {"hostname": hostname, "checks": checks}

    def _apply_route(self, identifier, progress):
        result = self.routes.apply(identifier, progress)
        if result["action"] == "publish":
            route = self.catalog.require(self.catalog.read(), "routes", result["hostname"])
            result["verification"] = {"ingress": "confirmed", "dns": "confirmed",
                                      "connector_connected": self.connectors.status(route["tunnel"])["connected"],
                                      "origin": "pending", "public_https": "pending"}
        return result

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        """Despacha operações validadas e devolve um identificador para trabalho remoto."""
        action = method.removeprefix("cloudflare-management.")
        if not isinstance(params, dict):
            raise TunnelError("invalid_arguments", "Parâmetros inválidos para a gestão Cloudflare.")
        if action.startswith("save-"):
            kind = action.removeprefix("save-")
            with self.lock:
                if self.operations.busy:
                    raise TunnelError("operation_in_progress", "Aguarde a operação Cloudflare atual para salvar o cadastro.")
                if kind == "origin":
                    self._assert_origin(field(params, "url", 2048))
                return self.catalog.save(kind, params)
        if action not in ACTIONS or set(params) - ACTIONS[action]:
            raise TunnelError("invalid_arguments", "Ação ou parâmetros inválidos para a gestão Cloudflare.")
        if action == "status":
            return self.status()
        if action == "activate":
            ports = params.get("administrative_ports", [])
            if not isinstance(ports, list) or any(type(value) is not int or not 1 <= value <= 65535 for value in ports):
                raise TunnelError("invalid_arguments", "Portas administrativas inválidas para a gestão Cloudflare.")
            self.administrative_ports = set(ports)
            self.connectors.activated.set()
            self.connectors.wake.set()
            self.registered.wake.set()
            return {"activated": True}
        if action == "operations.status":
            return self.operations.status(field(params, "operation_id", 32))
        if "confirm" in ACTIONS[action] and action != "test-registered-tunnel" and params.get("confirm") is not True:
            raise TunnelError("confirmation_required", "Confirme a operação Cloudflare antes de continuar.")
        with self.lock:
            if action == "diagnose":
                return self.operations.start(action, lambda progress: self._diagnose(params, progress))
            if action == "diagnose-route":
                hostname = dns_name(field(params, "hostname", 254))
                return self.operations.start(action, lambda progress: self._diagnose_route(hostname, progress))
            if action == "list-tunnels":
                return self.operations.start(action, lambda progress: self._list_tunnels(params, progress))
            if action == "import-gateway":
                return self.operations.start(action, self._import_gateway)
            if action == "preview-route":
                return self.operations.start(action, lambda progress: self.routes.preview(params, progress))
            if action in {"apply-route", "rollback-route"}:
                identifier = field(params, "preview_id", 32)
                callback = self._apply_route if action == "apply-route" else self.routes.rollback
                return self.operations.start(action, lambda progress: callback(identifier, progress))
            if action in REGISTERED_MUTATIONS or action == "test-registered-tunnel":
                key = alias(params, "alias")
                revision = params.get("revision")
                if ("revision" in params or action in REGISTERED_MUTATIONS) and (type(revision) is not int or revision < 0):
                    raise TunnelError("invalid_arguments", "Atualize a aba antes de operar este túnel Cloudflare.")
                if action == "set-registered-tunnel-active" and type(params.get("active")) is not bool:
                    raise TunnelError("invalid_arguments", "Informe se o túnel deve ficar ativo.")
                if action == "test-registered-tunnel":
                    return self.operations.start(action, lambda progress: self.registered.test(key, revision, progress))
                if action == "repair-registered-tunnel":
                    repair_id = field(params, "repair_id", 32)
                    if not re.fullmatch(r"[a-f0-9]{32}", repair_id):
                        raise TunnelError("invalid_repair", "Selecione uma correção oferecida por um diagnóstico recente.")
                    return self.operations.start(action, lambda progress: self.registered.repair(key, revision, repair_id, progress))
                return self.operations.start(action, lambda progress: self.registered.change(action, key, params, progress))
            tunnel = alias(params, "tunnel")
            return self.operations.start(action, lambda progress: self._change_connector(action, tunnel, progress))

    def close(self) -> None:
        self.stopped.set()
        self.operations.close()
        self.registered.close()
        self.connectors.close()
