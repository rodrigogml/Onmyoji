"""Exercita controle independente, autorização, concorrência e apresentação do daemon."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from onmyoji_daemon import management
from onmyoji_daemon.state_layout import SETUP_VERSION
from tests.test_web_conversations_http import panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in
from tests.web_chromium import run_browser_check
from webui.daemon_status import read_control_status
from webui import daemon_status

ROOT = Path(__file__).resolve().parents[1]
API = '/?section=daemon&api=daemon'


@pytest.fixture
def control_panel(tmp_path):
    php = shutil.which('php')
    if not php:
        pytest.skip('PHP CLI não disponível.')
    shutil.copytree(ROOT / 'webui', tmp_path / 'webui')
    create_admin(php, tmp_path)
    (tmp_path / 'configs/onmyoji-system.toml').write_text(
        f'[python]\nmode="global"\nexecutable={json.dumps(sys.executable)}\n', encoding='utf-8')
    state = {'state': 'running', 'installed': True, 'active': True, 'mode': 'service',
             'service_active': True, 'reachable': True, 'linked': True, 'version': SETUP_VERSION,
             'installed_version': SETUP_VERSION, 'started_at': int(time.time()) - 65, 'uptime': 65,
             'pid': 1234, 'restart_pending': False,
             'services': [{'name': 'gateway', 'enabled': True, 'state': 'running'},
                          {'name': 'telegram', 'enabled': False, 'state': 'stopped'}]}
    (tmp_path / 'fixture-state.json').write_text(json.dumps(state), encoding='utf-8')
    # Apenas a fronteira com o sistema operacional é simulada. PHP, launcher e worker são reais.
    (tmp_path / 'webui/daemon_status.py').write_text('''
import json, sys, time
from pathlib import Path
root = Path(__file__).resolve().parents[1]
path = root / 'fixture-state.json'
state = json.loads(path.read_text())
if sys.argv[1:] == ['--control-status']:
    print(json.dumps(state))
elif len(sys.argv) == 3 and sys.argv[1] == '--action':
    with (root / 'fixture-actions.txt').open('a') as output:
        output.write(sys.argv[2] + '\\n')
    time.sleep(1)
    failed = (root / 'fixture-fail').exists()
    if not failed:
        active = sys.argv[2] != 'stop'
        state.update(active=active, reachable=active, service_active=active, state='running' if active else 'stopped')
        state['restart_pending'] = False
        if active: state['pid'] += 1
        temporary = root / 'fixture-state-new.json'
        temporary.write_text(json.dumps(state))
        temporary.replace(path)
    print(json.dumps({'ok': not failed, 'message': 'Falha confirmada no teste.' if failed else 'Operação concluída e confirmada.'}))
else:
    print(json.dumps({'running': True, 'mode': 'service', 'version': '2026.12.05.0'}))
''', encoding='utf-8')
    return php, tmp_path


def wait_job(browser, url):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        status, result = request(browser, url, API)
        assert status == 200, result
        if result['job'] and result['job']['status'] in {'success', 'error'}:
            return result
        time.sleep(0.1)
    raise AssertionError('O worker não concluiu a operação.')


def test_daemon_control_rejects_unauthenticated_unconfirmed_cross_origin_and_stale_actions(control_panel, monkeypatch):
    php, root = control_panel
    browser, _ = new_browser()
    guest, _ = new_browser()
    with panel(php, root, monkeypatch) as (url, server):
        assert request(guest, url, API)[0] == 401
        assert request(guest, url, API, {'action': 'stop', 'confirm': True})[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=server))
        assert request(browser, url, API, {'action': 'stop', 'confirm': True})[0] == 403
        assert request(browser, url, API, {'action': 'stop', 'confirm': True}, csrf=csrf, headers={'Origin': 'https://example.invalid'})[0] == 403
        assert request(browser, url, API, {'action': 'stop', 'confirm': False}, csrf=csrf)[0] == 400
        assert request(browser, url, API, {'action': 'force', 'confirm': True}, csrf=csrf)[0] == 400
        assert request(browser, url, API, {'action': 'start', 'confirm': True}, csrf=csrf)[0] == 409
        assert not (root / 'fixture-actions.txt').exists()


def test_daemon_worker_confirms_restart_stop_start_and_preserves_failures(control_panel, monkeypatch):
    php, root = control_panel
    browser, _ = new_browser()
    with panel(php, root, monkeypatch) as (url, server):
        csrf = csrf_from(sign_in(browser, url, server=server))
        for action, active in [('restart', True), ('stop', False), ('start', True)]:
            code, job = request(browser, url, API, {'action': action, 'confirm': True}, csrf=csrf)
            assert code == 202, job
            assert request(browser, url, API, {'action': action, 'confirm': True}, csrf=csrf)[0] == 409
            result = wait_job(browser, url)
            assert result['job']['status'] == 'success'
            assert result['state']['active'] is active
            assert result['job']['action'] == action
            if action == 'restart':
                assert result['job']['message'].startswith('Daemon reiniciado em ')
            else:
                assert result['job']['message'] == 'Operação concluída e confirmada.'
            assert not result['update_busy']
        (root / 'fixture-fail').touch()
        assert request(browser, url, API, {'action': 'restart', 'confirm': True}, csrf=csrf)[0] == 202
        assert wait_job(browser, url)['job']['status'] == 'error'
        assert (root / 'fixture-actions.txt').read_text().splitlines() == ['restart', 'stop', 'start', 'restart']


def test_daemon_control_blocks_system_updates_and_shared_operation_lock(control_panel, monkeypatch):
    php, root = control_panel
    browser, _ = new_browser()
    with panel(php, root, monkeypatch) as (url, server):
        csrf = csrf_from(sign_in(browser, url, server=server))
        directory = root / 'tmp/web-ui/update'
        directory.mkdir(parents=True, exist_ok=True)
        update = directory / 'job.json'
        update.write_text(json.dumps({'id': 'a' * 32, 'status': 'running', 'created': int(time.time()), 'message': 'Atualizando'}))
        assert request(browser, url, API, {'action': 'restart', 'confirm': True}, csrf=csrf)[0] == 409
        update.unlink()
        # O mesmo lock usado por merge/atualização impede o controle concorrente.
        holder = subprocess.Popen([php, '-r', "require 'webui/src/update.php'; updateWithLock(getcwd(), function() {echo 'locked'; flush(); sleep(3);});"], cwd=root, stdout=subprocess.PIPE)
        try:
            assert holder.stdout.read(6) == b'locked'
            assert request(browser, url, API, {'action': 'restart', 'confirm': True}, csrf=csrf)[0] == 409
        finally:
            holder.wait(timeout=5)
        assert not (root / 'fixture-actions.txt').exists()


def test_control_status_keeps_process_identity_private_and_reports_pending_configuration(tmp_path, monkeypatch):
    identity = {'pid': 1234, 'setup_version': SETUP_VERSION, 'started_at': time.time() - 30,
                'configuration_revision': 'old', 'instance': 'private-id', 'root': 'private-root', 'token': 'private-token'}
    monkeypatch.setattr(management, 'daemon_status', lambda root: {'mode': 'process', 'active': True, 'service_active': False})
    monkeypatch.setattr(management, '_confirmed_daemon', lambda root: identity)
    monkeypatch.setattr(management, 'is_installed', lambda root: True)
    monkeypatch.setattr(management, 'configuration_revision', lambda root: 'new')
    monkeypatch.setattr(management, 'endpoint', lambda root: ('127.0.0.1', 1, 'private-token'))
    monkeypatch.setattr(management, 'call', lambda *args, **kwargs: [{'name': 'gateway', 'state': 'failed', 'enabled': True,
        'last_error': 'private-error', 'log_path': 'private-path', 'token': 'private-token'}])
    result = read_control_status(tmp_path)
    assert result['state'] == 'degraded' and result['restart_pending']
    assert result['uptime'] >= 30
    assert 'private-' not in json.dumps(result)
    identity['configuration_revision'] = 'new'
    assert not read_control_status(tmp_path)['restart_pending']


@pytest.mark.skipif(sys.platform != 'win32', reason='Consulta nativa do Windows.')
def test_windows_pid_check_uses_native_probe_without_tasklist(monkeypatch):
    from onmyoji_daemon import windows_update_service
    calls = []
    monkeypatch.setattr(windows_update_service, '_pid_alive', lambda pid: calls.append(pid) or True)
    assert management._pid_alive(1234)
    assert calls == [1234]


@pytest.mark.parametrize('action', ['start', 'stop', 'restart'])
def test_web_control_uses_the_central_lifecycle_and_hides_internal_error_details(monkeypatch, capsys, action):
    calls = []
    monkeypatch.setattr(sys, 'argv', ['daemon_status.py', '--action', action])
    monkeypatch.setattr(management, 'daemon_action', lambda root, selected: calls.append((root, selected)) or (False, 'Access denied: private-path private-token'))
    assert daemon_status.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert not result['ok'] and 'permissão' in result['message']
    assert 'private-' not in json.dumps(result)
    assert calls == [(ROOT, action)]


def test_control_status_does_not_report_a_process_outside_the_registered_service_as_healthy(tmp_path, monkeypatch):
    (tmp_path / 'configs/daemon').mkdir(parents=True)
    (tmp_path / 'configs/daemon/service.json').write_text('{}')
    monkeypatch.setattr(management, 'daemon_status', lambda root: {'mode': 'service', 'active': True, 'service_active': True})
    monkeypatch.setattr(management, '_confirmed_daemon', lambda root: {'pid': 1234})
    monkeypatch.setattr(management, '_service_main_pid', lambda root: 4321)
    monkeypatch.setattr(management, 'is_installed', lambda root: True)
    monkeypatch.setattr(management, 'configuration_revision', lambda root: '')
    monkeypatch.setattr(management, 'endpoint', lambda root: ('127.0.0.1', 1, 'token'))
    monkeypatch.setattr(management, 'call', lambda *args, **kwargs: [])
    result = read_control_status(tmp_path)
    assert result['state'] == 'unresponsive' and not result['linked']


def test_daemon_screen_confirmation_reconnection_navigation_and_mobile(control_panel, monkeypatch):
    php, root = control_panel
    browser, cookies = new_browser()
    with panel(php, root, monkeypatch) as (url, server):
        sign_in(browser, url, server=server)
        run_browser_check(root, url, cookies, r'''
        await command('Page.enable');
        await command('Page.navigate', {url: base + '/?section=daemon'});
        await waitFor("document.querySelector('[data-daemon-open=restart]:enabled')", 'O controle não ficou pronto.');
        const layout = await evaluate(`(() => ({headers:document.querySelectorAll('.page-header h1').length,
            panels:document.querySelectorAll('[data-daemon-controls] .content-panel').length,
            service:document.querySelector('#daemon-services').textContent}))()`);
        if (layout.headers !== 1 || layout.panels !== 3 || !layout.service.includes('Gateway HTTP')
            || !layout.service.includes('Gateway de Conversas') || !layout.service.includes('Desabilitado')) throw new Error(JSON.stringify(layout));
        if (await evaluate("getComputedStyle(document.querySelector('[data-daemon-open=start]')).display !== 'none' || getComputedStyle(document.querySelector('[data-daemon-services-empty]')).display !== 'none'")) throw new Error('Controles ou aviso vazio ocultos continuam visíveis.');
        await evaluate("document.querySelector('[data-daemon-open=restart]').click()");
        await waitFor("document.querySelector('#daemon-confirm').open", 'Confirmação ausente.');
        if (!await evaluate("document.activeElement.textContent.includes('Cancelar')")) throw new Error('Foco inicial não está em Cancelar.');
        await evaluate("document.querySelector('#daemon-confirm [value=cancel]').click()");
        if (await evaluate("document.querySelector('[data-daemon-job-result]').textContent !== '—'")) throw new Error('Cancelar executou o controle.');
        await command('Emulation.setDeviceMetricsOverride', {width:320,height:760,deviceScaleFactor:1,mobile:false});
        await evaluate("document.querySelector('[data-settings-close]').click()");
        if (await evaluate('document.documentElement.scrollWidth > innerWidth')) throw new Error('Overflow em 320px.');
        await command('Emulation.setDeviceMetricsOverride', {width:1500,height:950,deviceScaleFactor:1,mobile:false});
        await evaluate(`window.realFetch = window.fetch; window.dropReads = false; window.fetch = (url, options) => {
            if (window.dropReads && String(url).includes('api=daemon') && options.method === 'GET') return Promise.reject(new TypeError('offline'));
            return window.realFetch(url, options);
        }`);
        await evaluate("document.querySelector('[data-daemon-open=restart]').click(); window.dropReads = true; document.querySelector('[data-daemon-confirm]').click()");
        await waitFor("document.querySelector('[data-daemon-status]').textContent.includes('Aguardando reconexão')", 'Queda temporária sem acompanhamento.');
        await evaluate('window.dropReads = false; document.querySelector("[data-daemon-refresh]").click()');
        await waitFor("document.querySelector('[data-daemon-job-result]').textContent === 'Concluída'", 'Resultado não confirmado após reconexão.');
        await evaluate("document.querySelector('a[href=\"?section=visao-geral\"]').click()");
        await waitFor("document.querySelector('[data-portal-view=visao-geral]')", 'Navegação AJAX falhou.');
        await evaluate("document.querySelector('a[href=\"?section=daemon\"]').click()");
        await waitFor("document.querySelector('[data-daemon-open=restart]:enabled')", 'Controle não reinicializou na navegação.');
        await waitFor("document.querySelector('[data-daemon-job-result]').textContent === 'Concluída'", 'Última operação perdida na navegação.');
        ''')
