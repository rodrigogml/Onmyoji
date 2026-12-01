"""Exercita o fluxo Cloudflare pelo servidor PHP com um contrato Python simulado."""
from __future__ import annotations

from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

import pytest

from tests.web_admin_http import create_admin, new_browser, sign_in


ROOT = Path(__file__).resolve().parents[1]
API_TOKEN = "fixture-cloudflare-token-0123456789abcdef"
PYTHON_BRIDGE = """
import json
from pathlib import Path
import sys

assert sys.argv[1] == '--home'
request_path = Path(sys.argv[2]) / 'tmp' / 'request.json'
action = sys.argv[3]
data = json.load(sys.stdin)
if action in {'status', 'miniapps_status'}:
    result = {'settings': {'hostname': 'apps.exemplo.test'}, 'revision': 'a' * 64,
              'vault_profiles': ['local'], 'install_directory': str(request_path.parent),
              'account_entry_path_template': 'Shikigami/Serviço/Cloudflare:Conta:{alias}:TunnelApiToken',
              'management': {'revision': 3}, 'miniapps_zones': [{'alias': 'principal', 'domain': 'exemplo.test'}],
              'tunnel': {'configured': True, 'cloudflared_available': True}, 'daemon_running': True}
else:
    request = dict(data)
    if 'api_token' in request:
        request['received_fixture_token'] = request.pop('api_token') == 'fixture-cloudflare-token-0123456789abcdef'
    request_path.write_text(json.dumps({'action': action, 'data': request}), encoding='utf-8')
    if action == 'test_account_credentials':
        result = {'alias': data['alias'], 'account_id': data['account_id'], 'authenticated': True, 'token_status': 'active'}
    elif action == 'save_account':
        result = {'alias': data['alias'], 'revision': 4, 'saved': True}
    elif action == 'inspect_publication':
        result = {'operation_id': 'b' * 32, 'operation': 'inspect-publication', 'state': 'running'}
    elif action == 'operation_status':
        result = {'operation_id': 'b' * 32, 'operation': 'inspect-publication', 'state': 'succeeded',
                  'result': {'status': 'new'}}
    elif action == 'diagnose_executable':
        result = {'checks': [{'label': 'Plataforma', 'state': 'ok', 'detail': 'cloudflared fixture'}]}
    else:
        result = {'settings': data, 'revision': 'a' * 64}
print(json.dumps({'ok': True, 'data': result}))
"""


class CsrfField(HTMLParser):
    token = ""

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        fields = dict(attributes)
        if tag == "input" and fields.get("name") == "csrf":
            self.token = fields["value"] or ""


def test_cloudflare_page_orders_integrations_and_submits_only_authorized_fields(tmp_path: Path) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    module = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    module.parent.mkdir(parents=True)
    module.write_text(PYTHON_BRIDGE, encoding="utf-8")
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8")
    create_admin(php, tmp_path)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    address = f"127.0.0.1:{port}"
    url = f"http://{address}/?section=cloudflare"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    browser, _ = new_browser()
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, f"http://{address}", server=server)
            with browser.open(url, timeout=5) as response:
                page = response.read().decode("utf-8")

            assert page.index('href="?section=keepass"') < page.index('href="?section=cloudflare"') < page.index('href="?section=mcp"')
            assert page.index('data-portal-tab="executavel"') < page.index('data-portal-tab="contas"') < page.index('data-portal-tab="tuneis"')
            assert 'data-portal-open-dialog="cloudflare-executable-dialog"' in page
            parser = CsrfField()
            parser.feed(page)
            assert parser.token

            fields = {"action": "cloudflare:save_account", "revision": "3", "confirm": "1",
                      "alias": "principal", "account_id": "1" * 32,
                      "credential_profile": "local", "credential_entry_path": "Akuma/Serviço/Cloudflare:APIToken"}
            with pytest.raises(urllib.error.HTTPError) as failure:
                browser.open(url, urllib.parse.urlencode({**fields, "csrf": "invalid"}).encode(), timeout=5)
            assert failure.value.code == 403
            request_path = tmp_path / "tmp/request.json"
            assert not request_path.exists()

            def post_json(url: str, values: dict[str, str], expected_status: int = 200) -> dict:
                request = urllib.request.Request(url, data=urllib.parse.urlencode({**values, "csrf": parser.token}).encode(),
                                                 headers={"Accept": "application/json"})
                try:
                    response = browser.open(request, timeout=5)
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    assert response.getcode() == expected_status
                    assert response.headers.get_content_type() == "application/json"
                    return json.load(response)

            reply = post_json(url + "&tab=contas", {**fields, "token": "extra"})
            assert reply["ok"] and reply["fragments"] == ["cloudflare-notice", "cloudflare-contas", "cloudflare-tuneis"]
            assert "<!doctype html>" not in reply["markup"]
            expected = {key: value for key, value in fields.items() if key != "action"} | {"confirm": True, "revision": 3}
            assert json.loads(request_path.read_text(encoding="utf-8")) == {"action": "save_account", "data": expected}

            account_url = url + "&tab=contas"
            account = {key: fields[key] for key in ("alias", "account_id", "credential_profile", "credential_entry_path")}
            account["credential_path_mode"] = "custom"
            validate_account = "test_account_credentials"
            before_rejection = request_path.read_text(encoding="utf-8")
            rejected = post_json(account_url, {"action": "cloudflare:" + validate_account, "revision": "3",
                                               **account, "credential_mode": "existing", "api_token": API_TOKEN}, expected_status=422)
            assert not rejected["ok"] and rejected["message"]["kind"] == "error"
            assert API_TOKEN not in json.dumps(rejected)
            assert request_path.read_text(encoding="utf-8") == before_rejection

            for mode in ("existing", "provided"):
                credential = {"api_token": API_TOKEN} if mode == "provided" else {}
                checked = post_json(account_url, {"action": "cloudflare:" + validate_account, "revision": "3",
                                                  **account, "credential_mode": mode, **credential})
                assert checked["ok"] and checked["fragments"] == [] and not checked.get("markup")
                assert checked["message"] == {"kind": "success", "text": "O API Token tem acesso de leitura aos túneis desta conta."}
                assert API_TOKEN not in json.dumps(checked)
                received = {**account, "credential_mode": mode}
                if mode == "provided":
                    received["received_fixture_token"] = True
                assert json.loads(request_path.read_text(encoding="utf-8")) == {"action": validate_account, "data": received}

            saved = post_json(account_url, {"action": "cloudflare:save_account", **account, "revision": "3",
                                            "confirm": "1", "credential_mode": "provided", "api_token": API_TOKEN})
            assert saved["ok"] and "cloudflare-contas" in saved["fragments"]
            assert saved["message"] == {"kind": "success", "text": "Conta Cloudflare salva."}
            assert API_TOKEN not in json.dumps(saved)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_account",
                "data": {**account, "revision": 3, "confirm": True, "credential_mode": "provided", "received_fixture_token": True},
            }
            with browser.open(account_url, timeout=5) as response:
                assert API_TOKEN not in response.read().decode("utf-8")

            diagnostic = post_json(url, {"action": "cloudflare:diagnose_executable", "revision": ""})
            assert diagnostic["fragments"] == ["cloudflare-notice", "cloudflare-executable-diagnostic"]
            assert "cloudflared fixture" in diagnostic["markup"]

            with browser.open(url + "&tab=contas", urllib.parse.urlencode({**fields, "csrf": parser.token}).encode(), timeout=5) as response:
                assert response.url.endswith("section=cloudflare&tab=contas")

            mini_apps = f"http://{address}/?section=mini-apps"
            for action in ("inspect_publication", "operation_status"):
                payload = {"action": "mini-apps:" + action, "revision": "a" * 64,
                           "confirm": "1", "operation_id": "b" * 32}
                result = post_json(mini_apps, payload)

            assert 'value="mini-apps:provision"' in result["markup"]
            assert 'name="preview_id" value="' + "b" * 32 + '"' in result["markup"]
        finally:
            server.terminate()
