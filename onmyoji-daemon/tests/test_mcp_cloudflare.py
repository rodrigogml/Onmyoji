from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.cloudflare import CloudflareError, CloudflareService
from onmyoji_daemon.mcp.configuration import McpConfiguration


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def configured_service(tmp_path, *, zone_id="zone-default"):
    configuration = McpConfiguration(tmp_path)
    document = configuration.cloudflare()
    document["profiles"]["dns"] = {"enabled": True, "description": "DNS público.", "credential_profile": "vault", "credential_entry_path": "APIs/Cloudflare/dns", "credential_field": "password", "zone_id": zone_id}
    configuration.save_cloudflare(document)
    credentials = Mock()
    credentials.resolve.return_value = "private-token"
    return CloudflareService(tmp_path, credentials), credentials


def test_list_zones_uses_bearer_token_and_query_without_exposing_it(tmp_path, monkeypatch):
    service, credentials = configured_service(tmp_path)
    requests = []

    def open_request(request, timeout):
        requests.append((request, timeout))
        return Response({"success": True, "result": [{"id": "zone-1", "name": "example.test"}]})

    monkeypatch.setattr("onmyoji_daemon.mcp.cloudflare.service.urlopen", open_request)
    result = service.invoke("dns", "list_zones", {"query": {"name": "example.test"}})

    assert result == {"data": [{"id": "zone-1", "name": "example.test"}]}
    assert requests[0][0].full_url.endswith("/zones?name=example.test")
    assert requests[0][0].get_header("Authorization") == "Bearer private-token"
    credentials.resolve.assert_called_once_with("vault", "APIs/Cloudflare/dns", "password")
    assert "private-token" not in repr(result)


def test_dns_operations_use_profile_zone_and_require_write_confirmation(tmp_path, monkeypatch):
    service, _ = configured_service(tmp_path)
    requests = []
    monkeypatch.setattr("onmyoji_daemon.mcp.cloudflare.service.urlopen", lambda request, timeout: requests.append(request) or Response({"success": True, "result": {"id": "record-1"}}))

    with pytest.raises(CloudflareError, match="confirm=true"):
        service.invoke("dns", "create_dns_record", {"body": {"type": "A", "name": "www", "content": "192.0.2.1"}})
    result = service.invoke("dns", "create_dns_record", {"body": {"type": "A", "name": "www", "content": "192.0.2.1"}, "confirm": True})

    assert result == {"data": {"id": "record-1"}}
    assert requests[0].full_url.endswith("/zones/zone-default/dns_records")
    assert requests[0].method == "POST"


def test_record_identifier_and_zone_are_validated_before_credentials(tmp_path):
    service, credentials = configured_service(tmp_path, zone_id="")

    with pytest.raises(CloudflareError, match="zone_id"):
        service.invoke("dns", "list_dns_records", {})
    with pytest.raises(CloudflareError, match="record_id"):
        service.invoke("dns", "get_dns_record", {"zone_id": "zone-1"})
    credentials.resolve.assert_not_called()


def test_connection_requires_a_zone_list(tmp_path, monkeypatch):
    service, _ = configured_service(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.cloudflare.service.urlopen", lambda *_args, **_kwargs: Response({"success": True, "result": []}))

    assert service.test_connection("dns") == {"profile": "dns", "authenticated": True}


def test_cloudflare_failure_is_sanitized(tmp_path, monkeypatch):
    service, _ = configured_service(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.cloudflare.service.urlopen", lambda *_args, **_kwargs: Response({"success": False, "errors": [{"message": "private upstream detail"}]}))

    with pytest.raises(CloudflareError, match="recusou") as raised:
        service.invoke("dns", "list_zones", {})
    assert "private upstream detail" not in str(raised.value)


def test_registered_tunnel_hostname_cannot_be_changed_in_dns_mcp(tmp_path, monkeypatch):
    service, credentials = configured_service(tmp_path)
    from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog

    with CloudflareManagementCatalog(tmp_path).transaction() as state:
        state["zones"]["example"] = {"zone_id": "zone-default", "domain": "example.test"}
        state["tunnels"]["apps"] = {"zone": "example", "hostname": "apps.example.test"}
    with pytest.raises(CloudflareError) as create:
        service.invoke("dns", "create_dns_record", {
            "confirm": True, "body": {"name": "Apps.Example.Test.", "type": "CNAME"},
        })
    assert create.value.code == "managed_dns_record"
    credentials.resolve.assert_not_called()

    request = Mock(return_value=Response({"success": True, "result": {"name": "apps.example.test"}}))
    monkeypatch.setattr("onmyoji_daemon.mcp.cloudflare.service.urlopen", request)
    with pytest.raises(CloudflareError) as update:
        service.invoke("dns", "update_dns_record", {
            "confirm": True, "record_id": "tunnel-record", "body": {"name": "other.example.test"},
        })
    assert update.value.code == "managed_dns_record"
    assert request.call_count == 1
    assert request.call_args.args[0].method == "GET"


@pytest.fixture
def managed_route(tmp_path):
    catalog = CloudflareManagementCatalog(tmp_path)
    with catalog.transaction() as state:
        state["zones"]["default"] = {"zone_id": "zone-default", "domain": "example.test"}
        state["routes"]["dashboard.example.test"] = {
            "zone": "default", "hostname": "dashboard.example.test", "dns_record_id": "dashboard-id",
        }


def test_managed_route_blocks_record_id_and_dns_name_before_credentials(tmp_path, managed_route):
    service, credentials = configured_service(tmp_path)
    with pytest.raises(CloudflareError) as delete:
        service.invoke("dns", "delete_dns_record", {"confirm": True, "record_id": "dashboard-id"})
    assert delete.value.code == "managed_dns_record"
    with pytest.raises(CloudflareError) as replace:
        service.invoke("dns", "replace_dns_record", {
            "confirm": True, "record_id": "unrelated", "body": {"name": "dashboard"},
        })
    assert replace.value.code == "managed_dns_record"
    credentials.resolve.assert_not_called()


def test_protected_zone_allows_changes_to_other_records_and_blocks_unvalidated_import(tmp_path, monkeypatch, managed_route):
    service, _ = configured_service(tmp_path)
    requests = []

    def open_request(request, timeout):
        requests.append((request.method, request.full_url))
        return Response({"success": True, "result": {"name": "other.example.test"}})

    monkeypatch.setattr("onmyoji_daemon.mcp.cloudflare.service.urlopen", open_request)
    body = {"file": "other 3600 IN A 192.0.2.1"}
    with pytest.raises(CloudflareError) as import_error:
        service.invoke("dns", "import_dns_records", {"confirm": True, "body": body})
    assert import_error.value.code == "managed_dns_import"
    assert requests == []

    service.invoke("dns", "delete_dns_record", {"confirm": True, "record_id": "other-id"})
    service.invoke("dns", "delete_dns_record", {"confirm": True, "zone_id": "different", "record_id": "dashboard-id"})
    service.invoke("dns", "import_dns_records", {"confirm": True, "zone_id": "different", "body": body})
    assert requests == [
        ("GET", "https://api.cloudflare.com/client/v4/zones/zone-default/dns_records/other-id"),
        ("DELETE", "https://api.cloudflare.com/client/v4/zones/zone-default/dns_records/other-id"),
        ("DELETE", "https://api.cloudflare.com/client/v4/zones/different/dns_records/dashboard-id"),
        ("POST", "https://api.cloudflare.com/client/v4/zones/different/dns_records/import"),
    ]
