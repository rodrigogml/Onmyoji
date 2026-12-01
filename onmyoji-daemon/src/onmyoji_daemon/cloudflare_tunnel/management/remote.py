"""Operações Cloudflare no escopo da conta ou da zona, sem retorno de segredos."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

from ...mcp.credentials import CredentialError, KeePassCredentialResolver
from ..client import CloudflareClient, CloudflareHTTPError, validated_ingress
from ..configuration import TunnelDefinition
from ..exception import TunnelError
from ..recovery import _normalized_config, _remote_matches
from .catalog import CF_ID, TUNNEL_ID, dns_name, within_zone


FALLBACK = {"service": "http_status:404"}


def credential_client(credentials: KeePassCredentialResolver, reference: dict[str, Any]) -> ManagementCloudflareClient:
    try:
        token = credentials.resolve(reference["credential_profile"], reference["credential_entry_path"], "password")
    except (CredentialError, KeyError, TypeError) as error:
        raise TunnelError("credential_unavailable", "O KeePass não retornou o API Token Cloudflare cadastrado.") from error
    return ManagementCloudflareClient(token, timeout=8)


class ManagementCloudflareClient(CloudflareClient):
    """Amplia as operações do cliente compartilhado para vários recursos."""

    def verify_account_access(self, account_id: str) -> str:
        """Verifica o token da conta ou comprova leitura do Account ID declarado."""
        try:
            result = self._call("GET", f"/accounts/{account_id}/tokens/verify")
        except CloudflareHTTPError as error:
            if error.http_status not in {401, 403, 404}:
                raise
        else:
            status = result.get("status") if isinstance(result, dict) else None
            if status == "active":
                return status
            if status in ("disabled", "expired"):
                raise TunnelError("cloudflare_token_inactive", "O API Token da conta está desativado ou expirado.")
            raise TunnelError("invalid_response", "A Cloudflare não confirmou o estado do API Token da conta.")
        result = self._call("GET", f"/accounts/{account_id}")
        if not isinstance(result, dict) or result.get("id") != account_id:
            raise TunnelError("invalid_response", "A Cloudflare não confirmou a identidade da conta informada.")
        return "unverified"

    def tunnels(self, account_id: str, *, name: str | None = None) -> list[dict[str, str]]:
        query: dict[str, Any] = {"is_deleted": "false", "per_page": 100}
        if name is not None:
            query["name"] = name
        checked: list[dict[str, str]] = []
        for page in range(1, 51):
            result = self._call("GET", f"/accounts/{account_id}/cfd_tunnel?" + urlencode({**query, "page": page}))
            if not isinstance(result, list) or any(not isinstance(item, dict) for item in result):
                raise TunnelError("invalid_response", "Cloudflare não confirmou a listagem de Tunnels da conta.")
            for item in result:
                identifier, remote_name = item.get("id"), item.get("name")
                if not isinstance(identifier, str) or not TUNNEL_ID.fullmatch(identifier) or not isinstance(remote_name, str):
                    raise TunnelError("invalid_response", "Cloudflare retornou um Tunnel sem identidade válida.")
                checked.append({"tunnel_id": identifier, "name": remote_name, "config_src": item.get("config_src") or ""})
            if len(result) < query["per_page"]:
                return checked
        raise TunnelError("inventory_too_large", "A consulta retornou muitas páginas de Tunnels. Use um nome específico.")

    def create(self, account_id: str, name: str) -> str:
        result = self._call("POST", f"/accounts/{account_id}/cfd_tunnel", {"name": name, "config_src": "cloudflare"})
        identifier = result.get("id") if isinstance(result, dict) else None
        if not isinstance(identifier, str) or not TUNNEL_ID.fullmatch(identifier):
            raise TunnelError("invalid_response", "Cloudflare não confirmou o Tunnel ID. Consulte a conta antes de repetir.")
        return identifier

    def check_tunnel(self, account_id: str, tunnel_id: str, name: str) -> None:
        result = self._call("GET", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}")
        if (not isinstance(result, dict) or result.get("id") != tunnel_id or result.get("deleted_at")
                or result.get("config_src") != "cloudflare" or result.get("name") != name):
            raise TunnelError("unsupported_remote_tunnel", "O ID e o nome precisam corresponder a um Tunnel remoto ativo da conta.")

    def check_zone(self, zone: dict[str, Any], account_id: str) -> None:
        if self.zone_domain(zone["zone_id"], account_id) != zone["domain"]:
            raise TunnelError("zone_mismatch", "O domínio, o Zone ID e o Account ID precisam corresponder na Cloudflare.")

    def zone_domain(self, zone_id: str, account_id: str) -> str:
        result = self._call("GET", f"/zones/{zone_id}")
        account = result.get("account") if isinstance(result, dict) else None
        if not isinstance(account, dict) or account.get("id") != account_id or result.get("id") != zone_id or not isinstance(result.get("name"), str):
            raise TunnelError("zone_mismatch", "O domínio, o Zone ID e o Account ID precisam corresponder na Cloudflare.")
        return dns_name(result["name"])

    def check_zone_dns(self, zone_id: str) -> None:
        result = self._call("GET", f"/zones/{zone_id}/dns_records?per_page=1")
        if not isinstance(result, list):
            raise TunnelError("invalid_response", "Cloudflare não confirmou a consulta de registros DNS da zona.")

    def create_route_dns(self, definition: TunnelDefinition, marker: str) -> dict[str, Any]:
        if self.inspect_dns(definition, definition.tunnel_id) is not None:
            raise TunnelError("dns_conflict", "O DNS mudou desde a prévia. Revise o hostname antes de aplicar.")
        result = self._call("POST", f"/zones/{definition.zone_id}/dns_records", {
            "type": "CNAME", "name": definition.hostname, "content": f"{definition.tunnel_id}.cfargotunnel.com",
            "proxied": True, "comment": marker,
        })
        snapshot = dns_snapshot(result)
        if snapshot is None:
            raise TunnelError("invalid_response", "Cloudflare não confirmou o ID do CNAME criado.")
        return {**snapshot, "managed_marker": marker}

    def delete_route_dns(self, definition: TunnelDefinition, record: dict[str, Any]) -> None:
        existing = dns_snapshot(self.inspect_dns(definition, definition.tunnel_id))
        if existing != record:
            raise TunnelError("dns_conflict", "O registro DNS mudou de proprietário antes da remoção.")
        self._call("DELETE", f"/zones/{definition.zone_id}/dns_records/{record['id']}")


def signature(configuration: dict[str, Any]) -> str:
    return sha256(json.dumps(_normalized_config({"config": configuration}), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def dns_snapshot(record: Any) -> dict[str, Any] | None:
    if record is None:
        return None
    if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not CF_ID.fullmatch(record["id"]):
        raise TunnelError("invalid_response", "Cloudflare não informou um ID válido para o registro DNS da rota.")
    comment = record.get("comment")
    marker = comment if isinstance(comment, str) and re.fullmatch(r"Onmyoji-route:[a-f0-9]{32}", comment) else ""
    return {"id": record["id"], "managed_marker": marker}


def route_rule(hostname: str, url: str) -> dict[str, Any]:
    return {"hostname": hostname, "service": url, "originRequest": {"noTLSVerify": False}}


def rule_matches(expected: dict[str, Any], observed: dict[str, Any]) -> bool:
    return _remote_matches({"config": {"ingress": [expected]}}, {"config": {"ingress": [observed]}})


def change_route(configuration: dict[str, Any], hostname: str, before: dict[str, Any] | None,
                 after: dict[str, Any] | None, *, accept_existing: bool = False, position: int | None = None) -> dict[str, Any]:
    """Muda só a regra exata. Recusa ingress ambíguo, curinga conflitante ou drift de proprietário."""
    result = deepcopy(configuration)
    ingress = validated_ingress(result)
    if not ingress or ingress[-1] != FALLBACK:
        raise TunnelError("ingress_conflict", "O Tunnel precisa terminar com um fallback 404 exclusivo.")
    positions = []
    for index, rule in enumerate(ingress[:-1]):
        name = rule.get("hostname")
        if not isinstance(name, str) or not name:
            raise TunnelError("ingress_conflict", "O ingress contém uma regra sem hostname antes do fallback 404.")
        if name == hostname:
            positions.append(index)
        elif name.startswith("*.") and within_zone(hostname, name[2:]):
            raise TunnelError("ingress_conflict", "Uma regra curinga já abrange o hostname selecionado.")
    if len(positions) > 1:
        raise TunnelError("ingress_conflict", "Há mais de uma regra para o hostname selecionado.")
    index = positions[0] if positions else None
    actual = ingress[index] if index is not None else None
    if before is not None and (actual is None or not rule_matches(before, actual)):
        raise TunnelError("ingress_conflict", "A rota Cloudflare mudou desde o último estado confirmado.")
    if before is None and actual is not None and not (accept_existing and after and rule_matches(after, actual)):
        raise TunnelError("ingress_conflict", "O hostname já tem uma regra remota com outra configuração.")
    if after is not None:
        inherited = result.get("originRequest") or {}
        if not isinstance(inherited, dict):
            raise TunnelError("ingress_conflict", "As opções de origem do Tunnel não puderam ser verificadas.")
        if any(inherited.get(field) for field in ("caPool", "httpHostHeader", "originServerName", "matchSNItoHost")):
            raise TunnelError("ingress_conflict", "O Tunnel possui opções globais de Host, SNI ou CA que precisam de revisão antes de publicar.")
        if index is None:
            ingress.insert(len(ingress) - 1 if position is None else position, after)
        elif not rule_matches(after, actual):
            ingress[index] = after
    elif index is not None:
        ingress.pop(index)
    return result


def confirm_configuration(client: ManagementCloudflareClient, definition: TunnelDefinition, desired: dict[str, Any]) -> None:
    for attempt in range(4):
        if attempt:
            time.sleep(0.2 * attempt)
        checked = client.get_configuration(definition)
        if _remote_matches({"config": desired}, checked):
            return
    raise TunnelError("remote_verification_failed", "A Cloudflare ainda não confirmou a configuração da rota. Consulte a operação antes de repetir.")


def confirm_dns(client: ManagementCloudflareClient, definition: TunnelDefinition, expected: dict[str, Any] | None) -> None:
    for attempt in range(4):
        if attempt:
            time.sleep(0.2 * attempt)
        if dns_snapshot(client.inspect_dns(definition, definition.tunnel_id)) == expected:
            return
    raise TunnelError("remote_verification_failed", "A leitura do DNS ainda não confirmou a mudança aplicada.")
