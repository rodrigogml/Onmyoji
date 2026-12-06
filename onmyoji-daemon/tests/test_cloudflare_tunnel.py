"""Contratos de configuração, Cloudflare, processo e operações do Tunnel."""
from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import time
from unittest.mock import MagicMock, Mock
import urllib.error

import pytest

from onmyoji_daemon.cloudflare_tunnel.client import CloudflareClient
from onmyoji_daemon.cloudflare_tunnel.configuration import CloudflaredConfiguration, TunnelDefinition
from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
from onmyoji_daemon.cloudflare_tunnel.process import TunnelProcess
from onmyoji_daemon.cloudflare_tunnel.operations import TunnelOperations


def wait_operation(manager, operation):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = manager.status(operation["operation_id"])
        if result["state"] not in {"queued", "running"}:
            return result
        time.sleep(0.01)
    raise AssertionError("A operação não terminou.")


@pytest.mark.parametrize("values", [
    (None, "zone", "gateway.example.com"), ("", "zone", "gateway.example.com"),
    ("account/other", "zone", "gateway.example.com"), ("account", None, "gateway.example.com"),
    ("account", "zone", None), ("account", "zone", "localhost"), ("account", "zone", "*.example.com"),
    ("account", "zone", "Bad.example.com"), ("account", "zone", ".example.com"),
    ("account", "zone", "bad..example.com"), ("account", "zone", "-bad.example.com"),
])
def test_definition_rejects_missing_or_ambiguous_values(values):
    with pytest.raises(TunnelError):
        TunnelDefinition(*values).validate()


def test_definition_rejects_invalid_optional_identifiers():
    with pytest.raises(TunnelError):
        TunnelDefinition("account", "zone", "gateway.example.com", None).validate()
    with pytest.raises(TunnelError):
        TunnelDefinition("account", "zone", "gateway.example.com", tunnel_name=None).validate()
    with pytest.raises(TunnelError):
        TunnelDefinition("account", "zone", "gateway.example.com", tunnel_id="a/b").validate()


@pytest.mark.parametrize("values", [None, {"token": "private"}, {"account_id": "account"}, {"hostname": "gateway.example.com"}, {"cloudflared_executable": ""}, {"managed_version": "invalid"}, {"managed_digest": "sha256:invalid"}, {"install_directory": "relative"}, {"previous_executable": None}])
def test_executable_metadata_rejects_identity_secrets_and_invalid_fields(tmp_path, values):
    config = CloudflaredConfiguration(tmp_path)
    with pytest.raises(TunnelError):
        config.configure_executable(values)
    assert not config.path.exists()


def test_settings_handle_missing_invalid_and_unsupported_files(tmp_path):
    config = CloudflaredConfiguration(tmp_path)
    assert config.settings() == {}
    config.path.parent.mkdir(parents=True)
    config.path.write_text("invalid = [", encoding="utf-8")
    with pytest.raises(TunnelError) as captured:
        config.settings()
    assert captured.value.code == "invalid_config"
    config.path.write_text("schema_version = 2\n", encoding="utf-8")
    with pytest.raises(TunnelError) as captured:
        config.settings()
    assert captured.value.code == "unsupported_config"


def test_cloudflare_writes_require_confirmation_before_network():
    client = CloudflareClient("test-token")
    client._call = Mock(side_effect=AssertionError("não deve acessar rede"))
    definition = TunnelDefinition("account", "zone", "gateway.example.com", "tunnel")
    for action in (
        lambda: client.create_tunnel(definition, False),
        lambda: client.ensure_dns(definition, "tunnel", False),
        lambda: client.set_configuration(definition, {"config": {}}, False),
        lambda: client.delete_managed_dns(definition, "tunnel", "record", False),
    ):
        with pytest.raises(TunnelError) as captured:
            action()
        assert captured.value.code == "confirmation_required"
    client._call.assert_not_called()



def test_dns_create_81053_compares_filtered_and_unfiltered_zone_without_leaking_values():
    from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError

    client = CloudflareClient("api-private")
    calls = []
    def call(method, path, body=None):
        calls.append((method, path))
        if method == "POST":
            raise CloudflareHTTPError(400, method, path, {"errors": [{"code": 81053, "message": "token=secret"}]})
        if path == "/zones/zone":
            return {"name": "example.com"}
        if "name=" in path:
            return []
        return [{"name": "gateway.example.com", "type": "A", "content": "private-dns-value"}]
    client._call = call
    with pytest.raises(TunnelError) as caught:
        client.ensure_dns(TunnelDefinition("account", "zone", "gateway.example.com"), "tunnel", True)
    message = str(caught.value)
    assert caught.value.code == "dns_conflict"
    assert "81053" in message and "tipos: A" in message and "não retornados pelo filtro" in message
    assert "private" not in message and "secret" not in message
    assert len([method for method, _ in calls if method == "POST"]) == 1
    assert any("page=1" in path for method, path in calls if method == "GET")


def test_dns_create_81053_nested_error_chain_and_no_visible_dns_is_not_misdiagnosed():
    from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError

    client = CloudflareClient("api-private")
    calls = []
    def call(method, path, body=None):
        calls.append(method)
        if method == "POST":
            raise CloudflareHTTPError(400, method, path, {"errors": [
                {"code": 1004, "message": "password=private", "error_chain": [{"code": 81053, "message": "secret"}]}]})
        if path == "/zones/zone":
            return {"name": "example.com"}
        return []
    client._call = call
    with pytest.raises(TunnelError) as caught:
        client.ensure_dns(TunnelDefinition("account", "zone", "gateway.example.com"), "tunnel", True)
    assert caught.value.code == "dns_conflict"
    assert "81053" in str(caught.value) and "Listagem completa da zona não encontrou" in str(caught.value)
    assert "private" not in str(caught.value) and "secret" not in str(caught.value)
    assert calls.count("POST") == 1


def test_dns_create_refuses_wrong_zone_or_unreadable_zone_before_post():
    from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError

    definition = TunnelDefinition("account", "zone", "gateway.example.com")
    for zone_response in ({"name": "different.org"}, CloudflareHTTPError(403, "GET", "/zones/zone", None)):
        client = CloudflareClient("api-private")
        calls = []
        def call(method, path, body=None):
            calls.append((method, path))
            if path == "/zones/zone":
                if isinstance(zone_response, Exception):
                    raise zone_response
                return zone_response
            return []
        client._call = call
        with pytest.raises(TunnelError) as caught:
            client.ensure_dns(definition, "tunnel", True)
        assert caught.value.code == ("zone_unverified" if isinstance(zone_response, Exception) else "zone_mismatch")
        assert "Nenhum DNS foi alterado" in str(caught.value)
        assert all(method == "GET" for method, _ in calls)


def test_cloudflare_zone_validation_accepts_hostname_and_subdomain():
    client = CloudflareClient("api-private")
    client._call = Mock(return_value={"name": "example.com"})
    for hostname in ("example.com", "gateway.example.com", "deeper.gateway.example.com"):
        client.validate_zone_hostname(TunnelDefinition("account", "zone", hostname))
    assert client._call.call_count == 3


def test_cloudflare_preflight_rejects_zone_mismatch_before_dns_discovery():
    client = CloudflareClient("api-private")
    calls = []
    def call(method, path, body=None):
        calls.append((method, path))
        if path.endswith("/tokens/verify"):
            return {"status": "active"}
        if path == "/zones/zone":
            return {"name": "unrelated.com"}
        raise AssertionError("Não deve ler DNS nem Tunnels com Zone ID incorreto")
    client._call = call
    with pytest.raises(TunnelError) as caught:
        client.preflight_access(TunnelDefinition("account", "zone", "gateway.example.com"), lambda _: None)
    assert caught.value.code == "zone_mismatch"
    assert [path for _, path in calls] == ["/user/tokens/verify", "/zones/zone"]


def test_dns_reuses_compatible_record_without_writing():
    client = CloudflareClient("test-token")
    record = {"id": "record", "type": "CNAME", "content": "tunnel.cfargotunnel.com.", "proxied": True}
    client._call = Mock(side_effect=[[record], {"name": "example.com"}])
    assert client.ensure_dns(TunnelDefinition("account", "zone", "gateway.example.com"), "tunnel", True) == record
    assert [call.args[0] for call in client._call.call_args_list] == ["GET", "GET"]


@pytest.mark.parametrize("records", [
    [{"id": "record", "type": "A", "content": "127.0.0.1", "proxied": True}],
    [{"id": "record", "type": "CNAME", "content": "other.cfargotunnel.com", "proxied": True}],
    [{"id": "record", "type": "CNAME", "content": "tunnel.cfargotunnel.com", "proxied": False}],
    [{"type": "CNAME"}, {"type": "CNAME"}],
])
def test_dns_conflict_never_writes(records):
    client = CloudflareClient("test-token"); client._call = Mock(return_value=records)
    with pytest.raises(TunnelError) as captured:
        client.ensure_dns(TunnelDefinition("account", "zone", "gateway.example.com"), "tunnel", True)
    assert captured.value.code == "dns_conflict"
    assert client._call.call_count == 1


def test_dns_creation_and_owned_removal_are_explicit():
    client = CloudflareClient("test-token")
    record = {"id": "record", "type": "CNAME", "content": "tunnel.cfargotunnel.com", "proxied": True}
    client._call = Mock(side_effect=[[], {"name": "example.com"}, record])
    definition = TunnelDefinition("account", "zone", "gateway.example.com", "tunnel")
    assert client.ensure_dns(definition, "tunnel", True) == record
    assert client._call.call_args.args[0] == "POST"
    client._call = Mock(side_effect=[[record], {"id": "record"}])
    client.delete_managed_dns(definition, "tunnel", "record", True)
    assert client._call.call_args.args[:2] == ("DELETE", "/zones/zone/dns_records/record")
    client._call = Mock(return_value=[{**record, "id": "another"}])
    with pytest.raises(TunnelError):
        client.delete_managed_dns(definition, "tunnel", "record", True)
    assert client._call.call_count == 1


def test_cloudflare_creation_does_not_adopt_named_tunnel_implicitly():
    client = CloudflareClient("test-token"); client._call = Mock(return_value=[{"id": "existing"}])
    with pytest.raises(TunnelError) as captured:
        client.create_tunnel(TunnelDefinition("account", "zone", "gateway.example.com"), True)
    assert captured.value.code == "tunnel_name_conflict"
    client._call.assert_called_once()


def test_cloudflare_runtime_token_only_comes_from_token_endpoint():
    client = CloudflareClient("api-token"); client._call = Mock(return_value="runtime-token")
    assert client.tunnel_token("account", "tunnel") == "runtime-token"
    client._call.assert_called_once_with("GET", "/accounts/account/cfd_tunnel/tunnel/token")
    client._call.return_value = None
    with pytest.raises(TunnelError):
        client.tunnel_token("account", "tunnel")


def test_client_errors_never_include_remote_response_secrets(monkeypatch):
    client = CloudflareClient("api-token")
    error = urllib.error.HTTPError("https://api.cloudflare.com", 403, "token=private", {}, None)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.client.urllib.request.urlopen", Mock(side_effect=error))
    with pytest.raises(TunnelError) as captured:
        client.status("account", "tunnel")
    assert "403" in str(captured.value)
    assert "private" not in str(captured.value)



@pytest.mark.parametrize("path,expected", [
    ("/zones/private-zone/dns_records?name=token-private", "/zones/{zone_id}/dns_records"),
    ("/accounts/private-account/cfd_tunnel?name=private", "/accounts/{account_id}/cfd_tunnel"),
])
def test_cloudflare_http_error_reports_endpoint_and_numeric_codes_only(monkeypatch, path, expected):
    client = CloudflareClient("api-private")
    payload = json.dumps({"success": False, "errors": [
        {"code": 9109, "message": "token=private-do-not-print"},
        {"code": "10000", "message": "password=private-do-not-print"},
        {"code": "private-key", "message": "secret"}]}).encode()
    error = urllib.error.HTTPError("https://api.cloudflare.com?private=secret", 403, "token=private", {}, io.BytesIO(payload))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.client.urllib.request.urlopen", Mock(side_effect=error))
    with pytest.raises(TunnelError) as caught:
        client._call("GET", path)
    message = str(caught.value)
    assert caught.value.code == "cloudflare_http_error"
    assert expected in message and "HTTP 403" in message
    assert "9109" in message and "10000" in message
    assert "private" not in message and "secret" not in message
    if "/zones/" in path:
        assert "DNS > Edit" in message
    else:
        assert "Cloudflare Tunnel > Edit" in message


def test_cloudflare_response_rejection_only_exposes_numeric_codes(monkeypatch):
    client = CloudflareClient("api-private")
    reply = {"success": False, "errors": [{"code": 9999, "message": "token=private"}]}
    response = MagicMock()
    response.read.return_value = json.dumps(reply).encode()
    response.__enter__.return_value = response
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.client.urllib.request.urlopen", Mock(return_value=response))
    with pytest.raises(TunnelError) as caught:
        client._call("GET", "/zones/zone/dns_records?token=private")
    assert caught.value.code == "cloudflare_rejected"
    assert "9999" in str(caught.value) and "private" not in str(caught.value)


def test_cloudflare_token_verification_falls_back_to_account_tokens():
    client = CloudflareClient("api-private")
    calls = []
    def call(method, path):
        calls.append((method, path))
        if path == "/user/tokens/verify":
            from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
            raise CloudflareHTTPError(403, method, path, {"errors": [{"code": 10000}]})
        return {"status": "active"}
    client._call = call
    assert client.verify_token("account") == "active"
    assert calls == [("GET", "/user/tokens/verify"), ("GET", "/accounts/account/tokens/verify")]


@pytest.mark.parametrize("status", ["expired", "disabled"])
def test_cloudflare_token_inactive_is_rejected_before_resource_calls(status):
    client = CloudflareClient("api-private")
    client._call = Mock(return_value={"status": status})
    with pytest.raises(TunnelError) as caught:
        client.preflight_access(TunnelDefinition("account", "zone", "gateway.example.com"), lambda _: None)
    assert caught.value.code == "cloudflare_token_inactive"
    assert client._call.call_count == 1


def test_cloudflare_preflight_checks_both_resources_despite_dns_forbidden():
    client = CloudflareClient("api-private")
    calls = []
    def call(method, path):
        calls.append((method, path))
        if path.endswith("/tokens/verify"):
            return {"status": "active"}
        if path == "/zones/zone":
            return {"name": "example.com"}
        if "/dns_records" in path:
            from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
            raise CloudflareHTTPError(403, method, path, {"errors": [{"code": 9109}]})
        if "/cfd_tunnel" in path:
            return []
        raise AssertionError(path)
    client._call = call
    with pytest.raises(TunnelError) as caught:
        client.preflight_access(TunnelDefinition("account", "zone", "gateway.example.com"), lambda _: None)
    assert caught.value.code == "cloudflare_access_failed"
    assert "DNS: FALHOU" in str(caught.value) and "Tunnels: OK" in str(caught.value)
    assert "HTTP 403" in str(caught.value) and "DNS > Edit" in str(caught.value)
    assert all(method == "GET" for method, _ in calls)
    assert len(calls) == 4


def test_cloudflare_preflight_reports_independent_tunnel_permission_failure():
    client = CloudflareClient("api-private")
    def call(method, path):
        if path.endswith("/tokens/verify"):
            return {"status": "active"}
        if path == "/zones/zone":
            return {"name": "example.com"}
        if "/dns_records" in path:
            return []
        if "/cfd_tunnel" in path:
            from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
            raise CloudflareHTTPError(403, method, path, {"errors": [{"code": 10000}]})
        raise AssertionError(path)
    client._call = call
    with pytest.raises(TunnelError) as caught:
        client.preflight_access(TunnelDefinition("account", "zone", "gateway.example.com"), lambda _: None)
    assert caught.value.code == "cloudflare_access_failed"
    assert "DNS: OK" in str(caught.value) and "Tunnels: FALHOU" in str(caught.value)
    assert "Cloudflare Tunnel > Edit" in str(caught.value)


def test_cloudflare_preflight_treats_denied_verify_endpoints_as_inconclusive():
    client = CloudflareClient("api-private")
    def call(method, path):
        if path.endswith("/tokens/verify"):
            from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
            raise CloudflareHTTPError(403, method, path, None)
        if path == "/zones/zone":
            return {"name": "example.com"}
        return []
    client._call = call
    dns, tunnels, token_status = client.preflight_access(TunnelDefinition("account", "zone", "gateway.example.com"), lambda _: None)
    assert (dns, tunnels, token_status) == ([], [], "unverified")


def test_process_passes_runtime_token_only_in_child_environment(tmp_path, monkeypatch):
    binary = tmp_path / "cloudflared.exe"; binary.touch()
    received = {}
    child = SimpleNamespace(stdout=iter(()), poll=lambda: None, pid=123)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.process.subprocess.Popen", lambda command, **kwargs: received.update(command=command, **kwargs) or child)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.process.time.sleep", lambda _: None)
    monkeypatch.setenv("ONMYOJI_SUPERVISOR_TOKEN", "rpc-private")
    monkeypatch.setenv("OPENAI_API_KEY", "api-private")
    monkeypatch.setenv("TUNNEL_TOKEN_FILE", "private-token-file")
    monkeypatch.setenv("TUNNEL_CONFIG", "unexpected-config")
    process = TunnelProcess(str(binary), "runtime-private")
    process.start(); process.start()
    assert "runtime-private" not in str(received["command"])
    assert received["env"]["TUNNEL_TOKEN"] == "runtime-private"
    assert not {"ONMYOJI_SUPERVISOR_TOKEN", "OPENAI_API_KEY", "TUNNEL_TOKEN_FILE", "TUNNEL_CONFIG"} & received["env"].keys()
    assert "--no-autoupdate" in received["command"]
    assert process._safe_output("ERR https://example.com/oauth?code=private state=private token=runtime-private") == "ERR [url redacted] state=[redacted] token=[redacted]"


def test_process_failure_is_sanitized_and_reports_separate_readiness(tmp_path, monkeypatch):
    binary = tmp_path / "cloudflared.exe"; binary.touch()
    child = SimpleNamespace(stdout=iter([" ERR https://example.com?code=private token=runtime-private\n"]), poll=lambda: 1, returncode=1)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.process.subprocess.Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.process.time.sleep", lambda _: None)
    process = TunnelProcess(str(binary), "runtime-private")
    with pytest.raises(TunnelError):
        process.start()
    assert process.status()["running"] is False
    assert process.status()["connected"] is False
    assert "private" not in str(process.status())


def test_operations_reject_concurrent_mutations_and_sanitize_unknown_failure(tmp_path):
    manager = TunnelOperations(tmp_path, tmp_path / "state" / "tunnel")
    entered, release = threading.Event(), threading.Event()
    def work(progress):
        progress("verificando")
        entered.set()
        release.wait(3)
        raise RuntimeError("token=private")
    operation = manager.start("install", work)
    assert entered.wait(2)
    with pytest.raises(TunnelError) as captured:
        manager.start("other", lambda _: None)
    assert captured.value.code == "operation_in_progress"
    release.set()
    result = wait_operation(manager, operation)
    assert result["state"] == "failed" and result["error_code"] == "operation_failed"
    assert "private" not in manager.path.read_text(encoding="utf-8")
    assert not list((tmp_path / "tmp").iterdir())


def test_operations_mark_unfinished_work_interrupted_after_restart(tmp_path):
    path = tmp_path / "state" / "tunnel" / "operations.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schema_version": 1, "operations": {"old": {"operation_id": "old", "state": "running"}}}), encoding="utf-8")
    manager = TunnelOperations(tmp_path, path.parent)
    assert manager.status("old")["state"] == "interrupted"
    with pytest.raises(TunnelError) as captured:
        manager.status("missing")
    assert captured.value.code == "operation_not_found"
    manager.close()
    with pytest.raises(TunnelError):
        manager.start("late", lambda _: None)


def test_operations_succeed_and_preserve_result_after_restart(tmp_path):
    manager = TunnelOperations(tmp_path, tmp_path / "state" / "tunnel")
    operation = manager.start("configure", lambda progress: {"configured": True})
    result = wait_operation(manager, operation)
    assert result["state"] == "succeeded" and result["result"] == {"configured": True}
    assert TunnelOperations(tmp_path, manager.path.parent).status(operation["operation_id"]) == result
