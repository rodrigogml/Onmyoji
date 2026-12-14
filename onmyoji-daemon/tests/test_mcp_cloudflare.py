"""Contrato MCP no catálogo Cloudflare e transporte DNS."""
from __future__ import annotations

from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.cloudflare_tunnel.management.service import CloudflareManagementService
from onmyoji_daemon.cloudflare_tunnel.web import CloudflareWebSetup
from onmyoji_daemon.mcp.cloudflare.tools import CloudflareToolRegistry


PUBLIC_ID = "a" * 32
PRIVATE_ID = "b" * 32
RECORD_ID = "c" * 32
MANAGED_ID = "d" * 32


@pytest.fixture
def catalog(tmp_path):
    catalog = CloudflareManagementCatalog(tmp_path)
    for account, account_id in (("principal", "1" * 32), ("privada", "2" * 32)):
        catalog.save("account", {"alias": account, "account_id": account_id, "credential_profile": "cofre",
                                 "credential_entry_path": f"Contas/{account}", "confirm": True})
    for zone, account, zone_id in (("publica", "principal", PUBLIC_ID), ("interna", "principal", PRIVATE_ID),
                                    ("privada", "privada", "3" * 32)):
        data = {"alias": zone, "account": account, "zone_id": zone_id, "domain": f"{zone}.example",
                "credential_source": "account", "confirm": True}
        if zone == "publica":
            data.update(credential_source="zone", credential_profile="cofre", credential_entry_path="Zonas/Publica")
        catalog.save("zone", data)
    return catalog


def publish(catalog, accounts=("principal",), zones=("publica",)):
    catalog.save_mcp_scope(list(accounts), list(zones), catalog.read()["revision"])


def test_tools_are_opt_in_and_use_the_current_scope(catalog):
    registry = CloudflareToolRegistry(catalog.root)
    assert registry.definitions() == []
    publish(catalog, zones=())
    assert {tool["name"] for tool in registry.definitions()} == {
        "cloudflare.status", "cloudflare.list_tunnels", "cloudflare.operation_status",
    }

    publish(catalog)
    tools = {tool["name"]: tool["input_schema"] for tool in registry.definitions()}
    assert len(tools) == 14
    assert tools["cloudflare.get_zone"]["properties"]["zone"]["enum"] == ["publica"]
    assert tools["cloudflare.list_tunnels"]["properties"]["account"]["enum"] == ["principal"]
    assert registry.call("cloudflare.list_zones", {}) == {"data": [
        {"alias": "publica", "domain": "publica.example", "account": "principal", "zone_id": PUBLIC_ID},
    ]}
    for name, arguments in (
        ("cloudflare.get_zone", {"zone": "interna"}),
        ("cloudflare.list_tunnels", {"account": "privada"}),
        ("cloudflare.list_zones", {"account": "privada"}),
    ):
        with pytest.raises(TunnelError) as denied:
            registry.call(name, arguments)
        assert denied.value.code == "mcp_resource_unavailable"

    publish(catalog, accounts=(), zones=())
    with pytest.raises(TunnelError, match="indisponível"):
        registry.call("cloudflare.get_zone", {"zone": "publica"})


def test_mcp_scope_save_is_revisioned_and_requires_the_zone_account(catalog):
    setup = CloudflareWebSetup(catalog.root)
    revision = catalog.read()["revision"]
    payload = {"accounts": ["principal"], "zones": ["privada"], "revision": revision, "confirm": True}
    with pytest.raises(TunnelError) as invalid:
        setup.perform("save_mcp_scope", payload)
    assert invalid.value.code == "mcp_account_required"
    assert catalog.status()["mcp"] == {"accounts": [], "zones": []}

    payload["zones"] = ["publica"]
    assert setup.perform("save_mcp_scope", payload) == {"saved": True}
    assert catalog.status()["mcp"] == {"accounts": ["principal"], "zones": ["publica"]}
    with pytest.raises(TunnelError) as stale:
        setup.perform("save_mcp_scope", {**payload, "zones": []})
    assert stale.value.code == "stale_config"
    assert catalog.status()["mcp"]["zones"] == ["publica"]


def test_editing_or_recreating_a_zone_needs_a_new_selection(catalog):
    publish(catalog, zones=("publica", "interna"))
    catalog.save("zone", {"alias": "publica", "account": "principal", "zone_id": "e" * 32,
                          "domain": "new.example", "credential_source": "account", "confirm": True})
    catalog.delete_zone("interna", catalog.read()["revision"])
    catalog.save("zone", {"alias": "interna", "account": "principal", "zone_id": PRIVATE_ID,
                          "domain": "interna.example", "credential_source": "account", "confirm": True})

    assert catalog.status()["mcp"] == {"accounts": ["principal"], "zones": []}


@pytest.fixture
def api(monkeypatch):
    requests, resolved = [], []

    def resolve(*args):
        resolved.append(args)
        return "test-token"

    def open_request(request, timeout):
        requests.append(request)
        path = request.full_url.split("?")[0]
        if path.endswith("/export"):
            return BytesIO(b"test.example. 300 IN A 192.0.2.3\n")
        result = {"name": "regular.publica.example"}
        return BytesIO(json.dumps({"success": True, "result": result}).encode())

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.dns.KeePassCredentialResolver",
                        lambda _root: SimpleNamespace(resolve=resolve))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.client.urllib.request.urlopen", open_request)
    return requests, resolved


@pytest.mark.parametrize(("operation", "method", "suffix", "arguments"), [
    ("get_zone", "GET", "", {}),
    ("list_dns_records", "GET", "/dns_records?type=TXT", {"query": {"type": "TXT"}}),
    ("get_dns_record", "GET", f"/dns_records/{RECORD_ID}", {"record_id": RECORD_ID}),
    ("create_dns_record", "POST", "/dns_records", {"body": {"name": "record"}, "confirm": True}),
    ("update_dns_record", "PATCH", f"/dns_records/{RECORD_ID}", {"record_id": RECORD_ID, "body": {"ttl": 300}, "confirm": True}),
    ("replace_dns_record", "PUT", f"/dns_records/{RECORD_ID}", {"record_id": RECORD_ID, "body": {"name": "record"}, "confirm": True}),
    ("delete_dns_record", "DELETE", f"/dns_records/{RECORD_ID}", {"record_id": RECORD_ID, "confirm": True}),
    ("get_dns_usage", "GET", "/dns_records/usage", {}),
])
def test_dns_operations_use_catalog_credential(catalog, api, operation, method, suffix, arguments):
    publish(catalog)
    registry = CloudflareToolRegistry(catalog.root)
    assert registry.call(f"cloudflare.{operation}", {"zone": "publica", **arguments}) == {"data": {"name": "regular.publica.example"}}
    requests, resolved = api
    assert resolved == [("cofre", "Zonas/Publica", "password")]
    request, = requests
    assert request.full_url == f"https://api.cloudflare.com/client/v4/zones/{PUBLIC_ID}{suffix}"
    assert request.get_method() == method
    assert request.get_header("Authorization") == "Bearer test-token"


def test_bind_formats_and_account_credential(catalog, api):
    publish(catalog, zones=("interna",))
    registry = CloudflareToolRegistry(catalog.root)
    text = registry.call("cloudflare.export_dns_records", {"zone": "interna"})["data"]
    assert text == "test.example. 300 IN A 192.0.2.3\n"
    registry.call("cloudflare.import_dns_records", {"zone": "interna", "confirm": True, "body": {"file": text, "proxied": True}})
    (exported, imported), resolved = api
    assert exported.get_header("Accept") == "text/plain"
    assert imported.get_header("Content-type").startswith("multipart/form-data; boundary=")
    assert b'name="file"; filename="zone.txt"' in imported.data
    assert text.encode() in imported.data
    assert b'name="proxied"\r\n\r\ntrue\r\n' in imported.data
    assert resolved == [("cofre", "Contas/principal", "password")] * 2


def test_dns_writes_only_change_records_outside_managed_publications(catalog, api):
    publish(catalog)
    with catalog.transaction() as state:
        state["tunnels"]["managed"] = {"zone": "publica", "hostname": "tunnel.publica.example", "dns_record_id": MANAGED_ID}
    registry = CloudflareToolRegistry(catalog.root)
    for operation, arguments, code in (
        ("create_dns_record", {"body": {"name": "regular"}, "confirm": False}, "confirmation_required"),
        ("create_dns_record", {"body": {"name": "tunnel"}, "confirm": True}, "managed_dns_record"),
        ("update_dns_record", {"record_id": MANAGED_ID, "body": {"ttl": 10}, "confirm": True}, "managed_dns_record"),
        ("import_dns_records", {"body": {"file": "text"}, "confirm": True}, "managed_dns_import"),
        ("delete_dns_record", {"record_id": "../zones", "confirm": True}, "invalid_identifier"),
    ):
        with pytest.raises(TunnelError) as rejected:
            registry.call(f"cloudflare.{operation}", {"zone": "publica", **arguments})
        assert rejected.value.code == code
    assert not api[0]

    registry.call("cloudflare.delete_dns_record", {"zone": "publica", "record_id": RECORD_ID, "confirm": True})
    assert [request.get_method() for request in api[0]] == ["GET", "DELETE"]


def test_tunnel_operations_use_only_published_accounts_and_hide_admin_operations(catalog, monkeypatch):
    publish(catalog)
    service = CloudflareManagementService(catalog.root)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.service.credential_client", lambda *_: SimpleNamespace(
        tunnels=lambda account_id, **_kwargs: [{"account": account_id, "name": "tunnel"}],
    ))
    prefix = "cloudflare-management."
    try:
        status = service.rpc(prefix + "mcp.status", {})
        assert status["accounts"] == [{"alias": "principal", "account_id": "1" * 32}]
        assert [zone["alias"] for zone in status["zones"]] == ["publica"]
        assert "credential_entry_path" not in str(status)
        with pytest.raises(TunnelError, match="não está disponível"):
            service.rpc(prefix + "mcp.list-tunnels", {"account": "privada"})

        admin = service.operations.start("diagnose", lambda _: {"private": "result"})
        service.operations.worker.join(5)
        with pytest.raises(TunnelError, match="indisponível"):
            service.rpc(prefix + "mcp.operation-status", {"operation_id": admin["operation_id"]})

        queued = service.rpc(prefix + "mcp.list-tunnels", {"account": "principal"})
        service.operations.worker.join(5)
        params = {"operation_id": queued["operation_id"]}
        result = service.rpc(prefix + "mcp.operation-status", params)
        assert result["result"] == {"account": "principal", "tunnels": [{"account": "1" * 32, "name": "tunnel"}]}
        assert "scope" not in queued and "scope" not in result

        publish(catalog, accounts=("privada",), zones=())
        with pytest.raises(TunnelError, match="indisponível"):
            service.rpc(prefix + "mcp.operation-status", params)
    finally:
        service.close()
