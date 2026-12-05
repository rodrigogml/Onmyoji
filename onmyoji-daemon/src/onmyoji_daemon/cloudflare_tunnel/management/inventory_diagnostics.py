"""Consultas de dependências de um túnel antes de desconectar ou excluir."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from ipaddress import ip_address, ip_network
import re
from urllib.parse import urlencode, urlsplit

from ..client import validated_ingress
from ..exception import TunnelError
from .catalog import CF_ID, dns_name
from .health import check_http
from .remote import ManagementCloudflareClient, zone_api_token


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc).isoformat(timespec="seconds") if stamp.tzinfo else ""
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _network(value, parse):
    try:
        return str(parse(value)) if isinstance(value, str) else ""
    except ValueError:
        return ""


def _label(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", value) else ""


def _hostname(value, *, wildcard=False):
    if not isinstance(value, str):
        return ""
    prefix = "*." if wildcard and value.startswith("*.") else ""
    try:
        return prefix + dns_name(value[len(prefix):])
    except TunnelError:
        return ""


def describe_replica(connector, identifier):
    connections = [item for item in connector["conns"] if isinstance(item, dict)]
    origin_ips = {_network(item.get("origin_ip"), ip_address) for item in connections}
    centers = {_label(item.get("colo_name")) for item in connections}
    timestamps = [_timestamp(item.get("opened_at")) for item in connections]
    return {"id": identifier, "version": _label(connector.get("version")), "architecture": _label(connector.get("arch")),
            "started_at": _timestamp(connector.get("run_at")), "connections": len(connector["conns"]),
            "origin_ips": sorted(origin_ips - {""}), "colos": sorted(centers - {""}),
            "first_connection_at": min(filter(None, timestamps), default="")}


def _safe_origin(value):
    """Projeta a autoridade de destino, sem caminho, credencial ou opções TLS."""
    if re.fullmatch(r"http_status:[1-5][0-9]{2}|hello_world|socks-proxy|bastion", value):
        return value
    try:
        target = urlsplit(value)
        hostname = target.hostname
        if target.scheme in {"http", "https", "tcp", "ssh", "rdp", "smb"} and hostname:
            host = _network(hostname, ip_address) or _hostname(hostname)
            if not host and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", hostname):
                host = hostname
            if not host:
                return ""
            if ":" in host:
                host = "[" + host + "]"
            return f"{target.scheme}://{host}" + (f":{target.port}" if target.port is not None else "")
        if target.scheme in {"unix", "unix+tls"}:
            return target.scheme
    except (ValueError, TunnelError):
        pass
    return ""


def _ingress(client, base, source):
    if source == "local":
        return {"state": "local", "rules": []}
    try:
        result = client._call("GET", base + "/configurations")
        rules = validated_ingress(result.get("config") if isinstance(result, dict) else None)
    except TunnelError:
        return {"state": "unavailable", "rules": []}
    return {"state": "partial" if len(rules) > 50 else "ok", "rules": [
        {"hostname": _hostname(rule.get("hostname"), wildcard=True), "origin": _safe_origin(rule["service"]),
         "path_filtered": bool(rule.get("path"))}
        for rule in rules[:50]
    ]}


def _private_routes(client, account_id, tunnel_id):
    try:
        query = urlencode({"tunnel_id": tunnel_id, "is_deleted": "false", "per_page": 50})
        rows = client._call("GET", f"/accounts/{account_id}/teamnet/routes?{query}")
        if not isinstance(rows, list):
            raise TunnelError("invalid_response", "Resposta inválida para rotas privadas.")
    except TunnelError:
        return {"state": "unavailable", "networks": []}
    networks = {_network(item.get("network"), ip_network) for item in rows
                if isinstance(item, dict) and item.get("tunnel_id") == tunnel_id and not item.get("deleted_at")}
    return {"state": "partial" if len(rows) >= 50 else "ok", "networks": sorted(networks - {""})}


def _dns_records(client, zone_id, domain, target):
    query = urlencode({"type": "CNAME", "content.exact": target, "per_page": 50})
    rows = client._call("GET", f"/zones/{zone_id}/dns_records?{query}")
    if not isinstance(rows, list) or not all(isinstance(record, dict) for record in rows):
        raise TunnelError("invalid_response", "Resposta inválida para registros DNS.")
    result = []
    for record in rows:
        if record.get("type") != "CNAME" or str(record.get("content")).lower().rstrip(".") != target:
            continue
        hostname = _hostname(record.get("name"), wildcard=True)
        if hostname == domain or hostname.endswith("." + domain):
            result.append({"hostname": hostname, "target": target, "proxied": record.get("proxied") is True})
    return result, len(rows) >= 50


def _dns(client, root, credentials, state, account, tunnel_id, hostnames):
    account_id = account["account_id"]
    configured = {zone["zone_id"]: zone for zone in state["zones"].values()
                  if zone["account"] == account["alias"] and not zone.get("gateway_only")}
    visible = {}
    incomplete = False
    try:
        query = urlencode({"account.id": account_id, "per_page": 50})
        rows = client._call("GET", "/zones?" + query)
        if not isinstance(rows, list):
            raise TunnelError("invalid_response", "Resposta inválida para zonas.")
        incomplete = len(rows) >= 50
        for zone in rows:
            if (isinstance(zone, dict) and isinstance(zone.get("account"), dict)
                    and zone["account"].get("id") == account_id and CF_ID.fullmatch(str(zone.get("id", "")))):
                if domain := _hostname(zone.get("name")):
                    visible[zone["id"]] = domain
    except TunnelError:
        incomplete = True
    candidates = {**{key: zone["domain"] for key, zone in configured.items()}, **visible}
    incomplete |= any(not any(host == domain or host.endswith("." + domain) for domain in candidates.values())
                      for host in hostnames)
    ordered = sorted(candidates, key=lambda key: (
        not any(host == candidates[key] or host.endswith("." + candidates[key]) for host in hostnames), candidates[key]))
    target = f"{tunnel_id}.cfargotunnel.com"

    def inspect(zone_id):
        try:
            zone_client = client
            if zone_id in configured:
                token, _, _ = zone_api_token(root, credentials, configured[zone_id], account, account_token=client.token)
                zone_client = ManagementCloudflareClient(token, timeout=client.timeout)
            domain = visible[zone_id] if zone_id in visible else zone_client.zone_domain(zone_id, account_id)
            return _dns_records(zone_client, zone_id, domain, target)
        except TunnelError:
            return None

    with ThreadPoolExecutor(max_workers=4) as worker:
        findings = list(worker.map(inspect, ordered[:12]))
    complete_zones = [item for item in findings if item is not None]
    incomplete |= len(ordered) > len(findings) or len(complete_zones) != len(findings) or any(item[1] for item in complete_zones)
    records = sorted((record for item in complete_zones for record in item[0]), key=lambda record: record["hostname"])
    status = "ok" if not incomplete else "partial" if complete_zones else "unavailable"
    return {"state": status, "records": records[:50], "limited": len(records) > 50}


def _check_published_https(records):
    """Consulta a raiz pública dos primeiros hostnames com CNAME e proxy confirmados."""
    candidates = [item for item in records if item["proxied"] and not item["hostname"].startswith("*.")]

    def probe(record):
        result = check_http(f"https://{record['hostname']}", "HTTPS público", public=True, timeout=2, max_addresses=1)
        return result.get("http_status")

    with ThreadPoolExecutor(max_workers=4) as worker:
        selected = candidates[:5]
        for record, status in zip(selected, worker.map(probe, selected), strict=True):
            record["https_status"] = status


def inspect_dependencies(client, root, credentials, state, account, tunnel):
    """Devolve o que as credenciais permitem ler sem afetar a decisão de exclusão."""
    account_id, tunnel_id = account["account_id"], tunnel["tunnel_id"]
    base = f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}"
    with ThreadPoolExecutor(max_workers=2) as worker:
        private = worker.submit(_private_routes, client, account_id, tunnel_id)
        ingress = _ingress(client, base, tunnel["config_src"])
        names = [rule["hostname"] for rule in ingress["rules"] if rule["hostname"]]
        dns = _dns(client, root, credentials, state, account, tunnel_id, names)
        _check_published_https(dns["records"])
    return {"ingress": ingress, "dns": dns, "private_routes": private.result()}
