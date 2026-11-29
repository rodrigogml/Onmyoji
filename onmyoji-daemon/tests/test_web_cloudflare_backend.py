"""Contratos do canal privado de configuração Cloudflare do setup Web."""
import hashlib
import json
from pathlib import Path
import time

import pytest

from onmyoji_daemon.cloudflare_tunnel import web


def test_status_is_read_only_and_shows_local_binary(tmp_path, monkeypatch):
    binary = tmp_path / ("cloudflared.exe" if web.os.name == "nt" else "cloudflared")
    binary.write_bytes(b"not executed")
    setup = web.CloudflareWebSetup(tmp_path)
    monkeypatch.setattr(setup.configuration, "settings", lambda: {"cloudflared_executable": str(binary), "api_token": "private"})
    monkeypatch.setattr(web.McpConfiguration, "vault_profile_names", lambda self: ["production"])
    monkeypatch.setattr(web, "probe_cloudflared", lambda path: pytest.fail("status must not execute the binary"))
    monkeypatch.setattr(web, "_official_release", lambda version: pytest.fail("status must not fetch releases"))

    result = setup.perform("status", {})

    assert result["tunnel"]["cloudflared_available"] is True
    assert result["inspection_path"] == str(binary)
    assert result["vault_profiles"] == ["production"]
    assert result["daemon_running"] is False
    assert "private" not in json.dumps(result)


def test_new_binary_is_checked_against_official_bytes_before_rpc(tmp_path, monkeypatch):
    binary = tmp_path / web.asset_name()
    binary.write_bytes(b"official sample")
    binary.chmod(0o700)
    setup = web.CloudflareWebSetup(tmp_path)
    digest = "sha256:" + hashlib.sha256(binary.read_bytes()).hexdigest()
    monkeypatch.setattr(web, "_official_release", lambda version: ("2026.11.0", digest, 15))
    monkeypatch.setattr(web, "probe_cloudflared", lambda path: pytest.fail("the browser-selected file must not execute in the web process"))
    calls = []
    monkeypatch.setattr(setup, "_service", lambda name, start: calls.append((name, start)))
    monkeypatch.setattr(setup, "_started_operation", lambda action, params: calls.append((action, params)) or {"state": "queued"})

    offline = setup.perform("inspect_binary", {"path": str(binary), "online": False})
    assert offline["candidates"] == [{"executable": str(binary), "version": None, "verified": False}]
    verified = setup.perform("inspect_binary", {"path": str(binary)})
    assert verified["candidates"] == [{"executable": str(binary), "version": "2026.11.0", "verified": True}]
    assert setup.perform("use_binary", {"path": str(binary), "confirm": True}) == {"state": "queued"}
    assert calls == [("cloudflare-tunnel", True), ("use-cloudflared", {"executable": str(binary), "confirm": True})]

    binary.write_bytes(b"changed bytes!!")
    with pytest.raises(web.TunnelError, match="SHA-256"):
        setup.perform("use_binary", {"path": str(binary), "confirm": True})
    assert len(calls) == 2


def test_configure_requires_confirmation_revision_and_vault_reference(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    monkeypatch.setattr(setup.configuration.credentials, "password_exists", lambda profile, entry: (profile, entry) == ("prod", "Agent/Serviço/CloudflareTunnel:APIToken"))
    values = {"account_id": "a" * 32, "zone_id": "b" * 32, "hostname": "APP.EXAMPLE.COM",
              "credential_profile": "prod", "credential_entry_path": "Agent/Serviço/CloudflareTunnel:APIToken",
              "revision": setup.status()["revision"]}

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("configure", values)
    assert failure.value.code == "confirmation_required"
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("configure", {**values, "confirm": True, "api_token": "private"})
    assert failure.value.code == "invalid_arguments"
    assert not setup.configuration.path.exists()

    updated = setup.perform("configure", {**values, "confirm": True})
    assert updated["settings"]["hostname"] == "app.example.com"
    assert updated["settings"]["credential_profile"] == "prod"
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("configure", {**values, "confirm": True})
    assert failure.value.code == "stale_config"


def test_provision_requires_recent_new_inspection(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    calls = []
    id_ = "a" * 32
    inspection = {"operation_id": id_, "operation": "inspect-publication", "state": "succeeded", "finished_at": time.time(),
                  "result": {"status": "existing", "hostname": "app.example.com", "new_origin": "https://localhost:39390"}}
    monkeypatch.setattr(setup.configuration, "settings", lambda: {"hostname": "app.example.com", "gateway_url": "https://localhost:39390"})
    monkeypatch.setattr(setup, "_operation", lambda identifier: inspection)
    monkeypatch.setattr(setup, "_prepare_publication", lambda: calls.append("prepare") or {"gateway_url": "https://localhost:39390"})
    monkeypatch.setattr(setup, "_started_operation", lambda action, params: calls.append(action) or {"state": "queued"})

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("provision", {"preview_id": id_, "confirm": True})
    assert failure.value.code == "stale_preview"
    assert calls == []
    inspection["result"]["status"] = "new"
    assert setup.perform("provision", {"preview_id": id_, "confirm": True}) == {"state": "queued"}
    assert calls == ["prepare", "provision"]

    monkeypatch.setattr(setup, "_prepare_publication", lambda: {"gateway_url": "https://localhost:40800"})
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("provision", {"preview_id": id_, "confirm": True})
    assert failure.value.code == "stale_preview"


def test_operation_status_reads_sanitized_history_when_daemon_is_offline(tmp_path):
    setup = web.CloudflareWebSetup(tmp_path)
    id_ = "a" * 32
    history = Path(web.cloudflare_tunnel_state_path(tmp_path)) / "operations.json"
    history.parent.mkdir(parents=True)
    history.write_text(json.dumps({"operations": {id_: {"operation_id": id_, "operation": "inspect-publication", "state": "succeeded",
                       "result": {"status": "existing", "tunnel_token": "private", "current_origin": "https://user:secret@example.com/"}}}}),
                       encoding="utf-8")

    result = setup.perform("operation_status", {"operation_id": id_})

    assert result["result"] == {"status": "existing", "current_origin": ""}
