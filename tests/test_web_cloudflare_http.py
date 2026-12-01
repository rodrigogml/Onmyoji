"""Exercita o fluxo Cloudflare pelo servidor PHP com um contrato Python simulado."""
from __future__ import annotations

from html.parser import HTMLParser
from html import escape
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
UNVERIFIED_TOKEN = "fixture-cloudflare-denied-0123456789abcdef"
PYTHON_BRIDGE = """
import hmac
import json
from pathlib import Path
import sys

assert sys.argv[1] == '--home'
request_path = Path(sys.argv[2]) / 'tmp' / 'request.json'
accounts_path = request_path.with_name('accounts.json')
accounts = json.loads(accounts_path.read_text(encoding='utf-8')) if accounts_path.exists() else []
action = sys.argv[3]
data = json.load(sys.stdin)
if action in {'status', 'miniapps_status'}:
    result = {'settings': {'hostname': 'apps.exemplo.test'}, 'revision': 'a' * 64,
              'vault_profiles': ['local'],
              'install_directory': str(Path(sys.argv[2]) / 'state/daemon/services/cloudflare-tunnel/bin'),
              'account_entry_path_template': 'Shikigami/Serviço/Cloudflare:Conta:{alias}',
              'management': {'revision': 3 + len(accounts), 'accounts': accounts},
              'miniapps_zones': [{'alias': 'principal', 'domain': 'exemplo.test'}],
              'tunnel': {'configured': True, 'cloudflared_available': True}, 'daemon_running': True}
    state_path = request_path.with_name('miniapps-status.json' if action == 'miniapps_status' else 'status.json')
    if state_path.exists():
        result.update(json.loads(state_path.read_text(encoding='utf-8')))
else:
    request = dict(data)
    if 'api_token' in request:
        request['received_fixture_token'] = request.pop('api_token') == 'fixture-cloudflare-token-0123456789abcdef'
    if 'confirmation_key' in request:
        key = request.pop('confirmation_key')
        request['received_session_key'] = len(bytes.fromhex(key)) == 32 and key != 'f' * 64
    request_path.write_text(json.dumps({'action': action, 'data': request}), encoding='utf-8')
    if action == 'test_account_credentials':
        result = {'alias': data['alias'], 'account_id': data['account_id'], 'authenticated': True, 'token_status': 'active'}
    elif action == 'save_account' and data.get('credential_mode') == 'provided':
        assert data['confirm'] is True and data['revision'] == 3 + len(accounts)
        key = bytes.fromhex(data.pop('confirmation_key'))
        submitted_ticket = data.pop('confirmation_ticket', '')
        verified = data['api_token'] == 'fixture-cloudflare-token-0123456789abcdef'
        if not verified:
            digest = hmac.digest(key, json.dumps(data, sort_keys=True).encode(), 'sha256').hex()
            ticket = '1893456000.' + digest
            if submitted_ticket != ticket:
                error = {'code': 'confirmation_required', 'message': 'A Cloudflare recusou o API Token de teste.',
                         'details': {'confirmation_ticket': ticket}}
                if submitted_ticket:
                    error = {'code': 'confirmation_invalid', 'message': 'Solicite uma nova confirmação para os dados atuais.'}
                print(json.dumps({'ok': False, 'error': error}))
                raise SystemExit
        accounts.append({key: data[key] for key in ('alias', 'account_id', 'credential_profile', 'credential_entry_path')})
        accounts_path.write_text(json.dumps(accounts), encoding='utf-8')
        result = {'alias': data['alias'], 'account_id': data['account_id'], 'saved': True, 'verified': verified}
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


class PortalMessages(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.kind: str | None = None
        self.notifications: list[tuple[str, str]] = []
        self.content: list[str] = []

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        fields = dict(attributes)
        if tag == "span" and "data-portal-message" in fields:
            assert "hidden" in fields
            self.kind = fields["data-portal-message"]

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self.kind = None

    def handle_data(self, text: str) -> None:
        if self.kind:
            self.notifications.append((self.kind, text))
        else:
            self.content.append(text)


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
            assert escape(str(tmp_path / "state/daemon/services/cloudflare-tunnel/bin")) in page
            assert 'Importar publicação atual' not in page and 'value="cloudflare:import_gateway"' not in page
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
            account["credential_mode"] = "provided"
            validate_account = "test_account_credentials"
            checked = post_json(account_url, {"action": "cloudflare:" + validate_account, "revision": "3",
                                              **account, "api_token": API_TOKEN})
            assert checked["ok"] and checked["fragments"] == [] and not checked.get("markup")
            assert checked["message"] == {"kind": "success", "text": "A Cloudflare confirmou o acesso a esta conta."}
            assert API_TOKEN not in json.dumps(checked)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": validate_account, "data": {**account, "received_fixture_token": True},
            }

            saved = post_json(account_url, {"action": "cloudflare:save_account", **account, "revision": "3",
                                            "confirm": "1", "api_token": API_TOKEN, "confirmation_key": "f" * 64})
            assert saved["ok"] and "cloudflare-contas" in saved["fragments"]
            assert saved["message"] == {"kind": "success", "text": "Conta Cloudflare salva."}
            assert API_TOKEN not in json.dumps(saved)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_account",
                "data": {**account, "revision": 3, "confirm": True, "received_fixture_token": True, "received_session_key": True},
            }
            accounts_path = request_path.with_name("accounts.json")
            original_accounts = accounts_path.read_text(encoding="utf-8")
            rejected_fields = {"action": "cloudflare:save_account", **account, "revision": "4", "confirm": "1",
                               "alias": "segunda-conta", "account_id": "2" * 32, "api_token": UNVERIFIED_TOKEN}
            blocked = post_json(account_url, rejected_fields, expected_status=409)
            assert not blocked["ok"] and blocked["fragments"] == [] and not blocked.get("markup")
            challenge = blocked["accountConfirmation"]
            assert challenge["reason"] == "A Cloudflare recusou o API Token de teste."
            retry = {**rejected_fields, "confirmation_ticket": challenge["ticket"]}
            assert accounts_path.read_text(encoding="utf-8") == original_accounts

            for change in ({"alias": "outro-alias"}, {"api_token": UNVERIFIED_TOKEN + "-different"}):
                invalid = post_json(account_url, {**retry, **change}, expected_status=422)
                assert not invalid["ok"] and invalid["message"]["kind"] == "error"
                assert invalid["message"]["text"] == "Solicite uma nova confirmação para os dados atuais."
                assert not invalid.get("accountConfirmation")
                assert accounts_path.read_text(encoding="utf-8") == original_accounts
                assert UNVERIFIED_TOKEN not in json.dumps(invalid)

            forced = post_json(account_url, retry)
            assert forced["ok"] and "cloudflare-contas" in forced["fragments"]
            assert forced["message"] == {"kind": "warning", "text": "Conta Cloudflare salva sem acesso validado."}
            assert [account["alias"] for account in json.loads(accounts_path.read_text(encoding="utf-8"))] == ["principal", "segunda-conta"]
            for reply in (saved, blocked, forced):
                serialized = json.dumps(reply)
                assert "confirmation_key" not in serialized and "f" * 64 not in serialized
                assert API_TOKEN not in serialized and UNVERIFIED_TOKEN not in serialized
            with browser.open(account_url, timeout=5) as response:
                markup = response.read().decode("utf-8")
                assert API_TOKEN not in markup and UNVERIFIED_TOKEN not in markup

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

            mini_error = "O conector de teste está indisponível."
            mini_catalog_error = "O catálogo de teste das Mini Apps está indisponível."
            request_path.with_name("miniapps-status.json").write_text(json.dumps({
                "configuration_issue": {"message": mini_error}, "tunnel": {"last_error": mini_error},
                "catalog_issue": {"message": mini_catalog_error},
            }), encoding="utf-8")
            with browser.open(mini_apps, timeout=5) as response:
                markup = response.read().decode("utf-8").split("</main>", 1)[0]
            mini_notices = PortalMessages()
            mini_notices.feed(markup)
            assert mini_notices.notifications.count(("error", mini_error)) == 1
            assert ("error", mini_catalog_error) in mini_notices.notifications
            assert all(error not in "".join(mini_notices.content) for error in (mini_error, mini_catalog_error))
            assert "Operações recentes" in markup and 'value="mini-apps:provision"' in markup

            config_error = "Configuração de teste indisponível."
            catalog_error = "Catálogo de teste indisponível."
            tunnel_error = "Conexão de teste interrompida."
            tunnel_name = "Túnel de teste"
            request_path.with_name("status.json").write_text(json.dumps({
                "configuration_issue": {"message": config_error},
                "management": {"error": catalog_error, "tunnels": [
                    {"alias": "teste", "account": "principal", "name": tunnel_name,
                     "last_error": tunnel_error, "restart_pending": True},
                ]},
            }), encoding="utf-8")
            with browser.open(url + "&tab=tuneis", timeout=5) as response:
                workspace = response.read().decode("utf-8").split("</main>", 1)[0]
            notices = PortalMessages()
            notices.feed(workspace)
            for kind, message in [
                ("error", config_error), ("error", catalog_error), ("error", f"{tunnel_name} · {tunnel_error}"),
                ("warning", f"Reinicie o conector {tunnel_name} para usar a seleção atual de cloudflared."),
            ]:
                assert (kind, message) in notices.notifications
                assert message not in "".join(notices.content)

            for tab, tunnel_visible in [("executavel", False), ("tuneis", True)]:
                with browser.open(url + "&tab=" + tab, timeout=5) as response:
                    fallback = response.read().decode("utf-8").split("</main>", 1)[1]
                assert config_error in fallback
                assert (tunnel_error in fallback) == tunnel_visible
                assert (catalog_error in fallback) == tunnel_visible
        finally:
            server.terminate()
