"""Valida o catálogo da Web UI e a abertura isolada de um app no mesmo hostname."""
from __future__ import annotations

import http.client
import json
import shutil
import ssl
import threading
import urllib.request
from contextlib import closing, contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from onmyoji_daemon.rpc import RpcError, RpcServer
from tests.web_admin_http import ADMIN, PASSWORD, create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


ROOT = Path(__file__).resolve().parents[1]
CAPABILITY_PATH = "/apps/notas/_/" + "a" * 64 + "/"
EXTERNAL_URL = "https://apps.example.test/a/catalog/notas/"
ACTIVE_RELEASE = "b" * 32


@contextmanager
def panel_with_miniapp(tmp_path, monkeypatch, *, secure=False):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    certificate, key = tls_certificate(tmp_path)
    origin_context = start._tls_context(certificate, key)
    client_context = ssl.create_default_context(cafile=certificate)
    ca_file = tmp_path / "shikigami-miniapps/.state/tls/ca.pem"
    ca_file.parent.mkdir(parents=True)
    shutil.copyfile(certificate, ca_file)
    observed = {"calls": [], "requests": [], "external": False}

    class MiniAppOrigin(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            observed["requests"].append((self.command, self.path, self.headers, body))
            if self.path == CAPABILITY_PATH:
                status, payload, media_type = 200, b"""<!doctype html><script>
                    (async () => {
                        let blocked = false;
                        try { void parent.document.body; } catch (error) { blocked = error.name === 'SecurityError'; }
                        let status = 0;
                        let failure = '';
                        try {
                            const response = await fetch('./api', {
                                method:'PUT', headers:{'Content-Type':'application/json', 'X-Mini-App-Authorization':'app-token'},
                                body:JSON.stringify({text:'nota'})
                            });
                            status = response.status;
                        } catch (error) {
                            failure = error.message;
                        }
                        parent.postMessage({miniAppProbe:true, blocked, origin:self.origin, status, failure}, '*');
                    })();
                </script>""", "text/html"
            elif self.path == start.DEDICATED_APP_MOUNT + "/":
                status, payload, media_type = 200, b"Dedicated Mini App", "text/plain"
            elif self.path == CAPABILITY_PATH + "redirect":
                status, payload, media_type = 303, b"", "text/plain"
            elif self.path == CAPABILITY_PATH + "escape":
                status, payload, media_type = 302, b"", "text/plain"
            elif self.path == CAPABILITY_PATH + "api":
                status, payload, media_type = 204, b"", "application/json"
            else:
                status, payload, media_type = 404, b"", "text/plain"
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Set-Cookie", "must_not_escape=yes; Path=/")
            self.send_header("Clear-Site-Data", '"cookies", "storage"')
            self.send_header("Service-Worker-Allowed", "/")
            if self.path.endswith("/redirect"):
                self.send_header("Location", CAPABILITY_PATH + "new")
            if self.path.endswith("/escape"):
                self.send_header("Location", CAPABILITY_PATH + "%2e%2e/%2e%2e/%2e%2e/")
            if self.headers.get("Origin") == "null":
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Access-Control-Allow-Methods", "PUT, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Mini-App-Authorization")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        do_GET = do_HEAD = do_OPTIONS = do_PUT = reply

    def dispatch(method, params):
        observed["calls"].append((method, params))
        if method == "mini-apps.catalog.list":
            return {"apps": [{"slug": "notas", "title": "Notas & listas", "description": "<script>rascunhos</script>",
                              "state": "published", "kind": "backend", "active_release": ACTIVE_RELEASE,
                              "external_enabled": observed["external"], "external_available": observed["external"],
                              "external_url": EXTERNAL_URL if observed["external"] else None}]}
        if params.get("slug") != "notas":
            raise RpcError("Mini App não encontrado.", "app_not_found")
        if method == "mini-apps.catalog.open":
            return {"path": CAPABILITY_PATH, "title": "Notas & listas"}
        if method == "mini-apps.catalog.inspect":
            return {"slug": "notas", "state": "published"}
        if method == "mini-apps.catalog.set-external":
            if params["expected_release"] != ACTIVE_RELEASE:
                raise RpcError("A versão ativa mudou.", "release_changed")
            observed["external"] = params["enabled"]
            return {"external_enabled": observed["external"]}
        raise RpcError("Operação inesperada.")

    endpoint = tmp_path / "state/daemon/runtime/endpoint.json"
    endpoint.parent.mkdir(parents=True)
    rpc = RpcServer("127.0.0.1", 0, "d" * 43, dispatch)
    endpoint.write_text(json.dumps({"host": rpc.host, "port": rpc.port, "token": rpc.token}), encoding="utf-8")
    stop = threading.Event()
    broker = threading.Thread(target=rpc.serve_forever, args=(stop,), daemon=True)
    broker.start()
    monkeypatch.setattr(start, "ROOT", tmp_path)
    php_port = start.available_port()
    proxy_token = "panel-test-proxy"
    process = start._start_php(Path(php), "127.0.0.1", php_port, "ready", proxy_token, secure_proxy=secure)
    try:
        assert start._readiness(process, "127.0.0.1", php_port, "ready")
        with ThreadingHTTPServer(("127.0.0.1", 0), MiniAppOrigin) as origin:
            origin.daemon_threads = True
            origin.socket = origin_context.wrap_socket(origin.socket, server_side=True)
            registry = dict(start.SERVICES)
            registry["mini-apps"] = replace(registry["mini-apps"], publication_port=origin.server_port)
            monkeypatch.setattr(start, "SERVICES", registry)
            server = threading.Thread(target=origin.serve_forever, daemon=True)
            server.start()
            with start._TlsProxy(("127.0.0.1", 0), origin_context if secure else None, php_port, proxy_token) as panel:
                worker = threading.Thread(target=panel.serve_forever, daemon=True)
                worker.start()
                try:
                    base = f"{'https' if secure else 'http'}://127.0.0.1:{panel.server_port}"
                    yield base, panel.server_port, client_context if secure else None, observed
                finally:
                    panel.shutdown()
                    worker.join(5)
                    origin.shutdown()
                    server.join(5)
    finally:
        start.stop_server(process)
        stop.set()
        broker.join(5)
        rpc.close()


@pytest.mark.parametrize("secure", (False, True))
def test_catalog_launch_uses_panel_session_and_proxy_filters_app_credentials(tmp_path, monkeypatch, secure):
    with panel_with_miniapp(tmp_path, monkeypatch, secure=secure) as (base, port, context, observed):
        handlers = [urllib.request.HTTPSHandler(context=context)] if secure else []
        browser, _ = new_browser(*handlers)
        status, _, login = open_panel(browser, base, "/apps/notas")
        assert status == 401 and 'action="/apps/notas?auth=entrar"' in login
        assert observed["calls"] == []
        status, _, logged_in = open_panel(browser, base, "/apps/notas?auth=entrar", {
            "csrf": csrf_from(login), "username": ADMIN, "password": PASSWORD,
        })
        assert status == 200 and f'src="{CAPABILITY_PATH}"' in logged_in
        status, _, page = open_panel(browser, base, "/?section=apps")
        assert status == 200
        assert 'href="/apps/notas"' in page
        assert "Notas &amp; listas" in page and "&lt;script&gt;rascunhos&lt;/script&gt;" in page
        assert EXTERNAL_URL not in page
        fields = {"csrf": csrf_from(page), "revision": ACTIVE_RELEASE, "action": "apps:set-external", "slug": "notas", "exposure": "enable"}
        assert open_panel(browser, base, "/?section=apps", fields)[0] == 400
        assert not observed["external"]
        assert open_panel(browser, base, "/?section=apps", {**fields, "confirm": "1"})[0] == 400
        assert not observed["external"]
        assert "Ativar link externo" not in page

        status, headers, shell = open_panel(browser, base, "/apps/notas")
        assert status == 200 and "no-store" in headers.get("Cache-Control", "")
        assert f'src="{CAPABILITY_PATH}"' in shell
        assert 'sandbox="allow-scripts allow-forms"' in shell and "allow-same-origin" not in shell
        assert open_panel(browser, base, "/apps/ausente")[0] == 404

        def call(method, path, headers=None, body=None):
            conn = http.client.HTTPSConnection("127.0.0.1", port, context=context) if secure else http.client.HTTPConnection("127.0.0.1", port)
            with closing(conn):
                conn.request(method, path, headers=headers or {}, body=body)
                reply = conn.getresponse()
                return reply.status, reply.headers, reply.read()

        body = b"--test\r\nContent-Disposition: form-data; name=\"nota\"\r\n\r\nconteudo\r\n--test--\r\n"
        status, headers, _ = call("PUT", CAPABILITY_PATH + "api", {
            "Cookie": "panel=secret", "Authorization": "Bearer portal-secret", "X-CSRF-Token": "portal-csrf",
            "X-Onmyoji-Proxy-Token": "forged", "Origin": "null", "X-Mini-App-Authorization": "app-token",
            "Content-Type": "multipart/form-data; boundary=test",
        }, body)
        assert status == 204
        assert "sandbox allow-scripts allow-forms" in headers.get("Content-Security-Policy")
        assert headers.get("Access-Control-Allow-Origin") == "null"
        assert all(name not in headers for name in ("Set-Cookie", "Clear-Site-Data", "Service-Worker-Allowed"))
        method, path, upstream_headers, upstream_body = observed["requests"][-1]
        assert (method, path, upstream_body) == ("PUT", CAPABILITY_PATH + "api", body)
        assert upstream_headers.get("X-Mini-App-Authorization") == "app-token"
        assert all(name not in upstream_headers for name in ("Cookie", "Authorization", "X-CSRF-Token", "X-Onmyoji-Proxy-Token"))
        assert call("GET", CAPABILITY_PATH + "redirect")[1].get("Location") == CAPABILITY_PATH + "new"
        assert call("GET", CAPABILITY_PATH + "escape")[0] == 502
        assert call("GET", CAPABILITY_PATH.replace("a" * 64, "not-a-token"))[0] == 404


def test_dedicated_hostname_keeps_application_and_panel_traffic_separate(tmp_path, monkeypatch):
    """O destino é resolvido antes das rotas administrativas e só o app recebe credenciais próprias."""
    with panel_with_miniapp(tmp_path, monkeypatch, secure=True) as (base, port, context, observed):
        host = "notas.example.test"
        hosts = start.PublicHostCatalog(tmp_path)
        hosts.save("notas", 0, origin="https://" + host, mini_app="notas")

        with closing(http.client.HTTPSConnection("127.0.0.1", port, context=context)) as conn:
            conn.request("GET", "/", headers={
                "Host": host, "Cookie": "ONMYOJI_ADMIN_SESSION_HTTPS_123=private; notes=app",
                "Authorization": "Basic app-token", "X-Forwarded-Host": "127.0.0.1",
            })
            response = conn.getresponse()
            assert (response.status, response.read()) == (200, b"Dedicated Mini App")
        _, path, headers, _ = observed["requests"][-1]
        assert path == start.DEDICATED_APP_MOUNT + "/"
        assert headers["Host"] == host and headers["Authorization"] == "Basic app-token"
        assert headers["Cookie"] == "notes=app"
        assert "X-Forwarded-Host" not in headers and "X-Onmyoji-Proxy-Token" not in headers

        with closing(http.client.HTTPSConnection("127.0.0.1", port, context=context)) as conn:
            conn.request("GET", "/api/conversations/options", headers={"Host": host})
            response = conn.getresponse()
            assert response.status == 404
            response.read()
        assert observed["requests"][-1][1] == start.DEDICATED_APP_MOUNT + "/api/conversations/options"
        browser, _ = new_browser(urllib.request.HTTPSHandler(context=context))
        assert open_panel(browser, base, "/apps/notas", headers={"X-Forwarded-Host": host})[0] == 401
        hosts.delete("notas", 1)
        with closing(http.client.HTTPSConnection("127.0.0.1", port, context=context)) as conn:
            conn.request("GET", "/", headers={"Host": host})
            assert conn.getresponse().status == 400


def test_browser_miniapp_uses_opaque_origin_and_can_call_its_own_backend(tmp_path, monkeypatch):
    with panel_with_miniapp(tmp_path, monkeypatch) as (base, _port, _context, observed):
        browser, cookies = new_browser()
        sign_in(browser, base)
        run_browser_check(tmp_path, base, cookies, """
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source:`
        if (window === top) addEventListener('message', ({data}) => {
            if (data?.miniAppProbe) window.miniAppProbe = data;
        });
    `});
    await command('Page.navigate', {url: base + '/apps/notas'});
    try {
        await waitFor('window.miniAppProbe', 'O iframe não concluiu a chamada ao backend.');
    } catch (error) {
        throw new Error(error.message + '\\n' + await evaluate('document.body.innerText'));
    }
    const result = await evaluate('window.miniAppProbe');
    if (!result.blocked || result.origin !== 'null' || result.status !== 204) throw new Error(JSON.stringify(result));
""")
        for method, path, headers, _ in observed["requests"]:
            if path == CAPABILITY_PATH + "api" and method == "PUT":
                assert headers.get("Origin") == "null"
                assert headers.get("X-Mini-App-Authorization") == "app-token"
                break
        else:
            pytest.fail("Chamada do Mini App ao próprio backend ausente.")
