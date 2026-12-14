"""Publica ferramentas Cloudflare conforme a seleção no catálogo."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ...cloudflare_tunnel.exception import TunnelError
from ...cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from ...cloudflare_tunnel.management.dns import DNS_OPERATIONS, invoke_dns
from ...rpc import RpcError, call
from ...supervisor import endpoint


MANAGEMENT = {
    "status": ("status", "Consulta o inventário publicado de contas, zonas e túneis."),
    "list_tunnels": ("list-tunnels", "Inicia a consulta de túneis de uma conta publicada."),
    "operation_status": ("operation-status", "Acompanha a consulta de túneis iniciada pelo MCP."),
}


def _definition(operation, description, properties=None, required=()):
    return {
        "name": f"cloudflare.{operation}",
        "description": description,
        "input_schema": {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False},
    }


class CloudflareToolRegistry:
    """Resolve a seleção a cada descoberta ou chamada, inclusive em sessões abertas."""

    def __init__(self, root: Path):
        self.catalog = CloudflareManagementCatalog(root)

    def definitions(self) -> list[dict[str, Any]]:
        try:
            accounts, zones = self.catalog.mcp_scope(self.catalog.read())
        except TunnelError:
            return []
        return self._definitions(accounts, zones)

    @staticmethod
    def _definitions(accounts, zones):
        if not accounts:
            return []
        account = {"type": "string", "enum": sorted(accounts)}
        identifier = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
        definitions = [
            _definition("status", MANAGEMENT["status"][1]),
            _definition("list_tunnels", MANAGEMENT["list_tunnels"][1], {"account": account}, ("account",)),
            _definition("operation_status", MANAGEMENT["operation_status"][1], {"operation_id": identifier}, ("operation_id",)),
        ]
        if not zones:
            return definitions
        definitions.append(_definition("list_zones", "Lista as zonas publicadas pelo catálogo Cloudflare.", {"account": account}))
        zone = {"type": "string", "enum": sorted(zones)}
        for operation, (method, path, description) in DNS_OPERATIONS.items():
            properties = {"zone": zone}
            required = ["zone"]
            if "{record_id}" in path:
                properties["record_id"] = identifier
                required.append("record_id")
            if method == "GET":
                properties["query"] = {"type": "object", "description": "Filtros aceitos pela API Cloudflare."}
            else:
                properties["confirm"] = {"type": "boolean", "const": True}
                required.append("confirm")
            if operation == "import_dns_records":
                properties["body"] = {"type": "object", "properties": {"file": {"type": "string"}, "proxied": {"type": "boolean"}},
                                      "required": ["file"], "additionalProperties": False}
                required.append("body")
            elif method in {"POST", "PATCH", "PUT"}:
                properties["body"] = {"type": "object"}
                required.append("body")
            definitions.append(_definition(operation, description, properties, required))
        return definitions

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        accounts, zones = self.catalog.mcp_scope(self.catalog.read())
        definition = next((tool for tool in self._definitions(accounts, zones) if tool["name"] == name), None)
        if definition is None:
            raise TunnelError("mcp_tool_unavailable", "Ferramenta Cloudflare indisponível.")
        schema = definition["input_schema"]
        if (not isinstance(arguments, dict) or set(arguments) - schema["properties"].keys()
                or any(key not in arguments for key in schema["required"])):
            raise TunnelError("invalid_arguments", "Confira os argumentos da ferramenta Cloudflare.")
        operation = name.removeprefix("cloudflare.")
        if "account" in arguments and (not isinstance(account := arguments["account"], str) or account not in accounts):
            raise TunnelError("mcp_resource_unavailable", "A conta não está disponível para o MCP.")
        if operation == "list_zones":
            return {"data": [
                {field: entry[field] for field in ("alias", "domain", "account", "zone_id")}
                for _, entry in sorted(zones.items())
                if "account" not in arguments or entry["account"] == arguments["account"]
            ]}
        if operation in DNS_OPERATIONS:
            return invoke_dns(self.catalog, operation, arguments)
        try:
            host, port, token = endpoint(self.catalog.root)
            return call(host, port, token, f"cloudflare-management.mcp.{MANAGEMENT[operation][0]}", arguments, timeout=5)
        except RpcError as error:
            raise TunnelError(error.code or "daemon_rejected", "O daemon recusou a consulta Cloudflare.") from error
        except (OSError, ValueError) as error:
            raise TunnelError("daemon_unavailable", "O serviço de gestão Cloudflare está indisponível.") from error
