from __future__ import annotations

from copy import deepcopy
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
from onmyoji_daemon.cloudflare_tunnel.installer import managed_cloudflared_removal_lock
from onmyoji_daemon.cloudflare_tunnel.management import registered
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog, cloudflare_keepass_entry_path
from onmyoji_daemon.cloudflare_tunnel.management.remote import ManagementCloudflareClient
from onmyoji_daemon.cloudflare_tunnel.management.service import CloudflareManagementService
from onmyoji_daemon.mcp.credentials import CredentialError
from onmyoji_daemon.rpc import RpcError
from onmyoji_daemon.supervisor import Supervisor


ACCOUNT, OTHER_ACCOUNT, ZONE, OTHER_ZONE = (value * 32 for value in "abcd")
GATEWAY_ID = str(UUID(int=100))
HOSTNAME = "painel.example.com"


def _save(catalog, kind, **data):
    return catalog.save(kind, {"confirm": True, **data})


def configure(catalog: CloudflareManagementCatalog) -> None:
    _save(catalog, "account", alias="empresa", account_id=ACCOUNT, credential_profile="vault", credential_entry_path="api/tunnel")
    _save(catalog, "zone", alias="main", account="empresa", zone_id=ZONE, domain="example.com", credential_profile="vault", credential_entry_path="api/dns")
    _save(catalog, "hostname", zone="main", hostname=HOSTNAME)
    _save(catalog, "origin", alias="painel-lan", url="http://192.168.10.20:8080")
    _save(catalog, "tunnel", alias="painel", account="empresa", name="akuma-painel")


class Cloudflare:
    def __init__(self, monkeypatch):
        self.tunnels = {}
        self.connections = {}
        self.configurations = {}
        self.dns = {}
        self.remote_zones = []
        self.private_routes = []
        self.dns_token = "fake-dns-token"
        self.add_dns_then_timeout = False
        self.add_ingress_then_timeout = False
        self.refuse_tunnel_delete = False
        self.null_tunnel_details = set()
        self.calls = []
        monkeypatch.setattr(ManagementCloudflareClient, "_call", lambda client, *args, **kwargs: self.request(client.token, *args, **kwargs))

    def request(self, token, method, path, body=None, **_kwargs):
        self.calls.append((token, method, path))
        parsed = urlsplit(path)
        query = parse_qs(parsed.query)
        pieces = parsed.path.split("/")[1:]
        if pieces[:1] == ["user"]:
            return {"status": "active"}
        if pieces == ["zones"]:
            assert token == "fake-tunnel-token"
            return deepcopy(self.remote_zones)
        if pieces[:4] == ["accounts", ACCOUNT, "teamnet", "routes"]:
            assert token == "fake-tunnel-token"
            return deepcopy(self.private_routes)
        if pieces[0] == "zones":
            assert token == self.dns_token or (token == "fake-tunnel-token" and any(z["id"] == pieces[1] for z in self.remote_zones))
            zone = pieces[1]
            if len(pieces) == 2:
                return {"id": zone, "name": "example.com", "account": {"id": ACCOUNT}}
            if method == "GET":
                records = [deepcopy(value) for value in self.dns.values() if not query.get("name") or value["name"] == query["name"][0]]
                if "name.contains" in query:
                    records = [record for record in records if query["name.contains"][0].lower() in record["name"].lower()]
                if "type" in query:
                    records = [record for record in records if record["type"] == query["type"][0]]
                if "content.exact" in query:
                    records = [record for record in records if record["content"].lower().rstrip(".") == query["content.exact"][0]]
                if query.get("order") == ["name"]:
                    records.sort(key=lambda record: record["name"])
                if "page" in query:
                    page, size = int(query["page"][0]), int(query["per_page"][0])
                    records = records[(page - 1) * size:page * size]
                return records
            if method == "POST":
                record = {**body, "id": "e" * 32}
                self.dns[body["name"]] = record
                if self.add_dns_then_timeout:
                    raise TunnelError("cloudflare_unavailable", "Cloudflare não informou o resultado.")
                return deepcopy(record)
            assert method in {"DELETE", "PATCH"} and len(pieces) == 4
            identifier = pieces[3]
            [(key, _)] = [(key, record) for key, record in self.dns.items() if record["id"] == identifier]
            if method == "PATCH":
                self.dns[key].update(body)
                return deepcopy(self.dns[key])
            self.dns.pop(key)
            return {"id": identifier}
        assert token == "fake-tunnel-token"
        assert pieces[:3] == ["accounts", ACCOUNT, "cfd_tunnel"]
        if len(pieces) == 3:
            if method == "POST":
                identifier = str(UUID(int=len(self.tunnels) + 1))
                tunnel = {**body, "id": identifier, "token": "do-not-store-cloudflared-token"}
                self.tunnels[identifier] = tunnel
                self.configurations[identifier] = {"ingress": [{"service": "http_status:404"}], "warp-routing": {"enabled": False}}
                return deepcopy(tunnel)
            return [item for item in self.tunnels.values() if not item.get("deleted_at")
                    and (not query.get("name") or item["name"] == query["name"][0])]
        identifier = pieces[3]
        if len(pieces) == 4:
            if method == "GET" and identifier in self.null_tunnel_details:
                return None
            if method == "DELETE":
                if self.refuse_tunnel_delete:
                    raise TunnelError("remote_connections_active", "Ainda há conexões no túnel remoto.")
                self.tunnels[identifier]["deleted_at"] = "2026-12-03T00:00:00Z"
                self.tunnels[identifier].pop("config_src", None)
            return deepcopy(self.tunnels[identifier])
        if pieces[4] == "token":
            return "do-not-store-cloudflared-token"
        if pieces[4] == "connections":
            if method == "GET":
                return deepcopy(self.connections.get(identifier, []))
            assert method == "DELETE" and set(query) == {"client_id"}
            [connector_id] = query["client_id"]
            self.connections[identifier] = [
                connector for connector in self.connections[identifier] if connector["id"] != connector_id
            ]
            return None
        assert pieces[4] == "configurations"
        if method == "PUT":
            self.configurations[identifier] = deepcopy(body["config"])
            if self.add_ingress_then_timeout and len(body["config"]["ingress"]) > 1:
                raise TunnelError("cloudflare_unavailable", "Cloudflare não informou o resultado da mudança de ingress.")
        return {"config": deepcopy(self.configurations.get(identifier, {"ingress": []}))}


@pytest.fixture
def configured(tmp_path, monkeypatch):
    credentials = Mock()
    credentials.resolve.side_effect = lambda _profile, entry, _field, **_options: (
        "fake-dns-token" if entry == "api/dns" else "fake-tunnel-token"
    )
    remote = Cloudflare(monkeypatch)
    service = CloudflareManagementService(tmp_path, credentials)
    configure(service.catalog)
    try:
        yield service, remote
    finally:
        service.close()


def wait_until(condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    pytest.fail("A condição não foi confirmada no prazo.")


def rpc(service, action, /, **params):
    return service.rpc("cloudflare-management." + action, params)


def operation(service, action, /, *, expected="succeeded", **params):
    identifier = rpc(service, action, **params)["operation_id"]
    wait_until(lambda: rpc(service, "operations.status", operation_id=identifier)["state"] in {"succeeded", "failed", "interrupted"})
    result = rpc(service, "operations.status", operation_id=identifier)
    assert result["state"] == expected, result
    return result["result"] if expected == "succeeded" else result


def test_catalog_ignores_removed_tunnel_service_configuration(tmp_path):
    catalog = CloudflareManagementCatalog(tmp_path)
    assert catalog.status()["revision"] == 0 and not catalog.path.exists()
    configure(catalog)
    legacy = catalog.root / 'configs/daemon/services/cloudflare-tunnel/tunnel.toml'
    legacy.parent.mkdir(parents=True, exist_ok=True)
    original = (f'schema_version = 1\naccount_id = "{ACCOUNT}"\nzone_id = "{ZONE}"\n'
                f'hostname = "akuma.example.com"\ntunnel_id = "{GATEWAY_ID}"\ncredential_entry_path = "private/vault/ref"\n')
    legacy.write_text(original, encoding="utf-8")

    projected = CloudflareManagementCatalog(tmp_path).status()
    assert legacy.read_text(encoding="utf-8") == original
    assert "gateway" not in projected
    for kind, values, code in [
        ("hostname", {"hostname": "host.example.org", "zone": "main"}, "zone_mismatch"),
        ("origin", {"alias": "blocked", "url": "http://169.254.169.254"}, "invalid_origin"),
        ("origin", {"alias": "blocked", "url": "https://login:secret@example.org"}, "invalid_origin"),
        ("origin", {"alias": "blocked", "url": "http://localhost:1234", "revision": 0}, "stale_config"),
    ]:
        with pytest.raises(TunnelError) as refusal:
            _save(catalog, kind, **values)
        assert refusal.value.code == code
    assert catalog.status()["revision"] == projected["revision"]


@pytest.mark.parametrize("conflict", [None, "wrong_listener", "managed_dns"])
def test_adopts_existing_web_tunnel_with_same_dns_and_no_remote_writes(configured, monkeypatch, conflict):
    from onmyoji_daemon.public_hosts.cloudflare import read_tunnel_inventory
    from onmyoji_daemon import web_panel_origin

    service, remote = configured
    hostname = "akuma.example.com"
    remote.tunnels[GATEWAY_ID] = {"id": GATEWAY_ID, "account_tag": ACCOUNT, "name": "publicado",
                                  "config_src": "cloudflare", "status": "healthy"}
    target = "https://localhost:39390" if conflict == "wrong_listener" else "https://localhost:4433"
    remote.configurations[GATEWAY_ID] = {"ingress": [{"hostname": hostname, "service": target},
                                                   {"service": "http_status:404"}]}
    remote.dns[hostname] = {"id": "d" * 32, "type": "CNAME", "name": hostname, "proxied": True,
                            "content": GATEWAY_ID + ".cfargotunnel.com",
                            "comment": "Onmyoji-route:" + "d" * 32 if conflict == "managed_dns" else ""}
    monkeypatch.setattr(web_panel_origin, "read_panel_origin",
                        lambda _root, *, verify_identity: {"url": "https://127.0.0.1:4433"})
    params = {"zone": "main", "hostname_label": "akuma", "destination_type": "instance",
              "tunnel_id": GATEWAY_ID, "revision": service.catalog.read()["revision"], "confirm": True}

    if conflict:
        with pytest.raises(TunnelError) as rejected:
            rpc(service, "adopt-registered-tunnel", **params)
        assert rejected.value.code == {"wrong_listener": "ingress_conflict", "managed_dns": "dns_conflict"}[conflict]
        assert "akuma-example-com" not in service.catalog.read()["tunnels"]
    else:
        result = rpc(service, "adopt-registered-tunnel", **params)
        entry = service.catalog.read()["tunnels"][result["alias"]]
        assert entry["tunnel_id"] == GATEWAY_ID and entry["enabled"]
        route = read_tunnel_inventory(service.catalog.root).select(result["alias"], hostname)
        assert route.points_to_web_ui and route.provisioned
        journal = service.registered._read(result["alias"])
        assert journal["publication"]["dns_id"] == remote.dns[hostname]["id"]
    assert all(method == "GET" for _token, method, _path in remote.calls)


def test_publish_edit_remove_and_rollback_only_owned_dns(configured):
    service, remote = configured
    preview = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan")
    assert preview["dns_action"] == "create" and not any(method != "GET" for _token, method, _path in remote.calls)
    result = operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True)
    tunnel_id = result["tunnel_id"]
    assert service.status()["routes"][0]["dns_record_id"] == "e" * 32
    assert remote.configurations[tunnel_id]["ingress"][0]["service"] == "http://192.168.10.20:8080"
    assert remote.dns[HOSTNAME]["content"] == f"{tunnel_id}.cfargotunnel.com"
    replay = operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True, expected="failed")
    assert replay["error_code"] == "stale_preview"
    with pytest.raises(TunnelError, match="outro alias"):
        _save(service.catalog, "origin", alias="painel-lan", url="http://192.168.10.21:8080")
    _save(service.catalog, "origin", alias="outro", url="https://portal.example.org")
    move = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="outro")
    operation(service, "apply-route", preview_id=move["preview_id"], confirm=True)
    assert remote.configurations[tunnel_id]["ingress"][0]["service"] == "https://portal.example.org"
    remove = operation(service, "preview-route", action="remove", hostname=HOSTNAME)
    operation(service, "apply-route", preview_id=remove["preview_id"], confirm=True)
    assert HOSTNAME not in remote.dns and service.status()["routes"] == []
    old = operation(service, "rollback-route", preview_id=move["preview_id"], confirm=True, expected="failed")
    assert old["error_code"] == "rollback_conflict"
    operation(service, "rollback-route", preview_id=remove["preview_id"], confirm=True)
    assert HOSTNAME in remote.dns and service.status()["routes"][0]["origin"] == "outro"
    assert all("fake-" not in path.read_text(encoding="utf-8") and "do-not-store" not in path.read_text(encoding="utf-8")
               for path in service.catalog.root.rglob("*.json"))


def test_dns_inventory_filters_paginates_and_keeps_dns_values(configured):
    service, remote = configured
    remote.dns = {f"api-{index:02}.example.com": {"name": f"api-{index:02}.example.com", "type": "A",
                                                 "content": "192.0.2.5", "ttl": 1, "proxied": True}
                  for index in range(51)}
    remote.dns["api-mail.example.com"] = {"name": "api-mail.example.com", "type": "MX",
                                         "content": "mail.example.com", "priority": 10, "proxiable": False, "ttl": 3600}
    remote.dns["_sip._tcp.example.com"] = {"name": "_sip._tcp.example.com", "type": "SRV",
                                           "data": {"port": 5060, "target": "sip.example.com"}, "ttl": 60}

    first = operation(service, "list-dns-records", zone="main", query="API-", record_type="a")
    assert first["page"] == 1 and first["has_next"] and len(first["records"]) == 50
    assert (first["zone"], first["domain"], first["account"], first["record_type"]) == ("main", "example.com", "empresa", "A")
    assert first["records"][0] == {"name": "api-00.example.com", "type": "A", "content": "192.0.2.5", "ttl": 1, "proxied": True}
    last = operation(service, "list-dns-records", zone="main", query="API-", record_type="A", page=2)
    assert not last["has_next"] and [record["name"] for record in last["records"]] == ["api-50.example.com"]

    mixed = operation(service, "list-dns-records", zone="main", query="mail")
    assert mixed["records"] == [{"name": "api-mail.example.com", "type": "MX", "content": "mail.example.com",
                                 "priority": 10, "proxied": None, "ttl": 3600}]
    [srv] = operation(service, "list-dns-records", zone="main", record_type="SRV")["records"]
    assert srv["content"] == '{"port": 5060, "target": "sip.example.com"}'
    assert all(token == "fake-dns-token" and method == "GET" for token, method, _path in remote.calls)


@pytest.mark.parametrize(("fields", "error"), [
    ({"page": True}, "invalid_dns_page"), ({"page": 10001}, "invalid_dns_page"),
    ({"record_type": "A/TXT"}, "invalid_dns_record_type"), ({"record_type": "ß"}, "invalid_dns_record_type"),
])
def test_dns_inventory_refuses_invalid_filters(configured, fields, error):
    service, remote = configured
    result = operation(service, "list-dns-records", zone="main", expected="failed", **fields)
    assert result["error_code"] == error
    assert not remote.calls


def test_tunnel_inventory_excludes_only_confirmed_remote_tunnel_and_preserves_dns(configured):
    service, remote = configured
    gateway = service.catalog.root / 'configs/daemon/services/cloudflare-tunnel/tunnel.toml'
    gateway.parent.mkdir(parents=True, exist_ok=True)
    gateway.write_text(f'schema_version = 1\naccount_id = "{ACCOUNT}"\ntunnel_id = "{GATEWAY_ID}"\n', encoding="utf-8")
    local_id, active_id, external_id = (str(UUID(int=identifier)) for identifier in (101, 102, 103))
    for identifier, name, status, source in (
        (GATEWAY_ID, "gateway", "down", "cloudflare"), (local_id, "akuma-painel", "inactive", "cloudflare"),
        (active_id, "ativo", "healthy", "cloudflare"), (external_id, "externo", "down", "local"),
    ):
        remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": name, "config_src": source,
                                      "status": status, "token": "never-return-this-token"}
    remote.dns[HOSTNAME] = {"name": HOSTNAME, "type": "CNAME", "content": f"{external_id}.cfargotunnel.com"}
    original_dns = deepcopy(remote.dns)
    account = "empresa"
    inventory = operation(service, "list-tunnels", account=account)
    assert inventory["local_links_verified"] is True
    contents = {item["tunnel_id"]: item for item in inventory["tunnels"]}
    assert "never-return-this-token" not in str(inventory)
    assert not contents[GATEWAY_ID]["reserved"] and contents[GATEWAY_ID]["delete_ticket"]
    assert contents[local_id]["local_alias"] == "painel" and contents[local_id]["delete_blocker"]
    assert contents[active_id]["status"] == "healthy" and contents[active_id]["delete_blocker"]
    assert all("delete_ticket" not in contents[key] for key in (local_id, active_id))
    selection = {"account": account, "tunnel_id": external_id, "delete_ticket": contents[external_id]["delete_ticket"]}
    with pytest.raises(TunnelError, match="Confirme"):
        rpc(service, "delete-remote-tunnel", **selection)
    wrong_target = operation(service, "delete-remote-tunnel", expected="failed", confirm=True, **(selection | {"tunnel_id": local_id}))
    assert wrong_target["error_code"] == "stale_inventory"
    removed = operation(service, "delete-remote-tunnel", confirm=True, **selection)
    assert removed == {"account": account, "tunnel_id": external_id, "name": "externo", "deleted": True}
    assert remote.dns == original_dns
    assert [path for _token, method, path in remote.calls if method == "DELETE"] == [f"/accounts/{ACCOUNT}/cfd_tunnel/{external_id}"]
    assert operation(service, "delete-remote-tunnel", expected="failed", confirm=True, **selection)["error_code"] == "stale_inventory"


@pytest.mark.parametrize(("change", "error"), [
    ("conectado", "remote_connections_active"), ("renomeado", "stale_inventory"),
    ("conta_remota", "stale_inventory"), ("adotado", "tunnel_in_use"),
])
def test_tunnel_inventory_rechecks_dependencies_and_identity_before_deleting(configured, change, error):
    service, remote = configured
    identifier = str(UUID(int=104))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare", "status": "down"}
    tunnel = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier)
    if change == "conectado":
        remote.connections[identifier] = [{"conns": [{"id": "conexao-ativa"}]}]
    elif change == "renomeado":
        remote.tunnels[identifier]["name"] = "alterado"
    elif change == "conta_remota":
        remote.tunnels[identifier]["account_tag"] = OTHER_ACCOUNT
    else:
        _save(service.catalog, "tunnel", alias="externo", account="empresa", name="EXTERNO", tunnel_id=identifier)
    failed = operation(service, "delete-remote-tunnel", account="empresa", tunnel_id=identifier,
                       delete_ticket=tunnel["delete_ticket"], confirm=True, expected="failed")
    assert failed["error_code"] == error
    assert all(method == "GET" for _token, method, _path in remote.calls)


@pytest.mark.parametrize(("status", "connections"), [
    ("unknown", []),
    ("unknown", [{"id": "conector-antigo", "conns": []}]),
    ("healthy", []),
])
def test_prepare_remote_deletion_checks_current_connections_without_a_prior_list(configured, status, connections):
    service, remote = configured
    identifier = str(UUID(int=105))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare", "status": status}
    remote.connections[identifier] = connections
    remote.dns[HOSTNAME] = {"name": HOSTNAME, "type": "CNAME", "content": f"{identifier}.cfargotunnel.com"}
    original_dns = deepcopy(remote.dns)

    target = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier)

    assert target["status"] == status
    assert target["name"] == "externo" and len(target["delete_ticket"]) == 32
    path = f"/accounts/{ACCOUNT}/cfd_tunnel/{identifier}"
    assert all(method == "GET" for _token, method, _path in remote.calls)
    assert [called for _token, _method, called in remote.calls if called in {path, path + "/connections"}] == [
        path, path + "/connections",
    ]
    assert not any(called.startswith(f"/accounts/{ACCOUNT}/cfd_tunnel?") for _token, _method, called in remote.calls)
    selection = {key: target[key] for key in ("account", "tunnel_id", "delete_ticket")}
    prepare_calls = len(remote.calls)
    removed = operation(service, "delete-remote-tunnel", confirm=True, **selection)
    assert removed["deleted"] and remote.dns == original_dns
    assert [(method, called) for _token, method, called in remote.calls[prepare_calls:]] == [
        ("GET", path), ("GET", path + "/connections"), ("DELETE", path),
    ]


@pytest.mark.parametrize(("protection", "error"), [
    ("adopted", "tunnel_in_use"),
    ("unverified_connections", "invalid_response"),
])
def test_prepare_remote_deletion_rejects_reserved_bound_or_unverified_tunnels(configured, protection, error):
    service, remote = configured
    identifier = str(UUID(int=106))
    tunnel = {"id": identifier, "account_tag": ACCOUNT, "name": "externo", "config_src": "cloudflare"}
    remote.tunnels[identifier] = tunnel
    if protection == "adopted":
        _save(service.catalog, "tunnel", alias="externo", account="empresa", name="EXTERNO", tunnel_id=identifier)
    else:
        remote.connections[identifier] = [{"id": "conector-sem-inventario"}]

    failed = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier, expected="failed")

    assert failed["error_code"] == error
    assert not service.tunnel_delete_tickets
    assert all(method == "GET" for _token, method, _path in remote.calls)


@pytest.mark.parametrize("connector_id", [None, "", "conector-inválido"])
def test_remote_deletion_blocker_does_not_offer_cleanup_when_active_connector_identity_is_unverified(configured, connector_id):
    service, remote = configured
    identifier = str(UUID(int=106))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare"}
    connector = {"conns": [{"id": "conexao-ativa"}]}
    if connector_id is not None:
        connector["id"] = connector_id
    remote.connections[identifier] = [connector]

    target = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier)

    assert target["name"] == "externo" and target["connector_count"] == 1 and target["blocked_reason"]
    assert "delete_ticket" not in target and "cleanup_ticket" not in target
    assert all(method == "GET" for _token, method, _path in remote.calls)


@pytest.mark.parametrize("action", ["prepare-delete-remote-tunnel", "inspect-remote-tunnel"])
def test_remote_tunnel_diagnosis_reports_replica_dns_ingress_and_private_routes(configured, monkeypatch, action):
    service, remote = configured
    identifier, client_id, other = (str(UUID(int=n)) for n in (120, 121, 122))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare", "status": "healthy"}
    remote.connections[identifier] = [{"id": client_id, "version": "2026.11.0", "arch": "linux_amd64",
        "run_at": "2026-11-29T17:11:35.148055Z", "token": "private-token",
        "conns": [{"origin_ip": "203.0.113.10", "colo_name": "gru13", "opened_at": "2026-12-05T15:04:00Z"},
                  {"origin_ip": "203.0.113.10", "colo_name": "gru11", "opened_at": "2026-12-05T15:03:18Z"}]}]
    remote.configurations[identifier] = {"ingress": [
        {"hostname": "public.laveli.test", "service": "https://user:private-token@localhost:39390/?token=secret"},
        {"service": "http_status:404"},
    ]}
    remote.remote_zones = [{"id": OTHER_ZONE, "name": "laveli.test", "account": {"id": ACCOUNT}}]
    target = f"{identifier}.cfargotunnel.com"
    remote.dns["public.laveli.test"] = {"name": "public.laveli.test", "type": "CNAME", "content": target, "proxied": True}
    remote.dns["other.laveli.test"] = {"name": "other.laveli.test", "type": "CNAME", "content": f"{other}.cfargotunnel.com"}
    remote.private_routes = [{"network": "10.200.0.0/24", "tunnel_id": identifier}, {"network": "10.201.0.0/24", "tunnel_id": other}]
    probe = Mock(return_value={"http_status": 404})
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.inventory_diagnostics.check_http", probe)

    result = operation(service, action, account="empresa", tunnel_id=identifier)
    report = result["diagnostics"]
    assert result["status"] == "healthy" and "delete_ticket" not in result
    assert ("cleanup_ticket" in result) == (action == "prepare-delete-remote-tunnel")
    assert bool(service.tunnel_delete_tickets) == (action == "prepare-delete-remote-tunnel")
    assert report["connection_count"] == 2 and result["connector_count"] == 1
    [replica] = report["replicas"]
    assert replica["id"] == client_id and replica["architecture"] == "linux_amd64" and replica["version"] == "2026.11.0"
    assert replica["origin_ips"] == ["203.0.113.10"] and replica["colos"] == ["gru11", "gru13"]
    assert replica["first_connection_at"] == "2026-12-05T15:03:18+00:00"
    assert report["ingress"]["rules"][0]["origin"] == "https://localhost:39390"
    assert report["dns"]["records"] == [{"hostname": "public.laveli.test", "target": target, "proxied": True, "https_status": 404}]
    probe.assert_called_once_with("https://public.laveli.test", "HTTPS público", public=True, timeout=2, max_addresses=1)
    assert report["private_routes"] == {"state": "ok", "networks": ["10.200.0.0/24"]}
    assert "private-token" not in repr(result) and "token=secret" not in repr(result)
    assert all(method == "GET" for _token, method, _path in remote.calls)


def test_inspect_remote_tunnel_does_not_offer_details_for_a_locally_managed_tunnel(configured):
    service, remote = configured
    identifier = str(UUID(int=124))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo", "config_src": "cloudflare"}
    _save(service.catalog, "tunnel", alias="externo", account="empresa", name="externo", tunnel_id=identifier)
    result = operation(service, "inspect-remote-tunnel", account="empresa", tunnel_id=identifier, expected="failed")
    assert result["error_code"] == "tunnel_in_use"
    assert not service.tunnel_delete_tickets
    assert [method for _token, method, _path in remote.calls] == ["GET"]


def test_inspect_remote_tunnel_reports_other_evidence_when_replicas_are_unavailable(configured):
    service, remote = configured
    identifier = str(UUID(int=125))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo", "config_src": "cloudflare"}
    remote.connections[identifier] = [{"id": "conector-sem-inventario"}]

    result = operation(service, "inspect-remote-tunnel", account="empresa", tunnel_id=identifier)

    assert result["connector_count"] is None
    report = result["diagnostics"]
    assert report["connection_count"] is None and report["replicas"] == []
    assert report["private_routes"] == {"state": "ok", "networks": []}
    assert not service.tunnel_delete_tickets


def test_remote_deletion_marks_optional_evidence_unavailable_when_access_is_denied(configured, monkeypatch):
    service, remote = configured
    identifier = str(UUID(int=123))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare"}
    read = remote.request

    def request(token, method, path, **kwargs):
        if "/teamnet/routes?" in path or path.startswith("/zones") or path.endswith("/configurations"):
            raise TunnelError("cloudflare_forbidden", "Escopo de leitura insuficiente.")
        return read(token, method, path, **kwargs)

    monkeypatch.setattr(remote, "request", request)
    result = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier)
    assert result["delete_ticket"]
    assert result["diagnostics"]["connection_count"] == 0
    for section in ("ingress", "dns", "private_routes"):
        assert result["diagnostics"][section]["state"] == "unavailable"
    assert all(method == "GET" for _token, method, _path in remote.calls)


def test_remote_tunnel_cleanup_limits_confirmed_disconnects_and_prepares_separate_deletion(configured):
    service, remote = configured
    identifier, other_id, client_id = (str(UUID(int=value)) for value in (109, 110, 111))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare", "status": "healthy"}
    active_connector = {"id": client_id, "conns": [{"id": "conexao-ativa"}]}
    remote.connections[identifier] = [deepcopy(active_connector)]
    remote.connections[other_id] = [deepcopy(active_connector)]
    remote.dns[HOSTNAME] = {"name": HOSTNAME, "type": "CNAME", "content": f"{identifier}.cfargotunnel.com"}
    original_dns = deepcopy(remote.dns)

    target = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier)
    assert target["name"] == "externo" and target["blocked_reason"] and target["connector_count"] == 1
    assert "delete_ticket" not in target and all(method == "GET" for _token, method, _path in remote.calls)
    selection = {key: target[key] for key in ("account", "tunnel_id", "cleanup_ticket")}
    with pytest.raises(TunnelError, match="Confirme"):
        rpc(service, "cleanup-remote-tunnel-connections", **selection)
    wrong_target = operation(service, "cleanup-remote-tunnel-connections", confirm=True, expected="failed",
                             **(selection | {"tunnel_id": other_id}))
    assert wrong_target["error_code"] == "stale_inventory"
    delete_with_cleanup_ticket = operation(service, "delete-remote-tunnel", confirm=True, expected="failed",
                                           account="empresa", tunnel_id=identifier, delete_ticket=selection["cleanup_ticket"])
    assert delete_with_cleanup_ticket["error_code"] == "stale_inventory"
    assert all(method == "GET" for _token, method, _path in remote.calls)

    ready = operation(service, "cleanup-remote-tunnel-connections", confirm=True, **selection)
    assert ready["name"] == "externo" and ready["delete_ticket"] != selection["cleanup_ticket"]
    assert not ready.get("blocked_reason")
    assert remote.connections[identifier] == [] and remote.connections[other_id] == [active_connector]
    assert not remote.tunnels[identifier].get("deleted_at") and remote.dns == original_dns
    assert operation(service, "cleanup-remote-tunnel-connections", confirm=True, expected="failed",
                     **selection)["error_code"] == "stale_inventory"
    path = f"/accounts/{ACCOUNT}/cfd_tunnel/{identifier}"
    assert [called for _token, method, called in remote.calls if method == "DELETE"] == [
        path + f"/connections?client_id={client_id}",
    ]

    removed = operation(service, "delete-remote-tunnel", account="empresa", tunnel_id=identifier,
                        delete_ticket=ready["delete_ticket"], confirm=True)
    assert removed["deleted"] and remote.dns == original_dns
    assert [called for _token, method, called in remote.calls if method == "DELETE"][-1] == path


@pytest.mark.parametrize("change", ["adotado", "novo_conector"])
def test_remote_tunnel_cleanup_retries_when_protection_or_connections_change(configured, change):
    service, remote = configured
    identifier, client_id, replacement_id = (str(UUID(int=value)) for value in (112, 113, 114))
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": "externo",
                                  "config_src": "cloudflare", "status": "healthy"}
    remote.connections[identifier] = [{"id": client_id, "conns": [{"id": "conexao-ativa"}]}]
    target = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier)
    selection = {key: target[key] for key in ("account", "tunnel_id", "cleanup_ticket")}
    if change == "adotado":
        _save(service.catalog, "tunnel", alias="externo", account="empresa", name="EXTERNO", tunnel_id=identifier)
        refused = operation(service, "cleanup-remote-tunnel-connections", confirm=True, expected="failed", **selection)
        assert refused["error_code"] == "tunnel_in_use"
    else:
        remote.connections[identifier].append({"id": replacement_id, "conns": [{"id": "conexao-nova"}]})
        rechecked = operation(service, "cleanup-remote-tunnel-connections", confirm=True, **selection)
        assert rechecked["connector_count"] == 2 and rechecked["blocked_reason"]
        assert rechecked["cleanup_ticket"] != selection["cleanup_ticket"] and "delete_ticket" not in rechecked
    assert all(method == "GET" for _token, method, _path in remote.calls)


@pytest.mark.parametrize(("claim", "protected"), [
    ("nome_sem_journal", False), ("uuid_distinto", False), ("journal_sem_uuid", True),
    ("journal_sem_uuid_com_nome_antigo", True), ("uuid_em_journal_renomeado", True),
])
def test_remote_deletion_checks_local_tunnel_uuid_and_partial_creation(configured, claim, protected):
    service, remote = configured
    local = registered_forward(service)
    alias_ = local["alias"]
    name = service.catalog.read()["tunnels"][alias_]["name"]
    identifier, other_identifier = (str(UUID(int=value)) for value in (107, 108))
    remote_name = "renomeado" if claim in ("uuid_em_journal_renomeado", "journal_sem_uuid_com_nome_antigo") else name
    remote.tunnels[identifier] = {"id": identifier, "account_tag": ACCOUNT, "name": remote_name, "config_src": "cloudflare"}
    if claim == "uuid_distinto":
        with service.catalog.transaction() as state:
            state["tunnels"][alias_]["tunnel_id"] = other_identifier
    elif claim.startswith("journal_") or claim == "uuid_em_journal_renomeado":
        recorded_name = remote_name if claim == "journal_sem_uuid_com_nome_antigo" else name
        service.registered._write({"schema_version": 1, "alias": alias_, "account_id": ACCOUNT, "name": recorded_name,
                                   "tunnel_id": identifier if claim == "uuid_em_journal_renomeado" else "",
                                   "deleting": False, "publication": None, "marker": "Onmyoji-route:" + "0" * 32})

    [row] = operation(service, "list-tunnels", account="empresa")["tunnels"]
    assert row.get("local_alias") == (alias_ if protected else None)
    target = operation(service, "prepare-delete-remote-tunnel", account="empresa", tunnel_id=identifier,
                       expected="failed" if protected else "succeeded")
    if protected:
        assert target["error_code"] == "tunnel_in_use"
    else:
        assert target["delete_ticket"]
    assert all(method == "GET" for _token, method, _path in remote.calls)


def test_local_registration_cannot_provision_a_tunnel_or_claim_its_hostname_via_legacy_actions(configured):
    service, remote = configured
    result = service.catalog.register_tunnel({"hostname_label": "painel", "zone": "main", "destination_type": "instance",
                                              "revision": service.catalog.read()["revision"], "confirm": True})
    for action in ("start-connector", "restart-connector", "stop-connector"):
        refused = operation(service, action, tunnel=result["alias"], confirm=True, expected="failed")
        assert refused["error_code"] == "tunnel_configuration_pending"
    pending = operation(service, "preview-route", hostname=HOSTNAME, tunnel=result["alias"], origin="painel-lan", expected="failed")
    assert pending["error_code"] == "tunnel_configuration_pending"
    reserved = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan", expected="failed")
    assert reserved["error_code"] == "hostname_in_use"
    service.connectors._reconcile()
    assert not remote.calls and not service.connectors.workers


def registered_forward(service, label="registro", url="http://127.0.0.1:3000", **options):
    return service.catalog.register_tunnel({"hostname_label": label, "zone": "main", "destination_type": "forward",
                                            "destination_url": url, "revision": service.catalog.read()["revision"], "confirm": True,
                                            **options})


def change_registered(service, action, tunnel, **params):
    return operation(service, action, alias=tunnel["alias"], revision=service.catalog.read()["revision"], confirm=True, **params)


@pytest.fixture
def available_connector(configured, monkeypatch):
    available = lambda _catalog: {"cloudflared_available": True, "cloudflared_resolved": "synthetic-cloudflared"}
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.executable_status", available)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.executable_status", available)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.check_http",
                        lambda _url, label, **_options: {"state": "ok", "label": label, "detail": "Resposta simulada."})
    process = Mock()
    process.status.return_value = {"running": True, "connected": True, "pid": 100, "last_error": None}
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.TunnelProcess", Mock(return_value=process))
    return (*configured, process)


def retry_registered(service, key):
    with service.registered.observation_lock:
        service.registered.observed[key].next_attempt = 0
    service.registered.wake.set()


@pytest.mark.parametrize("interval", [None, True, "2", 0, 0.4, 2.55, 1441, float("nan")])
def test_registered_tunnel_rejects_invalid_revalidation_intervals(configured, interval):
    service, remote = configured
    with pytest.raises(TunnelError) as failure:
        registered_forward(service, revalidation_interval_minutes=interval)
    assert failure.value.code == "invalid_revalidation_interval"
    assert not remote.calls


def test_registered_tunnels_schedule_independent_revalidations(available_connector, monkeypatch):
    service, remote, process = available_connector
    old = registered_forward(service, label="padrao")
    custom = registered_forward(service, label="personalizado", revalidation_interval_minutes=2.5)
    old_key, custom_key = old["alias"], custom["alias"]
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(registered, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(service.connectors, "status", lambda _key: {"connected": True})
    for tunnel in (old, custom):
        change_registered(service, "set-registered-tunnel-active", tunnel, active=True)

    state = service.catalog.read()["tunnels"]
    assert "revalidation_interval_minutes" not in state[old_key]
    baseline = {item["alias"]: item for item in service.status()["tunnels"]}
    assert baseline[old_key]["revalidation_interval_minutes"] == 1.5
    assert baseline[old_key]["revalidation_in_seconds"] == 90
    assert baseline[custom_key]["revalidation_in_seconds"] == 150
    before = [call for call in remote.calls if call[1] != "GET"]
    process.stop.reset_mock()

    change_registered(service, "update-registered-tunnel", custom, hostname_label="personalizado", zone="main",
                      destination_type="forward", destination_url="http://127.0.0.1:3000", revalidation_interval_minutes=4)
    assert 0 <= service.registered.observed[custom_key].next_attempt - clock.now <= 5
    assert service.registered.observed[old_key].next_attempt == 1090
    clock.now = 1005
    service.registered.reconcile(custom_key, automatic=True)
    assert service.registered.observed[custom_key].next_attempt == 1245
    assert service.catalog.read()["tunnels"][custom_key]["revalidation_interval_minutes"] == 4
    clock.now = 1090
    service.connectors.activated.set()
    service.registered.wake.set()
    wait_until(lambda: service.registered.observed[old_key].next_attempt == 1180)
    assert service.registered.observed[custom_key].next_attempt == 1245
    assert [call for call in remote.calls if call[1] != "GET"] == before
    process.stop.assert_not_called()


def test_registered_tunnel_reconciles_its_dns_ingress_and_connector(available_connector, monkeypatch):
    service, remote, process = available_connector
    tunnel = registered_forward(service)
    key, hostname = tunnel["alias"], tunnel["hostname"]
    rpc(service, "activate")
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    wait_until(lambda: service.connectors.status(key)["connected"])
    [identifier] = remote.tunnels
    [published, fallback] = remote.configurations[identifier]["ingress"]
    assert published["service"] == "http://127.0.0.1:3000" and fallback == {"service": "http_status:404"}
    dns = remote.dns.pop(hostname)
    remote.configurations[identifier]["ingress"] = [fallback]
    retry_registered(service, key)
    wait_until(lambda: hostname in remote.dns)
    wait_until(lambda: service.registered.observed[key].public_https_state == "ok")
    assert remote.dns[hostname] == dns and list(remote.tunnels) == [identifier]
    assert remote.configurations[identifier]["ingress"] == [published, fallback]
    observed = next(item for item in service.status()["tunnels"] if item["alias"] == key)
    assert observed["active"] and observed["operational_state"] == "active" and observed["origin_url"] == published["service"]

    unhealthy = Mock(side_effect=lambda _url, label, **options:
                     {"state": "error", "detail": "O destino respondeu HTTP 502.", "http_status": 502}
                     if options.get("public") else {"state": "ok", "label": label, "detail": "Origem disponível."})
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.check_http", unhealthy)
    service.registered.reconcile(key)
    unhealthy.assert_any_call(f"https://{hostname}", "HTTPS público", public=True, timeout=2, max_addresses=1)
    observed = next(item for item in service.status()["tunnels"] if item["alias"] == key)
    assert observed["connected"] and observed["operational_state"] == "degraded"
    assert observed["operational_error_code"] == "public_https_unhealthy"

    change_registered(service, "set-registered-tunnel-active", tunnel, active=False)
    assert not service.connectors.status(key)["running"]
    process.stop.assert_called_once()
    assert hostname not in remote.dns and remote.configurations[identifier]["ingress"] == [fallback]
    assert not remote.tunnels[identifier].get("deleted_at")


def test_502_from_refused_origin_starts_only_the_linked_service(available_connector, monkeypatch):
    service, remote, process = available_connector
    tunnel = registered_forward(service, url="http://127.0.0.1:8000")
    key = tunnel["alias"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    remote_before = [item for item in remote.calls if item[1] != "GET"]
    origin_ready = False

    def probe(_url, label, **options):
        if origin_ready:
            return {"state": "ok", "label": label, "detail": "HTTP 200.", "http_status": 200}
        if options.get("public"):
            return {"state": "error", "label": label, "detail": "HTTP 502.", "http_status": 502}
        return {"state": "error", "label": label, "error_code": "tcp_connection_refused", "detail": "Conexão recusada."}

    def start(_name):
        nonlocal origin_ready
        origin_ready = True
        return "start_requested"

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.check_http", probe)
    starter = Mock(side_effect=start)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.start_stopped_service", starter)
    rpc(service, "activate")
    wait_until(lambda: service.connectors.status(key)["connected"])
    retry_registered(service, key)
    wait_until(lambda: service.registered.observed[key].public_https_state == "error")
    status = next(item for item in service.status()["tunnels"] if item["alias"] == key)
    assert status["connected"] and status["operational_error_code"] == "origin_connection_refused"
    assert status["public_https_state"] == "error" and status["origin_health"]["error_code"] == "tcp_connection_refused"
    starter.assert_not_called()

    change_registered(service, "update-registered-tunnel", tunnel, hostname_label="registro", zone="main",
                      destination_type="forward", destination_url="http://127.0.0.1:8000",
                      origin_windows_service="LocalBackend")
    service.registered.reconcile(key)
    starter.assert_not_called()
    with service.registered.observation_lock:
        service.registered.observed[key].refused_since -= 11
    retry_registered(service, key)
    wait_until(lambda: service.registered.observed[key].public_https_state == "ok")
    starter.assert_called_once_with("LocalBackend")
    retry_registered(service, key)
    wait_until(lambda: service.registered.observed[key].public_https_state == "ok" and
               service.registered.observed[key].error is None)
    assert [item for item in remote.calls if item[1] != "GET"] == remote_before
    process.stop.assert_not_called()


@pytest.mark.parametrize("failure", ["http", "tls"])
def test_origin_http_and_tls_errors_do_not_start_services(available_connector, monkeypatch, failure):
    service, _remote, _process = available_connector
    tunnel = registered_forward(service)
    key = tunnel["alias"]
    change_registered(service, "update-registered-tunnel", tunnel, hostname_label="registro", zone="main",
                      destination_type="forward", destination_url="http://127.0.0.1:3000",
                      origin_windows_service="LocalBackend")
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    result = {"state": "error", "detail": "Falha da origem."}
    if failure == "http":
        result["http_status"] = 502
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.check_http", lambda *_args, **_options: result)
    starter = Mock()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.start_stopped_service", starter)
    service.registered.reconcile(key, automatic=True)
    assert service.registered.observed[key].error.code == "origin_http_unhealthy"
    starter.assert_not_called()


def test_registered_tunnel_recovers_after_new_ingress_was_accepted_without_response(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    remote.add_ingress_then_timeout = True
    failed = change_registered(service, "update-registered-tunnel", tunnel, expected="failed", hostname_label="alterado",
                               zone="main", destination_type="forward", destination_url="http://127.0.0.1:3001")
    assert failed["error_code"] == "cloudflare_unavailable"
    assert remote.configurations[identifier]["ingress"][0]["hostname"] == "alterado.example.com" and not remote.dns
    service.registered.reconcile(tunnel["alias"])
    saved = service.catalog.read()["tunnels"][tunnel["alias"]]
    assert saved["tunnel_id"] == identifier and not saved["configuration_pending"] and saved["enabled"]
    assert list(remote.tunnels) == [identifier] and list(remote.dns) == ["alterado.example.com"]


@pytest.mark.parametrize("response_lost", [False, True])
def test_registered_tunnel_applies_origin_scheme_change_in_place(available_connector, monkeypatch, response_lost):
    service, remote, _process = available_connector
    tunnel = registered_forward(service, url="https://127.0.0.1:3000")
    key, hostname = tunnel["alias"], tunnel["hostname"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    dns_before = deepcopy(remote.dns[hostname])
    remote.calls.clear()
    remote.add_ingress_then_timeout = response_lost
    request = remote.request

    def keep_original_ingress_on_withdrawal(token, method, path, body=None, **options):
        if method == "PUT" and path.endswith("/configurations") and len(body["config"]["ingress"]) == 1:
            return None
        return request(token, method, path, body, **options)

    monkeypatch.setattr(remote, "request", keep_original_ingress_on_withdrawal)

    result = change_registered(service, "update-registered-tunnel", tunnel,
                               expected="failed" if response_lost else "succeeded",
                               hostname_label="registro", zone="main", destination_type="forward",
                               destination_url="http://127.0.0.1:3000")

    saved = service.catalog.read()["tunnels"][key]
    assert saved["destination_url"] == "http://127.0.0.1:3000"
    if response_lost:
        assert result["error_code"] == "cloudflare_unavailable" and saved["configuration_pending"]
        service.registered.reconcile(key)
    saved = service.catalog.read()["tunnels"][key]
    assert saved["enabled"] and not saved["configuration_pending"] and saved["tunnel_id"] == identifier
    assert remote.configurations[identifier]["ingress"][0] == {
        "hostname": hostname, "service": saved["destination_url"], "originRequest": {"noTLSVerify": False},
    }
    assert remote.dns[hostname] == dns_before
    assert [(method, path) for _, method, path in remote.calls if method != "GET"] == [
        ("PUT", f"/accounts/{ACCOUNT}/cfd_tunnel/{identifier}/configurations"),
    ]


def test_registered_deactivation_retries_only_owned_dns_and_retains_requested_inactive_state(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    key, hostname = tunnel["alias"], tunnel["hostname"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    original = remote.dns[hostname]["comment"]
    remote.dns[hostname]["comment"] = "publicação de terceiro"
    failed = change_registered(service, "set-registered-tunnel-active", tunnel, active=False, expected="failed")
    assert failed["error_code"] == "dns_conflict" and not service.catalog.read()["tunnels"][key]["enabled"]
    assert hostname in remote.dns and not service.connectors.status(key)["running"]
    assert service.registered.observed[key].next_attempt > time.monotonic()
    remote.dns[hostname]["comment"] = original
    rpc(service, "activate")
    retry_registered(service, key)
    wait_until(lambda: hostname not in remote.dns)
    wait_until(lambda: service.registered._read(key)["publication"] is None)
    assert not service.catalog.read()["tunnels"][key]["enabled"] and not service.connectors.status(key)["running"]


@pytest.mark.parametrize("already_deleted", [False, True])
def test_registered_delete_retains_inactive_catalog_if_remote_refuses_then_retries_explicitly(
    available_connector, monkeypatch, already_deleted,
):
    """A retomada conclui a exclusão mesmo quando a Cloudflare omite a origem da configuração."""
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    key = tunnel["alias"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    remote.refuse_tunnel_delete = True
    failed = change_registered(service, "delete-registered-tunnel", tunnel, expected="failed")
    assert failed["error_code"] == "remote_connections_active"
    assert not service.catalog.read()["tunnels"][key]["enabled"] and service.registered._read(key)["deleting"]
    assert not remote.dns
    executable = Mock(return_value={"cloudflared_available": False})
    with monkeypatch.context() as patch:
        patch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.executable_status", executable)
        diagnostic = operation(service, "test-registered-tunnel", alias=key)
    connector = _finding(diagnostic, "Conector local")
    assert connector["detail"] == "Túnel em exclusão." and connector["next_step"] == "action"
    assert "Concluir exclusão" in connector["guidance"]
    executable.assert_not_called()
    before = list(remote.calls)
    service.registered.reconcile(key)
    assert remote.calls == before
    remote.refuse_tunnel_delete = False
    if already_deleted:
        remote.tunnels[identifier].update(account_tag=ACCOUNT, remote_config=False, deleted_at="2026-12-10T11:14:03.579930Z")
        remote.tunnels[identifier].pop("config_src")
        diagnostic = operation(service, "test-registered-tunnel", alias=key)
        ingress = _finding(diagnostic, "Ingress Cloudflare")
        assert ingress["state"] == "ok" and "Concluir exclusão" in ingress["guidance"]
    change_registered(service, "delete-registered-tunnel", tunnel)
    assert remote.tunnels[identifier]["deleted_at"] and key not in service.catalog.read()["tunnels"]
    assert service.registered._read(key) is None
    mutations = [(method, path) for _token, method, path in remote.calls[len(before):] if method != "GET"]
    assert mutations == ([] if already_deleted else [("DELETE", f"/accounts/{ACCOUNT}/cfd_tunnel/{identifier}")])


@pytest.mark.parametrize(("fields", "code"), [
    ({"account_tag": OTHER_ACCOUNT, "deleted_at": "2026-12-10T11:14:03Z"}, "unsupported_remote_tunnel"),
    ({"id": str(UUID(int=101)), "deleted_at": "2026-12-10T11:14:03Z"}, "unsupported_remote_tunnel"),
    ({"config_src": "local"}, "unsupported_remote_tunnel"),
    ({"config_src": None}, "unsupported_remote_tunnel"),
    ({"name": "outro", "config_src": "cloudflare"}, "unsupported_remote_tunnel"),
    ({"deleted_at": "false"}, "invalid_response"),
])
def test_registered_tunnel_absence_requires_valid_identity_and_deletion(fields, code, monkeypatch):
    client = ManagementCloudflareClient("fixture-token", timeout=1)
    payload = {"id": GATEWAY_ID, "account_tag": ACCOUNT, "name": "tunnel", **fields}
    remote = Mock(return_value=payload)
    monkeypatch.setattr(client, "_call", remote)
    with pytest.raises(TunnelError) as rejected:
        client.tunnel_exists(ACCOUNT, GATEWAY_ID, "tunnel")
    assert rejected.value.code == code
    remote.assert_called_once_with("GET", f"/accounts/{ACCOUNT}/cfd_tunnel/{GATEWAY_ID}")


@pytest.mark.parametrize(("url", "expected"), [("http://registro.example.com", "origin_loop"), ("http://meta.local", "invalid_origin")])
def test_registered_forward_refuses_unsafe_dns_targets_and_publication_loops(available_connector, monkeypatch, url, expected):
    service, remote, _process = available_connector
    tunnel = registered_forward(service, url=url)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.health.socket.getaddrinfo",
                        lambda *_args, **_kwargs: [(0, 0, 0, "", ("169.254.169.254", 80))])
    failed = change_registered(service, "set-registered-tunnel-active", tunnel, active=True, expected="failed")
    assert failed["error_code"] == expected and not remote.calls


def test_registered_instance_uses_the_panel_origin_and_tls_parameters(available_connector, monkeypatch):
    service, remote, _process = available_connector
    panel = {"url": "https://192.168.1.8:8443", "host_header": "192.168.1.8:8443",
             "ca_file": "C:/test-public.pem", "server_name": "akuma.local"}
    resolver = Mock(return_value=panel)
    monkeypatch.setattr("onmyoji_daemon.web_panel_origin.read_panel_origin", resolver)
    check = Mock(side_effect=lambda _url, label, **_options: {"state": "ok", "label": label})
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.check_http", check)
    tunnel = service.catalog.register_tunnel({"hostname_label": "painel-tls", "zone": "main", "destination_type": "instance",
                                              "revision": service.catalog.read()["revision"], "confirm": True})
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    assert remote.configurations[identifier]["ingress"][0] == {
        "hostname": tunnel["hostname"], "service": panel["url"],
        "originRequest": {"noTLSVerify": False, "httpHostHeader": tunnel["hostname"], "caPool": panel["ca_file"],
                          "originServerName": panel["server_name"]},
    }
    before = len([method for _token, method, _path in remote.calls if method != "GET"])
    result = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    assert result["hostname"] == tunnel["hostname"] and len(result["checks"]) == 7
    resolver.assert_called_with(service.catalog.root, verify_identity=True)
    assert _finding(result, "Origem HTTP(S)")["tls_server_name"] == "akuma.local"
    check.assert_any_call(panel["url"], "Origem HTTP(S)", ca_file=panel["ca_file"], host_header=tunnel["hostname"],
                          server_name=panel["server_name"], timeout=3)
    check.assert_any_call("https://" + tunnel["hostname"], "HTTPS público", public=True)
    check.assert_any_call("http://" + tunnel["hostname"], "HTTP público", public=True)
    assert len([method for _token, method, _path in remote.calls if method != "GET"]) == before


def test_registered_instance_validates_and_reconciles_its_previous_tls_identity(available_connector, monkeypatch):
    service, remote, _process = available_connector
    panel = {"url": "https://127.0.0.1:39393", "ca_file": "C:/test-public.pem", "server_name": "painel-tls.example.com"}
    monkeypatch.setattr("onmyoji_daemon.web_panel_origin.read_panel_origin", lambda _root, *, verify_identity: panel)
    tunnel = service.catalog.register_tunnel({"hostname_label": "painel-tls", "zone": "main", "destination_type": "instance",
                                              "revision": service.catalog.read()["revision"], "confirm": True})
    key = tunnel["alias"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    original = deepcopy(remote.configurations[identifier])
    dns = deepcopy(remote.dns)
    writes = [call for call in remote.calls if call[1] != "GET"]

    panel["server_name"] = "localhost"
    probe = registered.check_http
    mismatch = {"state": "error", "label": "Origem HTTP(S)", "error_code": "tls_name_mismatch", "detail": "Nome TLS incompatível."}
    monkeypatch.setattr(registered, "check_http", lambda _url, _label, **options: mismatch.copy() if options.get("ca_file")
                        else probe(_url, _label, **options))
    diagnostic = operation(service, "test-registered-tunnel", alias=key)
    local = _finding(diagnostic, "Origem HTTP(S)")
    assert local["error_code"] == "tls_name_mismatch" and "cobre o nome TLS" in local["guidance"]
    with pytest.raises(TunnelError) as failure:
        service.registered.reconcile(key, automatic=True)
    assert failure.value.code == "tls_name_mismatch"
    assert [call for call in remote.calls if call[1] != "GET"] == writes

    monkeypatch.setattr(registered, "check_http", probe)
    diagnostic = operation(service, "test-registered-tunnel", alias=key)
    ingress = _finding(diagnostic, "Ingress Cloudflare")
    assert ingress["state"] == "pending" and ingress["repairs"][0]["label"] == "Aplicar ingress"
    assert remote.configurations[identifier] == original

    service.registered.reconcile(key, automatic=True)
    expected = deepcopy(original)
    expected["ingress"][0]["originRequest"]["originServerName"] = "localhost"
    assert remote.configurations[identifier] == expected
    assert list(remote.tunnels) == [identifier] and remote.dns == dns
    assert [method for _token, method, _path in remote.calls if method != "GET"][len(writes):] == ["PUT"]
    verified = operation(service, "test-registered-tunnel", alias=key)
    assert _finding(verified, "Ingress Cloudflare")["state"] == "ok"


def test_registered_inactive_check_validates_zone_and_defers_public_http_probes(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    result = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    checks = {item["label"]: item["state"] for item in result["checks"]}
    assert checks["Zona Cloudflare"] == "ok" and checks["HTTP público"] == checks["HTTPS público"] == "pending"
    assert set(method for _token, method, _path in remote.calls) == {"GET"}
    for label in ("Ingress Cloudflare", "CNAME Cloudflare", "Conector local"):
        check = _finding(result, label)
        assert check["next_step"] == "action" and "Ative o túnel" in check["guidance"]
        assert "retry_in_seconds" not in check and "recheck_in_seconds" not in check
    assert "Ingress Cloudflare" in _finding(result, "HTTPS público")["guidance"]


def test_registered_diagnostic_predicts_reconciliation_of_missing_managed_ingress(available_connector):
    service, remote, _ = available_connector
    tunnel = registered_forward(service)
    service.registered.busy = lambda: True
    rpc(service, "activate")
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    remote.configurations[identifier]["ingress"].pop(0)
    remote.dns.clear()

    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])

    ingress = _finding(diagnostic, "Ingress Cloudflare")
    assert ingress["state"] == "pending" and ingress["next_step"] == "local"
    assert 0 <= ingress["retry_in_seconds"] <= 90 and "fechar esta janela" in ingress["guidance"]
    assert _finding(diagnostic, "CNAME Cloudflare")["next_step"] == "local"
    assert "Ingress Cloudflare" in _finding(diagnostic, "CNAME Cloudflare")["guidance"]


@pytest.mark.parametrize(("http_status", "next_step"), [(403, "action"), (429, "external")])
def test_registered_diagnostic_distinguishes_write_rejection_from_waiting_for_cloudflare(
    available_connector, monkeypatch, http_status, next_step,
):
    service, remote, _ = available_connector
    tunnel = registered_forward(service)
    service.registered.busy = lambda: True
    rpc(service, "activate")
    request = remote.request

    def reject_creation(token, method, path, *args, **kwargs):
        if method == "POST" and path.endswith("/cfd_tunnel"):
            raise CloudflareHTTPError(http_status, method, path, None)
        return request(token, method, path, *args, **kwargs)

    monkeypatch.setattr(remote, "request", reject_creation)
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True, expected="failed")

    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])

    assert _finding(diagnostic, "Zona Cloudflare")["state"] == "ok"
    ingress = _finding(diagnostic, "Ingress Cloudflare")
    assert ingress["next_step"] == next_step and f"HTTP {http_status}" in ingress["detail"]
    assert ("retry_in_seconds" in ingress) == (http_status == 429)
    assert _finding(diagnostic, "CNAME Cloudflare")["next_step"] == next_step


def test_registered_diagnostic_expects_public_dns_only_after_confirmed_recent_change(available_connector, monkeypatch):
    service, _remote, _process = available_connector
    tunnel = registered_forward(service)
    now = 1000.0
    monkeypatch.setattr(registered, "wall_time", lambda: now)
    probe = registered.check_http

    def missing_dns(url, label, **options):
        if options.get("public"):
            return {"state": "error", "label": label, "error_code": "dns_name_missing", "detail": "Nome sem resolução."}
        return probe(url, label, **options)

    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    connector = service.connectors.status(tunnel["alias"])
    monkeypatch.setattr(service.connectors, "status", lambda _key: {**connector, "connected": True, "running": True})
    monkeypatch.setattr(registered, "check_http", missing_dns)
    now += 60

    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    assert _finding(diagnostic, "CNAME Cloudflare")["state"] == "ok"
    for label in ("HTTP público", "HTTPS público"):
        public = _finding(diagnostic, label)
        assert public["state"] == "pending" and public["next_step"] == "external"
        assert public["recheck_in_seconds"] == 240

    now += 240
    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    public = _finding(diagnostic, "HTTPS público")
    assert public["state"] == "error" and public["next_step"] == "action"
    assert "recheck_in_seconds" not in public


def test_registered_inactive_diagnosis_identifies_missing_executable(available_connector, monkeypatch):
    service, remote, _process = available_connector
    executable = Mock(return_value={"cloudflared_available": False})
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.registered.executable_status", executable)
    tunnel = registered_forward(service)
    assert not service.catalog.read()["tunnels"][tunnel["alias"]]["enabled"]
    executable.assert_not_called()

    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    connector = _finding(diagnostic, "Conector local")
    assert connector["state"] == "error" and connector["error_code"] == "executable_missing"
    assert "Configurações > Cloudflare > Executável" in connector["guidance"]
    assert _finding(diagnostic, "Zona Cloudflare")["state"] == "ok"
    assert set(method for _token, method, _path in remote.calls) == {"GET"}
    executable.assert_called_once()


@pytest.mark.parametrize(("status", "reason"), [(401, "recusou a autenticação"), (403, "negou acesso")])
def test_registered_diagnosis_explains_rejected_zone_access(available_connector, monkeypatch, status, reason):
    service, _remote, _process = available_connector
    tunnel = registered_forward(service)
    rejected = CloudflareHTTPError(status, "GET", f"/zones/{ZONE}", {})
    monkeypatch.setattr(service.routes, "_clients", Mock(side_effect=rejected))

    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    zone = _finding(diagnostic, "Zona Cloudflare")
    assert zone["state"] == "error" and reason in zone["detail"]
    assert "API Token no KeePass" in zone["guidance"]
    assert _finding(diagnostic, "CNAME Cloudflare")["state"] == "pending"


def test_registered_check_advances_reconciliation_after_detecting_changed_ingress(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    key = tunnel["alias"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    remote.configurations[identifier]["ingress"][0]["service"] = "http://elsewhere.example.com"
    scheduled = service.registered.observed[key].next_attempt

    result = operation(service, "test-registered-tunnel", alias=key)

    checks = {item["label"]: item for item in result["checks"]}
    assert checks["Ingress Cloudflare"]["error_code"] == "ingress_conflict"
    assert service.registered.observed[key].next_attempt < scheduled
    assert remote.configurations[identifier]["ingress"][0]["service"] == "http://elsewhere.example.com"


def _finding(diagnostic, label):
    return next(check for check in diagnostic["checks"] if check["label"] == label)


def _accept_repair(service, diagnostic, label, *, expected="succeeded"):
    [action] = _finding(diagnostic, label)["repairs"]
    return operation(service, "repair-registered-tunnel", alias=diagnostic["alias"], revision=diagnostic["revision"],
                     repair_id=action["repair_id"], confirm=True, expected=expected)


def test_registered_diagnostic_repair_confirmed_ingress_keeps_remote_scope_and_one_use(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    config = remote.configurations[identifier]
    config["ingress"][0]["service"] = "http://another.example.com"
    config["ingress"][-1]["originRequest"] = {}
    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    [action] = _finding(diagnostic, "Ingress Cloudflare")["repairs"]

    with pytest.raises(TunnelError, match="Confirme"):
        rpc(service, "repair-registered-tunnel", alias=tunnel["alias"], revision=diagnostic["revision"], repair_id=action["repair_id"])
    result = _accept_repair(service, diagnostic, "Ingress Cloudflare")

    assert _finding(result, "Ingress Cloudflare")["state"] == "ok"
    assert remote.configurations[identifier]["ingress"][0]["service"] == "http://127.0.0.1:3000"
    assert remote.configurations[identifier]["ingress"][-1] == {"service": "http_status:404", "originRequest": {}}
    invalid = _accept_repair(service, diagnostic, "Ingress Cloudflare", expected="failed")
    assert invalid["error_code"] == "stale_repair"


def test_registered_diagnostic_does_not_offer_to_overwrite_shared_ingress(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    [identifier] = remote.tunnels
    remote.configurations[identifier]["ingress"].insert(0, {"hostname": "other.example.com", "service": "http://elsewhere.example.com"})

    check = _finding(operation(service, "test-registered-tunnel", alias=tunnel["alias"]), "Ingress Cloudflare")

    assert check["error_code"] == "ingress_conflict"
    assert check["guidance"] and "repairs" not in check


def test_registered_diagnostic_restores_missing_owned_cname(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    record = remote.dns.pop(tunnel["hostname"])
    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])

    repaired = _accept_repair(service, diagnostic, "CNAME Cloudflare")

    assert _finding(repaired, "CNAME Cloudflare")["state"] == "ok"
    assert remote.dns[tunnel["hostname"]] == record


@pytest.mark.parametrize("changed_after_diagnosis", [False, True])
def test_registered_diagnostic_replace_one_cname_to_known_tunnel(available_connector, changed_after_diagnosis):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    key, hostname = tunnel["alias"], tunnel["hostname"]
    previous_id = str(UUID(int=987))
    remote.tunnels[previous_id] = {"id": previous_id, "name": "apply-externally", "account_tag": ACCOUNT, "config_src": "cloudflare"}
    record = {"id": "f" * 32, "name": hostname, "type": "CNAME", "content": previous_id + ".cfargotunnel.com",
              "proxied": True, "ttl": 1, "tags": ["owner:custom"]}
    remote.dns[hostname] = record
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True, expected="failed")
    diagnostic = operation(service, "test-registered-tunnel", alias=key)
    assert _finding(diagnostic, "CNAME Cloudflare")["error_code"] == "dns_conflict"
    if changed_after_diagnosis:
        remote.dns[hostname]["tags"] = ["owner:changed"]
        failed = _accept_repair(service, diagnostic, "CNAME Cloudflare", expected="failed")
        assert failed["error_code"] == "stale_repair"
        assert remote.dns[hostname]["content"] == previous_id + ".cfargotunnel.com"
        assert list(remote.tunnels) == [previous_id]
        return

    repaired = _accept_repair(service, diagnostic, "CNAME Cloudflare")

    identifier = service.catalog.read()["tunnels"][key]["tunnel_id"]
    assert _finding(repaired, "CNAME Cloudflare")["state"] == "ok"
    assert remote.dns[hostname]["content"] == identifier + ".cfargotunnel.com"
    assert remote.dns[hostname]["id"] == "f" * 32 and remote.dns[hostname]["tags"] == ["owner:custom"]
    assert not remote.tunnels[previous_id].get("deleted_at")
    assert not any(method == "DELETE" for _token, method, _path in remote.calls)


def test_registered_diagnostic_new_name_preserves_conflicting_tunnel(available_connector):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    previous_id = str(UUID(int=987))
    remote.tunnels[previous_id] = {"id": previous_id, "name": tunnel["alias"], "config_src": "cloudflare"}
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True, expected="failed")

    diagnostic = operation(service, "test-registered-tunnel", alias=tunnel["alias"])
    result = _accept_repair(service, diagnostic, "Ingress Cloudflare")

    assert _finding(result, "Ingress Cloudflare")["state"] == "ok"
    assert remote.tunnels[previous_id]["name"] == tunnel["alias"]
    assert service.catalog.read()["tunnels"][tunnel["alias"]]["name"] != tunnel["alias"]
    assert len(remote.tunnels) == 2


@pytest.mark.parametrize("null_details", [False, True])
def test_registered_diagnostic_refuses_cname_without_confirmed_same_account(available_connector, null_details):
    service, remote, _process = available_connector
    tunnel = registered_forward(service)
    hostname = tunnel["hostname"]
    previous_id = str(UUID(int=987))
    remote.tunnels[previous_id] = {"id": previous_id, "name": "external", "account_tag": OTHER_ACCOUNT, "config_src": "cloudflare"}
    if null_details:
        remote.null_tunnel_details.add(previous_id)
    remote.dns[hostname] = {"id": "f" * 32, "name": hostname, "type": "CNAME", "proxied": True,
                            "content": previous_id + ".cfargotunnel.com"}
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True, expected="failed")

    check = _finding(operation(service, "test-registered-tunnel", alias=tunnel["alias"]), "CNAME Cloudflare")

    assert check["error_code"] == "dns_conflict"
    assert check["guidance"] and "repairs" not in check


def test_registered_diagnostic_restarts_only_supervised_connector(available_connector):
    service, remote, process = available_connector
    tunnel = registered_forward(service)
    key = tunnel["alias"]
    process.status.return_value = {"running": True, "connected": False, "pid": 100, "last_error": "Falha de transporte"}
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    rpc(service, "activate")
    wait_until(lambda: service.connectors.status(key)["last_error"] == "Falha de transporte")
    diagnostic = operation(service, "test-registered-tunnel", alias=key)
    before_writes = [call for call in remote.calls if call[1] != "GET"]

    _accept_repair(service, diagnostic, "Conector local")
    wait_until(lambda: process.start.call_count >= 2)

    process.stop.assert_called_once()
    assert [call for call in remote.calls if call[1] != "GET"] == before_writes


@pytest.mark.parametrize("legacy", [False, True])
def test_diagnose_and_publish_dns_with_the_linked_account_token(configured, legacy):
    service, remote = configured
    default_path = cloudflare_keepass_entry_path(service.catalog.root, "Zona", "example.com")
    reference = ({"credential_profile": "vault", "credential_entry_path": default_path} if legacy
                 else {"credential_source": "account"})
    _save(service.catalog, "zone", alias="main", account="empresa", zone_id=ZONE, domain="example.com", **reference)
    remote.dns_token = "fake-tunnel-token"

    def resolve(profile, path, field, *, diagnose_missing_entry=False):
        assert (profile, field) == ("vault", "password")
        if path == default_path:
            assert legacy and diagnose_missing_entry
            raise CredentialError("entry_not_found", "Entrada legada ausente.")
        assert path == "api/tunnel"
        return "fake-tunnel-token"

    service.credentials.resolve.side_effect = resolve
    diagnosis = operation(service, "diagnose", zone="main")
    zone_check = next(check for check in diagnosis["checks"] if check["label"] == "Zona main")
    assert zone_check["state"] == "ok" and zone_check["credential_source"] == "account"
    assert zone_check["credential_fallback"] is legacy

    preview = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan")
    operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True)
    assert ("fake-tunnel-token", "POST", f"/zones/{ZONE}/dns_records") in remote.calls
    assert remote.dns[HOSTNAME]["type"] == "CNAME"


def test_partial_dns_write_can_be_recovered_without_deleting_foreign_record(configured):
    service, remote = configured
    preview = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan")
    remote.add_dns_then_timeout = True
    failed = operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True, expected="failed")
    assert failed["error_code"] == "cloudflare_unavailable" and not service.status()["routes"]
    original_comment = remote.dns[HOSTNAME]["comment"]
    remote.dns[HOSTNAME]["comment"] = "someone else's record"
    failure = operation(service, "rollback-route", preview_id=preview["preview_id"], confirm=True, expected="failed")
    assert failure["error_code"] == "rollback_conflict" and HOSTNAME in remote.dns
    remote.dns[HOSTNAME]["comment"] = original_comment
    operation(service, "rollback-route", preview_id=preview["preview_id"], confirm=True)
    assert HOSTNAME not in remote.dns
    [config] = remote.configurations.values()
    assert config["ingress"] == [{"service": "http_status:404"}]


def test_zone_account_conflict_and_out_of_date_remote_preview_do_not_write(configured):
    service, remote = configured
    _save(service.catalog, "account", alias="outra", account_id=OTHER_ACCOUNT, credential_profile="vault", credential_entry_path="api/tunnel")
    _save(service.catalog, "zone", alias="other", account="outra", zone_id=OTHER_ZONE, domain="example.org", credential_profile="vault", credential_entry_path="api/dns")
    _save(service.catalog, "hostname", zone="other", hostname="web.example.org")
    result = operation(service, "preview-route", hostname="web.example.org", tunnel="painel", origin="painel-lan", expected="failed")
    assert result["error_code"] == "zone_account_mismatch" and remote.calls == []
    preview = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan")
    remote.dns[HOSTNAME] = {"type": "A", "content": "192.0.2.1", "id": "e" * 32, "name": HOSTNAME}
    result = operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True, expected="failed")
    assert result["error_code"] == "dns_conflict"
    assert not any(method != "GET" for _token, method, _path in remote.calls)


def test_route_apply_distinguishes_confirmed_configuration_from_transport(configured):
    service, _remote = configured
    preview = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan")
    result = operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True)
    assert result["verification"] == {"ingress": "confirmed", "dns": "confirmed", "connector_connected": False,
                                      "origin": "pending", "public_https": "pending"}


def test_supervisor_starts_management_with_private_activation_and_no_gateway(tmp_path):
    catalog = CloudflareManagementCatalog(tmp_path)
    _save(catalog, "origin", alias="local", url="http://localhost:10000")
    supervisor = Supervisor(tmp_path)
    try:
        assert supervisor._cloudflare_origin_ports() == {10000}
        started = supervisor.start("cloudflare-management")
        assert started["state"] == "running", started
        status = supervisor.handle("cloudflare-management.status", {})
        assert status["activated"] and status["tunnels"] == []
        assert supervisor.status("gateway")["state"] == supervisor.status("mini-apps")["state"] == "stopped"
        with pytest.raises(RpcError) as internal:
            supervisor.handle("cloudflare-management.activate", {"administrative_ports": []})
        assert internal.value.code == "internal_operation"
    finally:
        supervisor.stop("cloudflare-management")
        supervisor.rpc.close()


def test_connectors_start_after_activation_keep_independent_state_and_mark_binary_change(configured, monkeypatch, tmp_path):
    service, remote = configured
    processes = []

    class FakeProcess:
        def __init__(self, executable, token):
            assert token == "do-not-store-cloudflared-token"
            self.executable, self.running = executable, False
            processes.append(self)

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

        def status(self):
            return {"running": self.running, "connected": self.running}

    first, second = str(tmp_path / "first-cloudflared"), str(tmp_path / "second-cloudflared")
    binary = [first]
    for module in ("service", "connectors"):
        monkeypatch.setattr(f"onmyoji_daemon.cloudflare_tunnel.management.{module}.executable_status",
                            lambda _catalog: {"cloudflared_executable": "cloudflared", "cloudflared_resolved": binary[0],
                                              "cloudflared_available": True, "managed_version": ""})
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.TunnelProcess", FakeProcess)
    _save(service.catalog, "tunnel", alias="outro", account="empresa", name="akuma-outro")
    operation(service, "start-connector", tunnel="painel", confirm=True)
    operation(service, "start-connector", tunnel="outro", confirm=True)
    assert processes == [] and len(remote.tunnels) == 2
    rpc(service, "activate", administrative_ports=[39390])
    wait_until(lambda: len(processes) == 2 and all(item["connected"] for item in service.status()["tunnels"]))
    binary[0] = second
    wait_until(lambda: all(item["restart_pending"] and item["executable"] == first for item in service.status()["tunnels"]))
    operation(service, "restart-connector", tunnel="painel", confirm=True)
    wait_until(lambda: len(processes) == 3 and service.connectors.status("painel")["connected"])
    assert service.connectors.status("outro")["executable"] == first
    assert service.connectors.status("painel")["executable"] == second

    with managed_cloudflared_removal_lock(tmp_path):
        assert rpc(service, "release-executable", executable=first, confirm=True) == {"released": True}
        assert not service.connectors.status("outro")["running"]
        assert service.connectors.status("painel")["running"]
        assert service.catalog.read()["tunnels"]["outro"]["enabled"]
    wait_until(lambda: service.connectors.status("outro")["connected"])
    assert service.connectors.status("outro")["executable"] == second

    operation(service, "stop-connector", tunnel="outro", confirm=True)
    assert not service.connectors.status("outro")["running"] and service.connectors.status("painel")["running"]
    assert not service.catalog.read()["tunnels"]["outro"]["enabled"]


def test_panel_connector_recovers_after_sustained_readiness_loss_without_republishing(available_connector, monkeypatch):
    service, remote, first = available_connector
    other = Mock()
    other.status.return_value = {"running": True, "connected": True, "pid": 101}
    reused = Mock()
    reused.status.return_value = {"running": True, "connected": False, "pid": 102}
    recovered = Mock()
    recovered.status.return_value = {"running": True, "connected": True, "pid": 103}
    launcher = Mock(side_effect=[first, other, reused, recovered])
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.TunnelProcess", launcher)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.service.executable_status",
                        lambda _catalog: {"cloudflared_available": True, "cloudflared_resolved": "synthetic-cloudflared"})
    monkeypatch.setattr("onmyoji_daemon.web_panel_origin.read_panel_origin",
                        lambda _root, *, verify_identity: {"url": "https://127.0.0.1:8443", "server_name": "akuma.local"})
    tunnel = service.catalog.register_tunnel({"hostname_label": "painel-tls", "zone": "main", "destination_type": "instance",
                                              "revision": service.catalog.read()["revision"], "confirm": True})
    key = tunnel["alias"]
    change_registered(service, "set-registered-tunnel-active", tunnel, active=True)
    rpc(service, "activate", administrative_ports=[39390])
    wait_until(lambda: service.connectors.status(key)["connected"])
    operation(service, "start-connector", tunnel="painel", confirm=True)
    wait_until(lambda: service.connectors.status("painel")["connected"])
    identifier = service.catalog.read()["tunnels"][key]["tunnel_id"]
    writes = [call for call in remote.calls if call[1] != "GET"]

    first.status.return_value = {"running": True, "connected": False, "pid": 100}
    wait_until(lambda: not service.connectors.status(key)["connected"])
    first.status.return_value = {"running": True, "connected": True, "pid": 100}
    wait_until(lambda: service.connectors.status(key)["connected"])
    first.stop.assert_not_called()
    assert launcher.call_count == 2

    with service.connectors.lock:
        recovery = service.connectors.workers[key].recovery
        recovery.grace_seconds = 0
    first.status.return_value = {"running": True, "connected": False, "pid": 100}
    wait_until(lambda: service.connectors.status(key).get("error_code") == "connector_unready")
    assert service.connectors.status(key)["running"]
    assert service.connectors.status(key)["recovery"]["retry_in_seconds"] > 0
    first.stop.assert_not_called()
    with service.connectors.lock:
        recovery.next_attempt_at = 0
    service.connectors.wake.set()

    wait_until(lambda: service.connectors.status(key).get("pid") == 102)
    first.stop.assert_called_once()
    assert sum(path.endswith(f"/{identifier}/token") for _, _, path in remote.calls) == 1
    wait_until(lambda: service.connectors.status(key).get("error_code") == "connector_unready")
    with service.connectors.lock:
        recovery.next_attempt_at = 0
    service.connectors.wake.set()

    wait_until(lambda: service.connectors.status(key).get("pid") == 103 and service.connectors.status(key)["connected"])
    reused.stop.assert_called_once()
    recovered.stop.assert_not_called()
    other.stop.assert_not_called()
    assert service.connectors.status("painel")["pid"] == 101
    assert sum(path.endswith(f"/{identifier}/token") for _, _, path in remote.calls) == 2
    assert [call for call in remote.calls if call[1] != "GET"] == writes


def test_disabling_connector_during_token_lookup_prevents_a_late_launch(available_connector, monkeypatch):
    service, _remote, process = available_connector
    requested = threading.Event()
    release_request = threading.Event()

    def fetch_token(_account, _tunnel):
        requested.set()
        assert release_request.wait(5)
        return "simulated-connector-token"

    client = Mock()
    client.tunnel_token.side_effect = fetch_token
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.credential_client",
                        lambda _credentials, _account: client)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.service.executable_status",
                        lambda _catalog: {"cloudflared_available": True, "cloudflared_resolved": "synthetic-cloudflared"})
    operation(service, "start-connector", tunnel="painel", confirm=True)
    rpc(service, "activate", administrative_ports=[39390])
    try:
        assert requested.wait(5)
        with service.connectors.lock:
            pending = service.connectors.workers["painel"]
        operation(service, "stop-connector", tunnel="painel", confirm=True)
    finally:
        release_request.set()
    wait_until(lambda: not pending.launching)
    process.start.assert_not_called()
    assert not service.connectors.status("painel")["running"]
    assert not service.catalog.read()["tunnels"]["painel"]["enabled"]


def test_connector_recovers_natively_while_fresh_token_is_requested(available_connector, monkeypatch):
    service, _remote, process = available_connector
    requested = threading.Event()
    release_request = threading.Event()

    def fetch_token(_account, _tunnel):
        requested.set()
        assert release_request.wait(5)
        return "simulated-fresh-token"

    client = Mock()
    client.tunnel_token.side_effect = fetch_token
    launcher = Mock(return_value=process)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.TunnelProcess", launcher)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.service.executable_status",
                        lambda _catalog: {"cloudflared_available": True, "cloudflared_resolved": "synthetic-cloudflared"})
    operation(service, "start-connector", tunnel="painel", confirm=True)
    rpc(service, "activate", administrative_ports=[39390])
    wait_until(lambda: service.connectors.status("painel")["connected"])

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.connectors.credential_client",
                        lambda _credentials, _account: client)
    process.status.return_value = {"running": True, "connected": False, "pid": 100}
    with service.connectors.lock:
        item = service.connectors.workers["painel"]
        item.token_reused = True
        item.recovery.grace_seconds = 0
    wait_until(lambda: service.connectors.status("painel").get("error_code") == "connector_unready")
    with service.connectors.lock:
        item.recovery.next_attempt_at = 0
    service.connectors.wake.set()
    try:
        assert requested.wait(5)
        process.stop.assert_not_called()
        process.status.return_value = {"running": True, "connected": True, "pid": 100}
    finally:
        release_request.set()
    wait_until(lambda: not item.launching and service.connectors.status("painel")["connected"])
    process.stop.assert_not_called()
    assert launcher.call_count == 1
