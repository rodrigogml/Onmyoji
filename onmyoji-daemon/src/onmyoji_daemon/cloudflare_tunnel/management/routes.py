"""Prévia, publicação, retirada e restauração de rotas HTTP externas."""
from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from ...mcp.credentials import KeePassCredentialResolver
from ..configuration import TunnelDefinition, write_local_json
from ..exception import TunnelError
from .catalog import CloudflareManagementCatalog, alias, dns_name, field
from .remote import FALLBACK, ManagementCloudflareClient, change_route, confirm_configuration, confirm_dns, credential_client, dns_snapshot, route_rule, rule_matches, signature, zone_api_token


PREVIEW_LIFETIME = 900


def provision_tunnel(catalog: CloudflareManagementCatalog, credentials: KeePassCredentialResolver,
                     tunnel_key: str, progress) -> tuple[dict[str, Any], int]:
    """Valida a adoção ou cria um Tunnel remoto e salva seu UUID antes de avançar."""
    state = catalog.read()
    tunnel = catalog.require_operational_tunnel(state, tunnel_key)
    account = catalog.require(state, "accounts", tunnel["account"])
    if account.get("gateway_only"):
        raise TunnelError("gateway_only", "Confirme a credencial da conta para gestão externa no catálogo.")
    account_id, name, identifier = account["account_id"], tunnel["name"], tunnel["tunnel_id"]
    catalog.assert_unreserved(account_id=account_id, tunnel_id=identifier, tunnel_name=name)
    client = credential_client(credentials, account)
    if identifier:
        progress("verificando a identidade do Tunnel remoto")
        client.check_tunnel(account_id, identifier, name)
        return tunnel, state["revision"]
    progress("verificando se o nome do Tunnel está livre")
    if client.tunnels(account_id, name=name):
        raise TunnelError("tunnel_name_conflict", "Já existe um Tunnel com esse nome. Consulte o ID e cadastre-o para adotar.")
    progress("criando Tunnel remoto e registrando sua identidade")
    with catalog.transaction(state["revision"]) as checked:
        catalog.assert_unreserved(account_id=account_id, tunnel_name=name)
        identifier = client.create(account_id, name)
        tunnel = {**tunnel, "tunnel_id": identifier}
        checked["tunnels"][tunnel_key] = tunnel
    return tunnel, state["revision"] + 1


class RouteOperations:
    """Compara as revisões locais e remotas e registra as etapas antes de escrever."""

    def __init__(self, catalog: CloudflareManagementCatalog, credentials: KeePassCredentialResolver, state_dir: Path,
                 validate_origin: Callable[[str], None]):
        self.catalog, self.credentials = catalog, credentials
        self.previews = state_dir / "previews"
        self.validate_origin = validate_origin

    def _save(self, data: dict[str, Any]) -> None:
        write_local_json(self.catalog.root, self.previews / (data["preview_id"] + ".json"), data)

    def _read(self, identifier: str) -> dict[str, Any]:
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise TunnelError("invalid_preview", "Identificador de prévia inválido.")
        try:
            data = json.loads((self.previews / (identifier + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise TunnelError("invalid_preview", "A prévia Cloudflare não está disponível.") from error
        if not isinstance(data, dict) or data.get("preview_id") != identifier or data.get("schema_version") != 1:
            raise TunnelError("invalid_preview", "A prévia Cloudflare é inválida.")
        return data

    def _resources(self, state: dict[str, Any], hostname: str, tunnel_key: str):
        tunnel = self.catalog.require_operational_tunnel(state, tunnel_key)
        host = self.catalog.require(state, "hostnames", hostname)
        zone = self.catalog.require(state, "zones", host["zone"])
        self.catalog.assert_tunnel_hostname_available(state, hostname)
        if tunnel["account"] != zone["account"]:
            raise TunnelError("zone_account_mismatch", "Zona e Tunnel precisam pertencer à mesma conta Cloudflare.")
        account = self.catalog.require(state, "accounts", tunnel["account"])
        self.catalog.assert_unreserved(hostname=hostname, account_id=account["account_id"], tunnel_id=tunnel["tunnel_id"], tunnel_name=tunnel["name"])
        if account.get("gateway_only") or zone.get("gateway_only") or host.get("reserved"):
            raise TunnelError("gateway_only", "Confirme credenciais próprias de conta e zona para publicações externas.")
        definition = TunnelDefinition(account["account_id"], zone["zone_id"], hostname, tunnel["tunnel_id"], tunnel["name"])
        return definition, account, zone

    def _clients(self, account, zone):
        tunnel_client = credential_client(self.credentials, account)
        token, source, _ = zone_api_token(self.catalog.root, self.credentials, zone, account, account_token=tunnel_client.token)
        dns_client = tunnel_client if source == "account" else ManagementCloudflareClient(token, timeout=8)
        dns_client.check_zone(zone, account["account_id"])
        return tunnel_client, dns_client

    def _inspect(self, definition, tunnel_client, dns_client):
        if definition.tunnel_id:
            tunnel_client.check_tunnel(definition.account_id, definition.tunnel_id, definition.tunnel_name)
            before_dns = dns_snapshot(dns_client.inspect_dns(definition, definition.tunnel_id))
            return tunnel_client.get_configuration(definition)["config"], before_dns
        if tunnel_client.tunnels(definition.account_id, name=definition.tunnel_name):
            raise TunnelError("tunnel_name_conflict", "Já existe um Tunnel com esse nome. Cadastre seu ID para adotar.")
        if dns_client.dns_records(definition):
            raise TunnelError("dns_conflict", "O hostname já possui DNS. Examine o registro antes de criar outro Tunnel.")
        return {"ingress": [dict(FALLBACK)]}, None

    def preview(self, params: dict[str, Any], progress) -> dict[str, Any]:
        state = self.catalog.read()
        hostname = dns_name(field(params, "hostname", 254))
        action = params.get("action", "publish")
        if action not in ("publish", "remove"):
            raise TunnelError("invalid_arguments", "A ação de rota deve ser publicar ou retirar.")
        previous = state["routes"].get(hostname)
        if action == "remove" and previous is None:
            raise TunnelError("unknown_route", "Não existe rota gerenciada para o hostname informado.")
        tunnel_key = previous["tunnel"] if action == "remove" else alias(params, "tunnel")
        if previous and previous["tunnel"] != tunnel_key:
            raise TunnelError("route_tunnel_mismatch", "Retire a rota atual antes de vincular outro Tunnel ao hostname.")
        definition, account, zone = self._resources(state, hostname, tunnel_key)
        origin_key, origin_url = (previous["origin"], previous["origin_url"]) if action == "remove" else self._origin(state, params)
        previous_rule = route_rule(hostname, previous["origin_url"]) if previous else None
        desired_rule = route_rule(hostname, origin_url) if action == "publish" else None
        progress("verificando a zona, DNS e ingress remoto")
        tunnel_client, dns_client = self._clients(account, zone)
        current, before_dns = self._inspect(definition, tunnel_client, dns_client)
        desired = change_route(current, hostname, previous_rule, desired_rule, accept_existing=action == "publish")
        existing_position = next((index for index, rule in enumerate(current["ingress"]) if rule.get("hostname") == hostname), None)
        if existing_position is not None and previous_rule is None:
            previous_rule = desired_rule
        owned = bool(previous and previous.get("dns_owned"))
        if owned and before_dns is not None and (previous["dns_record_id"] != before_dns["id"]
                                                  or previous["dns_marker"] != before_dns["managed_marker"]):
            raise TunnelError("dns_conflict", "O registro DNS mudou desde a última operação confirmada.")
        dns_action = (("reuse" if before_dns else "create") if action == "publish" else
                      "delete" if before_dns and owned else "preserve" if before_dns else "none")
        identifier = uuid4().hex
        data = {"schema_version": 1, "preview_id": identifier, "state": "prepared", "created_at": time.time(),
                "revision": state["revision"], "action": action, "hostname": hostname, "zone": zone["alias"],
                "zone_id": definition.zone_id, "account_id": definition.account_id, "tunnel_id": definition.tunnel_id,
                "tunnel": tunnel_key, "origin": origin_key, "origin_url": origin_url,
                "before_route": previous, "before_rule": previous_rule, "before_position": existing_position,
                "before_watermark": state["route_watermarks"].get(hostname),
                "after_rule": desired_rule, "before_signature": signature(current), "after_signature": signature(desired),
                "before_dns": before_dns, "dns_action": dns_action, "dns_marker": "Onmyoji-route:" + identifier}
        self._save(data)
        return {key: data[key] for key in ("preview_id", "action", "hostname", "zone", "tunnel", "tunnel_id", "origin", "origin_url", "dns_action")}

    def _origin(self, state, params):
        key = alias(params, "origin")
        origin_url = self.catalog.require(state, "origins", key)["url"]
        host = (urlsplit(origin_url).hostname or "").rstrip(".")
        if host in state["hostnames"] or host == self.catalog.gateway().get("hostname"):
            raise TunnelError("origin_loop", "O hostname da própria publicação não pode ser usado como origem.")
        self.validate_origin(origin_url)
        return key, origin_url

    def diagnose(self, hostname: str) -> dict[str, Any]:
        """Confirma que as regras e o CNAME ainda correspondem à última publicação."""
        state = self.catalog.read()
        route = self.catalog.require(state, "routes", hostname)
        definition, account, zone = self._resources(state, hostname, route["tunnel"])
        tunnel_client, dns_client = self._clients(account, zone)
        configuration, dns = self._inspect(definition, tunnel_client, dns_client)
        expected = route_rule(hostname, route["origin_url"])
        matching = [rule for rule in configuration["ingress"] if rule.get("hostname") == hostname]
        if len(matching) != 1 or not rule_matches(expected, matching[0]):
            raise TunnelError("ingress_drift", "O ingress remoto diverge da rota confirmada.")
        if dns != {"id": route["dns_record_id"], "managed_marker": route["dns_marker"]}:
            raise TunnelError("dns_drift", "O CNAME remoto diverge da rota confirmada.")
        return route

    def apply(self, identifier: str, progress) -> dict[str, Any]:
        data = self._read(identifier)
        state = self.catalog.read()
        if (data["state"] != "prepared" or not 0 <= time.time() - data["created_at"] <= PREVIEW_LIFETIME
                or state["revision"] != data["revision"]):
            raise TunnelError("stale_preview", "A prévia expirou, mudou ou já foi usada. Consulte novamente a rota.")
        if data["after_rule"] is not None:
            self.validate_origin(data["after_rule"]["service"])
        definition, account, zone = self._resources(state, data["hostname"], data["tunnel"])
        tunnel_client, dns_client = self._clients(account, zone)
        configuration, current_dns = self._inspect(definition, tunnel_client, dns_client)
        if signature(configuration) != data["before_signature"] or current_dns != data["before_dns"]:
            raise TunnelError("stale_preview", "O DNS ou ingress remoto mudou após a prévia.")
        data["state"] = "applying"
        self._save(data)
        try:
            created = not definition.tunnel_id
            if created:
                tunnel, revision = provision_tunnel(self.catalog, self.credentials, data["tunnel"], progress)
                definition = TunnelDefinition(definition.account_id, definition.zone_id, definition.hostname, tunnel["tunnel_id"], definition.tunnel_name)
                data.update(tunnel_id=tunnel["tunnel_id"], revision=revision)
                self._save(data)
            with self.catalog.transaction(data["revision"]) as checked:
                _definition, _account, _zone = self._resources(checked, data["hostname"], data["tunnel"])
                progress("confirmando o estado remoto antes da escrita")
                configuration, current_dns = self._inspect(definition, tunnel_client, dns_client)
                if created and configuration["ingress"] == [FALLBACK] and current_dns is None:
                    # A API pode incluir opções padrão após criar um túnel sem rotas.
                    desired = change_route(configuration, data["hostname"], None, data["after_rule"])
                    data.update(before_signature=signature(configuration), after_signature=signature(desired))
                    self._save(data)
                if signature(configuration) != data["before_signature"] or current_dns != data["before_dns"]:
                    raise TunnelError("stale_preview", "O DNS ou ingress remoto mudou durante a preparação da rota.")
                self._apply_changes(data, checked, definition, configuration, tunnel_client, dns_client, progress)
            data["state"] = "applied"
            self._save(data)
        except Exception:
            data["state"] = "failed"
            self._save(data)
            raise
        return {key: data[key] for key in ("preview_id", "action", "hostname", "tunnel_id", "dns_action")}

    def _apply_changes(self, data, state, definition, configuration, tunnel_client, dns_client, progress):
        desired = change_route(configuration, data["hostname"], data["before_rule"], data["after_rule"])
        if signature(desired) != data["after_signature"]:
            raise TunnelError("stale_preview", "A alteração atual não corresponde à prévia confirmada.")
        dns = data["before_dns"]
        if data["dns_action"] == "delete":
            progress("retirando o CNAME gerenciado")
            dns_client.delete_route_dns(definition, dns)
            dns = None
        if data["before_signature"] != data["after_signature"]:
            progress("aplicando o ingress do hostname")
            tunnel_client.set_configuration(definition, {"config": desired}, True)
            confirm_configuration(tunnel_client, definition, desired)
        if data["dns_action"] == "create":
            progress("criando o CNAME com proxy")
            dns = dns_client.create_route_dns(definition, data["dns_marker"])
        confirm_dns(dns_client, definition, dns)
        data["after_dns"] = dns
        self._save(data)
        state["route_watermarks"][data["hostname"]] = data["preview_id"]
        if data["action"] == "remove":
            state["routes"].pop(data["hostname"])
        else:
            existing = data["before_route"] or {}
            state["routes"][data["hostname"]] = {
                "hostname": data["hostname"], "zone": data["zone"], "tunnel": data["tunnel"],
                "origin": data["origin"], "origin_url": data["origin_url"], "dns_record_id": dns["id"],
                "dns_marker": dns["managed_marker"], "dns_owned": data["dns_action"] == "create" or existing.get("dns_owned", False),
                "preview_id": data["preview_id"],
            }

    def rollback(self, identifier: str, progress) -> dict[str, Any]:
        data = self._read(identifier)
        if data["state"] not in {"applied", "applying", "failed", "rolling_back"} or not data["tunnel_id"]:
            raise TunnelError("rollback_unavailable", "A prévia selecionada não tem alteração recuperável.")
        if data["before_rule"] is not None:
            self.validate_origin(data["before_rule"]["service"])
        with self.catalog.transaction() as state:
            definition, account, zone = self._resources(state, data["hostname"], data["tunnel"])
            if (definition.account_id, definition.zone_id, definition.tunnel_id) != (data["account_id"], data["zone_id"], data["tunnel_id"]):
                raise TunnelError("rollback_conflict", "A identidade Cloudflare da rota mudou após a operação.")
            if state["route_watermarks"].get(data["hostname"]) not in {data["before_watermark"], identifier}:
                raise TunnelError("rollback_conflict", "Uma operação posterior alterou o vínculo local do hostname.")
            tunnel_client, dns_client = self._clients(account, zone)
            configuration, dns = self._inspect(definition, tunnel_client, dns_client)
            current_signature = signature(configuration)
            if current_signature not in {data["before_signature"], data["after_signature"]}:
                raise TunnelError("rollback_conflict", "O ingress remoto foi alterado após a operação.")
            self._verify_rollback_dns(data, dns)
            data["state"] = "rolling_back"
            self._save(data)
            self._restore(data, state, definition, configuration, dns, tunnel_client, dns_client, progress)
        data["state"] = "rolled_back"
        self._save(data)
        return {"preview_id": identifier, "hostname": data["hostname"], "state": "rolled_back"}

    @staticmethod
    def _verify_rollback_dns(data, dns):
        if data["dns_action"] == "create":
            valid = dns is None or dns["managed_marker"] == data["dns_marker"] and (data.get("after_dns") in (None, dns))
        elif data["dns_action"] == "delete":
            valid = dns in (None, data["before_dns"], data.get("restored_dns")) or dns["managed_marker"] == data["dns_marker"]
        else:
            valid = dns == data["before_dns"]
        if not valid:
            raise TunnelError("rollback_conflict", "O DNS mudou após a operação. A restauração não foi aplicada.")

    def _restore(self, data, state, definition, configuration, dns, tunnel_client, dns_client, progress):
        if data["dns_action"] == "create" and dns is not None:
            progress("retirando o CNAME criado pela publicação")
            dns_client.delete_route_dns(definition, dns)
            dns = None
        if signature(configuration) != data["before_signature"]:
            progress("restaurando o ingress anterior")
            restored = change_route(configuration, data["hostname"], data["after_rule"], data["before_rule"], position=data["before_position"])
            if signature(restored) != data["before_signature"]:
                raise TunnelError("rollback_conflict", "O ingress atual não permite restaurar a prévia original.")
            tunnel_client.set_configuration(definition, {"config": restored}, True)
            confirm_configuration(tunnel_client, definition, restored)
        if data["dns_action"] == "delete" and dns is None:
            progress("restaurando o CNAME anteriormente gerenciado")
            dns = dns_client.create_route_dns(definition, data["dns_marker"])
            data["restored_dns"] = dns
            self._save(data)
        confirm_dns(dns_client, definition, dns)
        previous = data["before_route"]
        if data["before_watermark"] is None:
            state["route_watermarks"].pop(data["hostname"], None)
        else:
            state["route_watermarks"][data["hostname"]] = data["before_watermark"]
        if previous is None:
            state["routes"].pop(data["hostname"], None)
        else:
            if dns is not None:
                previous = {**previous, "dns_record_id": dns["id"], "dns_marker": dns["managed_marker"]}
            state["routes"][data["hostname"]] = previous
