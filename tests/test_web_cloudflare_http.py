"""Exercita o fluxo Cloudflare pelo servidor PHP com um contrato Python simulado."""
from __future__ import annotations

from hashlib import sha256
from html.parser import HTMLParser
from html import escape
import json
import os
from pathlib import Path
import re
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
VAULT_ACCOUNT_ID = "4" * 32
KEEPASS_TICKET = "1893456000." + "d" * 64 + "." + "e" * 64
REMOTE_TUNNEL_ID = "11111111-1111-4111-8111-111111111111"
REMOTE_DELETE_TICKET = "0" * 32
PYTHON_BRIDGE = """
import hmac
import json
from pathlib import Path
import re
import sys
import unicodedata

assert sys.argv[1] == '--home'
request_path = Path(sys.argv[2]) / 'tmp' / 'request.json'
accounts_path = request_path.with_name('accounts.json')
accounts = json.loads(accounts_path.read_text(encoding='utf-8')) if accounts_path.exists() else []
revision_path = accounts_path.with_suffix('.revision')
catalog_revision = int(revision_path.read_text()) if revision_path.exists() else 3 + len(accounts)
action = sys.argv[3]
data = json.load(sys.stdin)
if action in {'status', 'miniapps_status'}:
    request_path.with_name('status-request.json').write_text(json.dumps({'action': action, 'data': data}), encoding='utf-8')
    result = {'settings': {'hostname': 'apps.exemplo.test'}, 'revision': 'a' * 64,
              'vault_profiles': ['local'],
              'install_directory': str(Path(sys.argv[2]) / 'state/daemon/services/cloudflare-tunnel/bin'),
              'account_entry_path_template': 'Shikigami/Serviço/Cloudflare:Conta:{alias}',
              'zone_entry_path_template': 'Shikigami/Serviço/Cloudflare:Zona:{domain}',
              'management': {'revision': catalog_revision, 'accounts': accounts},
              'miniapps_zones': [{'alias': 'principal', 'domain': 'exemplo.test', 'account': 'principal'}],
              'tunnel': {'configured': True, 'cloudflared_available': True}, 'daemon_running': True}
    state_path = request_path.with_name('miniapps-status.json' if action == 'miniapps_status' else 'status.json')
    if state_path.exists():
        result.update(json.loads(state_path.read_text(encoding='utf-8')))
    versions_path = request_path.with_name('versions-status.json')
    if data.get('inspect_versions') is True and versions_path.exists():
        result.update(json.loads(versions_path.read_text(encoding='utf-8')))
    if action == 'status' and result.get('active_binary'):
        result['active_binary_revision'] = 'b' * 64
else:
    request = dict(data)
    if 'api_token' in request:
        request['received_fixture_token'] = request.pop('api_token') == 'fixture-cloudflare-token-0123456789abcdef'
    if 'confirmation_key' in request:
        key = request.pop('confirmation_key')
        request['received_session_key'] = len(bytes.fromhex(key)) == 32 and key != 'f' * 64
    request_path.write_text(json.dumps({'action': action, 'data': request}), encoding='utf-8')
    if action == 'validate_account_keepass':
        assert data['revision'] == catalog_revision and 'api_token' not in data and 'account_id' not in data
        plain = ''.join(c for c in unicodedata.normalize('NFKD', data['alias']) if not unicodedata.category(c).startswith('M'))
        alias = re.sub(r'[^a-z0-9]+', '-', plain.lower()).strip('-')
        entry_path = data['credential_entry_path'] or 'Shikigami/Serviço/Cloudflare:Conta:' + alias
        has_values = alias == 'ja-existe'
        result = {'alias': alias, 'credential_entry_path': entry_path, 'has_values': has_values, 'can_reuse': has_values,
                  'keepass_ticket': '1893456000.' + 'd' * 64 + '.' + 'e' * 64,
                  'account_id': '4' * 32, 'api_token': 'value-that-must-never-reach-the-browser'}
    elif action in {'test_account_credentials', 'save_account'} and data.get('credential_mode'):
        assert data['revision'] == catalog_revision
        assert data.pop('keepass_ticket') == '1893456000.' + 'd' * 64 + '.' + 'e' * 64
        if data['credential_mode'] == 'existing':
            assert 'account_id' not in data and 'api_token' not in data
            data.update(account_id='4' * 32, api_token='fixture-cloudflare-token-0123456789abcdef')
        if action == 'test_account_credentials':
            print(json.dumps({'ok': True, 'data': {'authenticated': True, 'account_id': data['account_id'], 'api_token': data['api_token']}}))
            raise SystemExit
        assert data['confirm'] is True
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
        revision_path.write_text(str(catalog_revision + 1))
        result = {'alias': data['alias'], 'account_id': data['account_id'], 'saved': True, 'verified': verified}
    elif action == 'save_account':
        assert 'account_id' not in data and any(account['alias'] == data['alias'] for account in accounts)
        result = {'alias': data['alias'], 'revision': 4, 'saved': True}
    elif action == 'test_saved_account':
        assert data['revision'] == catalog_revision
        account = next(account for account in accounts if account['alias'] == data['alias'])
        result = {'authenticated': True, 'account_id': account['account_id'], 'api_token': 'value-that-must-never-reach-the-browser'}
    elif action == 'save_zone':
        assert data['confirm'] is True and data['revision'] == catalog_revision
        assert any(account['alias'] == data['account'] for account in accounts)
        result = {'alias': data.get('alias', 'interno-exemplo-test'), 'saved': True}
    elif action == 'save_mcp_scope':
        status_path = request_path.with_name('status.json')
        status = json.loads(status_path.read_text(encoding='utf-8'))
        catalog = status['management']
        assert catalog['revision'] == data['revision'] and data['confirm'] is True
        catalog['mcp'] = {key: data[key] for key in ('accounts', 'zones')}
        catalog['revision'] += 1
        status_path.write_text(json.dumps(status), encoding='utf-8')
        result = {'saved': True}
    elif action == 'list_tunnels':
        assert data == {'account': 'principal'}
        result = {'state': 'succeeded', 'result': {'account': data['account'],
                  'tunnels': [
                      {'name': 'Túnel remoto de teste', 'tunnel_id': '8' * 32, 'config_src': 'cloudflare', 'reserved': True},
                      {'name': 'Túnel local', 'tunnel_id': '11111111-1111-4111-8111-111111111111', 'config_src': 'local'},
                      {'name': 'Túnel sem origem', 'tunnel_id': 'a' * 32},
                  ]}}
    elif action == 'list_dns_records':
        assert data == {'zone': 'exemplo', 'query': 'portal', 'record_type': 'CNAME', 'page': 2}
        result = {'operation_id': '7' * 32, 'state': 'queued', 'progress': 'Consultando DNS.'}
    elif action in {'inspect_remote_tunnel', 'prepare_remote_tunnel_delete'}:
        assert data == {'account': 'principal', 'tunnel_id': '11111111-1111-4111-8111-111111111111'}
        result = {'operation_id': ('5' if action == 'inspect_remote_tunnel' else '6') * 32,
                  'state': 'queued', 'progress': 'Consultando o túnel remoto.'}
    elif action == 'delete_remote_tunnel':
        assert data == {'account': 'principal', 'tunnel_id': '11111111-1111-4111-8111-111111111111',
                        'delete_ticket': '0' * 32, 'confirm': True}
        result = {'operation_id': 'f' * 32, 'state': 'queued', 'progress': 'Excluindo definição remota.'}
    elif action == 'test_zone_credentials':
        assert data['revision'] == catalog_revision and 'confirm' not in data
        if data.get('credential_path_mode') == 'standard':
            error = {'code': 'credential_entry_not_found', 'message': 'A entrada KeePass da zona não foi encontrada.'}
            print(json.dumps({'ok': False, 'error': error}))
            raise SystemExit
        result = {'authenticated': True, 'dns_read': True, 'credential_source': data.get('credential_source'),
                  'api_token': 'value-that-must-never-reach-the-browser'}
    elif action == 'delete_zone':
        assert data == {'alias': 'portal_interno', 'revision': catalog_revision, 'confirm': True}
        result = {'deleted': True}
    elif action == 'register_tunnel':
        assert data['revision'] == catalog_revision and data['confirm'] is True
        result = {'registered': True, 'alias': data['hostname_label'], 'hostname': data['hostname_label'] + '.exemplo.test'}
    elif action in {'update_tunnel', 'set_tunnel_active', 'delete_registered_tunnel'}:
        assert data['revision'] == catalog_revision and data['confirm'] is True
        result = {'updated': True, 'deleted': True, 'active': data.get('active') is True}
    elif action == 'test_registered_tunnel':
        assert data['revision'] == catalog_revision and 'confirm' not in data
        result = {'operation_id': 'c' * 32, 'state': 'running', 'progress': 'Verificando o túnel Cloudflare.'}
    elif action == 'repair_registered_tunnel':
        assert data == {'alias': 'painel', 'revision': catalog_revision, 'repair_id': 'd' * 32, 'confirm': True}
        result = {'operation_id': 'e' * 32, 'state': 'queued', 'progress': 'Corrigindo o CNAME.'}
    elif action == 'management_operation_status' and data['operation_id'] == '7' * 32:
        result = {'operation_id': '7' * 32, 'state': 'succeeded',
                  'result': {'zone': 'exemplo', 'domain': 'exemplo.test', 'account': 'principal', 'query': 'portal',
                             'record_type': 'CNAME', 'page': 2, 'has_next': False, 'records': [
                                 {'name': 'portal.exemplo.test', 'type': 'CNAME', 'content': 'origem.exemplo.test',
                                  'ttl': 1, 'proxied': True}]}}
    elif action == 'management_operation_status' and data['operation_id'] in {'5' * 32, '6' * 32}:
        details_only = data['operation_id'] == '5' * 32
        result = {'operation_id': data['operation_id'], 'state': 'succeeded',
                  'result': {'account': 'principal', 'tunnel_id': '11111111-1111-4111-8111-111111111111',
                             'name': 'Túnel local', 'delete_ticket': '0' * 32}}
        if details_only or request_path.with_name('blocked-tunnel').exists():
            result['result'].pop('delete_ticket')
            result['result'].update(status='healthy', connector_count=1, blocked_reason='Há conexões registradas.',
                                     cleanup_ticket='9' * 32, diagnostics={
                'connection_count': 4, 'replicas_limited': False, 'replicas': [{
                    'id': '22222222-2222-4222-8222-222222222222', 'version': '2026.11.0', 'architecture': 'linux_amd64',
                    'origin_ips': ['203.0.113.10'], 'connections': 4, 'colos': ['gru11'], 'started_at': '',
                    'first_connection_at': '2026-12-05T15:03:18+00:00',
                }],
                'ingress': {'state': 'ok', 'rules': [{'hostname': 'portal.exemplo.test',
                                                     'origin': 'https://localhost:39390', 'path_filtered': False}]},
                'dns': {'state': 'ok', 'limited': False, 'records': [{'hostname': 'portal.exemplo.test',
                         'target': '11111111-1111-4111-8111-111111111111.cfargotunnel.com', 'proxied': True, 'https_status': 404}]},
                'private_routes': {'state': 'ok', 'networks': []},
            })
            if details_only:
                result['result'].pop('cleanup_ticket')
    elif action == 'management_operation_status' and data['operation_id'] == 'f' * 32:
        result = {'operation_id': 'f' * 32, 'state': 'succeeded',
                  'result': {'account': 'principal', 'tunnel_id': '11111111-1111-4111-8111-111111111111',
                             'name': 'Túnel local', 'deleted': True}}
    elif action == 'management_operation_status':
        operation_id = data['operation_id']
        assert data == {'operation_id': operation_id} and operation_id in {'c' * 32, 'e' * 32}
        read = operation_id == 'c' * 32
        checks = ([{'state': 'pending', 'label': 'Ingress Cloudflare', 'detail': 'O ingress está pendente.',
                    'next_step': 'local', 'retry_in_seconds': 12},
                   {'state': 'error', 'label': 'CNAME Cloudflare', 'detail': 'O registro CNAME está apontando para outro túnel.',
                    'next_step': 'action',
                    'repairs': [{'repair_id': 'd' * 32, 'label': 'Corrigir CNAME', 'detail': 'Atualiza o CNAME deste hostname.'}]},
                   {'state': 'pending', 'label': 'HTTPS público', 'detail': 'Nome sem resolução.',
                    'next_step': 'external', 'error_code': 'dns_name_missing', 'recheck_in_seconds': 300}]
                  if read else [{'state': 'ok', 'label': 'Origem HTTP(S)', 'detail': 'O destino respondeu HTTP 401.',
                                 'tls_server_name': 'localhost'},
                                {'state': 'ok', 'label': 'HTTPS público', 'detail': 'O destino respondeu HTTP 200.'}])
        result = {'operation_id': operation_id, 'state': 'succeeded',
                  'result': {'alias': 'painel', 'hostname': 'painel.exemplo.test',
                             'revision': catalog_revision, 'checks': checks}}
        if not read:
            result['result']['followup_error'] = 'A verificação de HTTP público ainda está pendente.'
    elif action == 'delete_account':
        assert data['confirm'] is True and data['revision'] == catalog_revision
        assert type(data['delete_keepass']) is bool and any(account['alias'] == data['alias'] for account in accounts)
        accounts_path.write_text(json.dumps([account for account in accounts if account['alias'] != data['alias']]), encoding='utf-8')
        revision_path.write_text(str(catalog_revision + 1))
        result = {'deleted': True, 'keepass_deleted': data['delete_keepass']}
        if data['alias'] == 'ja-existe' and data['delete_keepass']:
            result.update(keepass_deleted=False, keepass_error={'code': 'vault_busy', 'message': 'Outra integração está atualizando o cofre KeePass.'})
    elif action == 'inspect_publication':
        result = {'operation_id': 'b' * 32, 'operation': 'inspect-publication', 'state': 'running'}
    elif action == 'miniapps_bind':
        assert data == {'revision': 'a' * 64, 'zone_alias': 'principal',
                        'hostname': 'akuma.exemplo.test', 'confirm': True}
        result = {'saved': True}
    elif action == 'operation_status':
        result = {'operation_id': 'b' * 32, 'operation': 'inspect-publication', 'state': 'succeeded',
                  'result': {'status': 'new'}}
    elif action == 'diagnose_executable':
        result = {'checks': [{'label': 'Plataforma', 'state': 'ok', 'detail': 'cloudflared fixture'}]}
    elif action in {'install_binary', 'update_binary', 'uninstall_binary'}:
        expected = {'confirm': True}
        if action == 'update_binary':
            expected['binary_revision'] = 'b' * 64
        assert data == expected
        state_path = request_path.with_name('status.json')
        state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
        versions = Path(sys.argv[2]) / 'state/daemon/services/cloudflare-tunnel/bin/versions'
        if action == 'install_binary':
            assert not state.get('managed_installed')
            version = '2026.12.1'
            executable = str(versions / version / 'cloudflared')
            state.update(managed_installed=True, active_binary=executable, active_binary_version=version, active_binary_source='managed')
            result = {'executable': executable, 'version': version}
        elif action == 'update_binary':
            version = state['active_binary_version']
            executable = state['active_binary']
            if version in {'2026.12.2', '2026.12.4'}:
                result = {'status': 'already_current', 'executable': executable, 'version': version}
            else:
                if state['active_binary_source'] == 'managed':
                    version = '2026.12.2'
                    executable = str(versions / version / 'cloudflared')
                else:
                    assert state['active_binary_source'] == 'system' and not state['managed_installed']
                    version = '2026.12.4'
                state.update(active_binary=executable, active_binary_version=version)
                result = {'status': 'updated', 'executable': executable, 'version': version}
        else:
            assert state['managed_installed'] and not state.get('managed_uninstall_blocked')
            state['managed_installed'] = False
            result = {'status': 'uninstalled'}
        state_path.write_text(json.dumps(state), encoding='utf-8')
    elif action == 'inspect_binary' and data.get('path'):
        executable = data['path']
        result = {'path': executable, 'candidates': [
            {'executable': executable, 'version': '2026.12.5', 'source': 'manual', 'selectable': True, 'verified': True},
        ]}
    elif action == 'inspect_binary':
        executable = str(Path(sys.argv[2]) / 'state/daemon/services/cloudflare-tunnel/bin/versions/2026.12.2/cloudflared')
        result = {'latest_version': '2026.12.2', 'candidates': [
            {'executable': executable, 'version': '2026.12.2', 'source': 'managed', 'selectable': True},
        ]}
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


class CloudflareLayout(HTMLParser):
    def __init__(self, markup: str) -> None:
        super().__init__()
        self.page_header = False
        self.panel_titles: set[str | None] = set()
        self.panel_fragments: dict[str, str | None] = {}
        self.catalogue_titles: set[str | None] = set()
        self.compact_details = False
        self.feed(markup)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        fields = dict(attributes)
        classes = (fields.get("class") or "").split()
        if tag == "header" and {"workspace-header", "page-header"}.issubset(classes):
            self.page_header = True
        if tag == "section" and "content-panel" in classes:
            self.panel_titles.add(fields.get("aria-labelledby"))
            if fragment := fields.get("data-portal-fragment"):
                self.panel_fragments[fragment] = fields.get("id")
        if tag == "table" and "catalog-table" in classes:
            self.catalogue_titles.add(fields.get("aria-labelledby"))
        if tag == "dl" and {"detail-list", "detail-list-plain"}.issubset(classes):
            self.compact_details = True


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
    tunnel_url = url + "&tab=tuneis"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    browser, _ = new_browser()
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, f"http://{address}", server=server)
            with browser.open(url, timeout=5) as response:
                page = response.read().decode("utf-8")

            assets = tmp_path / "webui/public/assets"
            for name in ("cloudflare.css", "cloudflare.js", "portal.js"):
                digest = sha256((assets / name).read_bytes()).hexdigest()[:16]
                assert f'"assets/{name}?v={digest}"' in page

            script = assets / "cloudflare.js"
            updated_script = script.read_bytes() + b"\n// Revised Cloudflare behavior in the fixture.\n"
            script.write_bytes(updated_script)
            with browser.open(url, timeout=5) as response:
                updated_page = response.read().decode("utf-8")
            assert f'"assets/cloudflare.js?v={sha256(updated_script).hexdigest()[:16]}"' in updated_page

            assert 'href="?section=tuneis"' not in page
            assert page.index('href="?section=keepass"') < page.index('href="?section=codex"') < page.index('href="?section=cloudflare"')
            assert re.findall(r'data-portal-tab="([^"]+)"', page) == ["executavel", "contas", "tuneis", "consultas", "mcp"]
            layout = CloudflareLayout(page)
            assert layout.page_header and layout.compact_details
            executable_fragments = {
                f"cloudflare-executable-{part}": f"cloudflare-executable-{part}"
                for part in ("current", "selection", "install")
            }
            assert layout.panel_fragments == executable_fragments | {
                "cloudflare-tunnels": "cloudflare-tunnels",
                "cloudflare-remote-tunnels": "cloudflare-remote-tunnels",
                "cloudflare-remote-dns": "cloudflare-remote-dns",
            }
            assert {"cloudflare-accounts-title", "cloudflare-zones-title"}.issubset(layout.panel_titles)
            assert layout.panel_titles.isdisjoint({"cloudflare-hostnames-title", "cloudflare-origins-title", "cloudflare-routes-title"})
            tunnel_panel, queries_panel = page.split('id="cloudflare-panel-tuneis"', 1)[1].split('id="cloudflare-panel-consultas"', 1)
            assert 'id="cloudflare-tunnels-title" tabindex="-1">Túneis</h2>' in tunnel_panel
            assert 'id="cloudflare-remote-tunnels"' not in tunnel_panel
            assert 'id="cloudflare-remote-tunnels"' in queries_panel and 'id="cloudflare-remote-dns"' in queries_panel
            assert 'id="cloudflare-tunnels-title"' not in queries_panel
            assert 'value="cloudflare:register_tunnel"' in tunnel_panel
            assert 'data-portal-open-dialog="cloudflare-executable-dialog"' in page
            assert escape(str(tmp_path / "state/daemon/services/cloudflare-tunnel/bin")) in page
            assert 'Importar publicação atual' not in page and 'value="cloudflare:import_gateway"' not in page
            parser = CsrfField()
            parser.feed(page)
            assert parser.token

            status_request = tmp_path / "tmp/status-request.json"
            assert json.loads(status_request.read_text(encoding="utf-8")) == {"action": "status", "data": {"inspect_versions": True}}
            with browser.open(tunnel_url, timeout=5) as response:
                tunnel_page = response.read().decode("utf-8")
            assert 'data-portal-tab="tuneis"' in tunnel_page and 'id="cloudflare-panel-tuneis"' in tunnel_page
            assert 'action="?section=cloudflare&amp;tab=tuneis"' in tunnel_page and 'value="cloudflare:register_tunnel"' in tunnel_page
            with browser.open(f"http://{address}/?section=tuneis", timeout=5) as response:
                assert response.geturl() == tunnel_url
            health_request = urllib.request.Request(tunnel_url + "&tunnel-health=1", headers={"Accept": "application/json"})
            with browser.open(health_request, timeout=5) as response:
                health = json.load(response)
            assert health["fragments"] == ["cloudflare-tunnels"] and "navigation" not in health
            assert 'id="cloudflare-remote-tunnels"' not in health["markup"]
            assert json.loads(status_request.read_text(encoding="utf-8")) == {"action": "status", "data": {}}
            assert 'name="revalidation_interval_minutes"' in tunnel_page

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

            account_url = url + "&tab=contas"
            routes_url = url + "&tab=consultas"
            for target, action in (
                (account_url, "save_hostname"),
                (routes_url, "save_origin"),
                (routes_url, "diagnose_route"),
                (routes_url, "preview_route"),
                (routes_url, "apply_route"),
                (routes_url, "rollback_route"),
            ):
                rejected = post_json(target, {"action": "cloudflare:" + action, "revision": "3", "confirm": "1"}, expected_status=422)
                assert not rejected["ok"] and rejected["fragments"] == []
                assert rejected["message"]["text"] == "Operação indisponível nesta seção."
                assert not request_path.exists()

            account = {key: fields[key] for key in ("alias", "account_id", "credential_profile", "credential_entry_path")}
            account["credential_path_mode"] = "custom"
            account["credential_mode"] = "provided"
            validate_account = "test_account_credentials"
            missing_vault_check = post_json(account_url, {"action": "cloudflare:" + validate_account, "revision": "3",
                                                          **account, "api_token": API_TOKEN}, expected_status=422)
            assert missing_vault_check["errorCode"] == "keepass_validation_required"
            assert not request_path.exists()

            vault_check = post_json(account_url, {"action": "cloudflare:validate_account_keepass", "revision": "3",
                                                  "alias": " Principal ", "credential_profile": "local", "credential_path_mode": "custom",
                                                  "credential_entry_path": account["credential_entry_path"],
                                                  "account_id": account["account_id"], "api_token": API_TOKEN, "token": "extra"})
            assert vault_check["ok"] and vault_check["fragments"] == [] and not vault_check.get("markup")
            assert vault_check["accountKeepass"] == {"ticket": KEEPASS_TICKET, "alias": "principal",
                                                      "entryPath": account["credential_entry_path"], "hasValues": False, "canReuse": False}
            assert VAULT_ACCOUNT_ID not in json.dumps(vault_check)
            assert "value-that-must-never-reach-the-browser" not in json.dumps(vault_check)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "validate_account_keepass",
                "data": {"revision": 3, "alias": "Principal", "credential_profile": "local", "credential_path_mode": "custom",
                         "credential_entry_path": account["credential_entry_path"], "received_session_key": True},
            }
            account["keepass_ticket"] = vault_check["accountKeepass"]["ticket"]
            checked = post_json(account_url, {"action": "cloudflare:" + validate_account, "revision": "3",
                                              **account, "api_token": API_TOKEN})
            assert checked["ok"] and checked["fragments"] == [] and not checked.get("markup")
            assert checked["message"] == {"kind": "success", "text": "A Cloudflare confirmou o acesso a esta conta."}
            assert API_TOKEN not in json.dumps(checked)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": validate_account,
                "data": {**account, "revision": 3, "received_fixture_token": True, "received_session_key": True},
            }

            saved = post_json(account_url, {"action": "cloudflare:save_account", **account, "revision": "3",
                                            "confirm": "1", "api_token": API_TOKEN, "confirmation_key": "f" * 64})
            assert saved["ok"] and "cloudflare-contas" in saved["fragments"]
            assert "cloudflare-accounts-title" in CloudflareLayout(saved["markup"]).catalogue_titles
            assert saved["message"] == {"kind": "success", "text": "Conta Cloudflare salva."}
            assert API_TOKEN not in json.dumps(saved)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_account",
                "data": {**account, "revision": 3, "confirm": True, "received_fixture_token": True, "received_session_key": True},
            }
            remote = post_json(routes_url, {"action": "cloudflare:list_tunnels", "revision": "4", "account": "principal"})
            assert remote["ok"] and remote["fragments"] == ["cloudflare-notice", "cloudflare-remote-tunnels"]
            assert "cloudflare-remote-tunnels-title" in CloudflareLayout(remote["markup"]).panel_titles
            table = re.search(r'<table class="data-table catalog-table"\s*[^>]*>(.*?)</table>', remote["markup"], re.S)
            assert table is not None
            markup = table[1]
            assert "<caption>Túneis na conta principal</caption>" in markup
            assert re.findall(r'<th scope="col">([^<]+)</th>', markup) == ["Nome", "Estado", "Configuração", "Ações"]
            assert [name.strip() for name in re.findall(r'<th scope="row">([^<]+)', markup)] == [
                "Túnel remoto de teste", "Túnel local", "Túnel sem origem",
            ]
            assert f'<small class="catalog-row-detail">{"8" * 32}</small>' in markup
            assert "Gerenciado na Cloudflare" in markup and "Reservado para Mini Apps" in markup
            assert "Configuração local" in markup and "Origem da configuração indisponível" in markup
            deletion_from_inventory = {
                "action": "cloudflare:delete_remote_tunnel", "revision": "4", "account": "principal",
                "tunnel_id": REMOTE_TUNNEL_ID, "delete_ticket": REMOTE_DELETE_TICKET,
            }
            cleanup_from_inventory = {
                "action": "cloudflare:cleanup_remote_tunnel_connections", "revision": "4", "account": "principal",
                "tunnel_id": REMOTE_TUNNEL_ID, "cleanup_ticket": REMOTE_DELETE_TICKET,
            }
            previous_request = request_path.read_bytes()
            assert not post_json(routes_url, deletion_from_inventory, expected_status=422)["ok"]
            assert not post_json(routes_url, deletion_from_inventory | {"confirm": "1"}, expected_status=422)["ok"]
            assert not post_json(routes_url, cleanup_from_inventory, expected_status=422)["ok"]
            assert not post_json(routes_url, cleanup_from_inventory | {"confirm": "1"}, expected_status=422)["ok"]
            verification_request = {"action": "cloudflare:prepare_remote_tunnel_delete", "revision": "4",
                                    "account": "principal", "tunnel_id": REMOTE_TUNNEL_ID}
            assert not post_json(routes_url, verification_request | {"account": "outra"}, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            assert f'id="cloudflare-delete-remote-tunnel-{REMOTE_TUNNEL_ID}"' in remote["markup"]
            assert f'id="cloudflare-inspect-remote-tunnel-{REMOTE_TUNNEL_ID}"' in remote["markup"]
            assert f'id="cloudflare-inspect-remote-tunnel-{"8" * 32}"' not in remote["markup"]
            details_request = verification_request | {"action": "cloudflare:inspect_remote_tunnel"}
            assert not post_json(routes_url, details_request | {"account": "outra"}, expected_status=422)["ok"]
            opening = post_json(routes_url, details_request)
            assert opening["ok"] and opening["message"]["kind"] == "pending"
            assert opening["fragments"] == ["cloudflare-notice", "cloudflare-remote-tunnel-details"]
            details_only = post_json(routes_url, {"action": "cloudflare:operation_status", "revision": "a" * 64,
                                                   "operation_id": "5" * 32})
            assert details_only["ok"] and details_only["fragments"] == opening["fragments"]
            details_dialog = details_only["markup"].split('id="cloudflare-remote-tunnel-details"', 1)[1].split('</dialog>', 1)[0]
            for evidence in ("linux_amd64", "portal.exemplo.test", "Rotas privadas", "Atualizar detalhes"):
                assert evidence in details_dialog, details_dialog
            assert 'name="delete_ticket"' not in details_dialog and 'name="cleanup_ticket"' not in details_dialog
            checking = post_json(routes_url, verification_request | {"confirm": "1", "delete_ticket": REMOTE_DELETE_TICKET})
            assert checking["ok"] and checking["message"]["kind"] == "pending"
            assert checking["fragments"] == ["cloudflare-notice", "cloudflare-remote-delete-confirmation"]
            blocked_tunnel = request_path.with_name("blocked-tunnel")
            blocked_tunnel.touch()
            details = post_json(routes_url, {"action": "cloudflare:operation_status", "revision": "a" * 64,
                                              "operation_id": "6" * 32})["markup"]
            for evidence in ("ID do túnel", "22222222-2222-4222-8222-222222222222", "203.0.113.10", "linux_amd64",
                             "https://localhost:39390", "portal.exemplo.test", "Raiz HTTPS HTTP 404", "Nenhuma rota privada"):
                assert evidence in details
            assert 'name="delete_ticket"' not in details and 'name="cleanup_ticket"' in details
            blocked_tunnel.unlink()
            assert post_json(routes_url, verification_request)["ok"]
            eligible = post_json(routes_url, {"action": "cloudflare:operation_status", "revision": "a" * 64,
                                               "operation_id": "6" * 32})
            assert eligible["ok"] and eligible["fragments"] == checking["fragments"]
            assert f'name="delete_ticket" value="{REMOTE_DELETE_TICKET}"' in eligible["markup"]
            assert not post_json(routes_url, cleanup_from_inventory | {"confirm": "1"}, expected_status=422)["ok"]
            assert not post_json(routes_url, deletion_from_inventory | {"tunnel_id": "8" * 32, "confirm": "1"},
                                 expected_status=422)["ok"]
            started = post_json(routes_url, deletion_from_inventory | {"confirm": "1", "force": "1"})
            assert started["message"]["kind"] == "pending"
            assert started["fragments"] == [*remote["fragments"], "cloudflare-remote-delete-confirmation"]
            assert 'name="delete_ticket"' not in started["markup"]
            deleted_remote = post_json(routes_url, {"action": "cloudflare:operation_status", "revision": "a" * 64,
                                                   "operation_id": "f" * 32})
            assert deleted_remote["ok"] and deleted_remote["fragments"] == started["fragments"]
            assert "Túnel local" not in deleted_remote["markup"] and "Túnel remoto de teste" in deleted_remote["markup"]

            inventory_state = request_path.with_name("status.json")
            inventory_state.write_text(json.dumps({"management": {
                "revision": 4, "accounts": [{"alias": "principal"}],
                "zones": [{"alias": "exemplo", "domain": "exemplo.test", "account": "principal", "zone_id": "2" * 32}],
            }}), encoding="utf-8")
            dns_query = {"action": "cloudflare:list_dns_records", "revision": "4", "zone": "exemplo",
                         "query": " portal ", "record_type": "CNAME", "page": "2"}
            assert not post_json(routes_url, dns_query | {"page": "-1"}, expected_status=422)["ok"]
            assert not post_json(tunnel_url, dns_query, expected_status=422)["ok"]
            queued = post_json(routes_url, dns_query | {"account": "forjada", "confirm": "1"})
            assert queued["ok"] and queued["fragments"] == ["cloudflare-notice", "cloudflare-remote-dns"]
            assert 'name="query" value="portal"' in queued["markup"]
            dns_records = post_json(routes_url, {"action": "cloudflare:operation_status", "revision": "a" * 64,
                                                 "operation_id": "7" * 32})
            assert dns_records["ok"] and dns_records["fragments"] == queued["fragments"]
            assert "portal.exemplo.test" in dns_records["markup"] and "origem.exemplo.test" in dns_records["markup"]
            inventory_state.unlink()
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

            existing = {"alias": "Já Existe", "revision": "5", "credential_profile": "local", "credential_path_mode": "standard"}
            existing_check = post_json(account_url, {"action": "cloudflare:validate_account_keepass", **existing})
            assert existing_check["accountKeepass"] == {"ticket": KEEPASS_TICKET, "alias": "ja-existe",
                                                         "entryPath": "Shikigami/Serviço/Cloudflare:Conta:ja-existe",
                                                         "hasValues": True, "canReuse": True}
            existing |= {"alias": "ja-existe", "credential_mode": "existing", "keepass_ticket": KEEPASS_TICKET,
                         "credential_entry_path": existing_check["accountKeepass"]["entryPath"]}
            checked = post_json(account_url, {"action": "cloudflare:" + validate_account, **existing})
            assert checked["ok"]
            request = json.loads(request_path.read_text(encoding="utf-8"))["data"]
            assert "account_id" not in request and "received_fixture_token" not in request
            reused = post_json(account_url, {"action": "cloudflare:save_account", **existing, "confirm": "1"})
            assert reused["ok"] and reused["fragments"] == ["cloudflare-notice", "cloudflare-contas", "cloudflare-tuneis", "cloudflare-consultas", "cloudflare-mcp"]
            assert all(VAULT_ACCOUNT_ID not in json.dumps(result) and API_TOKEN not in json.dumps(result) for result in (existing_check, checked, reused))

            with browser.open(account_url, timeout=5) as response:
                markup = response.read().decode("utf-8")
                assert all(value not in markup for value in (API_TOKEN, UNVERIFIED_TOKEN, VAULT_ACCOUNT_ID))

            diagnostic = post_json(url, {"action": "cloudflare:diagnose_executable", "revision": ""})
            assert diagnostic["fragments"] == ["cloudflare-notice", "cloudflare-executable-diagnostic"]
            assert "cloudflared fixture" in diagnostic["markup"]

            install_trigger = 'id="cloudflare-install-binary-trigger"'
            update_trigger = 'id="cloudflare-update-binary-trigger"'
            uninstall_trigger = 'id="cloudflare-uninstall-binary-trigger"'
            assert install_trigger in page and 'Instalar versão oficial' in page
            assert re.search(rf"<button\b[^>]*{update_trigger}[^>]*\bdisabled\b", page)
            assert uninstall_trigger not in page

            executable_url = url + "&tab=executavel"
            executable_fields = {"revision": "a" * 64, "confirm": "1"}
            install_fields = executable_fields | {"action": "cloudflare:install_binary"}
            binary_fragments = ["cloudflare-notice", *executable_fragments]
            installed = post_json(executable_url, install_fields)
            assert installed["ok"] and installed["fragments"] == binary_fragments
            installed_markup = installed["markup"]
            assert install_trigger not in installed_markup and 'Instalar versão oficial' not in installed_markup
            current_panel = installed_markup.split('id="cloudflare-executable-current"', 1)[1].split("</section>", 1)[0]
            managed_panel = installed_markup.split('id="cloudflare-executable-install"', 1)[1].split("</section>", 1)[0]
            assert update_trigger in current_panel and 'Atualizar</button>' in current_panel
            assert 'id="cloudflare-run-executable-diagnostic"' in current_panel
            assert 'id="cloudflare-update-binary-confirmation"' in current_panel
            assert f'name="binary_revision" value="{"b" * 64}"' in current_panel
            assert update_trigger not in managed_panel and uninstall_trigger in managed_panel
            assert 'Desinstalar</button>' in managed_panel and '2026.12.1' in current_panel

            update_fields = executable_fields | {"action": "cloudflare:update_binary", "binary_revision": "b" * 64}
            previous_request = request_path.read_bytes()
            assert not post_json(executable_url, update_fields | {"confirm": ""}, expected_status=422)["ok"]
            assert not post_json(executable_url, update_fields | {"binary_revision": "invalid"}, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            updated = post_json(executable_url, update_fields | {"path": "foreign", "version": "9999.1.1"})
            assert updated["ok"] and updated["fragments"] == binary_fragments
            assert updated["message"] == {"kind": "success", "text": "cloudflared 2026.12.2 atualizado."}
            assert '2026.12.2' in updated["markup"] and update_trigger in updated["markup"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "update_binary", "data": {"confirm": True, "binary_revision": "b" * 64},
            }
            current = post_json(executable_url, update_fields)
            assert current["ok"] and current["message"] == {
                "kind": "info", "text": "A instalação atual do cloudflared já está atualizada.",
            }
            assert update_trigger in current["markup"]

            status_path = request_path.with_name("status.json")
            state = json.loads(status_path.read_text(encoding="utf-8"))
            managed_binary = escape(state["active_binary"])
            state["managed_uninstall_blocked"] = True
            status_path.write_text(json.dumps(state), encoding="utf-8")
            with browser.open(executable_url, timeout=5) as response:
                blocked_markup = response.read().decode("utf-8")
            uninstall_button = rf'<button\b[^>]*{uninstall_trigger}[^>]*>'
            assert re.search(uninstall_button.removesuffix('>') + r'\bdisabled\b[^>]*>', blocked_markup)

            state.update(managed_uninstall_blocked=False, active_binary=str(tmp_path / "system/cloudflared"),
                         active_binary_source="system", active_binary_version="2026.12.3")
            status_path.write_text(json.dumps(state), encoding="utf-8")
            with browser.open(executable_url, timeout=5) as response:
                system_markup = response.read().decode("utf-8")
            assert update_trigger in system_markup and install_trigger not in system_markup
            enabled_uninstall = re.search(uninstall_button, system_markup)
            assert enabled_uninstall and "disabled" not in enabled_uninstall[0]
            inspected = post_json(executable_url, {"action": "cloudflare:inspect_binary", "revision": "a" * 64})
            assert inspected["ok"] and managed_binary in inspected["markup"]

            uninstall_fields = {"action": "cloudflare:uninstall_binary", "revision": "a" * 64}
            previous_request = request_path.read_bytes()
            assert not post_json(executable_url, uninstall_fields, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            removed = post_json(executable_url, uninstall_fields | {"confirm": "1", "path": state["active_binary"]})
            assert removed["ok"] and removed["fragments"] == binary_fragments
            removed_markup = removed["markup"]
            assert install_trigger in removed_markup and update_trigger in removed_markup and uninstall_trigger not in removed_markup
            assert escape(state["active_binary"]) in removed_markup and managed_binary not in removed_markup
            assert json.loads(request_path.read_text(encoding="utf-8")) == {"action": "uninstall_binary", "data": {"confirm": True}}

            external_path = state["active_binary"]
            external_candidate = {"executable": external_path, "source": "system", "version": None,
                                  "active": True, "verified": False, "selectable": False}
            verification_delay = "O status ainda não confirmou a versão do executável em uso."
            external_status = {
                "active_binary_version": "",
                "active_binary_available": True,
                "binary_candidates": [external_candidate],
                "binary_candidate_errors": [{"executable": external_path, "code": "unverified_executable", "message": verification_delay}],
            }
            versions_path = request_path.with_name("versions-status.json")
            versions_path.write_text(json.dumps(external_status), encoding="utf-8")

            external = post_json(executable_url, update_fields)
            assert external["ok"] and external["fragments"] == binary_fragments
            assert external["message"] == {"kind": "success", "text": "cloudflared 2026.12.4 atualizado."}
            with browser.open(executable_url, timeout=5) as response:
                reloaded_markup = response.read().decode("utf-8")
            external_option = rf'<option value="{re.escape(escape(external_path))}"([^>]*)>'
            for markup in (external["markup"], reloaded_markup):
                assert re.search(r"<dt>Versão</dt>\s*<dd>2026\.12\.4</dd>", markup)
                option = re.search(external_option + r"2026\.12\.4 · Sistema · Em uso", markup)
                assert option and "disabled" in option[1]
                assert install_trigger in markup and uninstall_trigger not in markup
                assert verification_delay not in markup
            external_state = json.loads(status_path.read_text(encoding="utf-8"))
            assert external_state["active_binary"] == external_path and not external_state["managed_installed"]

            other_path = str(tmp_path / "alternate/cloudflared")
            switched_status = external_status | {
                "active_binary": other_path,
                "binary_candidates": [external_candidate | {"active": False}, external_candidate | {"executable": other_path}],
                "binary_candidate_errors": [],
            }
            unavailable_status = external_status | {
                "active_binary": "",
                "active_binary_available": False,
                "settings": {"cloudflared_executable": external_path},
                "binary_candidates": [],
                "binary_candidate_errors": [],
            }
            for invalidated_status in (switched_status, unavailable_status):
                versions_path.write_text(json.dumps(invalidated_status), encoding="utf-8")
                with browser.open(executable_url, timeout=5) as response:
                    assert "2026.12.4" not in response.read().decode("utf-8")

            versions_path.write_text(json.dumps(external_status), encoding="utf-8")
            confirmed = post_json(executable_url, update_fields)
            assert confirmed["ok"] and confirmed["message"]["kind"] == "info"
            assert re.search(external_option + r"2026\.12\.4 · Sistema · Em uso", confirmed["markup"])

            damaged_message = "O executável em uso não corresponde mais ao SHA-256 verificado."
            damaged_status = external_status | {
                "binary_candidate_errors": [{"executable": external_path, "code": "checksum_mismatch", "message": damaged_message}],
            }
            versions_path.write_text(json.dumps(damaged_status), encoding="utf-8")
            with browser.open(executable_url, timeout=5) as response:
                damaged_markup = response.read().decode("utf-8")
            damaged_option = re.search(external_option, damaged_markup)
            assert damaged_option and "disabled" in damaged_option[1]
            assert "2026.12.4" not in damaged_markup and damaged_message in damaged_markup

            versions_path.write_text(json.dumps(external_status), encoding="utf-8")
            with browser.open(executable_url, timeout=5) as response:
                assert "2026.12.4" not in response.read().decode("utf-8")
            versions_path.unlink()

            manual_binary = str(tmp_path / "manual/cloudflared.exe")
            managed_binary_path = str(tmp_path / "state/daemon/services/cloudflare-tunnel/bin/versions/2026.12.6/cloudflared")
            managed_candidate = {"executable": managed_binary_path, "source": "managed", "version": "2026.12.6",
                                 "verified": False, "selectable": True, "active": False, "previous": False}
            faulty_binary = str(tmp_path / "invalid/cloudflared.exe")
            candidate = {"executable": manual_binary, "source": "manual", "version": None, "selectable": True, "active": True}
            version_state = {"active_binary": manual_binary, "active_binary_available": True, "active_binary_source": "manual",
                             "active_binary_version": None, "binary_candidates": [candidate]}
            status_path.write_text(json.dumps(version_state), encoding="utf-8")
            failure_reason = "O executável de teste não apresentou uma versão válida."
            versions_path.write_text(json.dumps({
                "active_binary_version": "2026.12.4",
                "managed_installed": True,
                "binary_candidates": [
                    candidate | {"version": "2026.12.4", "verified": True},
                    managed_candidate,
                    candidate | {"executable": faulty_binary, "active": False},
                ],
                "binary_candidate_errors": [{"executable": faulty_binary, "code": "invalid_version", "message": failure_reason}],
            }), encoding="utf-8")

            previous_request = request_path.read_bytes()
            with browser.open(executable_url, timeout=5) as response:
                version_markup = response.read().decode("utf-8")
            assert json.loads(status_request.read_text(encoding="utf-8")) == {"action": "status", "data": {"inspect_versions": True}}
            assert request_path.read_bytes() == previous_request
            manual_option = rf'<option value="{re.escape(escape(manual_binary))}"[^>]*>'
            assert re.search(r"<dt>Versão</dt>\s*<dd>2026\.12\.4</dd>", version_markup)
            assert re.search(manual_option + r"2026\.12\.4 · Caminho manual · Em uso", version_markup)
            managed_pattern = rf'<option value="{re.escape(escape(managed_binary_path))}"([^>]*)>([^<]*)</option>'
            managed_option = re.search(managed_pattern, version_markup)
            assert managed_option and managed_option[2].startswith("2026.12.6 · Instalação gerenciada")
            assert "Versão anterior" not in managed_option[2] and "Em uso" not in managed_option[2]

            navigation = urllib.request.Request(account_url, headers={"Accept": "application/json"})
            with browser.open(navigation, timeout=5) as response:
                navigation_result = json.load(response)
            assert navigation_result["navigation"] and navigation_result["section"] == "cloudflare"
            assert json.loads(status_request.read_text(encoding="utf-8")) == {"action": "status", "data": {"inspect_versions": True}}
            assert re.search(manual_option + r"2026\.12\.4 · Caminho manual · Em uso", navigation_result["markup"])
            assert f'<option value="{escape(faulty_binary)}"' not in version_markup
            assert "Versão a verificar" not in version_markup
            selection_panel = version_markup.split('id="cloudflare-executable-selection"', 1)[1].split("</section>", 1)[0]
            notices = PortalMessages()
            notices.feed(selection_panel)
            assert failure_reason in " ".join(notices.content)

            system_binary = str(tmp_path / "system/cloudflared.exe")
            versions_path.write_text(json.dumps({
                "active_binary": system_binary,
                "active_binary_source": "system",
                "active_binary_version": "2026.12.7",
                "managed_installed": True,
                "binary_candidates": [
                    {"executable": system_binary, "source": "system", "version": "2026.12.7",
                     "verified": True, "selectable": False, "active": True, "previous": False},
                    managed_candidate,
                ],
            }), encoding="utf-8")
            with browser.open(executable_url, timeout=5) as response:
                path_binary_markup = response.read().decode("utf-8")
            system_option = re.search(
                rf'<option value="{re.escape(escape(system_binary))}"([^>]*)>2026\.12\.7 · Sistema · Em uso',
                path_binary_markup,
            )
            assert system_option and "disabled" in system_option[1]
            managed_option = re.search(managed_pattern, path_binary_markup)
            assert managed_option and "disabled" not in managed_option[1]

            versions_path.unlink()
            manual = post_json(executable_url, {"action": "cloudflare:inspect_binary", "path": manual_binary, "revision": "a" * 64})
            assert manual["ok"] and json.loads(status_request.read_text(encoding="utf-8")) == {
                "action": "status", "data": {"inspect_versions": True},
            }
            with browser.open(executable_url, timeout=5) as response:
                legacy_markup = response.read().decode("utf-8")
            assert re.search(r"<dt>Versão</dt>\s*<dd>2026\.12\.5</dd>", legacy_markup)
            assert re.search(manual_option + r"2026\.12\.5 · Caminho manual · Em uso", legacy_markup)

            replacement_error = "O executável em uso foi substituído por um arquivo inválido."
            versions_path.write_text(json.dumps({
                "active_binary_version": "",
                "binary_candidates": [candidate | {"version": ""}],
                "binary_candidate_errors": [{"executable": manual_binary, "code": "invalid_executable", "message": replacement_error}],
            }), encoding="utf-8")
            with browser.open(executable_url, timeout=5) as response:
                failure_markup = response.read().decode("utf-8")
            failed_manual_option = re.search(manual_option, failure_markup)
            assert failed_manual_option and "disabled" in failed_manual_option[0]
            assert "2026.12.5" not in failure_markup and replacement_error in failure_markup
            versions_path.unlink()

            edit = {key: value for key, value in fields.items() if key != "account_id"} | {"revision": "6"}
            with browser.open(account_url, urllib.parse.urlencode({**edit, "csrf": parser.token}).encode(), timeout=5) as response:
                assert response.url.endswith("section=cloudflare&tab=contas")

            test_saved = {"action": "cloudflare:test_saved_account", "alias": "ja-existe", "revision": "6"}
            row_test = post_json(account_url, test_saved | {"account_id": VAULT_ACCOUNT_ID, "api_token": API_TOKEN})
            assert row_test["ok"] and row_test["fragments"] == [] and not row_test.get("markup")
            assert VAULT_ACCOUNT_ID not in json.dumps(row_test) and "value-that-must-never-reach-the-browser" not in json.dumps(row_test)
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "test_saved_account", "data": {"alias": "ja-existe", "revision": 6},
            }
            reference = {"credential_profile": "local", "credential_entry_path": "Akuma/Serviço/Cloudflare:Nova entrada"}
            edit_test = post_json(account_url, test_saved | reference | {"confirm": "1"})
            assert edit_test["ok"] and edit_test["fragments"] == []
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "test_saved_account", "data": {"alias": "ja-existe", "revision": 6, **reference},
            }

            zone = {"action": "cloudflare:save_zone", "revision": "6", "confirm": "1",
                    "account": "principal", "zone_id": "5" * 32, "domain": "interno.exemplo.test", "credential_profile": "local"}
            account_zone = zone | {"credential_source": "account", "credential_path_mode": "custom",
                                   "credential_entry_path": "caminho/forjado", "api_token": API_TOKEN}
            account_zone_fields = {key: account_zone[key] for key in ("account", "zone_id", "domain", "credential_source")}
            account_zone_fields["revision"] = 6
            draft_zone = post_json(account_url, account_zone | {"action": "cloudflare:test_zone_credentials"})
            assert draft_zone["ok"] and draft_zone["fragments"] == []
            assert draft_zone["message"]["text"] == "Zona e leitura de DNS confirmadas com o token da conta."
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "test_zone_credentials", "data": account_zone_fields,
            }
            saved_using_account = post_json(account_url, account_zone)
            assert saved_using_account["ok"] and "cloudflare-contas" in saved_using_account["fragments"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_zone", "data": account_zone_fields | {"confirm": True},
            }

            standard_zone = post_json(account_url, zone | {"credential_path_mode": "standard", "credential_entry_path": "caminho/forjado"})
            assert standard_zone["ok"] and "cloudflare-contas" in standard_zone["fragments"]
            forwarded_zone = {key: zone[key] for key in ("account", "zone_id", "domain", "credential_profile")}
            forwarded_zone |= {"revision": 6, "confirm": True}
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_zone", "data": forwarded_zone | {"credential_path_mode": "standard"},
            }

            custom_path = "Equipe/Cloudflare:Zona particular"
            edited_zone = zone | {"alias": "portal_interno", "credential_source": "zone",
                                  "credential_path_mode": "custom", "credential_entry_path": custom_path}
            custom_zone = post_json(account_url, edited_zone)
            assert custom_zone["ok"]
            custom_reference = {"alias": "portal_interno", "credential_source": "zone",
                                "credential_path_mode": "custom", "credential_entry_path": custom_path}
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_zone", "data": forwarded_zone | custom_reference,
            }

            zone_test_action = "test_zone_credentials"
            test_zone = post_json(account_url, edited_zone | {"action": "cloudflare:" + zone_test_action, "api_token": API_TOKEN})
            assert test_zone["ok"] and test_zone["fragments"] == [] and not test_zone.get("markup")
            assert test_zone["message"]["text"] == "A Cloudflare confirmou a zona na conta e a leitura dos registros DNS."
            assert "value-that-must-never-reach-the-browser" not in json.dumps(test_zone)
            forwarded_zone.pop("confirm")
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": zone_test_action, "data": forwarded_zone | custom_reference,
            }
            row_zone = post_json(account_url, {"action": "cloudflare:" + zone_test_action, "revision": "6", "alias": "portal_interno"})
            assert row_zone["ok"] and row_zone["fragments"] == []
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": zone_test_action, "data": {"revision": 6, "alias": "portal_interno"},
            }
            absent_zone_entry = post_json(account_url, zone | {
                "action": "cloudflare:" + zone_test_action, "credential_source": "zone", "credential_path_mode": "standard",
            }, expected_status=422)
            assert not absent_zone_entry["ok"]
            assert absent_zone_entry["errorCode"] == "credential_entry_not_found"
            assert absent_zone_entry["message"]["kind"] == "error"
            assert absent_zone_entry["message"]["text"] == "A entrada KeePass da zona não foi encontrada."
            assert not absent_zone_entry.get("fragments") and not absent_zone_entry.get("markup")

            zone_deletion = {"action": "cloudflare:delete_zone", "alias": "portal_interno", "revision": "6"}
            previous_request = request_path.read_bytes()
            unconfirmed_zone_deletion = post_json(account_url, zone_deletion, expected_status=422)
            assert not unconfirmed_zone_deletion["ok"] and request_path.read_bytes() == previous_request
            deleted_zone = post_json(account_url, zone_deletion | {"confirm": "1", "delete_keepass": "1"})
            assert deleted_zone["ok"] and deleted_zone["fragments"] == ["cloudflare-notice", "cloudflare-contas", "cloudflare-tuneis", "cloudflare-consultas", "cloudflare-mcp"]
            assert deleted_zone["message"] == {"kind": "success", "text": "Zona Cloudflare excluída do catálogo."}
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "delete_zone", "data": {"alias": "portal_interno", "revision": 6, "confirm": True},
            }

            deletion = {"action": "cloudflare:delete_account", "alias": "principal", "revision": "6"}
            previous_request = request_path.read_bytes()
            for malformed in (deletion, deletion | {"confirm": "1", "delete_keepass": "sim"}):
                refused = post_json(account_url, malformed, expected_status=422)
                assert not refused["ok"] and request_path.read_bytes() == previous_request

            deleted = post_json(account_url, deletion | {"confirm": "1", **reference})
            assert deleted["ok"] and deleted["fragments"] == ["cloudflare-notice", "cloudflare-contas", "cloudflare-tuneis", "cloudflare-consultas", "cloudflare-mcp"]
            assert deleted["message"] == {"kind": "success", "text": "Conta Cloudflare excluída."}
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "delete_account", "data": {"alias": "principal", "revision": 6, "confirm": True, "delete_keepass": False},
            }
            deleted_both = post_json(account_url, deletion | {"alias": "segunda-conta", "revision": "7", "confirm": "1", "delete_keepass": "1"})
            assert deleted_both["message"] == {"kind": "success", "text": "Conta Cloudflare e entrada KeePass excluídas."}
            assert json.loads(request_path.read_text(encoding="utf-8"))["data"]["delete_keepass"] is True

            partial = post_json(account_url, deletion | {"alias": "ja-existe", "revision": "8", "confirm": "1", "delete_keepass": "1"})
            assert partial["ok"] and partial["message"] == {"kind": "warning", "text": (
                "Conta Cloudflare excluída. Verifique o resultado da remoção no KeePass. Outra integração está atualizando o cofre KeePass."
            )}
            assert json.loads(accounts_path.read_text(encoding="utf-8")) == []

            tunnel = {"action": "cloudflare:register_tunnel", "revision": "9", "confirm": "1",
                      "hostname_label": "painel", "zone": "exemplo", "destination_type": "instance"}
            registration = {"revision": 9, "confirm": True, "hostname_label": "painel", "zone": "exemplo",
                            "destination_type": "instance"}
            unconfirmed = {key: value for key, value in tunnel.items() if key != "confirm"}
            previous_request = request_path.read_bytes()
            assert not post_json(tunnel_url, unconfirmed, expected_status=422)["ok"]
            assert not post_json(routes_url, tunnel, expected_status=422)["ok"]
            assert not post_json(tunnel_url, fields, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            saved_tunnel = post_json(tunnel_url, tunnel | {
                "destination_url": "https://origem.exemplo.test:8443", "hostname": "forjado.exemplo.test",
                "account": "outra-conta", "enabled": "1", "origin_windows_service": "IgnoredService",
            })
            assert saved_tunnel["ok"] and saved_tunnel["message"] == {"kind": "success", "text": "Túnel cadastrado."}
            assert saved_tunnel["fragments"] == ["cloudflare-notice", "cloudflare-tunnels", "cloudflare-tunnel-editors"]
            assert "cloudflare-tunnels-title" in CloudflareLayout(saved_tunnel["markup"]).panel_titles
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "register_tunnel", "data": registration,
            }
            destination = {"destination_type": "forward", "destination_url": "http://192.0.2.15:8080"}
            assert post_json(tunnel_url, tunnel | destination)["ok"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "register_tunnel", "data": registration | destination,
            }
            local_destination = destination | {"destination_url": "http://127.0.0.1:8000", "origin_windows_service": "LocalBackend"}
            assert post_json(tunnel_url, tunnel | local_destination)["ok"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "register_tunnel", "data": registration | local_destination,
            }
            assert post_json(tunnel_url, tunnel | local_destination | {"revalidation_interval_minutes": "2,5"})["ok"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "register_tunnel", "data": registration | local_destination | {"revalidation_interval_minutes": 2.5},
            }

            tunnel_ref = {"alias": "painel", "revision": "9"}
            edited_tunnel = tunnel | destination | tunnel_ref | {"action": "cloudflare:update_tunnel"}
            assert post_json(tunnel_url, edited_tunnel)["message"]["text"] == "Configuração do túnel salva."
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "update_tunnel", "data": registration | destination | {"alias": "painel"},
            }
            toggle = tunnel_ref | {"action": "cloudflare:set_tunnel_active", "confirm": "1"}
            previous_request = request_path.read_bytes()
            assert not post_json(tunnel_url, toggle | {"active": "true"}, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            for raw_value, active, message in (
                ("1", True, "Túnel marcado como ativo."), ("0", False, "Túnel desativado."),
            ):
                assert post_json(tunnel_url, toggle | {"active": raw_value})["message"]["text"] == message
                assert json.loads(request_path.read_text(encoding="utf-8")) == {
                    "action": "set_tunnel_active", "data": {"alias": "painel", "revision": 9, "active": active, "confirm": True},
                }
            diagnostic = post_json(tunnel_url, tunnel_ref | {"action": "cloudflare:test_registered_tunnel"})
            assert diagnostic["ok"] and diagnostic["message"]["kind"] == "pending"
            assert diagnostic["fragments"] == ["cloudflare-notice", "cloudflare-registered-tunnel-diagnostic"]
            diagnostic_poll = {"action": "cloudflare:operation_status", "operation_id": "c" * 32, "revision": "a" * 64}
            assert not post_json(routes_url, diagnostic_poll, expected_status=422)["ok"]
            completed = post_json(tunnel_url, diagnostic_poll)
            assert completed["ok"] and completed["fragments"] == diagnostic["fragments"]
            assert "O registro CNAME está apontando para outro túnel." in completed["markup"]
            assert "Ação necessária" in completed["markup"]
            assert "Onmyōji em andamento" in completed["markup"] and "Nova tentativa prevista em cerca de 12 s." in completed["markup"]
            assert "Aguardando DNS" in completed["markup"] and "Atualize o diagnóstico em cerca de 5 min." in completed["markup"]
            assert "Atualizar diagnóstico" in completed["markup"]
            assert 'value="cloudflare:repair_registered_tunnel"' in completed["markup"]
            repair = tunnel_ref | {"action": "cloudflare:repair_registered_tunnel", "repair_id": "d" * 32}
            previous_request = request_path.read_bytes()
            assert not post_json(tunnel_url, repair, expected_status=422)["ok"]
            assert not post_json(tunnel_url, repair | {"repair_id": "other", "confirm": "1"}, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            curing = post_json(tunnel_url, repair | {"confirm": "1", "tunnel_id": "foreign", "zone": "forged"})
            assert curing["ok"] and curing["message"]["kind"] == "pending"
            assert curing["fragments"] == [*diagnostic["fragments"], "cloudflare-tunnels", "cloudflare-tunnel-editors"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "repair_registered_tunnel", "data": {
                    "alias": "painel", "revision": 9, "repair_id": "d" * 32, "confirm": True,
                },
            }
            repaired = post_json(tunnel_url, {"action": "cloudflare:operation_status", "operation_id": "e" * 32,
                                              "revision": "a" * 64})
            assert repaired["ok"] and repaired["fragments"] == curing["fragments"]
            assert "Nome TLS da origem <code>localhost</code>" in repaired["markup"]
            assert "O destino respondeu HTTP 200." in repaired["markup"]
            assert 'value="cloudflare:repair_registered_tunnel"' not in repaired["markup"]
            assert repaired["message"]["kind"] == "warning"
            assert "verificação de HTTP público ainda está pendente" in repaired["message"]["text"]
            deletion = tunnel_ref | {"action": "cloudflare:delete_registered_tunnel"}
            previous_request = request_path.read_bytes()
            assert not post_json(tunnel_url, deletion, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            assert post_json(tunnel_url, deletion | {"confirm": "1"})["message"]["text"] == "Túnel excluído."

            # A publicação legada do Gateway continua fora do cadastro da Web UI.
            request_path.with_name("status.json").write_text(json.dumps({
                "settings": {"hostname": "gateway.exemplo.test"},
                "management": {"revision": 9, "accounts": [], "zones": [], "tunnels": [],
                               "gateway": {"hostname": "gateway.exemplo.test", "reserved": True}},
                "tunnel": {"configured": True, "provisioned": True, "connected": True,
                           "running": True, "cloudflared_available": True},
            }), encoding="utf-8")
            with browser.open(tunnel_url, timeout=5) as response:
                markup = response.read().decode("utf-8")
            assert "gateway.exemplo.test" not in markup
            assert "__integrated__" not in markup
            assert 'id="cloudflare-integrated-tunnel-dialog"' not in markup
            previous_request = request_path.read_bytes()
            for action in ("configure", "miniapps_bind", "diagnose", "inspect_publication", "provision",
                           "adopt_publication", "rollback_publication"):
                rejected = post_json(tunnel_url, {"action": "cloudflare:" + action, "revision": "a" * 64,
                                                  "confirm": "1"}, expected_status=422)
                assert not rejected["ok"]
                assert request_path.read_bytes() == previous_request

            # Mini Apps has neither forms nor permission to execute old or forged tunnel requests.
            mini_apps = f"http://{address}/?section=mini-apps"
            previous_request = request_path.read_bytes()
            with browser.open(mini_apps, timeout=5) as response:
                markup = response.read().decode("utf-8").split("</main>", 1)[0]
            assert 'href="?section=apps"' in markup
            assert 'value="mini-apps:' not in markup and 'value="cloudflare:provision"' not in markup
            for namespace in ("mini-apps", "cloudflare"):
                for action in ("configure", "miniapps_bind", "inspect_publication", "provision",
                               "adopt_publication", "rollback_publication", "operation_status"):
                    rejected = post_json(mini_apps, {"action": namespace + ":" + action,
                                                    "revision": "a" * 64, "confirm": "1",
                                                    "operation_id": "b" * 32}, expected_status=422)
                    assert not rejected["ok"]
                    assert request_path.read_bytes() == previous_request

            integrated_error = "O conector integrado de teste está indisponível."
            request_path.with_name("status.json").write_text(json.dumps({
                "configuration_issue": {"message": integrated_error},
                "tunnel": {"last_error": integrated_error},
            }), encoding="utf-8")
            with browser.open(tunnel_url, timeout=5) as response:
                markup = response.read().decode("utf-8").split("</main>", 1)[0]
            active_panel = markup.split('id="cloudflare-panel-tuneis"', 1)[1].split('id="cloudflare-panel-consultas"', 1)[0]
            assert integrated_error not in active_panel
            assert "integrated-tunnel-diagnostics" not in markup

            config_error = "Configuração de teste indisponível."
            catalog_error = "Catálogo de teste indisponível."
            tunnel_error = "Conexão de teste interrompida."
            tunnel_name = "Túnel de teste"
            request_path.with_name("status.json").write_text(json.dumps({
                "error": config_error,
                "management": {"error": catalog_error, "tunnels": [
                    {"alias": "teste", "account": "principal", "name": tunnel_name,
                     "last_error": tunnel_error, "restart_pending": True},
                ]},
            }), encoding="utf-8")
            with browser.open(tunnel_url, timeout=5) as response:
                workspace = response.read().decode("utf-8").split("</main>", 1)[0]
            notices = PortalMessages()
            notices.feed(workspace)
            for kind, message in [
                ("error", config_error), ("error", catalog_error), ("error", f"{tunnel_name} · {tunnel_error}"),
                ("warning", f"Reinicie o conector {tunnel_name} para usar a seleção atual de cloudflared."),
            ]:
                assert (kind, message) in notices.notifications
                assert message not in "".join(notices.content)

            for destination_url, tunnel_visible, catalog_visible in (
                (url + "&tab=executavel", False, False), (routes_url, False, True), (tunnel_url, True, True),
            ):
                with browser.open(destination_url, timeout=5) as response:
                    fallback = response.read().decode("utf-8").split("</main>", 1)[1]
                assert config_error in fallback
                assert (tunnel_error in fallback) == tunnel_visible
                assert (catalog_error in fallback) == catalog_visible
            scope_url = url + "&tab=mcp"
            request_path.with_name("status.json").write_text(json.dumps({"management": {
                "revision": 20,
                "accounts": [{"alias": "principal"}],
                "zones": [{"alias": "exemplo", "domain": "exemplo.test", "account": "principal"}],
            }}), encoding="utf-8")
            with browser.open(scope_url, timeout=5) as response:
                scope_page = response.read().decode("utf-8")
            assert 'Exposição ao MCP' in scope_page
            assert 'name="accounts[]" value="principal"' in scope_page
            assert 'name="zones[]" value="exemplo"' in scope_page
            assert 'value="exemplo" checked' not in scope_page
            assert 'section=mcp-cloudflare' not in scope_page

            scope = {"action": "cloudflare:save_mcp_scope", "confirm": "1", "revision": "20",
                     "accounts[]": "principal", "zones[]": "exemplo", "api_token": "must-not-forward"}
            previous_request = request_path.read_bytes()
            assert not post_json(account_url, scope, expected_status=422)["ok"]
            assert request_path.read_bytes() == previous_request
            saved_scope = post_json(scope_url, scope)
            assert saved_scope["ok"] and "cloudflare-mcp" in saved_scope["fragments"]
            assert 'name="zones[]" value="exemplo" checked' in saved_scope["markup"]
            assert json.loads(request_path.read_text(encoding="utf-8")) == {
                "action": "save_mcp_scope",
                "data": {"revision": 20, "confirm": True, "accounts": ["principal"], "zones": ["exemplo"]},
            }
            cleared_scope = post_json(scope_url, {"action": scope["action"], "confirm": "1", "revision": "21"})
            assert cleared_scope["ok"] and 'name="zones[]" value="exemplo" checked' not in cleared_scope["markup"]
        finally:
            server.terminate()


def test_web_ui_tunnel_uses_the_same_actions_and_editor_as_forwarding(tmp_path: Path) -> None:
    from tests.web_chromium import run_browser_check

    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    module = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    module.parent.mkdir(parents=True)
    module.write_text(PYTHON_BRIDGE, encoding="utf-8")
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n',
                      encoding="utf-8")
    fixture = tmp_path / "tmp/status.json"
    fixture.parent.mkdir(exist_ok=True)
    shared = {"zone": "exemplo", "active": True, "operational_state": "active", "tunnel_id": REMOTE_TUNNEL_ID}
    fixture.write_text(json.dumps({"management": {
        "revision": 9, "accounts": [{"alias": "principal"}],
        "zones": [{"alias": "exemplo", "domain": "exemplo.test"}],
        "tunnels": [
            shared | {"alias": "painel", "hostname": "painel.exemplo.test", "destination_type": "instance",
                      "origin_url": "https://127.0.0.1:8443"},
            shared | {"alias": "forward", "hostname": "forward.exemplo.test", "destination_type": "forward",
                      "destination_url": "http://127.0.0.1:8000"},
        ],
    }}), encoding="utf-8")
    create_admin(php, tmp_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    browser, cookies = new_browser()
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, base, server=server)
            run_browser_check(tmp_path, base, cookies, r"""
    await command('Page.navigate', {url: base + '/?section=cloudflare&tab=tuneis'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#cloudflare-edit-tunnel-painel')", 'Túnel da Web UI ausente.');
    const rows = await evaluate(`['painel', 'forward'].map(alias => {
        const row = document.querySelector('#cloudflare-tunnel-record-' + alias);
        const link = row.querySelector('a.catalog-icon-button');
        return {
            alias,
            labels: [...row.querySelectorAll('.tunnel-action-label')].map(label => label.textContent.trim()),
            stethoscope: !!row.querySelector('#cloudflare-test-tunnel-' + alias + ' svg circle[cx="18"]'),
            url: link?.href,
            newTab: link?.target === '_blank' && link.relList.contains('noopener') && link.relList.contains('noreferrer'),
        };
    })`);
        for (const {alias, labels, stethoscope, url, newTab} of rows) {
            if (labels.join(',') !== 'Abrir,Editar,Diagnóstico,Desativar,Excluir' || !stethoscope
                || url !== 'https://' + alias + '.exemplo.test/' || !newTab) {
            throw new Error(JSON.stringify(rows));
        }
    }
    // Use a local URL for the click so opening the tab never depends on public DNS.
    const tabUrl = base + '/assets/app.css';
    await command('Runtime.evaluate', {userGesture: true, expression: `(() => {
        const link = document.querySelector('#cloudflare-open-tunnel-painel');
        link.href = ${JSON.stringify(tabUrl)};
        link.click();
    })()`});
    let openedTab;
    const deadline = Date.now() + 5000;
    while (!openedTab && Date.now() < deadline) {
        const {targetInfos} = await command('Target.getTargets');
        openedTab = targetInfos.find(target => target.type === 'page' && target.url === tabUrl);
        if (!openedTab) await new Promise(resolve => setTimeout(resolve, 60));
    }
    if (!openedTab || await evaluate('location.search') !== '?section=cloudflare&tab=tuneis') {
        throw new Error('O link do túnel não abriu em uma nova aba.');
    }
    await command('Target.closeTarget', {targetId: openedTab.targetId});
    for (const alias of ['painel', 'forward']) {
        await evaluate("document.querySelector('#cloudflare-edit-tunnel-" + alias + "').click()");
        const dialog = '#cloudflare-edit-tunnel-dialog-' + alias;
        await waitFor("document.querySelector('" + dialog + "[open]')", 'O editor de túnel não abriu.');
        const fields = await evaluate(`(() => {
            const form = document.querySelector('${dialog} [data-cloudflare-tunnel-form]');
            return {action: form.elements.action.value, type: form.elements.destination_type.value,
                    destinationDisabled: form.elements.destination_url.disabled};
        })()`);
        const forwards = alias === 'forward';
        if (fields.action !== 'cloudflare:update_tunnel' || fields.type !== (forwards ? 'forward' : 'instance')
            || fields.destinationDisabled === forwards) throw new Error(JSON.stringify(fields));
        await evaluate("document.querySelector('" + dialog + " [data-portal-close-dialog]').click()");
    }
    await command('Page.navigate', {url: base + '/?section=mini-apps'});
    await waitFor("document.querySelector('#portal-view[data-portal-view=mini-apps]')", 'Mini Apps não abriu.');
    if (await evaluate(`!!document.querySelector('#portal-view form [name=action][value^="mini-apps:"], #portal-view form [name=action][value^="cloudflare:"]')`)) {
        throw new Error('Mini Apps ainda controla túneis.');
    }
""", timeout=45)
        finally:
            server.terminate()


def test_tunnel_actions_show_right_aligned_icons_when_stacked(tmp_path: Path) -> None:
    from tests.web_chromium import run_browser_check

    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    module = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    module.parent.mkdir(parents=True)
    module.write_text(PYTHON_BRIDGE, encoding="utf-8")
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n',
                      encoding="utf-8")
    fixture = tmp_path / "tmp/status.json"
    fixture.parent.mkdir(exist_ok=True)
    fixture.write_text(json.dumps({"management": {"revision": 9, "accounts": [{"alias": "principal"}],
                                                       "zones": [{"alias": "exemplo", "domain": "exemplo.test", "account": "principal"}],
                                                       "tunnels": [{
        "alias": "responsive", "hostname": "long-hostname-for-responsive-layout.exemplo.test",
        "destination_type": "forward", "destination_url": "http://127.0.0.1:8000",
        "active": True, "operational_state": "active", "tunnel_id": REMOTE_TUNNEL_ID,
    }, {"alias": "legado", "name": "Túnel legado", "account": "principal"}]}}), encoding="utf-8")
    create_admin(php, tmp_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    browser, cookies = new_browser()
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, base, server=server)
            run_browser_check(tmp_path, base, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=cloudflare&tab=consultas'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#cloudflare-panel-consultas:not([hidden])')", 'Consultas não abriu.');
    if (!await evaluate(`(() => {
        const tabs = [...document.querySelectorAll('.cloudflare-tablist [role=tab]')];
        return tabs.map(tab => tab.textContent.trim()).join('|') === 'Executável|Contas e Zonas|Túneis|Consultas|MCP'
            && tabs.every(tab => tab.getBoundingClientRect().right <= innerWidth)
            && document.querySelector('#cloudflare-remote-tunnels').checkVisibility()
            && document.querySelector('#cloudflare-remote-dns').checkVisibility()
            && !document.querySelector('#cloudflare-tunnels').checkVisibility()
            && !document.querySelector('a[href="?section=tuneis"]');
    })()`)) throw new Error('Ordem, conteúdo ou dimensões das abas incorretos.');
    await evaluate("window.cloudflareTabsPage = document.querySelector('#portal-view'); document.querySelector('#cloudflare-tab-tuneis').click()");
    await waitFor("document.querySelector('#cloudflare-edit-tunnel-responsive')?.checkVisibility()", 'O painel da aba Túneis não ficou visível.');
    if (!await evaluate(`(() => {
        const panel = document.querySelector('#cloudflare-tunnels');
        return document.querySelector('#portal-view') === window.cloudflareTabsPage
            && location.search === '?section=cloudflare&tab=tuneis'
            && panel.querySelector('h2').textContent.trim() === 'Túneis'
            && panel.querySelector('.panel-header svg').innerHTML === document.querySelector('#cloudflare-tab-tuneis svg').innerHTML
            && !document.querySelector('#cloudflare-remote-tunnels').checkVisibility();
    })()`)) throw new Error('A aba Túneis deve abrir no mesmo portal com o ícone e o painel próprios.');
    for (const width of [320, 760, 761, 1024, 1440]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        const stacked = width <= 760;
        const layouts = await evaluate(`['responsive', 'legado'].map(alias => {
            const row = document.querySelector('#cloudflare-tunnel-record-' + alias);
            const actions = row.querySelector('.catalog-row-actions');
            const controls = [...actions.querySelectorAll('.catalog-icon-button')];
            const rects = controls.map(control => control.getBoundingClientRect());
            const actionsBox = actions.getBoundingClientRect();
            return {
                alias,
                count: controls.length,
                sameLine: rects.every(rect => Math.abs(rect.top - rects[0].top) < 2),
                onNextLine: actionsBox.top >= row.cells[1].getBoundingClientRect().bottom,
                inside: rects.every(rect => rect.left >= actionsBox.left - 1 && rect.right <= innerWidth),
                rightAligned: Math.abs(actionsBox.right - rects.at(-1).right) < 1,
                compact: rects.every(rect => Math.abs(rect.width - rect.height) < 2),
                icons: controls.every(control => control.firstElementChild.checkVisibility()),
                names: controls.every(control => control.getAttribute('aria-label') && control.title),
                labels: controls.every(control =>
                    control.querySelector('.tunnel-action-label').checkVisibility() === ${!stacked}),
                overflow: document.documentElement.scrollWidth > innerWidth,
            };
        })`);
        for (const layout of layouts) {
            const expectedCount = layout.alias === 'responsive' ? 5 : 1;
            if (layout.count !== expectedCount || !layout.sameLine || layout.onNextLine !== stacked
                || !layout.inside || !layout.rightAligned || (stacked && !layout.compact)
                || !layout.icons || !layout.names || !layout.labels || layout.overflow) {
                throw new Error('Invalid tunnel actions at ' + width + 'px: ' + JSON.stringify(layout));
            }
        }
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 900, deviceScaleFactor: 1, mobile: false});
    await evaluate("document.querySelector('#cloudflare-tab-mcp').click()");
    await waitFor("document.querySelector('#cloudflare-panel-mcp:not([hidden]) form')", 'MCP não abriu.');
    for (const width of [320, 1440]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        if (!await evaluate(`(() => {
            const panel = document.querySelector('#cloudflare-mcp-scope');
            const header = panel.querySelector('.panel-header');
            const inset = parseFloat(getComputedStyle(header).paddingInlineStart);
            const bounds = panel.getBoundingClientRect();
            return [...panel.querySelectorAll('.cloudflare-help, form')].every(element => {
                const box = element.getBoundingClientRect();
                return box.left - bounds.left >= inset && bounds.right - box.right >= inset;
            }) && document.documentElement.scrollWidth <= innerWidth;
        })()`)) throw new Error('O conteúdo do painel MCP precisa de espaço nas laterais em ' + width + 'px.');
    }
    const account = '#cloudflare-panel-mcp [name="accounts[]"]';
    const zone = '#cloudflare-panel-mcp [name="zones[]"]';
    if (await evaluate("document.querySelector(" + JSON.stringify(account) + ").checked || document.querySelector(" + JSON.stringify(zone) + ").checked")) {
        throw new Error('A exposição inicial do MCP deveria estar vazia.');
    }
    await evaluate("document.querySelector(" + JSON.stringify(zone) + ").click()");
    if (!await evaluate("document.querySelector(" + JSON.stringify(account) + ").checked")) throw new Error('A zona precisa marcar a conta.');
    await evaluate("document.querySelector(" + JSON.stringify(account) + ").click()");
    if (await evaluate("document.querySelector(" + JSON.stringify(zone) + ").checked")) throw new Error('Desmarcar a conta precisa limpar a zona.');
    await evaluate("document.querySelector(" + JSON.stringify(zone) + ").click(); document.querySelector('#cloudflare-panel-mcp button[type=submit]').click()");
    await waitFor("document.querySelector('#cloudflare-panel-mcp [name=revision]').value === '10'", 'A seleção MCP não foi salva.');
    if (!await evaluate("document.querySelector(" + JSON.stringify(zone) + ").checked")) throw new Error('A zona publicada precisa continuar marcada.');
""", timeout=45)
        finally:
            server.terminate()
