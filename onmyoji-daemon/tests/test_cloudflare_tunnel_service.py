"""Ciclo de vida independente, ativação e recuperação do serviço Tunnel."""
from __future__ import annotations

import os
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
from threading import Event
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel import TunnelError, TunnelService
from onmyoji_daemon.cloudflare_tunnel.connector_recovery import ConnectorRecovery
from onmyoji_daemon.cloudflare_tunnel.installer import managed_cloudflared_removal_lock
from onmyoji_daemon.cloudflare_tunnel.service import active_binary_revision
from onmyoji_daemon.gateway.component.tls import server_context
from onmyoji_daemon.mcp.credentials import CredentialError
from onmyoji_daemon.rpc import call
from onmyoji_daemon.state_layout import cloudflared_bin_path


def wait_operation(service, operation):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = service.rpc("cloudflare-tunnel.operations.status", {"operation_id": operation["operation_id"]})
        if status["state"] not in {"queued", "running"}:
            return status
        time.sleep(0.01)
    raise AssertionError("A operação do serviço não terminou.")


class FakeProcess:
    instances = []

    def __init__(self, executable, token):
        self.executable, self.token = executable, token
        self.returncode = None
        self.process = None
        self.connected = True
        self.stops = 0
        self.instances.append(self)

    def start(self):
        self.process = SimpleNamespace(poll=lambda: self.returncode)

    def stop(self):
        self.stops += 1
        self.returncode = 0

    def status(self):
        running = self.process is not None and self.returncode is None
        return {"running": running, "connected": running and self.connected, "pid": 456 if running else None, "last_error": None}


@pytest.fixture
def service(tmp_path, monkeypatch):
    resolver = Mock()
    resolver.password_exists.return_value = True
    resolver.resolve.return_value = "api-private"
    result = TunnelService(tmp_path, tmp_path / "configs" / "daemon" / "services" / "cloudflare-tunnel", resolver)
    ca = tmp_path / "configs" / "gateway" / "ca.pem"
    ca.parent.mkdir(parents=True)
    ca.write_text("ca", encoding="utf-8")
    binary = tmp_path / "test-tools" / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
    binary.parent.mkdir()
    binary.write_bytes(b"installed")
    binary.chmod(0o755)
    result.configuration.configure({"account_id": "account", "zone_id": "zone", "hostname": "gateway.example.com", "tunnel_id": "existing",
                                    "credential_profile": "vault", "credential_entry_path": "APIs/Tunnel", "gateway_url": "https://localhost:39390",
                                    "ca_file": str(ca), "cloudflared_executable": str(binary)})
    client = Mock()
    client.tunnel_token.return_value = "runtime-private"
    client.create_tunnel.return_value = {"id": "created"}
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.CloudflareClient", Mock(return_value=client))
    FakeProcess.instances = []
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.TunnelProcess", FakeProcess)
    yield result, resolver, client, ca
    result.close()


@pytest.fixture
def controlled_service(request, monkeypatch):
    monkeypatch.setattr(TunnelService, "_monitor", lambda self: None)
    service = request.getfixturevalue("service")
    service[0].recovery = ConnectorRecovery(grace_seconds=2)
    return service


def confirm_existing_origin(service, ca):
    service.configuration.configure({"provisioned_gateway_url": "https://localhost:39390", "provisioned_ca_file": str(ca)}, validate_credentials=False)


def activate(service, ca):
    return service.rpc("cloudflare-tunnel.activate", {"gateway_url": "https://localhost:39390", "ca_file": str(ca)})


@pytest.mark.parametrize("connector", ["integrated", "management"])
def test_uninstall_refuses_running_managed_connector(service, connector, monkeypatch):
    tunnel, _, _, ca = service
    managed = cloudflared_bin_path(tunnel.root) / "versions" / "2026.11.2" / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"managed executable")
    managed.chmod(0o700)
    external = tunnel.configuration.settings()["cloudflared_executable"]

    if connector == "integrated":
        tunnel.configuration.configure_executable({"cloudflared_executable": str(managed)})
        confirm_existing_origin(tunnel, ca)
        assert wait_operation(tunnel, activate(tunnel, ca))["state"] == "succeeded"
        tunnel.configuration.configure_executable({"cloudflared_executable": external})
        assert tunnel.status()["cloudflared_running_executable"] == str(managed)
    else:
        monkeypatch.setattr("onmyoji_daemon.supervisor.endpoint", lambda root: ("127.0.0.1", 12345, "token"))

        def rpc_call(host, port, token, method, params, *, timeout):
            assert method == "cloudflare-management.status"
            return {"tunnels": [{"running": True, "executable": str(managed)}]}

        monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.call", rpc_call)

    operation = tunnel.rpc("cloudflare-tunnel.uninstall-cloudflared", {"confirm": True})
    result = wait_operation(tunnel, operation)
    assert result["state"] == "failed" and result["error_code"] == "executable_in_use"
    assert managed.read_bytes() == b"managed executable"
    assert tunnel.configuration.settings()["cloudflared_executable"] == external


def test_managed_connector_waits_for_transient_removal_lock(service, monkeypatch):
    tunnel, _, _, ca = service
    managed = cloudflared_bin_path(tunnel.root) / "versions" / "2026.11.2" / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"managed executable")
    managed.chmod(0o700)
    tunnel.configuration.configure_executable({"cloudflared_executable": str(managed)})
    confirm_existing_origin(tunnel, ca)
    attempted = Event()

    def lock(root, *, timeout=0):
        attempted.set()
        return managed_cloudflared_removal_lock(root, timeout=timeout)

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.managed_cloudflared_removal_lock", lock)
    with managed_cloudflared_removal_lock(tunnel.root):
        operation = activate(tunnel, ca)
        assert attempted.wait(2)
        assert not FakeProcess.instances

    assert wait_operation(tunnel, operation)["state"] == "succeeded"
    assert tunnel.status()["cloudflared_running_executable"] == str(managed)


def test_disabled_legacy_binary_keeps_administration_available(service):
    tunnel, _, client, ca = service
    confirm_existing_origin(tunnel, ca)
    legacy = tunnel.configuration.path.parent / "custom" / "cloudflared.exe"
    legacy.parent.mkdir()
    legacy.write_bytes(b"legacy")
    legacy.chmod(0o755)
    path = tunnel.configuration.path
    original = path.read_text(encoding="utf-8")
    lines = [line for line in original.splitlines() if not line.startswith("cloudflared_executable =")]
    lines.append(f"cloudflared_executable = {json.dumps(str(legacy))}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = wait_operation(tunnel, activate(tunnel, ca))

    assert result["state"] == "failed" and result["error_code"] == "executable_missing"
    assert not tunnel.status()["cloudflared_available"]
    assert not tunnel.failed.is_set() and not tunnel.stopped.is_set()
    assert not FakeProcess.instances
    client.tunnel_token.assert_not_called()


def test_wrapper_is_administratively_ready_without_configuration(tmp_path):
    service = TunnelService(tmp_path, tmp_path / "configs" / "tunnel")
    try:
        assert not service.status()["configured"]
        assert not service.status()["running"]
        assert not service.failed.is_set()
    finally:
        service.close()


def test_use_existing_binary_is_serialized_and_requires_no_tunnel_credentials(tmp_path, monkeypatch):
    resolver = Mock(); resolver.password_exists.side_effect = AssertionError("Não consultar credencial."); resolver.resolve.side_effect = AssertionError("Não resolver credencial.")
    service = TunnelService(tmp_path, tmp_path / "configs" / "tunnel", resolver)
    binary = tmp_path / "cloudflared.exe"; binary.write_bytes(b"existing")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7", stderr=""))
    try:
        result = wait_operation(service, service.rpc("cloudflare-tunnel.use-cloudflared", {"confirm": True, "executable": str(binary)}))
        assert result["state"] == "succeeded" and result["operation"] == "use-cloudflared"
        assert service.configuration.settings()["cloudflared_executable"] == str(binary.resolve())
        assert not service.status()["configured"] and not service.status()["running"]
        assert binary.read_bytes() == b"existing"
        resolver.resolve.assert_not_called(); resolver.password_exists.assert_not_called()
    finally:
        service.close()


@pytest.mark.parametrize("same_selection", [True, False])
def test_selecting_existing_binary_restarts_connector_only_when_reference_changes(service, tmp_path, monkeypatch, same_selection):
    tunnel, resolver, _client, ca = service
    binary = tmp_path / "cloudflared.exe"; binary.write_bytes(b"existing")
    if same_selection:
        tunnel.configuration.configure_executable({"cloudflared_executable": str(binary.resolve())})
    confirm_existing_origin(tunnel, ca)
    tunnel.activated = True
    stop, start = Mock(), Mock()
    monkeypatch.setattr(tunnel, "_stop_connector", stop)
    monkeypatch.setattr(tunnel, "_start_with_recovery", start)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7", stderr=""))
    resolver.reset_mock()

    result = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.use-cloudflared", {"confirm": True, "executable": str(binary)}))

    assert result["state"] == "succeeded"
    assert stop.call_count == start.call_count == (0 if same_selection else 1)
    resolver.resolve.assert_not_called(); resolver.password_exists.assert_not_called()


def test_install_before_tunnel_configuration_is_available_and_does_not_start_connector(tmp_path, monkeypatch):
    resolver = Mock()
    resolver.password_exists.side_effect = AssertionError("Instalação não requer cofre.")
    resolver.resolve.side_effect = AssertionError("Instalação não resolve token.")
    service = TunnelService(tmp_path, tmp_path / "configs" / "tunnel", resolver)
    binary = cloudflared_bin_path(tmp_path) / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"installed")
    binary.chmod(0o755)
    ca = tmp_path / "configs" / "gateway-ca.pem"; ca.write_text("ca", encoding="utf-8")
    installer = Mock()
    def install(*_args):
        service.configuration.configure_executable({"cloudflared_executable": str(binary), "managed_version": "2026.10.7"})
        return {"executable": str(binary)}
    installer.install.side_effect = install
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.CloudflaredInstaller", Mock(return_value=installer))
    client, process = Mock(), Mock()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.CloudflareClient", client)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.TunnelProcess", process)
    try:
        activate(service, ca)
        result = wait_operation(service, service.rpc("cloudflare-tunnel.install-cloudflared", {"confirm": True}))
        assert result["state"] == "succeeded"
        assert service.status()["cloudflared_available"]
        assert not service.status()["configured"] and not service.status()["running"]
        assert "ca_file" not in service.configuration.settings() or service.configuration.settings()["ca_file"] == ""
        assert activate(service, ca)["configured"] is False
        incomplete = wait_operation(service, service.rpc("cloudflare-tunnel.provision", {"confirm": True}))
        assert incomplete["error_code"] == "incomplete_config"
        assert not service.failed.is_set() and not service.stopped.is_set()
        resolver.password_exists.assert_not_called(); resolver.resolve.assert_not_called()
        client.assert_not_called(); process.assert_not_called()
    finally:
        service.close()


def test_service_rejects_persistent_state_outside_configs(tmp_path):
    with pytest.raises(TunnelError):
        TunnelService(tmp_path, tmp_path / "workspace")


def test_provisioned_configuration_does_not_start_before_supervisor_activation(service):
    tunnel, resolver, client, ca = service
    confirm_existing_origin(tunnel, ca)
    assert tunnel.status()["ingress_ready"]
    assert tunnel.status()["running"] is False
    client.tunnel_token.assert_not_called()
    resolver.resolve.assert_not_called()


def test_activation_is_idempotent_and_does_not_persist_tokens(service):
    tunnel, resolver, client, ca = service
    confirm_existing_origin(tunnel, ca)
    operation = activate(tunnel, ca)
    result = wait_operation(tunnel, operation)
    assert result["state"] == "succeeded"
    assert tunnel.status()["running"] and tunnel.status()["connected"]
    activate(tunnel, ca)
    assert len(FakeProcess.instances) == 1
    assert FakeProcess.instances[0].token == "runtime-private"
    resolver.resolve.assert_called_once_with("vault", "APIs/Tunnel", "password")
    client.tunnel_token.assert_called_once_with("account", "existing")
    persisted = tunnel.configuration.path.read_text(encoding="utf-8") + tunnel.operations.path.read_text(encoding="utf-8")
    assert "runtime-private" not in persisted and "api-private" not in persisted


@pytest.mark.parametrize("destination_exists", [False, True])
def test_service_requires_setup_before_using_legacy_operation_history(tmp_path, destination_exists):
    directory = tmp_path / "configs/daemon/services/cloudflare-tunnel"
    directory.mkdir(parents=True)
    legacy = directory / "operations.json"
    legacy.write_bytes(b"legacy history")
    destination = tmp_path / "state/daemon/services/cloudflare-tunnel/operations.json"
    if destination_exists:
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b"current history")

    with pytest.raises(TunnelError) as caught:
        TunnelService(tmp_path, directory)

    assert caught.value.code == "legacy_operation_state"
    assert "setupOnmyoji.py" in str(caught.value)
    assert legacy.read_bytes() == b"legacy history"
    assert destination.exists() is destination_exists
    if destination_exists:
        assert destination.read_bytes() == b"current history"
    assert not (directory / "tunnel.toml").exists()


def test_activation_after_restart_keeps_configuration_and_records_history_in_state(service):
    tunnel, resolver, client, ca = service
    confirm_existing_origin(tunnel, ca)
    settings = tunnel.configuration.path.read_bytes()
    first = wait_operation(tunnel, activate(tunnel, ca))
    assert first["state"] == "succeeded"
    tunnel.close()

    restarted = TunnelService(tunnel.root, tunnel.data_dir, resolver)
    try:
        assert restarted.operations.status(first["operation_id"]) == first
        second = wait_operation(restarted, activate(restarted, ca))
        assert second["state"] == "succeeded"
        assert second["operation_id"] != first["operation_id"]
        assert restarted.operations.path == tunnel.root / "state/daemon/services/cloudflare-tunnel/operations.json"
        assert restarted.configuration.path.read_bytes() == settings
        assert set(restarted.data_dir.iterdir()) == {restarted.configuration.path}
        assert len(restarted.operations.records) == 2
    finally:
        restarted.close()


def test_activation_requires_explicit_valid_ca_and_never_skips_remote_provisioning(service):
    tunnel, resolver, client, ca = service
    with pytest.raises(TunnelError):
        tunnel.rpc("cloudflare-tunnel.activate", {"gateway_url": "http://localhost:39390", "ca_file": str(ca)})
    result = activate(tunnel, ca)
    assert not result["running"] and not result["ingress_ready"]
    client.get_configuration.assert_not_called()
    client.tunnel_token.assert_not_called()


def existing_panel_route(service, tmp_path):
    tunnel, _, client, _ = service
    legacy_ca = tmp_path / "configs" / "daemon" / "services" / "gateway" / "tls" / "ca.pem"
    confirm_existing_origin(tunnel, legacy_ca)
    current_ca = tmp_path / "state" / "daemon" / "services" / "gateway" / "tls" / "ca.pem"
    current_ca.parent.mkdir(parents=True)
    current_ca.touch()
    route = {"hostname": "gateway.example.com", "service": "https://localhost:39393",
             "originRequest": {"caPool": str(current_ca), "noTLSVerify": False, "originServerName": "localhost"}}
    rules = [route, {"service": "http_status:404"}]
    client.get_configuration.return_value = {"config": {"ingress": rules}}
    return current_ca, legacy_ca, route, rules


def test_activation_resumes_migrated_panel_route_without_confirming_gateway(service, tmp_path):
    tunnel, _, client, _ = service
    current_ca, legacy_ca, route, _ = existing_panel_route(service, tmp_path)
    context = server_context(current_ca.parent)
    context.num_tickets = 0
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        route["service"] = f"https://127.0.0.1:{listener.getsockname()[1]}"

        def accept_tls():
            with listener.accept()[0] as connection, context.wrap_socket(connection, server_side=True):
                pass

        handshake = worker.submit(accept_tls)
        result = wait_operation(tunnel, activate(tunnel, current_ca))
        handshake.result(timeout=5)

    assert result["state"] == "succeeded"
    status = tunnel.status()
    assert status["running"] and status["connected"]
    assert status["ingress_ready"] is False
    assert tunnel.configuration.settings()["provisioned_ca_file"] == str(legacy_ca)
    assert status["gateway_url"] == "https://localhost:39390"
    assert client.get_configuration.call_args.args[0].hostname == "gateway.example.com"
    assert client.get_configuration.call_args.args[0].tunnel_id == "existing"
    client.tunnel_token.assert_called_once_with("account", "existing")
    client.ensure_dns.assert_not_called()
    client.configure_ingress.assert_not_called()
    client.set_configuration.assert_not_called()


@pytest.mark.parametrize("mismatch", ["hostname", "ca", "tls_disabled", "sni_from_host", "non_loopback", "extra_rule", "fallback"])
def test_activation_declines_unverified_migrated_route(service, tmp_path, monkeypatch, mismatch):
    tunnel, _, client, _ = service
    current_ca, legacy_ca, route, rules = existing_panel_route(service, tmp_path)
    if mismatch == "hostname":
        route["hostname"] = "other.example.com"
    elif mismatch == "ca":
        route["originRequest"]["caPool"] = str(legacy_ca)
    elif mismatch == "tls_disabled":
        route["originRequest"]["noTLSVerify"] = True
    elif mismatch == "sni_from_host":
        route["originRequest"]["matchSNItoHost"] = True
    elif mismatch == "non_loopback":
        route["service"] = "https://example.net:39393"
    elif mismatch == "extra_rule":
        rules.insert(1, {"hostname": "other.example.com", "service": "https://localhost:8443"})
    else:
        rules[1]["service"] = "http_status:503"
    make_context = Mock(side_effect=AssertionError("Ingress rejeitado antes de abrir a prova TLS"))
    monkeypatch.setattr(ssl, "create_default_context", make_context)

    wait_operation(tunnel, activate(tunnel, current_ca))

    make_context.assert_not_called()
    client.tunnel_token.assert_not_called()
    assert not tunnel.status()["running"] and not tunnel.status()["ingress_ready"]


def test_tls_verification_failure_leaves_migrated_connector_stopped(service, tmp_path, monkeypatch):
    tunnel, _, client, _ = service
    current_ca, _, _, _ = existing_panel_route(service, tmp_path)
    make_context = Mock(side_effect=ssl.SSLCertVerificationError("CA inválida"))
    monkeypatch.setattr(ssl, "create_default_context", make_context)

    wait_operation(tunnel, activate(tunnel, current_ca))

    make_context.assert_called_once_with(cafile=str(current_ca))
    client.tunnel_token.assert_not_called()
    assert not tunnel.status()["running"] and not tunnel.status()["ingress_ready"]
    assert not tunnel.failed.is_set() and not tunnel.stopped.is_set()


def test_confirmed_provision_reuses_existing_tunnel_and_starts_after_activation(service):
    tunnel, resolver, client, ca = service
    activate(tunnel, ca)
    result = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True}))
    assert result["state"] == "succeeded"
    client.create_tunnel.assert_not_called()
    client.ensure_dns.assert_called_once()
    client.configure_ingress.assert_called_once()
    assert tunnel.status()["ingress_ready"] and tunnel.status()["running"]


def test_new_tunnel_preflight_denial_prevents_remote_creation(service):
    tunnel, _, client, _ = service
    tunnel.configuration.configure({"tunnel_id": ""}, validate_credentials=False)
    client.preflight_access.side_effect = TunnelError("cloudflare_access_failed", "DNS negado.")
    operation = tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True})
    result = wait_operation(tunnel, operation)
    assert result["state"] == "failed" and result["error_code"] == "cloudflare_access_failed"
    client.inspect_dns.assert_not_called()
    client.create_tunnel.assert_not_called()
    assert not tunnel.configuration.settings()["tunnel_id"]


def test_new_tunnel_id_survives_partial_provisioning_failure_and_retry(service):
    tunnel, resolver, client, ca = service
    tunnel.configuration.configure({"tunnel_id": ""}, validate_credentials=False)
    client.configure_ingress.side_effect = TunnelError("ingress_conflict", "Regras adicionais impedem substituição.")
    failed = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True}))
    assert failed["state"] == "failed" and failed["error_code"] == "ingress_conflict"
    assert tunnel.configuration.settings()["tunnel_id"] == "created"
    client.configure_ingress.side_effect = None
    succeeded = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True}))
    assert succeeded["state"] == "succeeded"
    client.create_tunnel.assert_called_once()


def test_new_tunnel_is_not_created_when_hostname_is_already_taken(service):
    tunnel, _, client, _ = service
    tunnel.configuration.configure({"tunnel_id": ""}, validate_credentials=False)
    client.inspect_dns.side_effect = TunnelError("dns_conflict", "Hostname em uso.")
    result = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True}))
    assert result["state"] == "failed" and result["error_code"] == "dns_conflict"
    client.create_tunnel.assert_not_called()


def test_offline_configuration_uses_live_gateway_origin_on_confirmed_provision(service):
    tunnel, _, client, ca = service
    tunnel.rpc("cloudflare-tunnel.activate", {"gateway_url": "https://localhost:45000", "ca_file": str(ca)})
    # Simula uma edição offline que reteve a porta padrão, enquanto o wrapper
    # já conhece a origem real anunciada pelo Supervisor.
    tunnel.configuration.configure({"gateway_url": "https://localhost:39390", "ca_file": ""}, validate_credentials=False)
    result = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True}))
    assert result["state"] == "succeeded"
    assert client.configure_ingress.call_args.args[2] == "https://localhost:45000"


@pytest.mark.parametrize("remote_url,recognized", [("https://localhost:39390", True), ("https://localhost:39999", False)])
def test_origin_update_authorizes_only_last_confirmed_remote_ingress(service, tmp_path, remote_url, recognized):
    """A mudança de porta e CA só autoriza substituir o ingress confirmado."""
    tunnel, _, client, ca = service
    confirm_existing_origin(tunnel, ca)
    remote = {"config": {"warp-routing": {"enabled": False}, "ingress": [
        {"hostname": "gateway.example.com", "service": remote_url, "originRequest": {"caPool": str(ca), "noTLSVerify": False}},
        {"service": "http_status:404"}]}}
    client.get_configuration.return_value = remote
    state_ca = tmp_path / "state" / "daemon" / "services" / "gateway" / "tls" / "ca.pem"
    state_ca.parent.mkdir(parents=True)
    state_ca.write_text("new-ca", encoding="utf-8")
    status = tunnel.rpc("cloudflare-tunnel.activate", {"gateway_url": "https://localhost:45000", "ca_file": str(state_ca)})
    assert status["ingress_ready"] is False
    assert tunnel.configuration.settings()["provisioned_ca_file"] == str(ca)
    client.configure_ingress.assert_not_called()

    result = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.provision", {"confirm": True}))
    assert result["state"] == "succeeded"
    assert client.configure_ingress.call_args.args[4] == str(state_ca)
    assert client.configure_ingress.call_args.kwargs["expected_previous"] == (remote if recognized else None)
    assert tunnel.configuration.settings()["provisioned_ca_file"] == str(state_ca)


@pytest.mark.parametrize("action", ["configure", "provision", "install-cloudflared", "update-cloudflared", "rollback-cloudflared", "use-cloudflared"])
def test_mutating_rpc_requires_confirmation(service, action):
    tunnel, _, _, _ = service
    with pytest.raises(TunnelError) as captured:
        tunnel.rpc("cloudflare-tunnel." + action, {})
    assert captured.value.code == "confirmation_required"


def test_async_configure_preserves_identity_and_returns_operation(service):
    tunnel, _, _, _ = service
    operation = tunnel.rpc("cloudflare-tunnel.configure", {"confirm": True, "credential_entry_path": "APIs/Outra"})
    assert operation["operation_id"]
    assert wait_operation(tunnel, operation)["state"] == "succeeded"
    settings = tunnel.configuration.settings()
    assert settings["tunnel_id"] == "existing" and settings["credential_entry_path"] == "APIs/Outra"


def test_credential_error_retries_without_exposing_provider_details(controlled_service):
    tunnel, resolver, client, ca = controlled_service
    confirm_existing_origin(tunnel, ca)
    resolver.resolve.side_effect = CredentialError("private", "password=api-private")
    result = wait_operation(tunnel, activate(tunnel, ca))
    assert result["state"] == "failed"
    assert result["error_code"] == "credential_unavailable"
    assert "api-private" not in str(result)
    assert not tunnel.failed.is_set() and not tunnel.stopped.is_set()
    assert tunnel.status()["recovery"]["retry_in_seconds"] > 0

    resolver.resolve.side_effect = None
    tunnel._monitor_once(time.monotonic() + 3)
    assert tunnel.status()["connected"] is True
    client.tunnel_token.assert_called_once_with("account", "existing")


def test_monitor_leaves_connector_running_after_native_reconnect(controlled_service):
    tunnel, _, client, ca = controlled_service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    connector = FakeProcess.instances[0]
    now = time.monotonic()
    tunnel._monitor_once(now)
    connector.connected = False

    tunnel._monitor_once(now + 1)
    tunnel._monitor_once(now + 2)
    assert tunnel.status()["running"] and not tunnel.status()["connected"]

    connector.connected = True
    tunnel._monitor_once(now + 3)
    assert tunnel.status()["connected"]
    assert tunnel.status()["recovery"]["unready_seconds"] is None
    assert connector.stops == 0
    client.tunnel_token.assert_called_once()


def test_monitor_fetches_new_token_when_reused_token_does_not_reconnect(controlled_service):
    tunnel, _, client, ca = controlled_service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    now = time.monotonic()
    tunnel._monitor_once(now)
    original = FakeProcess.instances[0]
    original.connected = False
    client.tunnel_token.return_value = "new-runtime-token"

    tunnel._monitor_once(now + 1)
    tunnel._monitor_once(now + 3)
    replacement = FakeProcess.instances[1]
    assert original.stops == 1
    assert replacement.token == "runtime-private"
    client.tunnel_token.assert_called_once()

    replacement.connected = False
    tunnel._monitor_once(now + 9)
    assert replacement.stops == 1
    assert FakeProcess.instances[2].token == "new-runtime-token"
    assert client.tunnel_token.call_count == 2
    assert not tunnel.failed.is_set() and not tunnel.stopped.is_set()
    client.ensure_dns.assert_not_called()
    client.configure_ingress.assert_not_called()


def test_monitor_keeps_connector_that_reconnected_during_token_fetch(controlled_service):
    tunnel, _, client, ca = controlled_service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    connector = FakeProcess.instances[0]
    connector.connected = False

    def fetch_token(*_args):
        connector.connected = True
        return "unused-token"

    client.tunnel_token.side_effect = fetch_token
    tunnel._monitor_once(time.monotonic() + 5)

    assert tunnel.status()["connected"]
    assert len(FakeProcess.instances) == 1
    assert connector.stops == 0
    assert client.tunnel_token.call_count == 2


def test_monitor_honors_activation_received_during_operation(controlled_service):
    tunnel, _, client, ca = controlled_service
    confirm_existing_origin(tunnel, ca)
    release_operation = Event()
    operation = tunnel.operations.start("inspect-publication", lambda _progress: release_operation.wait(5))
    try:
        activation = activate(tunnel, ca)
        assert activation["activated"] and not activation["running"]
        tunnel._monitor_once(time.monotonic())
        client.tunnel_token.assert_not_called()
    finally:
        release_operation.set()

    assert wait_operation(tunnel, operation)["state"] == "succeeded"
    tunnel._monitor_once(time.monotonic())
    assert tunnel.status()["connected"]
    client.tunnel_token.assert_called_once()


def test_connector_cannot_start_after_close_during_token_fetch(controlled_service):
    tunnel, _, client, ca = controlled_service
    confirm_existing_origin(tunnel, ca)
    fetching_token, release_token = Event(), Event()

    def fetch_token(*_args):
        fetching_token.set()
        assert release_token.wait(5)
        return "late-token"

    client.tunnel_token.side_effect = fetch_token
    operation = activate(tunnel, ca)
    try:
        assert fetching_token.wait(2)
        tunnel.close()
    finally:
        release_token.set()
    tunnel.operations.worker.join(timeout=2)

    assert not FakeProcess.instances
    assert wait_operation(tunnel, operation)["state"] == "interrupted"


def test_unexpected_connector_death_requests_supervisor_recovery(service):
    tunnel, _, _, ca = service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    FakeProcess.instances[0].returncode = 17
    assert tunnel.stopped.wait(2)
    assert tunnel.failed.is_set()
    assert tunnel.status()["error_code"] == "connector_exited"


def test_planned_shutdown_stops_child_without_reporting_failure(service):
    tunnel, _, _, ca = service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    process = FakeProcess.instances[0]
    tunnel.close()
    assert process.stops == 1
    assert not tunnel.failed.is_set()
    assert not tunnel.status()["running"]


def test_status_separates_connected_state_and_invalidates_changed_runtime_identity(service):
    tunnel, _, _, ca = service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    FakeProcess.instances[0].connected = False
    assert tunnel.status()["running"] and not tunnel.status()["connected"]
    tunnel.configuration.configure({"tunnel_id": "other"}, validate_credentials=False)
    assert not tunnel.status()["ingress_ready"]


def test_runtime_identity_transition_stops_previous_child_before_starting_new(service):
    tunnel, _, client, ca = service
    confirm_existing_origin(tunnel, ca)
    wait_operation(tunnel, activate(tunnel, ca))
    previous = FakeProcess.instances[0]
    tunnel.configuration.configure({"tunnel_id": "other", "provisioned_gateway_url": "https://localhost:39390", "provisioned_ca_file": str(ca)}, validate_credentials=False)
    wait_operation(tunnel, activate(tunnel, ca))
    assert previous.stops == 1
    assert len(FakeProcess.instances) == 2
    assert tunnel.status()["running"] and tunnel.status()["ingress_ready"]


def test_install_update_and_rollback_are_asynchronous(service, monkeypatch):
    tunnel, _, _, _ = service
    installer = Mock()
    installer.install.return_value = {"version": "2026.10.7"}
    installer.rollback.return_value = {"version": "2026.10.6"}
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.CloudflaredInstaller", Mock(return_value=installer))
    for action in ("install-cloudflared", "update-cloudflared"):
        operation = tunnel.rpc("cloudflare-tunnel." + action, {"confirm": True, "version": "2026.10.7", "adopt": True})
        assert wait_operation(tunnel, operation)["result"] == {"version": "2026.10.7"}
    operation = tunnel.rpc("cloudflare-tunnel.rollback-cloudflared", {"confirm": True})
    assert wait_operation(tunnel, operation)["result"] == {"version": "2026.10.6"}
    installer.rollback.assert_called_once_with(True)


@pytest.mark.parametrize("outcome", ["updated", "already_current", "replacement_failed", "catalog_unavailable"])
def test_update_active_external_restores_integrated_connector_after_replacement(service, monkeypatch, outcome):
    tunnel, _, _, ca = service
    confirm_existing_origin(tunnel, ca)
    assert wait_operation(tunnel, activate(tunnel, ca))["state"] == "succeeded"
    previous = FakeProcess.instances[0]
    binary = Path(previous.executable)
    revision = active_binary_revision(tunnel.configuration.settings(), str(binary))
    initial_selection = tunnel.configuration.settings()
    release = Mock(return_value={"released": True} if outcome != "catalog_unavailable" else {})
    monkeypatch.setattr(tunnel, "_release_catalog_executable", release)

    def update(confirm, executable, progress, *, before_replace):
        assert confirm and executable == str(binary)
        assert previous.status()["running"] and binary.read_bytes() == b"installed"
        if outcome == "already_current":
            return {"status": outcome, "executable": executable, "version": "2026.12.1"}
        before_replace()
        assert not previous.status()["running"]
        if outcome == "replacement_failed":
            raise TunnelError("update_permission_denied", "Não foi possível trocar o arquivo.")
        binary.write_bytes(b"updated")
        return {"status": outcome, "executable": executable, "version": "2026.12.1"}

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.CloudflaredInstaller.update_external", Mock(side_effect=update))

    operation = tunnel.rpc("cloudflare-tunnel.update-active-cloudflared", {"confirm": True, "binary_revision": revision})
    result = wait_operation(tunnel, operation)

    assert tunnel.configuration.settings() == initial_selection
    if outcome == "already_current":
        assert result["result"]["status"] == "already_current"
        release.assert_not_called()
    else:
        release.assert_called_once_with({"executable": str(binary), "confirm": True})
    if outcome == "catalog_unavailable":
        assert result["error_code"] == "executable_in_use"
    elif outcome == "replacement_failed":
        assert result["error_code"] == "update_permission_denied"
    else:
        assert result["result"]["status"] == outcome
    restarted = outcome in {"updated", "replacement_failed"}
    assert previous.stops == int(restarted)
    assert len(FakeProcess.instances) == 1 + int(restarted)
    assert tunnel.status()["running"] and tunnel.status()["cloudflared_running_executable"] == str(binary)
    assert binary.read_bytes() == (b"updated" if outcome == "updated" else b"installed")


def test_update_active_managed_installs_new_release_and_releases_previous_binary(service, monkeypatch):
    tunnel, _, _, _ = service
    base = cloudflared_bin_path(tunnel.root)
    name = Path(tunnel.configuration.settings()["cloudflared_executable"]).name
    previous = base / "versions" / "2026.11.1" / name
    installed = base / "versions" / "2026.12.1" / name
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"old release")
    previous.chmod(0o700)
    tunnel.configuration.configure_executable({"cloudflared_executable": str(previous)})
    revision = active_binary_revision(tunnel.configuration.settings(), str(previous))
    installer = Mock()
    installer.install.return_value = {"executable": str(installed), "version": "2026.12.1"}
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.CloudflaredInstaller", Mock(return_value=installer))
    release = Mock(return_value={"released": True})
    monkeypatch.setattr(tunnel, "_release_catalog_executable", release)

    operation = tunnel.rpc("cloudflare-tunnel.update-active-cloudflared", {"confirm": True, "binary_revision": revision})
    result = wait_operation(tunnel, operation)

    assert result["result"] == {"executable": str(installed), "version": "2026.12.1", "status": "updated"}
    installer.install.assert_called_once()
    installer.update_external.assert_not_called()
    release.assert_called_once_with({"executable": str(previous), "confirm": True})


def test_update_active_rejects_stale_revision_and_client_selected_path(service, monkeypatch):
    tunnel, _, _, _ = service
    installer = Mock()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.service.CloudflaredInstaller", installer)
    payload = {"confirm": True, "binary_revision": "0" * 64}

    with pytest.raises(TunnelError) as error:
        tunnel.rpc("cloudflare-tunnel.update-active-cloudflared", {**payload, "executable": "cloudflared"})
    assert error.value.code == "invalid_arguments"
    result = wait_operation(tunnel, tunnel.rpc("cloudflare-tunnel.update-active-cloudflared", payload))
    assert result["error_code"] == "stale_binary_selection"
    installer.assert_not_called()


def test_service_rejects_unknown_method_and_non_object_parameters(service):
    tunnel, _, _, _ = service
    with pytest.raises(TunnelError):
        tunnel.rpc("cloudflare-tunnel.unknown", {})
    with pytest.raises(TunnelError):
        tunnel.rpc("cloudflare-tunnel.status", None)


def test_parent_death_stops_posix_wrapper_without_spawning_orphan(tmp_path, monkeypatch):
    import onmyoji_daemon.cloudflare_tunnel.service as module
    parent = {"pid": 123}
    monkeypatch.setattr(module, "os", SimpleNamespace(name="posix", environ={"ONMYOJI_SUPERVISOR_PID": "123"}, getppid=lambda: parent["pid"]))
    tunnel = TunnelService(tmp_path, tmp_path / "configs" / "tunnel")
    try:
        parent["pid"] = 999
        assert tunnel.stopped.wait(2)
        assert not tunnel.failed.is_set()
    finally:
        tunnel.close()


def test_entrypoint_responds_without_miniapps_configuration_or_cloudflared(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    source = Path(__file__).resolve().parents[1] / "src"
    temporary = tmp_path / "tmp"; temporary.mkdir()
    environment = {**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1", "TEMP": str(temporary), "TMP": str(temporary), "TMPDIR": str(temporary)}
    process = subprocess.Popen([sys.executable, "-B", "-m", "onmyoji_daemon.cloudflare_tunnel", "--onmyoji-root", str(tmp_path), "--data-dir", str(tmp_path / "configs" / "tunnel"), "--port", str(port), "--token", "ephemeral-test"], env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                ping = call("127.0.0.1", port, "ephemeral-test", "ping", timeout=0.2)
                break
            except OSError:
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError(process.communicate(timeout=2))
                time.sleep(0.02)
        assert ping["service"] == "cloudflare-tunnel"
        assert not call("127.0.0.1", port, "ephemeral-test", "cloudflare-tunnel.status")["configured"]
        call("127.0.0.1", port, "ephemeral-test", "shutdown")
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill(); process.wait(timeout=5)
