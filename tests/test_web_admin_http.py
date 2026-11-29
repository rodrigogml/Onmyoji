"""Exercita a autenticação do painel em sessões de navegadores independentes."""

from contextlib import contextmanager
from copy import copy
import os
from pathlib import Path
import shutil
import socket
import subprocess

import pytest

from tests.web_admin_http import ADMIN, PASSWORD, create_admin, csrf_from, new_browser, open_panel, sign_in, wait_for_panel


@pytest.fixture
def panel(tmp_path):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = {key: value for key, value in os.environ.items() if key not in {
        "ONMYOJI_WEBUI_PROXY_TOKEN", "PHP_CLI_SERVER_WORKERS", "ONMYOJI_SETUP_PASSWORD",
    }}

    @contextmanager
    def start(**overrides):
        server = subprocess.Popen(
            [php, "-d", "display_errors=0", "-S", address, "-t", "webui/public"], cwd=tmp_path,
            env=environment | overrides, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            yield server
        finally:
            server.terminate()
            server.wait(timeout=10)

    return php, tmp_path, f"http://{address}", start


def test_panel_requires_installer_provisioning_and_protects_requests(panel):
    php, root, url, start = panel
    browser, _ = new_browser()
    with start() as server:
        status, _, page = wait_for_panel(browser, url, server)
        assert status == 503
        assert "Crie a conta de administrador" in page
        assert open_panel(browser, url, "/?auth=entrar", {"username": ADMIN, "password": PASSWORD})[0] == 503
        create_admin(php, root)
        status, headers, page = open_panel(browser, url, "/?section=git")
        assert status == 401
        assert "Manter conectado neste dispositivo" in page
        assert "Atualização do sistema" not in page
        assert headers.get("WWW-Authenticate") is None
        token = csrf_from(page)
        assert open_panel(browser, url, "/?auth=entrar", {"csrf": "invalid", "username": ADMIN, "password": PASSWORD})[0] == 403
        status, _, page = open_panel(browser, url, "/?auth=entrar", {"csrf": token, "username": ADMIN, "password": "incorrect"})
        assert status == 401
        assert "Usuário ou senha inválidos" in page
        headers = {"Accept": "application/json"}
        status, response_headers, body = open_panel(browser, url, "/?section=git", {"action": "update:apply"}, headers=headers)
        assert status == 401 and "application/json" in response_headers["Content-Type"] and '"ok":false' in body


def test_remembered_logins_survive_restart_independently_and_logout_revokes_only_one(panel):
    php, root, url, start = panel
    create_admin(php, root)
    phone, phone_cookies = new_browser()
    desktop, desktop_cookies = new_browser()
    guest, guest_cookies = new_browser()

    with start() as server:
        sign_in(phone, url, remember=True, server=server)
        sign_in(desktop, url, remember=True)
        sign_in(guest, url)
        assert not any(cookie.expires for cookie in guest_cookies)
        tokens = [next(cookie for cookie in cookies if cookie.expires) for cookies in (phone_cookies, desktop_cookies)]
        assert tokens[0].value != tokens[1].value
        assert all(cookie.has_nonstandard_attr("HttpOnly") and cookie.get_nonstandard_attr("SameSite") == "Strict"
                   for cookie in tokens)
        persisted = (root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8")
        assert PASSWORD not in persisted and all(cookie.value not in persisted for cookie in tokens)

    for cookies in (phone_cookies, desktop_cookies, guest_cookies):
        cookies.clear_session_cookies()

    with start() as server:
        status, _, page = wait_for_panel(phone, url, server)
        assert status == 200
        assert "Sair deste dispositivo" in page
        assert open_panel(desktop, url)[0] == 200
        assert open_panel(guest, url)[0] == 401

        assert open_panel(phone, url, "/?auth=sair", {"csrf": "invalid"})[0] == 403
        assert open_panel(phone, url)[0] == 200
        assert open_panel(phone, url, "/?auth=sair", {"csrf": csrf_from(page)})[0] == 401
        assert open_panel(desktop, url)[0] == 200

        replay, replay_cookies = new_browser()
        replay_cookies.set_cookie(copy(tokens[0]))
        assert open_panel(replay, url)[0] == 401


def test_backend_rejects_forwarded_and_direct_network_requests(panel):
    php, root, url, start = panel
    create_admin(php, root)
    browser, _ = new_browser()
    with start(ONMYOJI_WEBUI_PROXY_TOKEN="integration-test-proxy-token") as server:
        assert wait_for_panel(browser, url, server)[0] == 403
        assert open_panel(browser, url, headers={"X-Onmyoji-Proxy-Token": "invalid"})[0] == 403
        assert open_panel(browser, url, headers={"X-Onmyoji-Proxy-Token": "integration-test-proxy-token", "Forwarded": "proto=https"})[0] == 403
