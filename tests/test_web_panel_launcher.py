from __future__ import annotations

import http.client
import ipaddress
import json
import shutil
import ssl
import subprocess
import sys
import threading
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.cloudflare_tunnel.management.panel_origin import read_panel_origin
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from webui import start


ROOT = Path(__file__).resolve().parents[1]


def test_https_panel_registers_only_its_public_certificate_and_live_address(tmp_path, monkeypatch):
    monkeypatch.setattr(start, "ROOT", tmp_path)
    certificate, private_key = tls_certificate(tmp_path)
    bundle = tmp_path / "bundle.pem"
    bundle.write_bytes(certificate.read_bytes() + private_key.read_bytes())
    registration = start._register_tunnel_origin("192.168.4.8", 8443, bundle, "painel.lan")
    assert registration is not None
    try:
        origin = read_panel_origin(tmp_path)
        assert origin["url"] == "https://192.168.4.8:8443"
        assert origin["host_header"] == "192.168.4.8:8443"
        assert origin["server_name"] == "painel.lan"
        published = Path(origin["ca_file"])
        assert published.is_relative_to(tmp_path / "state/web-ui/panel-origins")
        assert published.read_text(encoding="ascii") == certificate.read_text(encoding="ascii")
        ssl.create_default_context(cafile=origin["ca_file"])

        value = json.loads(registration.path.read_text(encoding="utf-8"))
        registration.path.write_text(json.dumps({**value, "observed_at": 0}), encoding="utf-8")
        with pytest.raises(TunnelError, match="Inicie o painel web"):
            read_panel_origin(tmp_path)
        registration.next_heartbeat = 0
        registration.refresh()
        assert read_panel_origin(tmp_path) == origin
    finally:
        registration.close()
    with pytest.raises(TunnelError, match="Inicie o painel web"):
        read_panel_origin(tmp_path)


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
            finally:
                proxy.shutdown()
                worker.join(timeout=5)


def test_tls_proxy_accepts_only_active_instance_tunnel_host_from_its_own_machine(panel_root):
    certificate, private_key = tls_certificate(panel_root)
    server = start._tls_context(certificate, private_key)
    client = ssl.create_default_context(cafile=str(certificate))
    token = "backend-authorization-for-tunnel-test"
    hostname = "panel.example.test"
    catalog = CloudflareManagementCatalog(panel_root)
    with catalog.transaction() as state:
        state["tunnels"]["panel"] = {"hostname": hostname, "destination_type": "instance", "enabled": True,
                                    "configuration_pending": False, "tunnel_id": "a" * 32}

    with _php_server(token) as upstream, start._TlsProxy(("127.0.0.1", 0), server, upstream, token) as proxy:
        proxy.tunnel_origin = start._register_tunnel_origin("127.0.0.1", proxy.server_port, certificate, None)
        assert proxy.tunnel_origin is not None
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
            with catalog.transaction() as state:
                state["tunnels"]["panel"]["enabled"] = False
            assert _request(proxy.server_port, context=client, headers=headers)[0] == 400
        finally:
            proxy.shutdown()
            worker.join(timeout=5)
            proxy.tunnel_origin.close()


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
