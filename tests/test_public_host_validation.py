"""Provas HTTPS dos listeners reais e dos pontos de observação do catálogo."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
import ssl
import threading
import urllib.error
import urllib.request

import pytest

from onmyoji_daemon.callbacks.service import CallbacksService
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.gateway.service import PublicGateway
from onmyoji_daemon.miniapps import MiniAppsGateway
from onmyoji_daemon.public_hosts import callbacks as callback_control, proof, validation
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from onmyoji_daemon.public_hosts.exception import PublicHostError
from onmyoji_daemon.public_hosts.web import perform
from onmyoji_daemon.supervision.publication import PublicationCoordinator
from tests.web_admin_http import tls_certificate
from webui import start


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _client(context):
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))


def test_callbacks_proof_through_the_tls_panel_enables_the_selected_return_url(tmp_path, monkeypatch):
    """Exercita a rota HTTPS até o listener sem uma sessão administrativa ou um Gateway."""
    certificate, key = tls_certificate(tmp_path)
    browser = _client(ssl.create_default_context(cafile=str(certificate)))
    callbacks = CallbacksService(tmp_path, tmp_path / "configs/daemon/services/callbacks", 0)
    coordinator = PublicationCoordinator(tmp_path, {}, lambda *_: None)
    with ExitStack() as stack:
        callbacks.start_http()
        stack.callback(callbacks.stop_http)
        monkeypatch.setattr(start, "ROOT", tmp_path)
        monkeypatch.setattr(start, "CALLBACKS_HTTPS_PORT", callbacks.http_port)
        monkeypatch.setattr(callback_control, "CALLBACKS_HTTPS_PORT", callbacks.http_port)
        monkeypatch.setattr(callback_control, "callback_status", lambda root: (callbacks.http_ready, None))
        context = start._tls_context(certificate, key)
        panel = stack.enter_context(start._TlsProxy(("127.0.0.1", 0), context, 1, "fixture"))
        stack.enter_context(serving(panel))
        origin = f"https://127.0.0.1:{panel.server_port}"
        coordinator.hosts.save("painel", 0, origin=origin)
        perform(tmp_path, "oauth_save", {"revision": 1, "origin": origin})
        params = {"revision": 2, "origin": origin}
        attempt = perform(tmp_path, "oauth_external_start", params)
        assert not coordinator._callback_origins()["web_origin"]
        with browser.open(attempt["url"], timeout=5) as response:
            assert response.status == 200
        perform(tmp_path, "oauth_external_confirm", {**params, "nonce": attempt["nonce"]})
        callbacks.rpc("callbacks.publication.update", coordinator._callback_origins())
        assert perform(tmp_path, "list", {})["oauth"]["options"][0]["verified"] is True
        for name in ("btg", "email", "google", "mercadolivre", "mercadopago", "spotify"):
            result = callbacks.rpc("callbacks.oauth.callback-url", {"integration": name})
            assert result["callbackUrl"] == f"{origin}/oauth/mcp/{name}/callback"


def test_panel_does_not_acknowledge_a_proof_while_the_local_listener_is_down(tmp_path, monkeypatch):
    """A Web UI reconhece a rota, mas só Callbacks pode confirmar a chegada do desafio."""
    certificate, key = tls_certificate(tmp_path)
    browser = _client(ssl.create_default_context(cafile=str(certificate)))
    monkeypatch.setattr(start, "ROOT", tmp_path)
    listener = CallbacksService(tmp_path, tmp_path / "configs/daemon/services/callbacks", 0)
    monkeypatch.setattr(callback_control, "callback_status", lambda root: (True, None))
    with start._TlsProxy(("127.0.0.1", 0), start._tls_context(certificate, key), 1, "fixture") as panel, serving(panel):
        origin = f"https://127.0.0.1:{panel.server_port}"
        PublicHostCatalog(tmp_path).save("painel", 0, origin=origin)
        params = {"origin": origin, "revision": 1}
        # O RPC sozinho não basta se a CA local estiver ausente.
        with pytest.raises(PublicHostError, match="HTTPS local"):
            perform(tmp_path, "oauth_external_start", params)
        assert not (tmp_path / "tmp/public-host-proofs").exists()
        with pytest.raises(urllib.error.HTTPError) as caught:
            browser.open(origin + "/oauth/mcp/google/callback?code=private-code&state=private-state", timeout=5)
        with caught.value as error:
            body = error.read()
            assert error.code == 503 and b"private" not in body and b"127.0.0.1" not in body
            assert error.headers["Referrer-Policy"] == "no-referrer"
        listener.start_http()
        try:
            monkeypatch.setattr(start, "CALLBACKS_HTTPS_PORT", listener.http_port)
            monkeypatch.setattr(callback_control, "CALLBACKS_HTTPS_PORT", listener.http_port)
            link = perform(tmp_path, "oauth_external_start", params)
        finally:
            listener.stop_http()
        with pytest.raises(urllib.error.HTTPError) as caught:
            browser.open(link["url"], timeout=5)
        with caught.value as error:
            assert error.code == 503 and error.headers["Cache-Control"] == "no-store"
            assert error.headers.get(proof.HEADER) is None
            body = error.read().decode()
            assert "gere outro link de validação" in body and link["nonce"] not in body
        assert proof.check(tmp_path, link["nonce"])[1] is None
        with pytest.raises(PublicHostError, match="HTTPS local"):
            perform(tmp_path, "oauth_test", params)
        listener.http_port = 0
        listener.start_http()
        try:
            monkeypatch.setattr(start, "CALLBACKS_HTTPS_PORT", listener.http_port)
            monkeypatch.setattr(callback_control, "CALLBACKS_HTTPS_PORT", listener.http_port)
            new = perform(tmp_path, "oauth_external_start", params)
            with browser.open(new["url"], timeout=5) as response:
                assert response.status == 200
            perform(tmp_path, "oauth_external_confirm", {**params, "nonce": new["nonce"]})
        finally:
            listener.stop_http()


def test_panel_proof_validates_tls_and_records_independent_external_receipt(tmp_path, monkeypatch):
    certificate, key = tls_certificate(tmp_path)
    context = start._tls_context(certificate, key)
    trust = ssl.create_default_context(cafile=str(certificate))
    browser = _client(trust)
    monkeypatch.setattr(start, "ROOT", tmp_path)
    with start._TlsProxy(("127.0.0.1", 0), context, 1, "fixture") as panel, serving(panel):
        catalog = PublicHostCatalog(tmp_path)
        catalog.save("painel", 0, origin=f"https://127.0.0.1:{panel.server_port}")
        check = validation.HostValidation(catalog)
        assert check.probe("painel", "web-ui", 1)["code"] == "certificate_invalid"
        monkeypatch.setenv("SSL_CERT_FILE", str(certificate))
        local = check.probe("painel", "web-ui", 1)
        assert (local["code"], local["scope"]) == ("verified", "server_local_address")
        assert check.probe("painel", "callbacks", 1)["code"] == "route_unavailable"

        attempt = check.start_external("painel", "web-ui", 1)
        with pytest.raises(PublicHostError) as waiting:
            check.confirm_external("painel", "web-ui", 1, attempt["nonce"])
        assert waiting.value.code == "probe_waiting"
        for request in (
            urllib.request.Request(attempt["url"], method="HEAD"),
            urllib.request.Request(attempt["url"] + "?other"),
            urllib.request.Request(attempt["url"], headers={"Host": "outro.example.com"}),
        ):
            with pytest.raises(urllib.error.HTTPError) as failure:
                browser.open(request, timeout=5)
            assert failure.value.code in (400, 404)
            assert proof.check(tmp_path, attempt["nonce"])[1] is None
        with browser.open(attempt["url"], timeout=5) as response:
            assert response.status == 200 and response.headers["Cache-Control"] == "no-store"
            assert "Hosts da aplicação" in response.read().decode("utf-8")
        with pytest.raises(urllib.error.HTTPError, match="404"):
            browser.open(attempt["url"], timeout=5)
        external = check.confirm_external("painel", "web-ui", 1, attempt["nonce"])
        assert (external["code"], external["scope"]) == ("verified", "external_browser")
        assert {item["scope"] for item in check.evidence(catalog.inspect("painel")) if item["service"] == "web-ui"} == {
            "server_local_address", "external_browser",
        }
        confirmed = check.evidence(catalog.inspect("painel"))
        catalog.rename("painel", "novo-painel", 1)
        assert check.evidence(catalog.inspect("novo-painel")) == confirmed
        monkeypatch.setattr(validation.time, "time", lambda: external["expires_at"] + 1)
        assert check.evidence(catalog.inspect("novo-painel")) == []


@pytest.mark.parametrize(("status", "expected"), [(200, "wrong_instance"), (301, "redirected"), (404, "route_unavailable")])
def test_https_response_without_proof_does_not_validate(tmp_path, monkeypatch, status, expected):
    certificate, key = tls_certificate(tmp_path)
    context = start._tls_context(certificate, key)

    class OtherServer(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            if status == 301:
                self.send_header("Location", "/other")
            self.end_headers()

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), OtherServer) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        with serving(server):
            catalog = PublicHostCatalog(tmp_path)
            catalog.save("alheio", 0, origin=f"https://127.0.0.1:{server.server_port}")
            monkeypatch.setenv("SSL_CERT_FILE", str(certificate))
            result = validation.HostValidation(catalog).probe("alheio", "web-ui", 1)
    assert (result["code"], result["http_status"]) == (expected, status)


def test_gateway_dispatches_proofs_to_callbacks_and_miniapps(tmp_path, monkeypatch):
    gateway = PublicGateway(tmp_path, tmp_path / "configs/daemon/services/gateway", "fixture", 0)
    callbacks = CallbacksService(tmp_path, tmp_path / "configs/daemon/services/callbacks", 0)
    apps = MiniAppsGateway(tmp_path, tmp_path / "configs/daemon/services/mini-apps", "fixture", 0)
    with ExitStack() as stack:
        gateway.start_http()
        stack.callback(gateway.close)
        callbacks.start_http()
        stack.callback(callbacks.stop_http)
        stack.callback(apps.db.close)
        apps.start_http()
        stack.callback(apps.stop_http)
        gateway.context({"public_origin": "https://127.0.0.1", "tunnel": {}})
        for service, publisher in (("callbacks", callbacks), ("mini-apps", apps)):
            description = publisher.rpc(f"{service}.publication.describe", {})
            gateway.rpc("gateway.publication.sync", {
                "owner": service, "generation": "fixture", "listeners": description["listeners"], "available": True,
            })
        status = gateway.status()
        default_context = ssl.create_default_context
        trust = default_context(cafile=status["ca_file"])
        monkeypatch.setattr(validation.ssl, "create_default_context",
                            lambda *args, **kwargs: default_context(*args, **kwargs) if args or kwargs else trust)
        catalog = PublicHostCatalog(tmp_path)
        catalog.save("gateway-direto", 0, origin=status["http_url"])
        check = validation.HostValidation(catalog)
        for service in ("callbacks", "mini-apps"):
            assert check.probe("gateway-direto", service, 1)["code"] == "verified"
        gateway.rpc("gateway.listeners.disable", {"owner": "callbacks", "path_prefix": "oauth", "confirm": True})
        assert check.probe("gateway-direto", "callbacks", 1)["code"] == "route_unavailable"
        assert check.probe("gateway-direto", "mini-apps", 1)["code"] == "verified"


def test_tunnel_and_direct_hosts_share_probe_and_detect_stale_evidence(tmp_path, monkeypatch):
    tunnels = CloudflareManagementCatalog(tmp_path)
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"] = {"destination_type": "instance", "hostname": "akuma.example.com",
                                     "enabled": True, "configuration_pending": False, "tunnel_id": "abc"}
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("akuma", 0, tunnel="akuma")
    catalog.save("direto", 1, origin="https://direto.example.com")
    check = validation.HostValidation(catalog)
    attempts = []

    def run(origin, path, expected):
        assert proof.receive(tmp_path, "mini-apps", path, "GET", origin.removeprefix("https://")) == expected
        attempts.append(origin)
        return "verified", "server_public_address", 200

    monkeypatch.setattr(validation, "_probe", run)
    for alias in ("akuma", "direto"):
        assert check.probe(alias, "mini-apps", 2)["code"] == "verified"
    assert attempts == ["https://akuma.example.com", "https://direto.example.com"]
    external = check.start_external("akuma", "mini-apps", 2)
    data, _ = proof.check(tmp_path, external["nonce"])
    path = proof.PREFIXES["mini-apps"] + external["nonce"]
    assert proof.receive(tmp_path, "callbacks", path, "GET", "akuma.example.com") is None
    assert proof.receive(tmp_path, "mini-apps", path, "GET", "other.example.com") is None
    assert proof.receive(tmp_path, "mini-apps", path, "GET", "akuma.example.com") == data["response"]
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"]["tunnel_id"] = "other"
    assert check.evidence(catalog.inspect("akuma")) == []
    with pytest.raises(PublicHostError) as stale:
        check.confirm_external("akuma", "mini-apps", 2, external["nonce"])
    assert stale.value.code == "stale_probe"


def test_dns_and_scope_failures_stop_before_any_socket_connection(tmp_path, monkeypatch):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("direto", 0, origin="https://direto.example.com")
    check = validation.HostValidation(catalog)
    monkeypatch.setattr(validation.socket, "create_connection", lambda *_args, **_kwargs: pytest.fail("unexpected connection"))
    monkeypatch.setattr(validation, "_addresses", lambda *_args: ())
    assert check.probe("direto", "web-ui", 1)["code"] == "dns_failed"
    monkeypatch.setattr(validation, "_addresses", lambda *_args: (ip_address("169.254.169.254"),))
    assert check.probe("direto", "web-ui", 1)["code"] == "address_blocked"


def test_expired_challenge_cannot_confirm_and_is_pruned(tmp_path, monkeypatch):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("direto", 0, origin="https://akuma.example.com")
    check = validation.HostValidation(catalog)
    attempt = check.start_external("direto", "web-ui", 1)
    nonce = attempt["nonce"]
    monkeypatch.setattr(proof.time, "time", lambda: attempt["expires_at"] + 61)
    assert proof.receive(tmp_path, "web-ui", proof.PREFIXES["web-ui"] + nonce, "GET", "akuma.example.com") is None
    with pytest.raises(PublicHostError) as expired:
        check.confirm_external("direto", "web-ui", 1, nonce)
    assert expired.value.code == "invalid_probe"
    check.start_external("direto", "web-ui", 1)
    assert not (tmp_path / "tmp/public-host-proofs" / f"{nonce}.json").exists()


def test_unsupported_service_and_stale_revision_leave_no_challenge(tmp_path: Path):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("direto", 0, origin="https://akuma.example.com")
    check = validation.HostValidation(catalog)
    for service, revision, code in (("webhooks", 1, "service_route_unavailable"), ("web-ui", 0, "stale_revision")):
        with pytest.raises(PublicHostError) as refusal:
            check.start_external("direto", service, revision)
        assert refusal.value.code == code
    assert not (tmp_path / "tmp/public-host-proofs").exists()
