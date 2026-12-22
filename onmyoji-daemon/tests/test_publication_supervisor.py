"""Contratos de identidade, geração e reconciliação da publicação no Daemon."""
from __future__ import annotations

from dataclasses import replace
import json
import socket
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon.rpc import RpcError
from onmyoji_daemon.state_layout import service_tls_path
from onmyoji_daemon.supervisor import Supervisor


def running(service, generation="one"):
    service.process = SimpleNamespace(poll=lambda: None)
    service.state, service.generation = "running", generation


def test_internal_publication_writes_cannot_be_forwarded_by_administrative_rpc(tmp_path):
    supervisor = Supervisor(tmp_path)
    for method in ("gateway.publication.sync", "gateway.publication.unavailable", "gateway.publication.context", "mini-apps.publication.update", "callbacks.publication.update", "cloudflare-management.activate"):
        with pytest.raises(RpcError) as caught:
            supervisor.handle(method, {"owner": "mini-apps"})
        assert caught.value.code == "internal_operation"
    supervisor.rpc.close()


def test_declarations_cannot_publish_another_port_prefix_or_ca(tmp_path):
    supervisor = Supervisor(tmp_path)
    coordinator = supervisor.publications
    ca = service_tls_path(tmp_path, "callbacks") / "ca.pem"
    ca.parent.mkdir(parents=True)
    ca.write_text("public-certificate", encoding="utf-8")
    listener = {"path_prefix": "oauth", "target": "https://127.0.0.1:39393", "ca_file": str(ca), "ready": True}
    valid = {"schema_version": 1, "listeners": [listener]}
    assert coordinator.validate_description("callbacks", valid)["listeners"][0]["target"] == listener["target"]
    for patch in ({"target": "https://example.com:39393"}, {"target": "https://127.0.0.1:39390"}, {"path_prefix": "reikon"}, {"owner": "reikon"}, {"ca_file": str(tmp_path / "elsewhere.pem")}):
        with pytest.raises(RpcError) as caught:
            coordinator.validate_description("callbacks", {"schema_version": 1, "listeners": [{**listener, **patch}]})
        assert caught.value.code == "invalid_publication"
    for malformed in (None, [], "invalid"):
        with pytest.raises(RpcError) as caught:
            coordinator.validate_description("callbacks", malformed)
        assert caught.value.code == "invalid_publication"
    supervisor.rpc.close()


def test_busy_same_generation_publisher_keeps_confirmed_declaration(tmp_path, monkeypatch):
    supervisor = Supervisor(tmp_path)
    gateway, callbacks = supervisor.services["gateway"], supervisor.services["callbacks"]
    running(gateway)
    running(callbacks)
    listener = {"path_prefix": "oauth", "target": "http://127.0.0.1:39393", "ready": True}
    coordinator = supervisor.publications
    coordinator.descriptions["callbacks"] = ("one", {"schema_version": 1, "listeners": [listener]}, 0)
    calls = []

    def request(name, method, params, **kwargs):
        calls.append((name, method, params))
        if method == "gateway.status":
            return {"ready": True, "http_url": "https://localhost:39390", "ca_file": "ca.pem"}
        if method == "gateway.publication.sync":
            return {"listeners": [{**item, "enabled": True} for item in params["listeners"]]}
        return None

    coordinator.request = request
    monkeypatch.setattr(coordinator, "_transport_ready", lambda _listener: True)
    coordinator.reconcile()
    sync = next(params for _name, method, params in calls if method == "gateway.publication.sync")
    assert sync["owner"] == "callbacks" and sync["generation"] == "one"
    assert sync["listeners"] == [listener]
    supervisor.rpc.close()


def test_old_generation_description_is_never_applied(tmp_path):
    supervisor = Supervisor(tmp_path)
    coordinator = supervisor.publications
    running(supervisor.services["gateway"])
    callbacks = supervisor.services["callbacks"]
    running(callbacks)
    ca = service_tls_path(tmp_path, "callbacks") / "ca.pem"
    ca.parent.mkdir(parents=True)
    ca.touch()
    methods = []

    def request(name, method, params, **kwargs):
        methods.append(method)
        if method == "gateway.status":
            return {"ready": True, "http_url": "https://localhost:39390", "ca_file": "ca.pem"}
        if method == "callbacks.publication.describe":
            callbacks.generation = "restarted"
            return {"schema_version": 1, "listeners": [{"path_prefix": "oauth", "target": "https://127.0.0.1:39393", "ca_file": str(ca), "ready": True}]}
        return None

    coordinator.request = request
    coordinator.reconcile()
    assert "gateway.publication.sync" not in methods
    assert "callbacks.publication.update" not in methods
    supervisor.rpc.close()


def test_intentional_nonzero_exit_is_not_recovered(tmp_path, monkeypatch):
    supervisor = Supervisor(tmp_path)
    service = supervisor.services["cloudflare-management"]
    service.process = SimpleNamespace(poll=lambda: 1, returncode=1)
    service.enabled, service.intentional_stop = True, True
    calls = []
    monkeypatch.setattr(supervisor, "start", lambda name: calls.append(name))
    supervisor._recover_enabled_services_once()
    assert supervisor.status("cloudflare-management")["state"] == "stopped"
    assert calls == []
    supervisor.rpc.close()


def test_outbound_reconciliation_skips_a_busy_service(tmp_path):
    supervisor = Supervisor(tmp_path)
    service = supervisor.services["mini-apps"]
    service.outbound_lock.acquire()
    try:
        assert supervisor._call_service("mini-apps", "mini-apps.publication.describe", {}, skip_busy=True) is None
    finally:
        service.outbound_lock.release()
        supervisor.rpc.close()


def test_publisher_cannot_target_supervisor_rpc_or_announce_ambiguous_contract(tmp_path):
    supervisor = Supervisor(tmp_path)
    mini = supervisor.services["mini-apps"]
    listener = {"path_prefix": "a", "target": "http://127.0.0.1:39391", "ready": True}
    try:
        for patch in ({"target": "http://127.0.0.1:\n39391"}, {"ready": "true"}, {"path_prefix": "internal"}, {"path_prefix": "../a"}):
            with pytest.raises(RpcError) as caught:
                supervisor.publications.validate_description("mini-apps", {"schema_version": 1, "listeners": [{**listener, **patch}]})
            assert caught.value.code == "invalid_publication"
        with pytest.raises(RpcError):
            supervisor.publications.validate_description("mini-apps", {"schema_version": True, "listeners": [listener]})
        mini.spec = replace(mini.spec, publication_port=supervisor.rpc.port)
        with pytest.raises(RpcError) as caught:
            supervisor.publications.validate_description("mini-apps", {"schema_version": 1, "listeners": [{**listener, "target": f"http://127.0.0.1:{supervisor.rpc.port}"}]})
        assert caught.value.code == "invalid_publication"
    finally:
        supervisor.rpc.close()


def test_publication_snapshot_reports_last_confirmation_and_sanitized_conflict(tmp_path, monkeypatch):
    supervisor = Supervisor(tmp_path)
    gateway, callbacks = supervisor.services["gateway"], supervisor.services["callbacks"]
    running(gateway)
    running(callbacks)
    coordinator = supervisor.publications
    listener = {"path_prefix": "oauth", "target": "http://127.0.0.1:39393", "ready": True}
    coordinator.descriptions["callbacks"] = ("one", {"schema_version": 1, "listeners": [listener]}, float("inf"))
    snapshots, rejected = [], []

    def request(name, method, params, **kwargs):
        if method == "gateway.status":
            return {"ready": True, "http_url": "https://localhost:39390", "ca_file": "ca.pem"}
        if method == "gateway.publication.sync":
            if rejected:
                raise RpcError("token=must-not-leak", "prefix_conflict", {"token": "must-not-leak"})
            return {"listeners": [{**listener, "enabled": True}]}
        if method == "callbacks.publication.update":
            snapshots.append(params)

    try:
        coordinator.request = request
        monkeypatch.setattr(coordinator, "_transport_ready", lambda _listener: True)
        coordinator.reconcile()
        confirmed = snapshots[-1]["confirmed_at"]
        assert confirmed and snapshots[-1]["last_error"] is None
        rejected.append(True)
        coordinator.reconcile()
        assert snapshots[-1]["confirmed_at"] == confirmed
        assert snapshots[-1]["error_code"] == "prefix_conflict"
        assert snapshots[-1]["listeners"] == []
        assert "must-not-leak" not in json.dumps(snapshots[-1])
        gateway.generation = "new"
        coordinator.reconcile()
        assert snapshots[-1]["confirmed_at"] is None
    finally:
        supervisor.rpc.close()


def test_supervisor_publishes_real_callbacks_through_gateway(tmp_path):
    """Confirma a rota HTTPS antes de gerar a URI, sem exigir Mini Apps nem um túnel."""
    import asyncio
    import ssl
    from aiohttp import ClientSession, TCPConnector

    supervisor = Supervisor(tmp_path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        callback_port = probe.getsockname()[1]
    callbacks = supervisor.services["callbacks"]
    original_command = callbacks.spec.command
    callbacks.spec = replace(callbacks.spec, publication_port=callback_port,
                             command=lambda data: original_command(data) + ["--http-port", str(callback_port)])
    gateway = supervisor.services["gateway"]
    original_gateway_command = gateway.spec.command
    gateway.spec = replace(gateway.spec, command=lambda data: original_gateway_command(data) + ["--http-port", "0"])
    try:
        assert supervisor.start("callbacks")["state"] == "running"
        assert supervisor.start("gateway")["state"] == "running"
        coordinator = supervisor.publications
        coordinator.hosts.save("painel", 0, origin="https://painel.example.com")
        coordinator.hosts.bind("callbacks", 1, host="painel")
        coordinator.reconcile()
        status = supervisor.handle("gateway.status", {})
        assert {item["path_prefix"] for item in status["listeners"] if item["ready"]} == {"oauth"}
        assert not supervisor.handle("callbacks.status", {})["publication"]["web_ready"]
        attempt = coordinator.validation.start_external("painel", "callbacks", 2)

        async def verify():
            target = urlsplit(attempt["url"])
            context = ssl.create_default_context(cafile=status["ca_file"])
            async with ClientSession(connector=TCPConnector(ssl=context)) as session:
                async with session.get(status["http_url"] + target.path, headers={"Host": target.netloc}) as response:
                    assert response.status == 200
                async with session.get(status["http_url"] + "/internal/v1/status") as response:
                    assert response.status == 404

        asyncio.run(verify())
        coordinator.validation.confirm_external("painel", "callbacks", 2, attempt["nonce"])
        coordinator.reconcile()
        uri = supervisor.handle("callbacks.oauth.callback-url", {"integration": "email"})
        assert uri["callbackUrl"] == "https://painel.example.com/oauth/mcp/email/callback"
        supervisor.stop("callbacks")
        listeners = supervisor.handle("gateway.listeners.list", {})["listeners"]
        assert all(not item["ready"] for item in listeners)
        assert supervisor.status("gateway")["state"] == "running"
    finally:
        supervisor.stop("callbacks")
        supervisor.stop("gateway")
        supervisor.rpc.close()
