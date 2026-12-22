"""Seleção da origem OAuth entre o catálogo de hosts, o painel antigo e o Gateway."""
from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon import web_panel_origin
from onmyoji_daemon.callbacks.service import CallbacksService
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.oauth_broker import OAuthError
from onmyoji_daemon.public_hosts import proof, validation
from onmyoji_daemon.registry import SERVICES
from onmyoji_daemon.supervision.publication import PublicationCoordinator
from onmyoji_daemon.web_panel_hosts import panel_hosts_path


PANEL = "https://painel.example.com"
PREVIOUS = "https://antigo.example.com"


def _running(service):
    return SimpleNamespace(spec=SERVICES[service], process=SimpleNamespace(poll=lambda: None),
                           state="running", generation="current", port=None)


@pytest.fixture
def publication(tmp_path, monkeypatch):
    callbacks = CallbacksService(tmp_path, tmp_path / "configs/daemon/services/callbacks",
                                 SERVICES["callbacks"].publication_port)
    callbacks.http_ready = True
    callbacks.tls_dir.mkdir(parents=True)
    (callbacks.tls_dir / "ca.pem").touch()

    def rpc(service, method, params, **_kwargs):
        if method == "gateway.status":
            return {"ready": True, "http_url": "https://localhost:39390", "ca_file": "ca.pem"}
        if method == "gateway.publication.sync":
            return {"listeners": [{**item, "enabled": True} for item in params["listeners"]]}
        assert service == "callbacks"
        return callbacks.rpc(method, params)

    coordinator = PublicationCoordinator(tmp_path, {"callbacks": _running("callbacks")}, rpc)
    monkeypatch.setattr(coordinator, "_transport_ready", lambda listener: True)
    monkeypatch.setattr(web_panel_origin, "_active_panel", lambda root: {"server_name": "local.example.com", "port": 443})
    return coordinator, callbacks


def _legacy_panel(root):
    path = panel_hosts_path(root)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"origins": [PREVIOUS, PANEL], "oauth_origin": PREVIOUS}), encoding="utf-8")


def _assert_unavailable(callbacks):
    status = callbacks.publication_status()
    assert not status["web_ready"] and not status["legacy_ready"]
    with pytest.raises(OAuthError):
        callbacks.rpc("callbacks.oauth.callback-url", {"integration": "email"})


def test_single_verified_host_is_automatic_until_a_second_host_requires_selection(publication, monkeypatch):
    coordinator, callbacks = publication
    hosts = coordinator.hosts
    coordinator.reconcile()
    assert callbacks.publication_status()["web_origin"] == "https://local.example.com"
    hosts.save("painel", 0, origin=PANEL)
    coordinator.reconcile()
    _assert_unavailable(callbacks)
    monkeypatch.setattr(validation, "_probe", lambda *_: ("verified", "server_public_address", 200))
    coordinator.validation.probe("painel", "callbacks", 1)
    coordinator.reconcile()
    assert callbacks.rpc("callbacks.oauth.callback-url", {"integration": "email"})["callbackUrl"] == PANEL + "/oauth/mcp/email/callback"
    assert callbacks.publication_status()["gateway_ready"] is False
    hosts.save("outro", 1, origin=PREVIOUS)
    coordinator.reconcile()
    _assert_unavailable(callbacks)
    hosts.bind("callbacks", 2, host="painel")
    coordinator.services["gateway"] = _running("gateway")
    coordinator.reconcile()
    status = callbacks.publication_status()
    assert status["web_ready"] and status["legacy_ready"]
    assert status["web_origin"] == status["public_origin"] == PANEL


def test_explicit_preference_overrides_legacy_only_with_a_valid_proof(publication, tmp_path, monkeypatch):
    coordinator, callbacks = publication
    _legacy_panel(tmp_path)
    coordinator.hosts.save("painel", 0, origin=PANEL)
    check = coordinator.validation
    attempt = check.start_external("painel", "callbacks", 1)
    target = urlsplit(attempt["url"])
    assert proof.receive(tmp_path, "callbacks", target.path, "GET", target.netloc)
    receipt = check.confirm_external("painel", "callbacks", 1, attempt["nonce"])
    coordinator.reconcile()
    assert callbacks.publication_status()["web_origin"] == PREVIOUS
    coordinator.hosts.bind("callbacks", 1, host="painel")
    coordinator.reconcile()
    assert callbacks.publication_status()["web_origin"] == PANEL
    monkeypatch.setattr(validation.time, "time", lambda: receipt["expires_at"])
    coordinator.reconcile()
    _assert_unavailable(callbacks)
    assert coordinator.hosts.resolve("callbacks")["alias"] == "painel"


@pytest.mark.parametrize(("service", "scope", "code"), [
    ("callbacks", "server_local_address", "verified"),
    ("callbacks", "server_public_address", "wrong_instance"),
    ("web-ui", "server_public_address", "verified"),
])
def test_inadequate_proof_cannot_enable_the_preference_or_legacy_origin(publication, tmp_path, monkeypatch,
                                                                        service, scope, code):
    coordinator, callbacks = publication
    _legacy_panel(tmp_path)
    coordinator.hosts.save("painel", 0, origin=PANEL)
    coordinator.hosts.bind("callbacks", 1, host="painel")
    monkeypatch.setattr(validation, "_probe", lambda *_: (code, scope, 200))
    coordinator.validation.probe("painel", service, 2)
    coordinator.reconcile()
    _assert_unavailable(callbacks)


def test_disabled_tunnel_and_invalid_catalog_do_not_switch_to_the_previous_host(publication, tmp_path):
    coordinator, callbacks = publication
    _legacy_panel(tmp_path)
    tunnels = CloudflareManagementCatalog(tmp_path)
    with tunnels.transaction() as state:
        state["tunnels"]["painel"] = {"destination_type": "instance", "hostname": "painel.example.com",
                                       "enabled": False, "configuration_pending": False, "tunnel_id": "fixture"}
    coordinator.hosts.save("painel", 0, tunnel="painel")
    coordinator.hosts.bind("callbacks", 1, host="painel")
    coordinator.reconcile()
    _assert_unavailable(callbacks)
    coordinator.hosts.path.write_text("{", encoding="utf-8")
    coordinator.reconcile()
    _assert_unavailable(callbacks)


@pytest.mark.parametrize("explicit", [True, False])
def test_dedicated_mini_app_host_is_never_a_callback_origin(publication, tmp_path, monkeypatch, explicit):
    coordinator, callbacks = publication
    _legacy_panel(tmp_path)
    coordinator.hosts.save("app", 0, origin=PREVIOUS, mini_app="agenda")
    if explicit:
        coordinator.hosts.bind("callbacks", 1, host="app")
    monkeypatch.setattr(validation, "_probe", lambda *_: ("verified", "server_public_address", 200))
    coordinator.validation.probe("app", "callbacks", coordinator.hosts.read()["revision"])
    coordinator.reconcile()
    _assert_unavailable(callbacks)
