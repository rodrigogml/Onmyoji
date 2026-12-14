"""Serviço RPC para o catálogo e a operação local de Cloudflare."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from ...mcp.credentials import KeePassCredentialResolver
from ...state_layout import state_path
from ..client import CloudflareHTTPError
from ..exception import TunnelError
from ..operations import TunnelOperations
from .catalog import (
    CF_ID, TUNNEL_ID, TUNNEL_REGISTRATION_FIELDS, TUNNEL_UPDATE_FIELDS, CloudflareManagementCatalog, alias, dns_name, field,
)
from .connectors import Connectors, executable_status
from .inventory_diagnostics import describe_replica, inspect_dependencies
from .registered import RegisteredTunnels
from .remote import (
    ACTIVE_TUNNEL_STATUS, DNS_INVENTORY_MAX_PAGE, DNS_RECORD_TYPE, ManagementCloudflareClient, credential_client, zone_api_token,
)
from .routes import RouteOperations, provision_tunnel


ACTIONS = {
    "status": set(), "activate": {"administrative_ports"}, "diagnose": {"account", "zone"},
    "list-tunnels": {"account"}, "list-dns-records": {"zone", "query", "record_type", "page"},
    "inspect-remote-tunnel": {"account", "tunnel_id"},
    "prepare-delete-remote-tunnel": {"account", "tunnel_id"},
    "cleanup-remote-tunnel-connections": {"account", "tunnel_id", "cleanup_ticket", "confirm"},
    "delete-remote-tunnel": {"account", "tunnel_id", "delete_ticket", "confirm"},
    "operations.status": {"operation_id"},
    "mcp.status": set(), "mcp.list-tunnels": {"account"}, "mcp.operation-status": {"operation_id"},
    "preview-route": {"action", "hostname", "tunnel", "origin"},
    "apply-route": {"preview_id", "confirm"}, "rollback-route": {"preview_id", "confirm"},
    "start-connector": {"tunnel", "confirm"}, "stop-connector": {"tunnel", "confirm"},
    "restart-connector": {"tunnel", "confirm"},
    "release-executable": {"executable", "confirm"},
    "adopt-registered-tunnel": {*TUNNEL_REGISTRATION_FIELDS, "tunnel_id"},
    "update-registered-tunnel": set(TUNNEL_UPDATE_FIELDS),
    "set-registered-tunnel-active": {"alias", "revision", "confirm", "active"},
    "delete-registered-tunnel": {"alias", "revision", "confirm"},
    "test-registered-tunnel": {"alias", "revision", "confirm"},
    "repair-registered-tunnel": {"alias", "revision", "repair_id", "confirm"},
}

REGISTERED_MUTATIONS = {"update-registered-tunnel", "set-registered-tunnel-active", "delete-registered-tunnel", "repair-registered-tunnel"}
TUNNEL_DELETE_TICKET_TTL = 600
MAX_TUNNEL_DELETE_TICKETS = 5000


@dataclass(frozen=True)
class TunnelDeleteTicket:
    """Vincula a confirmação ao túnel consultado e aos conectores escolhidos para remoção."""

    account: str
    account_id: str
    tunnel_id: str
    name: str
    config_source: str
    expires_at: float
    connector_ids: tuple[str, ...] = ()


class CloudflareManagementService:
    """Administra o catálogo e conectores externos, independentemente do Gateway."""

    def __init__(self, root: Path, credentials: KeePassCredentialResolver | None = None):
        self.catalog = CloudflareManagementCatalog(root)
        self.credentials = credentials or KeePassCredentialResolver(root)
        directory = state_path(root, "daemon", "services", "cloudflare-management")
        self.operations = TunnelOperations(root, directory)
        self.tunnel_delete_tickets: dict[str, TunnelDeleteTicket] = {}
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

    @staticmethod
    def _mcp_account(state: dict[str, Any], account: str) -> dict[str, Any]:
        accounts, _ = CloudflareManagementCatalog.mcp_scope(state)
        if account not in accounts:
            raise TunnelError("mcp_resource_unavailable", "A conta não está disponível para o MCP.")
        return accounts[account]

    def _mcp_status(self) -> dict[str, Any]:
        state = self.status()
        accounts, zones = (set(state["mcp"][group]) for group in ("accounts", "zones"))
        return {
            "accounts": [{"alias": item["alias"], "account_id": item["account_id"]}
                         for item in state["accounts"] if item["alias"] in accounts],
            "zones": [{key: item[key] for key in ("alias", "account", "zone_id", "domain")}
                      for item in state["zones"] if item["alias"] in zones],
            "hostnames": [{key: item[key] for key in ("hostname", "zone")}
                          for item in state["hostnames"] if item["zone"] in zones],
            "tunnels": [{key: item[key] for key in ("alias", "account", "zone", "hostname", "name", "tunnel_id", "enabled", "connected")
                         if key in item} for item in state["tunnels"]
                        if item["account"] in accounts and item.get("zone") in zones],
        }

    def _mcp_operation_status(self, operation_id: str) -> dict[str, Any]:
        record = self.operations.status(operation_id)
        scope = record.get("scope", {})
        accounts, _ = self.catalog.mcp_scope(self.catalog.read())
        account = accounts.get(scope.get("account"))
        if record["operation"] != "mcp.list-tunnels" or not account or account["account_id"] != scope.get("account_id"):
            raise TunnelError("operation_not_found", "Operação MCP Cloudflare indisponível.")
        record.pop("scope")
        return record

    def _list_tunnels(self, params, progress, *, mcp_account_id: str | None = None):
        state = self.catalog.read()
        key = alias(params, "account")
        account = self._mcp_account(state, key) if mcp_account_id is not None else self.catalog.require(state, "accounts", key)
        if mcp_account_id is not None and account["account_id"] != mcp_account_id:
            raise TunnelError("mcp_resource_unavailable", "A conta não está disponível para o MCP.")
        progress("consultando Tunnels cadastrados na conta Cloudflare")
        result = credential_client(self.credentials, account).tunnels(account["account_id"], include_status=True)
        if mcp_account_id is not None:
            if self._mcp_account(self.catalog.read(), key)["account_id"] != mcp_account_id:
                raise TunnelError("mcp_resource_unavailable", "A conta não está disponível para o MCP.")
            return {"account": key, "tunnels": result}
        now = time.monotonic()
        self.tunnel_delete_tickets = {key: value for key, value in self.tunnel_delete_tickets.items() if value.expires_at > now}
        claims = self._local_tunnel_claims(state, account["account_id"])
        tunnels = []
        for item in result:
            local_alias, reserved, blocker = self._tunnel_delete_blocker(account, item["tunnel_id"], item["name"], claims)
            if not blocker and item["status"] in ACTIVE_TUNNEL_STATUS:
                blocker = "O túnel tem conexões ativas. Aguarde o encerramento delas antes de excluí-lo."
            row = {**item, "reserved": reserved}
            if local_alias:
                row["local_alias"] = local_alias
            if blocker:
                row["delete_blocker"] = blocker
            else:
                row["delete_ticket"] = self._issue_tunnel_delete_ticket(account, item, now)
            tunnels.append(row)
        return {"account": account["alias"], "tunnels": tunnels, "local_links_verified": True}

    def _issue_tunnel_delete_ticket(self, account, tunnel, now, connector_ids=()):
        if len(self.tunnel_delete_tickets) >= MAX_TUNNEL_DELETE_TICKETS:
            self.tunnel_delete_tickets.pop(next(iter(self.tunnel_delete_tickets)))
        ticket = uuid4().hex
        self.tunnel_delete_tickets[ticket] = TunnelDeleteTicket(
            account["alias"], account["account_id"], tunnel["tunnel_id"], tunnel["name"],
            tunnel["config_src"], now + TUNNEL_DELETE_TICKET_TTL, connector_ids,
        )
        return ticket

    def _local_tunnel_claims(self, state, account_id):
        """Separa vínculos comprovados por UUID de criações pendentes na conta."""
        by_id, pending_names = {}, {}
        for key, tunnel in state["tunnels"].items():
            if identifier := tunnel.get("tunnel_id"):
                by_id[identifier.lower()] = key
                continue
            account = state["accounts"].get(tunnel["account"], {})
            if account.get("account_id") != account_id:
                continue
            name = tunnel["name"].casefold()
            if "destination_type" not in tunnel:
                # O cadastro legado pode ter criado o túnel antes de gravar seu UUID.
                pending_names[name] = key
                continue
            try:
                journal = self.registered._read(key)
            except TunnelError:
                pending_names[name] = key
                continue
            if journal and not journal.get("retired"):
                if identifier := journal["tunnel_id"]:
                    by_id[identifier.lower()] = key
                else:
                    # A Cloudflare pode ter recebido a criação sem devolver seu UUID.
                    pending_names[name] = key
                    pending_names[journal["name"].casefold()] = key
        return by_id, pending_names

    def _tunnel_delete_blocker(self, account, tunnel_id, name, claims, *, for_deletion=True):
        by_id, pending_names = claims
        if local_alias := by_id.get(tunnel_id.lower()):
            return local_alias, False, "O túnel está vinculado ao catálogo do Onmyōji. Gerencie-o em Configurações → Cloudflare → Túneis."
        if local_alias := pending_names.get(name.casefold()):
            return local_alias, False, "Um cadastro pendente usa esse nome. Revise-o em Configurações → Cloudflare → Túneis."
        if for_deletion and account.get("gateway_only"):
            return "", False, "A conta requer uma credencial autorizada. Configure-a em Contas e Zonas."
        return "", False, ""

    def _prepare_delete_remote_tunnel(self, account_alias, tunnel_id, progress):
        with self.catalog.transaction() as state:
            account = self.catalog.require(state, "accounts", account_alias)
            progress("conferindo a identidade e as conexões do túnel para preparar a exclusão")
            client = credential_client(self.credentials, account)
            tunnel = self._inspect_external_tunnel(state, account, client, tunnel_id)
        return self._diagnose_remote_deletion(state, account, client, tunnel, progress)

    def _inspect_external_tunnel(self, state, account, client, tunnel_id, *, for_deletion=True):
        tunnel = client.inspect_inventory_tunnel(account["account_id"], tunnel_id)
        claims = self._local_tunnel_claims(state, account["account_id"])
        _, _, blocker = self._tunnel_delete_blocker(account, tunnel_id, tunnel["name"], claims, for_deletion=for_deletion)
        if blocker:
            raise TunnelError("tunnel_in_use", blocker)
        return tunnel

    def _inspect_remote_tunnel(self, account_alias, tunnel_id, progress):
        state = self.catalog.read()
        account = self.catalog.require(state, "accounts", account_alias)
        client = credential_client(self.credentials, account)
        tunnel = self._inspect_external_tunnel(state, account, client, tunnel_id, for_deletion=False)
        result, _ = self._remote_tunnel_diagnostics(state, account, client, tunnel, progress, require_replicas=False)
        return result

    def _remote_delete_options(self, account, tunnel, connectors):
        now = time.monotonic()
        # A listagem dedicada confirma as conexões mesmo quando o resumo do túnel está defasado.
        if not connectors:
            return {"delete_ticket": self._issue_tunnel_delete_ticket(account, tunnel, now)}
        target = {"blocked_reason": "A Cloudflare ainda registra conexões deste túnel. "
                  "Pare o cloudflared nos servidores de origem e clique em Verificar novamente."}
        if None not in connectors:
            target["cleanup_ticket"] = self._issue_tunnel_delete_ticket(account, tunnel, now, tuple(dict.fromkeys(connectors)))
        return target

    def _diagnose_remote_deletion(self, state, account, client, tunnel, progress):
        report, identifiers = self._remote_tunnel_diagnostics(state, account, client, tunnel, progress)
        return {**report, **self._remote_delete_options(account, tunnel, identifiers)}

    def _remote_tunnel_diagnostics(self, state, account, client, tunnel, progress, *, require_replicas=True):
        progress("consultando réplicas, ingress, DNS e rotas privadas")
        target = {"account": account["alias"], **tunnel}
        dependencies = inspect_dependencies(client, self.catalog.root, self.credentials, state, account, tunnel)
        try:
            replicas = client.inventory_tunnel_replicas(account["account_id"], tunnel["tunnel_id"])
        except TunnelError:
            if require_replicas:
                raise
            report = {**dependencies, "connection_count": None, "replicas": [], "replicas_limited": False}
            return {**target, "connector_count": None, "diagnostics": report}, []
        identifiers = [client.replica_id(replica) for replica in replicas]
        diagnostics = {
            **dependencies, "connection_count": sum(len(replica["conns"]) for replica in replicas),
            "replicas": [describe_replica(replica, identity) for replica, identity in zip(replicas[:50], identifiers[:50], strict=True)],
            "replicas_limited": len(replicas) > 50,
        }
        return {**target, "connector_count": len(replicas), "diagnostics": diagnostics}, identifiers

    def _take_tunnel_delete_ticket(self, account_alias, tunnel_id, identifier, *, cleanup=False):
        ticket = self.tunnel_delete_tickets.get(identifier)
        if (ticket is None or ticket.account != account_alias or ticket.tunnel_id != tunnel_id
                or ticket.expires_at <= time.monotonic() or bool(ticket.connector_ids) != cleanup):
            raise TunnelError("stale_inventory", "A confirmação expirou ou mudou. Clique em Verificar novamente.")
        self.tunnel_delete_tickets.pop(identifier)
        return ticket

    def _remote_delete_account(self, state, ticket):
        account = state["accounts"].get(ticket.account)
        if not account or account["account_id"] != ticket.account_id:
            raise TunnelError("stale_inventory", "A conta Cloudflare selecionada mudou. Consulte o inventário novamente.")
        return account

    def _cleanup_remote_tunnel_connections(self, account_alias, tunnel_id, identifier, progress):
        ticket = self._take_tunnel_delete_ticket(account_alias, tunnel_id, identifier, cleanup=True)
        with self.catalog.transaction() as state:
            account = self._remote_delete_account(state, ticket)
            client = credential_client(self.credentials, account)
            progress("conferindo os conectores selecionados antes de remover suas conexões")
            tunnel = self._inspect_external_tunnel(state, account, client, tunnel_id)
            if tunnel["name"] != ticket.name or (ticket.config_source and tunnel["config_src"] != ticket.config_source):
                raise TunnelError("stale_inventory", "A identidade do túnel mudou na Cloudflare. Consulte o inventário novamente.")
            replicas = client.inventory_tunnel_replicas(ticket.account_id, tunnel_id)
            connectors = {client.replica_id(replica) for replica in replicas}
            if connectors and connectors.issubset(ticket.connector_ids):
                progress("removendo as conexões dos conectores confirmados na Cloudflare")
                for connector_id in ticket.connector_ids:
                    if connector_id in connectors:
                        client.cleanup_inventory_tunnel_connector(ticket.account_id, tunnel_id, connector_id)
                progress("verificando as conexões restantes antes de oferecer a exclusão")
                tunnel = self._inspect_external_tunnel(state, account, client, tunnel_id)
        return self._diagnose_remote_deletion(state, account, client, tunnel, progress)

    def _delete_remote_tunnel(self, account_alias, tunnel_id, identifier, progress):
        ticket = self._take_tunnel_delete_ticket(account_alias, tunnel_id, identifier)
        with self.catalog.transaction() as state:
            account = self._remote_delete_account(state, ticket)
            claims = self._local_tunnel_claims(state, account["account_id"])
            _local_alias, _reserved, blocker = self._tunnel_delete_blocker(account, tunnel_id, ticket.name, claims)
            if blocker:
                raise TunnelError("tunnel_in_use", blocker)
            progress("conferindo a identidade e as conexões do túnel antes da exclusão")
            credential_client(self.credentials, account).delete_inventory_tunnel(ticket.account_id, tunnel_id, ticket.name, ticket.config_source)
        return {"account": account_alias, "tunnel_id": tunnel_id, "name": ticket.name, "deleted": True}

    def _list_dns_records(self, params, progress):
        state = self.catalog.read()
        zone = self.catalog.require(state, "zones", alias(params, "zone"))
        account = self.catalog.require(state, "accounts", zone["account"])
        query = field(params, "query", 253, optional=True)
        record_type = field(params, "record_type", 12, optional=True)
        page = params.get("page", 1)
        if record_type and (not record_type.isascii() or not DNS_RECORD_TYPE.fullmatch(record_type.upper())):
            raise TunnelError("invalid_dns_record_type", "Informe um tipo DNS válido, como A, AAAA ou CNAME.")
        record_type = record_type.upper()
        if type(page) is not int or not 1 <= page <= DNS_INVENTORY_MAX_PAGE:
            raise TunnelError("invalid_dns_page", f"Informe uma página de DNS entre 1 e {DNS_INVENTORY_MAX_PAGE}.")
        progress("conferindo a zona e consultando seus registros DNS")
        token, _, _ = zone_api_token(self.catalog.root, self.credentials, zone, account, diagnose_missing_entry=True)
        client = ManagementCloudflareClient(token, timeout=8)
        try:
            client.check_zone(zone, account["account_id"])
            records, has_next = client.inventory_dns(zone["zone_id"], zone["domain"], query, record_type, page)
        except CloudflareHTTPError as error:
            if error.http_status == 401:
                raise TunnelError(error.code, "A Cloudflare recusou a autenticação para consultar o DNS. Confira o API Token no KeePass.") from error
            if error.http_status == 403:
                raise TunnelError(error.code, "A Cloudflare negou a leitura da zona ou do DNS. Confira as permissões Zone Read e DNS Read do API Token.") from error
            raise
        return {"zone": zone["alias"], "domain": zone["domain"], "account": account["alias"], "query": query,
                "record_type": record_type, "page": page, "has_next": has_next, "records": records}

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
        if action in {"save-account", "save-zone", "save-hostname", "save-tunnel"}:
            kind = action.removeprefix("save-")
            with self.lock:
                if self.operations.busy:
                    raise TunnelError("operation_in_progress", "Aguarde a operação Cloudflare atual para salvar o cadastro.")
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
        if action == "mcp.status":
            return self._mcp_status()
        if action == "mcp.operation-status":
            return self._mcp_operation_status(field(params, "operation_id", 32))
        if "confirm" in ACTIONS[action] and action != "test-registered-tunnel" and params.get("confirm") is not True:
            raise TunnelError("confirmation_required", "Confirme a operação Cloudflare antes de continuar.")
        if action == "release-executable":
            executable = Path(field(params, "executable", 4096))
            if not executable.is_absolute() or ".." in executable.parts:
                raise TunnelError("invalid_executable", "Informe o caminho absoluto do executável em atualização.")
            self.connectors.release_executable(executable)
            return {"released": True}
        with self.lock:
            if action == "adopt-registered-tunnel":
                if self.operations.busy:
                    raise TunnelError("operation_in_progress", "Aguarde a operação Cloudflare atual para adotar o túnel.")
                return self.registered.adopt(params, lambda _message: None)
            if action == "diagnose":
                return self.operations.start(action, lambda progress: self._diagnose(params, progress))
            if action == "list-tunnels":
                return self.operations.start(action, lambda progress: self._list_tunnels(params, progress))
            if action == "mcp.list-tunnels":
                key = alias(params, "account")
                account_id = self._mcp_account(self.catalog.read(), key)["account_id"]
                record = self.operations.start(action, lambda progress: self._list_tunnels(params, progress, mcp_account_id=account_id),
                                               scope={"account": key, "account_id": account_id})
                record.pop("scope")
                return record
            if action == "list-dns-records":
                return self.operations.start(action, lambda progress: self._list_dns_records(params, progress))
            if action in {"inspect-remote-tunnel", "prepare-delete-remote-tunnel", "cleanup-remote-tunnel-connections", "delete-remote-tunnel"}:
                account = alias(params, "account")
                tunnel_id = field(params, "tunnel_id", 36)
                if not TUNNEL_ID.fullmatch(tunnel_id):
                    raise TunnelError("invalid_inventory_selection", "Consulte o inventário e selecione o túnel.")
                if action == "inspect-remote-tunnel":
                    return self.operations.start(action, lambda progress: self._inspect_remote_tunnel(account, tunnel_id, progress))
                if action == "prepare-delete-remote-tunnel":
                    return self.operations.start(action, lambda progress: self._prepare_delete_remote_tunnel(account, tunnel_id, progress))
                cleanup = action == "cleanup-remote-tunnel-connections"
                ticket = field(params, "cleanup_ticket" if cleanup else "delete_ticket", 32)
                if not CF_ID.fullmatch(ticket):
                    raise TunnelError("invalid_inventory_selection", "Consulte o inventário e selecione um túnel para excluir.")
                callback = self._cleanup_remote_tunnel_connections if cleanup else self._delete_remote_tunnel
                return self.operations.start(action, lambda progress: callback(account, tunnel_id, ticket, progress))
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
