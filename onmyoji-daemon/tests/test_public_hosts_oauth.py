"""Preferência de Callbacks, elegibilidade das rotas e diagnósticos da Web UI."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon import supervisor
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.oauth_broker import OAUTH_CALLBACKS
from onmyoji_daemon.public_hosts import oauth, proof, validation
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from onmyoji_daemon.public_hosts.exception import PublicHostError
from onmyoji_daemon.public_hosts.web import perform
from onmyoji_daemon.web_panel_hosts import panel_hosts_path


DIRECT = "https://portal.example.com:8443"
TUNNEL = "https://web.example.com"


def panel(root):
    return perform(root, "list", {})["oauth"]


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


def test_tunnel_probe_preserves_preference_until_atomic_save(tmp_path, monkeypatch):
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
    assert not view["running"] and view["effective"] is None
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


def test_external_confirmation_requires_correct_route_and_current_tunnel(tmp_path):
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
def test_local_or_failed_test_does_not_publish_the_host(tmp_path, monkeypatch, scope, code, error):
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


def test_changing_an_alias_during_probe_does_not_publish_a_result(tmp_path, monkeypatch):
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
