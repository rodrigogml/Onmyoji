"""Operações Cloudflare no escopo da conta ou da zona, sem retorno de segredos."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

from ...mcp.credentials import CredentialError, KeePassCredentialResolver
from ..client import CloudflareClient, CloudflareHTTPError, validated_ingress
from ..configuration import TunnelDefinition
from ..exception import TunnelError
from ..ingress_snapshot import _normalized_config, _remote_matches
from .catalog import CF_ID, TUNNEL_ID, dns_name, legacy_zone_uses_standard_entry, within_zone


FALLBACK = {"service": "http_status:404"}
DNS_INVENTORY_PAGE_SIZE = 50
DNS_INVENTORY_MAX_PAGE = 10000
DNS_RECORD_TYPE = re.compile(r"[A-Z0-9]{1,12}")
TUNNEL_STATUS = ("inactive", "degraded", "healthy", "down")
ACTIVE_TUNNEL_STATUS = ("degraded", "healthy")


def credential_client(credentials: KeePassCredentialResolver, reference: dict[str, Any]) -> ManagementCloudflareClient:
    try:
        token = credentials.resolve(reference["credential_profile"], reference["credential_entry_path"], "password")
    except (CredentialError, KeyError, TypeError) as error:
        raise TunnelError("credential_unavailable", "O KeePass não retornou o API Token Cloudflare cadastrado.") from error
    return ManagementCloudflareClient(token, timeout=8)


def _zone_credential_error(error: CredentialError, source: str) -> TunnelError:
    entry = "da conta vinculada" if source == "account" else "da zona"
    if error.code == "entry_not_found":
        detail = (" Confira a entrada configurada em Contas e Zonas." if source == "account" else
                  " Cadastre o API Token no campo Senha ou marque Personalizar entrada para indicar outra entrada. "
                  "Se o token da conta autoriza a leitura da zona e do DNS, selecione o API Token da conta.")
        return TunnelError("credential_entry_not_found", f"A entrada KeePass {entry} não foi encontrada." + detail)
    if error.code == "secret_not_found":
        return TunnelError("secret_not_found", f"O campo Senha da entrada KeePass {entry} está vazio. "
                           "Preencha-o com um API Token que autorize a leitura da zona e do DNS ou selecione outra entrada.")
    if error.code == "entry_read_failed":
        return TunnelError("credential_entry_read_failed", f"O cofre KeePass abriu, mas o campo Senha da entrada {entry} não pôde ser lido. Confira a entrada selecionada.")
    messages = {
        "profile_not_found": "O perfil KeePass selecionado não existe na configuração da instância.",
        "vault_not_found": "O cofre associado ao perfil KeePass não foi encontrado.",
        "vault_unavailable": "Não foi possível acessar o arquivo do cofre KeePass.",
        "entry_denied": "A entrada KeePass não está nas raízes autorizadas para este perfil.",
        "entry_not_unique": "Há mais de uma entrada KeePass com esse caminho ou título. Use um caminho de entrada único.",
        "auth_unavailable": "Não foi possível obter a senha mestra no provedor configurado para o KeePass.",
        "keepass_error": "O KeePassXC recusou o acesso ao cofre. Confira o perfil, o arquivo e a senha mestra configurados.",
        "cli_not_found": "O keepassxc-cli não foi encontrado. Confira a configuração do KeePass da instância.",
        "timeout": "O KeePass excedeu o tempo limite ao acessar o cofre.",
        "vault_busy": "Outra integração está atualizando o cofre KeePass. Tente novamente.",
    }
    if error.code in messages:
        code = "credential_entry_denied" if error.code == "entry_denied" else error.code
        return TunnelError(code, messages[error.code])
    return TunnelError("credential_unavailable", f"Não foi possível acessar a entrada KeePass {entry}. Confira o perfil e o caminho da credencial.")


def zone_api_token(root: Path, credentials: KeePassCredentialResolver, zone: dict[str, Any], account: dict[str, Any], *,
                   account_token: str | None = None, diagnose_missing_entry: bool = False) -> tuple[str, str, bool]:
    """Resolve o token, a fonte efetiva e o uso da compatibilidade legada."""
    legacy_standard = legacy_zone_uses_standard_entry(root, zone)

    def resolve(reference: dict[str, Any], diagnose: bool) -> str:
        try:
            parameters = (reference["credential_profile"], reference["credential_entry_path"], "password")
        except (KeyError, TypeError) as error:
            raise CredentialError("invalid_entry", "Referência KeePass Cloudflare inválida.") from error
        token = credentials.resolve(*parameters, diagnose_missing_entry=True) if diagnose else credentials.resolve(*parameters)
        if not isinstance(token, str) or not token:
            raise CredentialError("secret_not_found", "Campo Senha da entrada KeePass vazio.")
        return token

    if zone.get("credential_source") != "account":
        try:
            return resolve(zone, diagnose_missing_entry or legacy_standard), "zone", False
        except CredentialError as error:
            if error.code != "entry_not_found" or not legacy_standard:
                raise _zone_credential_error(error, "zone") from None
    try:
        token = account_token if account_token is not None else resolve(account, diagnose_missing_entry or legacy_standard)
    except CredentialError as error:
        raise _zone_credential_error(error, "account") from None
    return token, "account", legacy_standard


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

    def tunnels(self, account_id: str, *, name: str | None = None, include_status: bool = False) -> list[dict[str, str]]:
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
                if (not isinstance(identifier, str) or not TUNNEL_ID.fullmatch(identifier) or not isinstance(remote_name, str)
                        or item.get("account_tag", account_id) != account_id):
                    raise TunnelError("invalid_response", "Cloudflare retornou um Tunnel sem identidade válida.")
                config_source = item.get("config_src")
                row = {"tunnel_id": identifier, "name": remote_name,
                       "config_src": config_source if config_source in ("local", "cloudflare") else ""}
                if include_status:
                    status = item.get("status")
                    row["status"] = status if status in TUNNEL_STATUS else "unknown"
                checked.append(row)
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
        if not self._check_tunnel_identity(account_id, tunnel_id, name):
            raise TunnelError("unsupported_remote_tunnel", "O ID e o nome precisam corresponder a um Tunnel remoto ativo da conta.")

    def tunnel_exists(self, account_id: str, tunnel_id: str, name: str) -> bool:
        """Distingue remoção confirmada de uma divergência em um túnel ativo."""
        try:
            return self._check_tunnel_identity(account_id, tunnel_id, name)
        except CloudflareHTTPError as error:
            if error.http_status != 404 or any(item["tunnel_id"] == tunnel_id for item in self.tunnels(account_id)):
                raise
            return False

    def _check_tunnel_identity(self, account_id: str, tunnel_id: str, name: str) -> bool:
        result = self._managed_tunnel_details(account_id, tunnel_id)
        if result.get("name") != name:
            raise TunnelError("unsupported_remote_tunnel", "O nome do Tunnel remoto mudou na conta selecionada.")
        return not bool(result.get("deleted_at"))

    def managed_tunnel_available(self, account_id: str, tunnel_id: str) -> bool:
        """Confirma um túnel por ID no escopo da conta, sem usar seu nome como prova."""
        return not bool(self._managed_tunnel_details(account_id, tunnel_id).get("deleted_at"))

    def _managed_tunnel_details(self, account_id: str, tunnel_id: str) -> dict[str, Any]:
        result = self._call("GET", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}")
        if not isinstance(result, dict) or result.get("id") != tunnel_id or result.get("account_tag", account_id) != account_id:
            raise TunnelError("unsupported_remote_tunnel", "A identidade do Tunnel remoto mudou ou não pertence à conta selecionada.")
        deleted_at = result.get("deleted_at")
        if deleted_at not in (None, ""):
            try:
                if datetime.fromisoformat(deleted_at).tzinfo is None:
                    raise ValueError("Data sem fuso horário.")
            except (TypeError, ValueError) as error:
                raise TunnelError("invalid_response", "A Cloudflare retornou um estado de exclusão inválido para o túnel.") from error
        # A Cloudflare pode omitir config_src no registro de um túnel já excluído.
        if not deleted_at and result.get("config_src") != "cloudflare":
            raise TunnelError("unsupported_remote_tunnel", "O túnel ainda existe, mas a Cloudflare não confirmou que sua configuração é remota. Confira a origem da configuração no painel da Cloudflare.")
        return result

    def delete_managed_tunnel(self, account_id: str, tunnel_id: str) -> None:
        # Cloudflare recusa a exclusão se houver conectores ativos. Nenhuma conexão é forçada a sair.
        self._call("DELETE", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}")

    def inspect_inventory_tunnel(self, account_id: str, tunnel_id: str) -> dict[str, str]:
        """Confirma a identidade atual do túnel no inventário da conta selecionada."""
        path = f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}"
        try:
            current = self._call("GET", path)
        except CloudflareHTTPError as error:
            if error.http_status != 404:
                raise
            raise TunnelError("stale_inventory", "O túnel já não aparece na conta Cloudflare. Consulte o inventário novamente.") from error
        if (not isinstance(current, dict) or current.get("id") != tunnel_id
                or current.get("account_tag", account_id) != account_id
                or not isinstance(current.get("name"), str) or not current["name"] or current.get("deleted_at")):
            raise TunnelError("stale_inventory", "A identidade do túnel mudou na Cloudflare. Consulte o inventário novamente.")
        config_source, status = current.get("config_src"), current.get("status")
        return {"tunnel_id": tunnel_id, "name": current["name"],
                "config_src": config_source if config_source in ("local", "cloudflare") else "",
                "status": status if status in TUNNEL_STATUS else "unknown"}

    def inventory_tunnel_replicas(self, account_id: str, tunnel_id: str) -> list[dict[str, Any]]:
        """Lê as réplicas que ainda têm conexões no inventário dedicado."""
        path = f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/connections"
        connections = self._call("GET", path)
        if not isinstance(connections, list) or any(
            not isinstance(connector, dict) or not isinstance(connector.get("conns"), list)
            for connector in connections
        ):
            raise TunnelError("invalid_response", "A Cloudflare não confirmou as conexões do túnel. Consulte o inventário novamente.")
        return [connector for connector in connections if connector["conns"]]

    @staticmethod
    def replica_id(connector: dict[str, Any]) -> str | None:
        identifier = connector.get("id")
        return identifier.lower() if isinstance(identifier, str) and TUNNEL_ID.fullmatch(identifier.lower()) else None

    def inventory_tunnel_connections(self, account_id: str, tunnel_id: str) -> list[str | None]:
        """Retorna os IDs dos conectores com conexões registradas, incluindo os sem ID verificável."""
        return [self.replica_id(connector) for connector in self.inventory_tunnel_replicas(account_id, tunnel_id)]

    def cleanup_inventory_tunnel_connector(self, account_id: str, tunnel_id: str, connector_id: str) -> None:
        """Remove da Cloudflare o registro de um conector identificado no túnel."""
        if not TUNNEL_ID.fullmatch(connector_id):
            raise TunnelError("invalid_connector", "A Cloudflare não confirmou o identificador do conector.")
        path = f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/connections"
        self._call("DELETE", path + "?" + urlencode({"client_id": connector_id}))

    def assert_inventory_tunnel_disconnected(self, account_id: str, tunnel_id: str) -> None:
        if self.inventory_tunnel_connections(account_id, tunnel_id):
            raise TunnelError(
                "remote_connections_active",
                "A Cloudflare voltou a registrar conexões deste túnel. Clique em Verificar novamente para revisar os conectores.",
            )

    def delete_inventory_tunnel(self, account_id: str, tunnel_id: str, name: str, config_source: str) -> None:
        """Reconfirma a identidade e as conexões imediatamente antes da exclusão."""
        current = self.inspect_inventory_tunnel(account_id, tunnel_id)
        if current["name"] != name or (config_source and current["config_src"] != config_source):
            raise TunnelError("stale_inventory", "A identidade do túnel mudou na Cloudflare. Consulte o inventário novamente.")
        self.assert_inventory_tunnel_disconnected(account_id, tunnel_id)
        try:
            removed = self._call("DELETE", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}")
        except CloudflareHTTPError as error:
            if error.http_status in (400, 409):
                self.assert_inventory_tunnel_disconnected(account_id, tunnel_id)
            raise
        if not isinstance(removed, dict) or removed.get("id") != tunnel_id:
            raise TunnelError("invalid_response", "A Cloudflare não confirmou a exclusão do túnel. Consulte o inventário antes de tentar novamente.")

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

    def inventory_dns(self, zone_id: str, domain: str, query: str, record_type: str, page: int) -> tuple[list[dict[str, Any]], bool]:
        """Consulta os registros DNS da zona usando filtros nativos e uma página limitada."""
        filters = {"order": "name", "direction": "asc", "per_page": DNS_INVENTORY_PAGE_SIZE}
        if query:
            filters["name.contains"] = query
        if record_type:
            filters["type"] = record_type
        path = f"/zones/{zone_id}/dns_records?"
        records = self._call("GET", path + urlencode({**filters, "page": page}))
        if not isinstance(records, list) or len(records) > DNS_INVENTORY_PAGE_SIZE:
            raise TunnelError("invalid_response", "A Cloudflare não confirmou a página de registros DNS da zona.")
        projected = [_dns_inventory_record(record, domain) for record in records]
        has_next = False
        if len(projected) == DNS_INVENTORY_PAGE_SIZE and page < DNS_INVENTORY_MAX_PAGE:
            # O cliente compartilhado expõe os registros, sem os metadados de paginação.
            following = self._call("GET", path + urlencode({**filters, "page": page + 1}))
            if not isinstance(following, list):
                raise TunnelError("invalid_response", "A Cloudflare não confirmou a próxima página de registros DNS.")
            has_next = bool(following)
        return projected, has_next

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

    def exact_cname(self, definition: TunnelDefinition) -> dict[str, Any] | None:
        """Aceita para correção apenas um CNAME individual do hostname exato."""
        records = self.dns_records(definition)
        if len(records) != 1:
            return None
        record = records[0]
        if (record.get("type") != "CNAME" or record.get("name") != definition.hostname
                or not isinstance(record.get("content"), str) or not isinstance(record.get("id"), str)
                or not CF_ID.fullmatch(record["id"])):
            return None
        return record

    def replace_route_cname(self, definition: TunnelDefinition, observed: dict[str, Any], marker: str) -> dict[str, Any]:
        """Altera o destino do CNAME confirmado, preservando o ID e demais atributos DNS."""
        if self.exact_cname(definition) != observed:
            raise TunnelError("stale_repair", "O CNAME mudou após o diagnóstico. Execute o diagnóstico novamente.")
        changes = {"content": f"{definition.tunnel_id}.cfargotunnel.com", "proxied": True, "comment": marker}
        result = self._call("PATCH", f"/zones/{definition.zone_id}/dns_records/{observed['id']}", changes)
        expected = {"id": observed["id"], "managed_marker": marker}
        if dns_snapshot(result) != expected:
            raise TunnelError("remote_verification_failed", "A Cloudflare não confirmou o CNAME atualizado.")
        confirm_dns(self, definition, expected)
        return expected


def _dns_inventory_record(value: Any, domain: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TunnelError("invalid_response", "A Cloudflare retornou um registro DNS inválido.")
    name, kind = value.get("name"), value.get("type")
    if (not isinstance(name, str) or len(name) > 254 or not within_zone(name.lower().rstrip("."), domain)
            or not isinstance(kind, str) or not DNS_RECORD_TYPE.fullmatch(kind)):
        raise TunnelError("invalid_response", "A Cloudflare retornou um registro DNS sem nome ou tipo válido para a zona.")
    content, data = value.get("content"), value.get("data")
    if not isinstance(content, str) and isinstance(data, dict):
        content = json.dumps(data, ensure_ascii=False, sort_keys=True)
    ttl, proxied, priority = value.get("ttl"), value.get("proxied"), value.get("priority")
    record = {"name": name, "type": kind, "content": content[:4096] if isinstance(content, str) else "",
              "ttl": ttl if type(ttl) is int and ttl >= 1 else None,
              "proxied": proxied if type(proxied) is bool and value.get("proxiable") is not False else None}
    if type(priority) is int and priority >= 0:
        record["priority"] = priority
    return record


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
    if not ingress or not rule_matches(FALLBACK, ingress[-1]):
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
