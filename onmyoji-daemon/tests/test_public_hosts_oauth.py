"""Preferência de Callbacks, elegibilidade das rotas e diagnósticos da Web UI."""
from __future__ import annotations

import json
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon import supervisor
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.oauth_broker import OAUTH_CALLBACKS
from onmyoji_daemon.public_hosts import callbacks, oauth, proof, validation
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from onmyoji_daemon.public_hosts.exception import PublicHostError
from onmyoji_daemon.public_hosts.web import perform
from onmyoji_daemon.web_panel_hosts import panel_hosts_path


DIRECT = "https://portal.example.com:8443"
TUNNEL = "https://web.example.com"


def panel(root):
    return perform(root, "list", {})["oauth"]


@pytest.fixture
def ready_listener(monkeypatch):
    monkeypatch.setattr(callbacks, "callback_status", lambda root: (True, None))
    monkeypatch.setattr(callbacks, "callback_connection", Mock())


def tunnels(root):
    inventory = CloudflareManagementCatalog(root)
    with inventory.transaction() as state:
        for alias, destination in (("web", "instance"), ("notas", "mini-app"), ("redirect", "forward"),
                                   ("desativado", "instance"), ("pendente", "instance")):
            state["tunnels"][alias] = {"destination_type": destination, "hostname": alias + ".example.com",
                                       "enabled": alias != "desativado", "configuration_pending": alias == "pendente",
                                       "tunnel_id": "sample"}
            if destination == "mini-app":
                state["tunnels"][alias]["mini_app"] = "notas"
    return inventory


def test_tunnel_probe_preserves_preference_until_atomic_save(tmp_path, monkeypatch, ready_listener):
    inventory = tunnels(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("direto", 0, origin=DIRECT)
    catalog.save("app", 1, origin="https://app.example.com", mini_app="agenda")
    catalog.bind("webhooks", 2, host="direto")
    perform(tmp_path, "oauth_save", {"revision": 3, "origin": DIRECT})
    before = catalog.read()
    view = panel(tmp_path)
    assert view["preferred"] == view["selected"] == DIRECT
    assert {item["origin"] for item in view["options"]} == {DIRECT, TUNNEL}
    assert {item["path"] for item in view["callbacks"]} == set(OAUTH_CALLBACKS)
    assert view["running"] and view["effective"] is None
    assert "web" not in before["hosts"]

    def verify(origin, target, expected):
        assert origin == TUNNEL
        assert proof.receive(tmp_path, "callbacks", target, "GET", urlsplit(origin).netloc) == expected
        return "verified", "server_public_address", 200

    monkeypatch.setattr(validation, "_probe", verify)
    choice = {"revision": 4, "origin": TUNNEL}
    assert perform(tmp_path, "oauth_test", choice)["message"]
    assert catalog.read() == before
    assert panel(tmp_path)["preferred"] == DIRECT
    perform(tmp_path, "oauth_save", choice)
    state = catalog.read()
    assert state["revision"] == 5
    assert state["bindings"] == {"webhooks": {"preferred_host": "direto"}, "callbacks": {"preferred_host": "web"}}
    assert state["hosts"]["web"]["access"] == {"type": "tunnel", "tunnel_alias": "web", "route": "web.example.com"}
    assert panel(tmp_path)["preferred"] == panel(tmp_path)["selected"] == TUNNEL
    assert oauth.resolve_callback_host(catalog, validation.HostValidation(catalog)) == (TUNNEL, True, False)
    with pytest.raises(PublicHostError, match="revisão"):
        perform(tmp_path, "oauth_save", {"origin": DIRECT, "revision": 4})
    with inventory.transaction() as changes:
        changes["tunnels"]["web"]["enabled"] = False
    view = panel(tmp_path)
    assert view["preferred"] == TUNNEL and view["selected"] is None and view["issue"]
    assert oauth.resolve_callback_host(catalog, validation.HostValidation(catalog)) == (TUNNEL, False, False)
    perform(tmp_path, "oauth_save", {"revision": 5, "origin": ""})
    assert catalog.read()["bindings"] == {"webhooks": {"preferred_host": "direto"}}
    assert panel(tmp_path)["selected"] == DIRECT


@pytest.mark.parametrize("origin", [None, 3, "https://other.example.com", "https://app.example.com",
                                    "https://notas.example.com", "https://redirect.example.com",
                                    "https://desativado.example.com", "https://pendente.example.com", DIRECT + "/"])
def test_requests_can_only_use_an_available_exact_panel_origin(tmp_path, origin):
    tunnels(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("app", 0, origin="https://app.example.com", mini_app="agenda")
    catalog.save("direto", 1, origin=DIRECT)
    for action in ("oauth_test", "oauth_external_start", "oauth_save"):
        with pytest.raises(PublicHostError):
            perform(tmp_path, action, {"revision": 2, "origin": origin})
    assert not (tmp_path / "tmp/public-host-proofs").exists()
    assert catalog.read()["bindings"] == {}


def test_external_confirmation_requires_correct_route_and_current_tunnel(tmp_path, ready_listener):
    inventory = tunnels(tmp_path)
    params = {"revision": 0, "origin": TUNNEL}
    assert panel(tmp_path)["selected"] == TUNNEL
    attempt = perform(tmp_path, "oauth_external_start", params)
    target = urlsplit(attempt["url"])
    confirm = {**params, "nonce": attempt["nonce"]}
    with pytest.raises(PublicHostError, match="ainda não chegou"):
        perform(tmp_path, "oauth_external_confirm", confirm)
    assert proof.receive(tmp_path, "callbacks", target.path, "GET", target.netloc)
    assert perform(tmp_path, "oauth_external_confirm", confirm)["message"]
    assert panel(tmp_path)["options"] == [{"alias": "web", "origin": TUNNEL, "verified": True}]
    assert not PublicHostCatalog(tmp_path).path.exists()
    with inventory.transaction() as state:
        state["tunnels"]["web"]["tunnel_id"] = "substituido"
    with pytest.raises(PublicHostError, match="mudou durante o teste"):
        perform(tmp_path, "oauth_external_confirm", confirm)
    assert not panel(tmp_path)["options"][0]["verified"]
    with pytest.raises(PublicHostError, match="inválido"):
        perform(tmp_path, "oauth_external_confirm", {**params, "nonce": None})


@pytest.mark.parametrize(("scope", "code", "error"), [("server_local_address", "verified", "local_only"),
                                                      ("server", "dns_failed", "dns_failed")])
def test_local_or_failed_test_does_not_publish_the_host(tmp_path, monkeypatch, ready_listener, scope, code, error):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("painel", 0, origin=DIRECT)
    monkeypatch.setattr(validation, "_probe", lambda *_: (code, scope, None))
    with pytest.raises(PublicHostError) as caught:
        perform(tmp_path, "oauth_test", {"revision": 1, "origin": DIRECT})
    assert caught.value.code == error
    assert not panel(tmp_path)["options"][0]["verified"]
    assert oauth.resolve_callback_host(catalog, validation.HostValidation(catalog)) == (DIRECT, False, False)


def test_tunnel_alias_collision_never_overwrites_or_probes_the_direct_host(tmp_path):
    tunnels(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("web", 0, origin=DIRECT)
    view = panel(tmp_path)
    assert view["issue"] and not view["selected"]
    assert [item["origin"] for item in view["options"]] == [DIRECT]
    with pytest.raises(PublicHostError):
        perform(tmp_path, "oauth_save", {"revision": 1, "origin": TUNNEL})
    assert catalog.read()["hosts"]["web"]["origin"] == DIRECT
    catalog.rename("web", "direto", 1)
    perform(tmp_path, "oauth_save", {"revision": 2, "origin": TUNNEL})
    assert panel(tmp_path)["preferred"] == TUNNEL


def test_reusing_a_hostname_on_a_different_tunnel_does_not_replace_a_preference(tmp_path):
    inventory = tunnels(tmp_path)
    perform(tmp_path, "oauth_save", {"revision": 0, "origin": TUNNEL})
    with inventory.transaction() as state:
        state["tunnels"]["novo"] = state["tunnels"].pop("web")
    view = panel(tmp_path)
    assert view["issue"] and view["preferred"] == TUNNEL and not view["options"]
    with pytest.raises(PublicHostError):
        perform(tmp_path, "oauth_save", {"revision": 1, "origin": TUNNEL})
    assert PublicHostCatalog(tmp_path).read()["bindings"]["callbacks"]["preferred_host"] == "web"


def test_changing_an_alias_during_probe_does_not_publish_a_result(tmp_path, monkeypatch, ready_listener):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("painel", 0, origin=DIRECT)

    def rename(*_args):
        catalog.rename("painel", "novo", 1)
        return "verified", "server_public_address", 200

    monkeypatch.setattr(validation, "_probe", rename)
    with pytest.raises(PublicHostError, match="vínculo do host mudou"):
        perform(tmp_path, "oauth_test", {"revision": 1, "origin": DIRECT})
    assert not panel(tmp_path)["options"][0]["verified"]


def test_old_origins_remain_visible_until_a_preference_is_chosen(tmp_path):
    tunnels(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("direto", 0, origin=DIRECT)
    path = panel_hosts_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"origins": [DIRECT]}), encoding="utf-8")
    view = panel(tmp_path)
    assert view["selected"] == DIRECT and view["preferred"] is None and "anterior" in view["issue"]
    path.write_text(json.dumps({"origins": [DIRECT, TUNNEL]}), encoding="utf-8")
    assert not panel(tmp_path)["selected"]
    path.write_text("{", encoding="utf-8")
    assert "hosts.json" in panel(tmp_path)["issue"]
    perform(tmp_path, "oauth_save", {"revision": 1, "origin": TUNNEL})
    assert panel(tmp_path)["selected"] == TUNNEL
    assert path.read_text(encoding="utf-8") == "{"


def test_status_exposes_only_the_active_service_origin(tmp_path, monkeypatch):
    monkeypatch.setattr(callbacks, "callback_connection", Mock())
    monkeypatch.setattr(supervisor, "endpoint", lambda _: ("127.0.0.1", 4000, "private"))
    status = {"http_ready": False, "publication": {"web_ready": True, "web_origin": DIRECT,
                                                   "legacy_ready": True, "public_origin": TUNNEL, "ca_file": "private"}}
    monkeypatch.setattr(oauth, "call", lambda *args, **kwargs: status)
    assert oauth.callback_status(tmp_path) == (False, None)
    status["http_ready"] = True
    assert oauth.callback_origin(tmp_path) == DIRECT
    view = panel(tmp_path)
    assert view["running"] and view["effective"] == DIRECT and "private" not in json.dumps(view)
    status["publication"]["web_ready"] = False
    assert oauth.callback_origin(tmp_path) == TUNNEL
    status["publication"]["legacy_ready"] = False
    assert oauth.callback_status(tmp_path) == (True, None)
    del status["publication"]
    assert oauth.callback_status(tmp_path) == (True, None)


@pytest.mark.parametrize(("state", "enabled", "can_start", "message"), [
    ("stopped", False, True, "desabilitado"),
    ("stopped", True, True, "parado"),
    ("failed", True, True, "falhou"),
    ("starting", True, False, "ainda não está pronto"),
    ("running", True, False, "ainda não está pronto"),
])
def test_unavailable_listener_blocks_new_proofs_but_preserves_preferences(
        tmp_path, monkeypatch, state, enabled, can_start, message):
    tunnels(tmp_path)
    monkeypatch.setattr(callbacks, "callback_status", lambda root: (False, None))
    monkeypatch.setattr(supervisor, "endpoint", lambda root: ("127.0.0.1", 4000, "private"))
    rpc = Mock(return_value={"name": "callbacks", "enabled": enabled, "state": state, "last_error": "private"})
    monkeypatch.setattr(callbacks, "call", rpc)
    view = panel(tmp_path)
    assert not view["running"] and view["can_start"] is can_start
    assert message in view["service_message"] and "private" not in json.dumps(view)
    params = {"revision": 0, "origin": TUNNEL}
    for action in ("oauth_test", "oauth_external_start"):
        with pytest.raises(PublicHostError, match=message) as error:
            perform(tmp_path, action, params)
        assert error.value.code == "callbacks_unavailable"
    assert not (tmp_path / "tmp/public-host-proofs").exists()
    perform(tmp_path, "oauth_save", params)
    assert panel(tmp_path)["preferred"] == TUNNEL
    assert all(call.args[3:] == ("status", {"service": "callbacks"}) for call in rpc.call_args_list)


def test_missing_daemon_never_offers_to_enable_or_exposes_rpc_errors(tmp_path, monkeypatch):
    assert not panel(tmp_path)["can_start"]
    monkeypatch.setattr(supervisor, "endpoint", lambda root: ("127.0.0.1", 4000, "private"))
    monkeypatch.setattr(callbacks, "callback_status", lambda root: (False, None))
    monkeypatch.setattr(callbacks, "call", Mock(side_effect=[None, {"name": "telegram"}, OSError("private")]))
    for _ in range(3):
        view = panel(tmp_path)
        assert not view["running"] and not view["can_start"]
        assert "daemon" in view["service_message"] and "private" not in json.dumps(view)


@pytest.mark.parametrize("payload", [{}, {"confirm": False}, {"confirm": 1}, {"confirm": "1"},
                                     {"confirm": True, "service": "telegram"}])
def test_enabling_is_explicit_and_does_not_accept_a_service_name(tmp_path, monkeypatch, payload):
    rpc = Mock()
    monkeypatch.setattr(callbacks, "call", rpc)
    with pytest.raises(PublicHostError):
        perform(tmp_path, "oauth_enable", payload)
    rpc.assert_not_called()


@pytest.mark.parametrize(("enabled", "state", "https_ok", "expected"), [
    (False, "stopped", False, "habilitação"),
    (True, "failed", False, "falhou"),
    (True, "running", False, "HTTPS local"),
    (True, "running", True, None),
])
def test_enabling_confirms_start_and_local_tls_before_reporting_success(
        tmp_path, monkeypatch, enabled, state, https_ok, expected):
    monkeypatch.setattr(supervisor, "endpoint", lambda root: ("127.0.0.1", 4000, "private"))
    rpc = Mock(side_effect=[{"name": "callbacks", "enabled": enabled},
                            {"name": "callbacks", "state": state, "last_error": "private"}])
    monkeypatch.setattr(callbacks, "call", rpc)
    monkeypatch.setattr(callbacks, "callback_status", lambda root: (True, None))
    connection = Mock()
    if not https_ok:
        connection.connect.side_effect = OSError("private")
    monkeypatch.setattr(callbacks, "callback_connection", Mock(return_value=connection))
    if expected:
        with pytest.raises(PublicHostError, match=expected) as error:
            perform(tmp_path, "oauth_enable", {"confirm": True})
        assert "private" not in str(error.value)
    else:
        assert "iniciado" in perform(tmp_path, "oauth_enable", {"confirm": True})["message"]
        connection.close.assert_called_once()
    actions = ["enable", "start"] if enabled else ["enable"]
    assert [call.args[3:] for call in rpc.call_args_list] == [(action, {"service": "callbacks"}) for action in actions]
    assert not PublicHostCatalog(tmp_path).path.exists()
