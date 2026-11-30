"""Exercita a fronteira navegador, PHP e Gateway sem iniciar o Codex."""

from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from uuid import uuid4

import pytest

from onmyoji_daemon.telegram import Gateway, Settings
from onmyoji_daemon.web_conversations.service import ENDPOINT, start_web_conversations
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in


@contextmanager
def panel(php, root):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = {name: value for name, value in os.environ.items() if name not in {
        "PHP_CLI_SERVER_WORKERS", "ONMYOJI_WEBUI_PROXY_TOKEN",
    }}
    with subprocess.Popen([php, "-S", address, "-t", "webui/public", "webui/panel_router.php"],
                          cwd=root, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            yield f"http://{address}", server
        finally:
            server.terminate()


def request(browser, url, path, data=None, *, csrf=None, headers=None):
    outgoing = {"Accept": "application/json", "Content-Type": "application/json", **(headers or {})}
    if csrf is not None:
        outgoing["X-CSRF-Token"] = csrf
    req = urllib.request.Request(url + path, headers=outgoing,
                                 data=None if data is None else json.dumps(data).encode("utf-8"))
    try:
        response = browser.open(req, timeout=5)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, json.load(response)


def gateway_for(root):
    service = root / "configs/daemon/services/telegram"
    service.mkdir(parents=True)
    workspace = root / "workspace"
    workspace.mkdir()
    (root / "configs/onmyoji-system.toml").write_text(
        '[codex]\nproject_directory=' + json.dumps(workspace.as_posix()) + '\nmodel="fixture"\n', encoding="utf-8",
    )
    (root / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    (service / "config.toml").write_text('schema_version=1\n[telegram]\nvault_profile="fixture"\ntoken_entry="fixture"\n',
                                         encoding="utf-8")
    return Gateway(Settings.load(root, service))


def test_authenticated_web_input_reaches_durable_gateway_inbox(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    wakes = []
    monkeypatch.setattr(gateway, "_wake_worker", wakes.append)
    create_admin(php, tmp_path)
    browser, _ = new_browser()
    guest, _ = new_browser()
    with panel(php, tmp_path) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        assert request(guest, url, "/api/conversations")[0] == 401
        assert request(browser, url, "/api/conversations")[0] == 503
        (tmp_path / "configs/web-ui/conversations.toml").write_text("# Piloto\nenabled = true\n", encoding="utf-8")
        api = start_web_conversations(gateway)
        assert api is not None
        try:
            assert request(browser, url, "/api/conversations", {"title": "Conversa HTTP"})[0] == 403
            assert request(browser, url, "/api/conversations", {}, csrf=csrf,
                           headers={"Origin": "http://outro.exemplo"})[0] == 403
            status, response = request(browser, url, "/api/conversations", {"title": "Conversa HTTP"}, csrf=csrf)
            assert status == 201
            conversation = response["conversation"]["id"]
            path = f"/api/conversations/{conversation}/messages"
            payload = {"client_message_id": str(uuid4()), "text": "Texto recebido pelo Gateway"}
            status, receipt = request(browser, url, path, payload, csrf=csrf)
            assert status == 202
            assert request(browser, url, path, payload, csrf=csrf) == (202, receipt)
            assert request(browser, url, path, dict(payload, text="Outra mensagem"), csrf=csrf)[0] == 409
            assert wakes and all(destination == "web:" + conversation for destination in wakes)
            pending = gateway.store.next_input("web:" + conversation, 0)
            assert pending is not None and pending["origin"] == "web" and pending["text"] == payload["text"]
            assert request(browser, url, path)[1]["messages"] == [receipt["message"]]
            assert request(browser, url, f"{path}/{receipt['message']['id']}")[1] == receipt

            endpoint = json.loads((tmp_path / ENDPOINT).read_text(encoding="utf-8"))
            link = http.client.HTTPConnection("127.0.0.1", endpoint["port"], timeout=5)
            try:
                link.request("GET", path)
                response = link.getresponse()
                assert response.status == 401
                response.read()
                link.request("GET", path, headers={"Authorization": "Bearer " + endpoint["token"],
                                                   "X-Onmyoji-Principal": "a" * 64})
                response = link.getresponse()
                assert response.status == 404
                response.read()
            finally:
                link.close()
        finally:
            api.close()
            gateway.database.close()
        assert not (tmp_path / ENDPOINT).exists()
