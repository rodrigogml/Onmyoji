from __future__ import annotations

import http.client
import io
import ipaddress
import json
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.cloudflare_tunnel.management.health import check_http
from onmyoji_daemon.supervisor import Supervisor
from onmyoji_daemon.web_panel_hosts import panel_hosts_path
from onmyoji_daemon.web_panel_origin import PanelOriginError, read_panel_oauth_origin, read_panel_origin
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from webui import start


ROOT = Path(__file__).resolve().parents[1]


def test_https_panel_registers_only_its_public_certificate_and_live_address(tmp_path, monkeypatch):
    monkeypatch.setattr(start, "ROOT", tmp_path)
    certificate, private_key = tls_certificate(tmp_path)
    bundle = tmp_path / "bundle.pem"
    bundle.write_bytes(certificate.read_bytes() + private_key.read_bytes())
    registration = start._register_panel_origin("192.168.4.8", 8443, bundle, "painel.lan", "127.0.0.1")
    assert registration is not None
    try:
        origin = read_panel_origin(tmp_path)
        assert origin["url"] == "https://127.0.0.1:8443"
        assert origin["host_header"] == "127.0.0.1:8443"
        assert origin["server_name"] == "painel.lan"
        assert read_panel_origin(tmp_path, verify_identity=True)["server_name"] == "127.0.0.1"
        published = Path(origin["ca_file"])
        assert published.is_relative_to(tmp_path / "state/web-ui/panel-origins")
        assert published.read_text(encoding="ascii") == certificate.read_text(encoding="ascii")
        ssl.create_default_context(cafile=origin["ca_file"])
        assert read_panel_oauth_origin(tmp_path) == "https://painel.lan:8443"

        catalog = CloudflareManagementCatalog(tmp_path)
        with catalog.transaction() as state:
            state["tunnels"]["panel"] = {"hostname": "panel.example.test", "destination_type": "instance",
                                         "enabled": True, "configuration_pending": False, "tunnel_id": "a" * 32}
            state["tunnels"]["forward"] = {**state["tunnels"]["panel"], "destination_type": "forward",
                                            "hostname": "forward.example.test"}
        catalog.migrate_panel_hosts()
        assert json.loads(panel_hosts_path(tmp_path).read_text(encoding="utf-8")) == {
            "origins": ["https://panel.example.test"],
        }
        assert read_panel_oauth_origin(tmp_path) == "https://panel.example.test"
        with catalog.transaction() as state:
            state["tunnels"]["panel"]["enabled"] = False
        catalog.migrate_panel_hosts()
        assert read_panel_oauth_origin(tmp_path) == "https://panel.example.test"

        config = {"origins": ["https://panel.example.test", "https://direct.example.test:8443"]}
        panel_hosts_path(tmp_path).write_text(json.dumps(config), encoding="utf-8")
        assert read_panel_oauth_origin(tmp_path) is None
        panel_hosts_path(tmp_path).write_text(json.dumps(config | {
            "oauth_origin": "https://direct.example.test:8443",
        }), encoding="utf-8")
        assert read_panel_oauth_origin(tmp_path) == "https://direct.example.test:8443"

        value = json.loads(registration.path.read_text(encoding="utf-8"))
        legacy = {name: setting for name, setting in value.items() if name != "loopback"}
        registration.path.write_text(json.dumps(legacy), encoding="utf-8")
        assert read_panel_origin(tmp_path)["url"] == "https://192.168.4.8:8443"
        registration.path.write_text(json.dumps({**value, "observed_at": 0}), encoding="utf-8")
        with pytest.raises(PanelOriginError, match="Inicie o painel web"):
            read_panel_origin(tmp_path)
        registration.next_heartbeat = 0
        registration.refresh()
        assert read_panel_origin(tmp_path) == origin
    finally:
        registration.close()
    with pytest.raises(PanelOriginError, match="Inicie o painel web"):
        read_panel_origin(tmp_path)
    assert read_panel_oauth_origin(tmp_path) is None


def test_https_probe_reports_a_name_mismatch_and_accepts_the_verified_local_identity(tmp_path):
    class Origin(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(401 if self.headers["Host"] == "painel.example.test" else 500)
            self.end_headers()

        def log_message(self, *_args):
            pass

    certificate, key = tls_certificate(tmp_path)
    context = start._tls_context(certificate, key)
    with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as origin:
        origin.socket = context.wrap_socket(origin.socket, server_side=True)
        worker = threading.Thread(target=origin.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"https://127.0.0.1:{origin.server_port}"
            options = {"ca_file": str(certificate), "host_header": "painel.example.test"}
            mismatch = check_http(url, "Origem", server_name="painel.example.test", **options)
            assert mismatch["state"] == "error" and mismatch["error_code"] == "tls_name_mismatch"
            invalid = check_http(url, "Origem", server_name="127.0.0.1")
            assert invalid["state"] == "error" and invalid["error_code"] == "tls_certificate_invalid"
            verified = check_http(url, "Origem", server_name="127.0.0.1", **options)
            assert verified["state"] == "ok" and verified["http_status"] == 401
        finally:
            origin.shutdown()
            worker.join(timeout=2)


def test_supervisor_recovers_the_https_panel_after_an_abrupt_exit(panel_root):
    """A nova geração atende HTTPS antes de expirar o registro da anterior."""
    if start.find_php(panel_root) is None:
        pytest.skip("PHP CLI indisponível.")
    for name in ("service.py", "start.py", "start_setup.py", "php_linux.py", "php_windows.py"):
        shutil.copyfile(ROOT / "webui" / name, panel_root / "webui" / name)
    port = start.available_port()
    directory = panel_root / "configs/daemon/services/web-ui"
    directory.mkdir(parents=True)
    (directory / "config.toml").write_text(f"port = {port}\n", encoding="utf-8")
    (directory.parents[1] / "services.json").write_text('{"web-ui": {"enabled": true}}', encoding="utf-8")

    supervisor = Supervisor(panel_root)
    try:
        assert port in supervisor._http_ports()
        assert supervisor.services["web-ui"].enabled
        initial = supervisor.start("web-ui")
        assert initial["state"] == "running", initial
        origin = read_panel_origin(panel_root, verify_identity=True)
        assert origin["url"] == f"https://127.0.0.1:{port}"
        tls = {"ca_file": origin["ca_file"], "server_name": origin["server_name"]}
        assert check_http(origin["url"], "Origem", **tls)["http_status"] == 200

        process = supervisor.services["web-ui"].process
        process.kill()
        process.wait(timeout=5)
        assert read_panel_origin(panel_root, verify_identity=True) == origin
        supervisor._recover_enabled_services_once()

        recovered = supervisor.status("web-ui")
        assert recovered["state"] == "running", recovered
        assert recovered["pid"] != initial["pid"]
        assert read_panel_origin(panel_root, verify_identity=True) == origin
        assert check_http(origin["url"], "Origem", **tls)["http_status"] == 200
        assert supervisor.stop("web-ui")["state"] == "stopped"
        supervisor._recover_enabled_services_once()
        assert supervisor.status("web-ui")["pid"] is None
        with pytest.raises(PanelOriginError, match="Inicie o painel web"):
            read_panel_origin(panel_root)
    finally:
        supervisor.stop("web-ui")
        supervisor.rpc.close()


def _request(port, path="/", *, method="GET", context=None, headers=None, body=None):
    connection = (
        http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=5)
        if context is not None else http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    )
    with closing(connection):
        connection.request(method, path, headers=headers or {}, body=body)
        response = connection.getresponse()
        return response.status, response.read(), response.getheaders()


@pytest.fixture
def panel_root(tmp_path, monkeypatch):
    base = tmp_path / "webui"
    public = base / "public"
    (public / "assets").mkdir(parents=True)
    shutil.copyfile(ROOT / "webui" / "panel_router.php", base / "panel_router.php")
    (public / "index.php").write_text(
        """<?php
        header('Content-Type: application/json');
        header('Set-Cookie: fixture=one; Path=/; Secure', false);
        header('Set-Cookie: another=two; Path=/; Secure', false);
        echo json_encode([
            'proxy' => getenv('ONMYOJI_WEBUI_PROXY_TOKEN', true) === ($_SERVER['HTTP_X_ONMYOJI_PROXY_TOKEN'] ?? null),
            'client' => $_SERVER['HTTP_X_ONMYOJI_CLIENT'] ?? null,
            'spoofed' => isset($_SERVER['HTTP_X_FORWARDED_FOR']) || isset($_SERVER['HTTP_FORWARDED']),
            'host' => $_SERVER['HTTP_HOST'],
            'cookie' => $_SERVER['HTTP_COOKIE'] ?? '',
            'csrf' => $_SERVER['HTTP_X_CSRF_TOKEN'] ?? null,
            'body' => file_get_contents('php://input'),
        ]);
        """,
        encoding="utf-8",
    )
    (public / "setup.php").write_text("<?php echo 'should never be visible';", encoding="utf-8")
    (public / "assets" / "app.css").write_text("body {}", encoding="utf-8")
    monkeypatch.setattr(start, "ROOT", tmp_path)
    return tmp_path


@contextmanager
def _php_server(token=""):
    command = shutil.which("php")
    if command is None:
        pytest.skip("PHP CLI indisponível")
    port = start.available_port()
    ready = "readiness-test"
    process = start._start_php(Path(command), "127.0.0.1", port, ready, token)
    try:
        assert start._readiness(process, "127.0.0.1", port, ready)
        yield port
    finally:
        start.stop_server(process)


def test_loopback_server_rejects_non_local_hosts_and_unlisted_public_files(panel_root):
    with _php_server() as port:
        status, data, _ = _request(port)
        assert status == 200
        assert not json.loads(data)["proxy"]
        assert _request(port, headers={"Host": "elsewhere.test"})[0] == 403
        assert _request(port, headers={"X-Onmyoji-Proxy-Token": "forged"})[0] == 403
        assert _request(port, "/setup.php")[0] == 404
        assert _request(port, "/index.php/extra")[0] == 404
        assert _request(port, "/assets/app.css")[0:2] == (200, b"body {}")


def test_versioned_static_assets_are_served_with_php_unavailable(panel_root):
    directory = panel_root / "state/web-ui/public-skin"
    directory.mkdir(parents=True)
    styles = b":root { color: red; }"
    digest = sha256(styles).hexdigest()
    brand_path = f"/assets/brand/{digest}.css"
    (directory / f"{digest}.css").write_bytes(styles)
    app_revision = sha256(b"body {}").hexdigest()[:16]
    app_path = f"/assets/app.css?v={app_revision}"

    with start._TlsProxy(("127.0.0.1", 0), None, 0, "fixture") as proxy:
        worker = threading.Thread(target=proxy.serve_forever, daemon=True)
        worker.start()
        port = proxy.server_address[1]
        try:
            for path, body, revision in ((brand_path, styles, digest), (app_path, b"body {}", app_revision)):
                status, data, headers = _request(port, path)
                headers = dict(headers)
                assert (status, data) == (200, body) and "immutable" in headers["Cache-Control"]
                assert headers["X-Onmyoji-Asset-Revision"] == revision
                assert _request(port, path, method="HEAD")[:2] == (200, b"")
                assert _request(port, path, headers={"If-None-Match": headers["ETag"]})[:2] == (304, b"")
            _, _, stale = _request(port, "/assets/app.css?v=" + "0" * 16)
            assert dict(stale)["CDN-Cache-Control"] == "no-store"
            assert "X-Onmyoji-Asset-Revision" not in dict(stale)
            (directory / f"{digest}.css").write_bytes(b"changed")
            assert _request(port, brand_path)[0] == 404
            assert _request(port, app_path, method="POST")[0] == 405
            for _ in range(start.PANEL_PHP_CONNECTIONS):
                assert proxy.php_slots.acquire(blocking=False)
            try:
                status, body, _ = _request(port, "/api/conversations")
                assert status == 503 and json.loads(body) == {"error": {"code": "panel_busy"}}
                assert _request(port, app_path)[:2] == (200, b"body {}")
            finally:
                for _ in range(start.PANEL_PHP_CONNECTIONS):
                    proxy.php_slots.release()
        finally:
            proxy.shutdown()
            worker.join(timeout=5)


def test_tls_proxy_isolates_identity_blocks_direct_backend_and_preserves_forms(panel_root):
    certificate, private_key = tls_certificate(panel_root)
    context = start._tls_context(certificate, private_key)
    client = ssl.create_default_context(cafile=str(certificate))
    proxy_token = "backend-secret-known-only-to-proxy"

    with _php_server(proxy_token) as upstream:
        assert _request(upstream)[0] == 403
        assert _request(upstream, "/assets/app.css")[0] == 403
        with start._TlsProxy(("127.0.0.1", 0), context, upstream, proxy_token, "panel.lan") as proxy:
            worker = threading.Thread(target=proxy.serve_forever, daemon=True)
            worker.start()
            try:
                port = proxy.server_address[1]
                status, body, headers = _request(
                    port, "/?section=git", method="POST", context=client, body="revision=example",
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Cookie": "id=fixture",
                        "X-Onmyoji-Proxy-Token": "forged",
                        "X-Onmyoji-Client": "192.168.0.99",
                        "X-Forwarded-For": "192.168.0.100",
                        "Forwarded": "for=192.168.0.101",
                    },
                )
                assert status == 200
                assert json.loads(body) == {
                    "proxy": True, "client": "127.0.0.1", "spoofed": False,
                    "host": f"127.0.0.1:{port}", "cookie": "id=fixture", "csrf": None, "body": "revision=example",
                }
                assert [value for name, value in headers if name == "Set-Cookie"] == [
                    "fixture=one; Path=/; Secure", "another=two; Path=/; Secure",
                ]
                assert _request(port, "/assets/app.css", context=client)[0:2] == (200, b"body {}")
                assert _request(port, context=client, headers={"Host": f"panel.lan:{port}"})[0] == 200
                assert _request(port, context=client, headers={"Host": "other.lan"})[0] == 400
                assert _request(port, "/setup.php", context=client)[0] == 404
                status, body, _ = _request(port, "/api/conversations", method="POST", context=client,
                                           headers={"X-CSRF-Token": "example"}, body="{}")
                assert status == 200 and json.loads(body)["csrf"] == "example"
                conversation = f"/api/conversations/{'a' * 16}"
                fork = f"{conversation}/fork/{'b' * 16}"
                status, body, _ = _request(port, fork, method="POST", context=client,
                                           headers={"X-CSRF-Token": "example"}, body="{}")
                assert status == 200
                forwarded = json.loads(body)
                assert forwarded["csrf"] == "example" and forwarded["body"] == "{}"
                queue = f"{conversation}/messages/{'b' * 16}/queue"
                status, body, _ = _request(port, queue, method="POST", context=client,
                                           headers={"X-CSRF-Token": "queue-csrf"}, body='{"action":"discard","revision":1}')
                assert status == 200
                assert json.loads(body)["csrf"] == "queue-csrf"
                assert json.loads(body)["body"] == '{"action":"discard","revision":1}'
                resume = f"{conversation}/messages/{'b' * 16}/resume"
                resume_body = json.dumps({"resume_token": "c" * 24})
                status, body, _ = _request(port, resume, method="POST", context=client,
                                           headers={"X-CSRF-Token": "resume-csrf"}, body=resume_body)
                assert status == 200
                forwarded = json.loads(body)
                assert forwarded["csrf"] == "resume-csrf"
                assert forwarded["body"] == resume_body
                assert _request(port, resume + '/extra', method="POST", context=client)[0] == 404
                assert _request(port, queue + '/extra', method="POST", context=client)[0] == 404
                assert _request(port, f"{conversation}/attachments/{'b' * 16}/queue", method="POST", context=client)[0] == 404
                assert _request(port, f"{conversation}/fork", method="POST", context=client)[0] == 404
                assert _request(port, f"{conversation}/fork/invalid", method="POST", context=client)[0] == 404
                assert _request(port, "/?section=git", method="PATCH", context=client, body="{}")[0] == 405
                assert _request(port, "/?section=git", method="DELETE", context=client, body="{}")[0] == 405
                assert _request(port, "/assets/app.css", method="DELETE", context=client)[0] == 405
                assert _request(port, "/api/conversations/" + "a" * 16, method="PATCH", context=client,
                                headers={"Transfer-Encoding": "chunked"})[0] == 400
                assert _request(port, "/api/conversations/invalid/messages", context=client)[0] == 404
                assert _request(port, start.READY_PATH, context=client)[0] == 404
                assert _request(port, method="POST", context=client, headers={"Transfer-Encoding": "chunked"})[0] == 400
                assert _request(port, method="POST", context=client, headers={"Content-Length": str(start.MAX_BODY_BYTES + 1)})[0] == 413
                notes_body = json.dumps({"content": "a" * (3 * 1024 * 1024)})
                status, body, _ = _request(port, "/?section=notas&api=upload", method="POST", context=client,
                                           headers={"Content-Type": "application/json", "X-CSRF-Token": "notes-csrf"}, body=notes_body)
                assert status == 200
                forwarded = json.loads(body)
                assert forwarded["csrf"] == "notes-csrf" and forwarded["body"] == notes_body
                assert _request(port, "/?section=notas&api=upload", method="POST", context=client,
                                headers={"Content-Length": str(start.MAX_EDITOR_BODY_BYTES + 1)})[0] == 413
            finally:
                proxy.shutdown()
                worker.join(timeout=5)


def test_tls_proxy_uses_configured_hosts_independently_of_tunnel_state(panel_root):
    certificate, private_key = tls_certificate(panel_root)
    server = start._tls_context(certificate, private_key)
    client = ssl.create_default_context(cafile=str(certificate))
    token = "backend-authorization-for-tunnel-test"
    hostname = "panel.example.test"
    config = panel_hosts_path(panel_root)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"origins": [f"https://{hostname}"]}), encoding="utf-8")

    with _php_server(token) as upstream, start._TlsProxy(("127.0.0.1", 0), server, upstream, token) as proxy:
        worker = threading.Thread(target=proxy.serve_forever, daemon=True)
        worker.start()
        try:
            headers = {"Host": hostname, "Origin": f"https://{hostname}", "X-CSRF-Token": "fixture"}
            status, data, _ = _request(proxy.server_port, "/api/conversations", method="POST", context=client,
                                       headers=headers, body="{}")
            assert status == 200
            assert json.loads(data)["host"] == hostname
            assert json.loads(data)["csrf"] == "fixture"
            assert not proxy.accepts_host(hostname, None, ipaddress.ip_address("192.168.4.15"))
            assert _request(proxy.server_port, context=client, headers={"Host": "other.example.test"})[0] == 400
            config.write_text('{"origins": []}', encoding="utf-8")
            assert _request(proxy.server_port, context=client, headers=headers)[0] == 400
        finally:
            proxy.shutdown()
            worker.join(timeout=5)


@pytest.mark.parametrize("bind_lan", [False, True], ids=["loopback", "lan"])
def test_tls_launcher_publishes_loopback_with_legacy_stdout(panel_root, monkeypatch, bind_lan):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI indisponível.")
    host = ipaddress.ip_address("127.0.0.1")
    if bind_lan:
        addresses = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)
        candidates = [ipaddress.ip_address(address[4][0]) for address in addresses]
        host = next((ip for ip in candidates if start._lan_ip(ip)), None)
        if host is None:
            pytest.skip("Este ambiente não tem interface IPv4 privada.")
    with socket.socket() as listener:
        listener.bind((str(host), 0))
        port = listener.getsockname()[1]
    certificate, key = tls_certificate(panel_root)
    server = start._tls_context(certificate, key)
    client = ssl.create_default_context(cafile=str(certificate))
    ready = threading.Event()
    php_processes = []
    start_php = start._start_php
    register = start._register_panel_origin

    def start_backend(*args, **kwargs):
        process = start_php(*args, **kwargs)
        php_processes.append(process)
        return process

    def register_origin(*args, **kwargs):
        registration = register(*args, **kwargs)
        ready.set()
        return registration

    monkeypatch.setattr(start, "_start_php", start_backend)
    monkeypatch.setattr(start, "_register_panel_origin", register_origin)
    with (
        io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as output,
        monkeypatch.context() as terminal,
        ThreadPoolExecutor() as executor,
    ):
        terminal.setattr(sys, "stdout", output)
        launched = executor.submit(start._serve, Path(php), host, port, server, "localhost", certificate)
        try:
            assert ready.wait(10)
            origin = read_panel_origin(panel_root)
            assert origin["url"] == f"https://127.0.0.1:{port}"
            assert origin["server_name"] == "localhost"
            status, data, _ = _request(port, context=client)
            assert status == 200 and json.loads(data)["proxy"] is True
        finally:
            for process in php_processes:
                start.stop_server(process)
        with pytest.raises(start.PanelLaunchError, match="servidor PHP encerrou"):
            launched.result(timeout=5)
        assert f"https://localhost:{port}/" in output.buffer.getvalue().decode("cp1252")


def test_tls_panel_serves_only_registered_oauth_paths_without_portal_credentials(panel_root, monkeypatch):
    """Usa origens TLS independentes e verifica os cabeçalhos no listener de Callbacks."""
    certificate, key = tls_certificate(panel_root)
    panel_context = start._tls_context(certificate, key)
    client_context = ssl.create_default_context(cafile=str(certificate))
    callback_directory = panel_root / "state/daemon/services/callbacks/tls"
    callback_directory.mkdir(parents=True)
    callback_certificate, callback_key = tls_certificate(callback_directory)
    shutil.copyfile(callback_certificate, callback_directory / "ca.pem")
    callback_context = start._tls_context(callback_certificate, callback_key)
    result_path = "/oauth/result/" + "a" * 32
    received = []

    class CallbackOrigin(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            pass

        def do_GET(self):
            received.append((self.path, dict(self.headers.items())))
            if self.path == result_path:
                body = b"Resultado OAuth"
                self.send_response(200)
            else:
                body = b""
                self.send_response(303)
                self.send_header("Location", result_path)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    token = "portal-private-proxy-token"
    with ThreadingHTTPServer(("127.0.0.1", 0), CallbackOrigin) as callbacks, _php_server(token) as backend:
        callbacks.socket = callback_context.wrap_socket(callbacks.socket, server_side=True, do_handshake_on_connect=False)
        monkeypatch.setattr(start, "CALLBACKS_HTTPS_PORT", callbacks.server_port)
        callback_worker = threading.Thread(target=callbacks.serve_forever, daemon=True)
        callback_worker.start()
        try:
            with start._TlsProxy(("127.0.0.1", 0), panel_context, backend, token, "panel.lan") as proxy:
                panel_worker = threading.Thread(target=proxy.serve_forever, daemon=True)
                panel_worker.start()
                try:
                    port = proxy.server_port
                    request_headers = {"Host": "panel.lan", "Cookie": "session=private", "Authorization": "Basic private",
                                       "X-Onmyoji-Client": "forged", "X-Onmyoji-Proxy-Token": "forged", "X-CSRF-Token": "portal-token"}
                    providers = ("btg", "email", "google", "mercadolivre", "mercadopago", "spotify")
                    paths = [f"/oauth/mcp/{provider}/callback?state=one%2Btwo&code=fixture" for provider in providers]
                    for path in paths:
                        status, _, headers = _request(port, path, context=client_context, headers=request_headers)
                        assert status == 303
                        assert dict(headers)["Location"] == result_path
                        assert dict(headers)["Cache-Control"] == "no-store"
                    assert _request(port, result_path, context=client_context, headers=request_headers)[0:2] == (200, b"Resultado OAuth")
                    for path in ("/oauth/mcp/unknown/callback", "/oauth/mcp/email/callback/extra", "/oauth/result/invalid", "/internal/v1/status"):
                        assert _request(port, path, context=client_context, headers=request_headers)[0] == 404
                    for method in ("HEAD", "POST"):
                        assert _request(port, paths[0], method=method, context=client_context, headers=request_headers)[0] == 405
                    assert [path for path, _ in received] == [*paths, result_path]
                    private_headers = {"cookie", "authorization", "x-csrf-token", "x-onmyoji-client", "x-onmyoji-proxy-token"}
                    assert all(not private_headers.intersection(name.lower() for name in headers) for _, headers in received)
                    status, data, _ = _request(port, context=client_context, headers=request_headers)
                    assert status == 200 and json.loads(data)["cookie"] == "session=private"
                finally:
                    proxy.shutdown()
                    panel_worker.join(timeout=5)
        finally:
            callbacks.shutdown()
            callback_worker.join(timeout=5)


def test_admin_devices_keep_separate_secure_logins_over_tls(tmp_path, monkeypatch):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    monkeypatch.setattr(start, "ROOT", tmp_path)
    create_admin(php, tmp_path)
    certificate, key = tls_certificate(tmp_path)
    server_context = start._tls_context(certificate, key)
    browser_context = ssl.create_default_context(cafile=str(certificate))
    phone, phone_cookies = new_browser(urllib.request.HTTPSHandler(context=browser_context))
    desktop, desktop_cookies = new_browser(urllib.request.HTTPSHandler(context=browser_context))
    token = "backend-authorization-for-integration-test"

    with _php_server(token) as upstream, start._TlsProxy(("127.0.0.1", 0), server_context, upstream, token, None) as proxy:
        worker = threading.Thread(target=proxy.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"https://127.0.0.1:{proxy.server_address[1]}"
            sign_in(phone, url, remember=True)
            sign_in(desktop, url, remember=True)
            for cookies in (phone_cookies, desktop_cookies):
                assert len(list(cookies)) == 2
                assert all(cookie.secure and cookie.has_nonstandard_attr("HttpOnly") for cookie in cookies)
                cookies.clear_session_cookies()

            status, _, page = open_panel(phone, url)
            assert status == 200
            assert open_panel(phone, url, "/?auth=sair", {"csrf": csrf_from(page)})[0] == 401
            assert open_panel(desktop, url)[0] == 200
        finally:
            proxy.shutdown()
            worker.join(timeout=5)


def test_cli_requires_certificate_and_key_before_exposing_the_panel():
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "webui" / "start.py"), "--listen", "192.168.0.1"],
        capture_output=True, check=False, text=True, encoding="utf-8", errors="replace", timeout=8,
    )
    assert result.returncode == 2 and "--cert e --key" in result.stderr


@pytest.mark.parametrize("address", ["0.0.0.0", "8.8.8.8", "::", "2001:4860:4860::8888"])
def test_cli_rejects_public_and_wildcard_binds(address):
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "webui" / "start.py"), "--listen", address],
        capture_output=True, check=False, text=True, encoding="utf-8", errors="replace", timeout=8,
    )
    assert result.returncode == 2 and "RFC 1918" in result.stderr
