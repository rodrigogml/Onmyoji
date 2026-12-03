from __future__ import annotations

from copy import deepcopy
import time
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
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
        self.configurations = {}
        self.dns = {}
        self.dns_token = "fake-dns-token"
        self.add_dns_then_timeout = False
        self.calls = []
        monkeypatch.setattr(ManagementCloudflareClient, "_call", lambda client, *args, **kwargs: self.request(client.token, *args, **kwargs))

    def request(self, token, method, path, body=None, **_kwargs):
        self.calls.append((token, method, path))
        parsed = urlsplit(path)
        query = parse_qs(parsed.query)
        pieces = parsed.path.split("/")[1:]
        if pieces[:1] == ["user"]:
            return {"status": "active"}
        if pieces[0] == "zones":
            assert token == self.dns_token
            zone = pieces[1]
            if len(pieces) == 2:
                return {"id": zone, "name": "example.com", "account": {"id": ACCOUNT}}
            if method == "GET":
                return [deepcopy(value) for value in self.dns.values() if not query.get("name") or value["name"] == query["name"][0]]
            if method == "POST":
                record = {**body, "id": "e" * 32}
                self.dns[body["name"]] = record
                if self.add_dns_then_timeout:
                    raise TunnelError("cloudflare_unavailable", "Cloudflare não informou o resultado.")
                return deepcopy(record)
            assert method == "DELETE" and len(pieces) == 4
            identifier = pieces[3]
            [(key, _)] = [(key, record) for key, record in self.dns.items() if record["id"] == identifier]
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
            return [item for item in self.tunnels.values() if not query.get("name") or item["name"] == query["name"][0]]
        identifier = pieces[3]
        if len(pieces) == 4:
            return deepcopy(self.tunnels[identifier])
        if pieces[4] == "token":
            return "do-not-store-cloudflared-token"
        assert pieces[4] == "configurations"
        if method == "PUT":
            self.configurations[identifier] = deepcopy(body["config"])
        return {"config": deepcopy(self.configurations[identifier])}


@pytest.fixture
def configured(tmp_path, monkeypatch):
    credentials = Mock()
    credentials.resolve.side_effect = lambda _profile, entry, _field: "fake-dns-token" if entry == "api/dns" else "fake-tunnel-token"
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


def test_catalog_saves_and_rejects_a_stale_revision_and_reserved_gateway(tmp_path):
    catalog = CloudflareManagementCatalog(tmp_path)
    assert catalog.status()["revision"] == 0 and not catalog.path.exists()
    configure(catalog)
    legacy = catalog.gateway_configuration.path
    legacy.parent.mkdir(parents=True, exist_ok=True)
    original = (f'schema_version = 1\naccount_id = "{ACCOUNT}"\nzone_id = "{ZONE}"\n'
                f'hostname = "akuma.example.com"\ntunnel_id = "{GATEWAY_ID}"\ncredential_entry_path = "private/vault/ref"\n')
    legacy.write_text(original, encoding="utf-8")

    projected = CloudflareManagementCatalog(tmp_path).status()
    assert projected["gateway"]["hostname"] == "akuma.example.com" and projected["gateway"]["reserved"]
    assert "credential_entry_path" not in projected["gateway"]
    assert legacy.read_text(encoding="utf-8") == original
    for kind, values, code in [
        ("hostname", {"hostname": "akuma.example.com", "zone": "main"}, "gateway_reserved"),
        ("tunnel", {"alias": "taken", "account": "empresa", "name": "another-name", "tunnel_id": GATEWAY_ID}, "gateway_reserved"),
        ("hostname", {"hostname": "host.example.org", "zone": "main"}, "zone_mismatch"),
        ("origin", {"alias": "blocked", "url": "http://169.254.169.254"}, "invalid_origin"),
        ("origin", {"alias": "blocked", "url": "https://login:secret@example.org"}, "invalid_origin"),
        ("origin", {"alias": "blocked", "url": "http://localhost:1234", "revision": 0}, "stale_config"),
    ]:
        with pytest.raises(TunnelError) as refusal:
            _save(catalog, kind, **values)
        assert refusal.value.code == code
    assert catalog.status()["revision"] == projected["revision"]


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


def test_import_gateway_reuses_verified_zone_and_reserves_hostname_without_remote_write(configured):
    service, remote = configured
    legacy = service.catalog.gateway_configuration.path
    legacy.parent.mkdir(parents=True, exist_ok=True)
    source = (f'schema_version = 1\naccount_id = "{ACCOUNT}"\nzone_id = "{ZONE}"\n'
              f'hostname = "akuma.example.com"\ntunnel_id = "{GATEWAY_ID}"\ncredential_profile = "vault"\n'
              'credential_entry_path = "api/tunnel"\ndns_credential_profile = "vault"\ndns_credential_entry_path = "api/dns"\n')
    legacy.write_text(source, encoding="utf-8")

    result = operation(service, "import-gateway", confirm=True)
    assert result == {"account": "empresa", "zone": "main", "hostname": "akuma.example.com", "tunnel_id": GATEWAY_ID, "imported": True}
    revision = service.status()["revision"]
    assert {"hostname": "akuma.example.com", "zone": "main", "reserved": True} in service.status()["hostnames"]
    assert not operation(service, "import-gateway", confirm=True)["imported"]
    assert service.status()["revision"] == revision
    assert legacy.read_text(encoding="utf-8") == source
    assert remote.calls == [("fake-dns-token", "GET", f"/zones/{ZONE}")] * 2


def test_route_diagnosis_distinguishes_prepared_ingress_from_transport(configured, monkeypatch):
    service, _remote = configured
    probes = []

    def check_http(url, label, *, public=False):
        probes.append((url, public))
        return {"label": label, "state": "error" if public else "ok", "detail": "resultado da sondagem"}

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.service.check_http", check_http)
    preview = operation(service, "preview-route", hostname=HOSTNAME, tunnel="painel", origin="painel-lan")
    result = operation(service, "apply-route", preview_id=preview["preview_id"], confirm=True)
    assert result["verification"] == {"ingress": "confirmed", "dns": "confirmed", "connector_connected": False,
                                      "origin": "pending", "public_https": "pending"}
    diagnosis = operation(service, "diagnose-route", hostname=HOSTNAME)
    assert [check["state"] for check in diagnosis["checks"]] == ["ok", "pending", "ok", "error"]
    assert probes == [("http://192.168.10.20:8080", False), ("https://painel.example.com", True)]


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


def test_connectors_start_after_activation_keep_independent_state_and_mark_binary_change(configured, monkeypatch):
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

    binary = ["first-cloudflared"]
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
    binary[0] = "second-cloudflared"
    wait_until(lambda: all(item["restart_pending"] and item["executable"] == "first-cloudflared" for item in service.status()["tunnels"]))
    operation(service, "restart-connector", tunnel="painel", confirm=True)
    wait_until(lambda: len(processes) == 3 and service.connectors.status("painel")["connected"])
    assert service.connectors.status("outro")["executable"] == "first-cloudflared"
    assert service.connectors.status("painel")["executable"] == "second-cloudflared"
    operation(service, "stop-connector", tunnel="outro", confirm=True)
    assert not service.connectors.status("outro")["running"] and service.connectors.status("painel")["running"]
    assert not service.catalog.read()["tunnels"]["outro"]["enabled"]
