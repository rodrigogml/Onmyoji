"""Instalação pelo painel sem depender de uma instalação externa utilizável."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import time

import pytest

from onmyoji_daemon.codex_cli_configuration import CodexCliConfigurationError
from onmyoji_daemon.setup_codex_install import CodexRelease
from onmyoji_daemon.web_conversations import codex_configuration, codex_updates
from onmyoji_daemon.web_conversations.service import CODEX_SETTINGS_PATH, start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in


@pytest.mark.parametrize('source', ['empty', 'broken', 'unsupported', 'same-version', 'no-catalog'])
def test_managed_install_preserves_external_and_accepts_missing_binary(tmp_path, monkeypatch, source):
    php = shutil.which('php')
    if not php:
        pytest.skip('PHP indisponível')
    shutil.copytree(Path(__file__).resolve().parents[1] / 'webui', tmp_path / 'webui')
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    external = tmp_path / 'external/codex.exe'
    external.parent.mkdir()
    external.write_text('original', encoding='utf-8')
    configured = '' if source == 'empty' else str(external)
    with (tmp_path / 'configs/onmyoji-system.toml').open('a', encoding='utf-8') as file:
        file.write(f'executable = {json.dumps(configured)}\n')
    target = tmp_path / 'state/codex-cli/bin/versions/2.0.0/bin/codex.exe'
    release = CodexRelease('2.0.0', 'test-target', 'a' * 64, None, ())
    calls = []

    def probe(root, path, *, active):
        if path == str(target) and target.exists():
            return {'path': path, 'version': '2.0.0'}
        if source in ('empty', 'broken'):
            raise CodexCliConfigurationError('invalid_executable', 'Ausente')
        return {'path': str(external), 'version': '2.0.0' if source == 'same-version' else '1.0.0'}

    def catalog(root, binary):
        if source == 'no-catalog':
            raise CodexCliConfigurationError('catalog_unavailable', 'Entre no Codex para consultar modelos.')
        return [{'id': 'fixture', 'label': 'Fixture', 'efforts': [], 'default_effort': '', 'is_default': True}]

    def install(root, report, cancelled, *, release):
        calls.append(release)
        target.parent.mkdir(parents=True)
        target.write_text('new', encoding='utf-8')
        return target

    for module in (codex_configuration, codex_updates):
        monkeypatch.setattr(module, 'probe_executable', probe)
        monkeypatch.setattr(module, 'cli_model_catalog', catalog)
    monkeypatch.setattr(codex_updates, 'managed_codex_executables', lambda root: [])
    monkeypatch.setattr(codex_updates, 'external_codex_updater', lambda *args: None)
    monkeypatch.setattr(codex_updates.external_packages, 'external_codex_package', lambda *args: None)
    release_queries = []

    def latest_release(cancelled):
        release_queries.append(release)
        return release

    monkeypatch.setattr(codex_updates, 'latest_codex_release', latest_release)
    monkeypatch.setattr(codex_updates, 'managed_codex_release_executable', lambda *args: target)
    monkeypatch.setattr(codex_updates, 'install_codex', install)
    api = start_web_conversations(gateway)
    browser, _ = new_browser()
    with closing(gateway.database), closing(api), panel(php, tmp_path, monkeypatch) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        status, snapshot = request(browser, url, CODEX_SETTINGS_PATH, {'action': 'snapshot'}, csrf=csrf)
        assert status == 200
        revision = snapshot['settings']['revision']

        def act(action, **fields):
            return request(browser, url, CODEX_SETTINGS_PATH, {'action': action, 'revision': revision, **fields}, csrf=csrf)

        assert request(browser, url, CODEX_SETTINGS_PATH, {'action': 'snapshot'})[0] == 403
        if source == 'unsupported':
            status, result = act('update_plan')
            assert status == 200, result
            plan = result['plan']
            assert not plan['can_update'] and plan['current_path'] == configured
            assert 'método de atualização' in plan['message']
            assert not {'id', 'target_path', 'target_version'} & plan.keys()
            assert calls == release_queries == []
            assert act('update_start', plan='unconfirmed')[0] == 409
            assert request(browser, url, CODEX_SETTINGS_PATH)[1]['settings']['executable'] == configured

        status, result = act('install_plan')
        assert status == 200, result
        plan = result['plan']
        assert plan['managed_install'] and plan['target_path'] == str(target)
        assert calls == []
        status, operation = act('update_start', plan=plan['id'])
        assert status == 202, operation
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status, result = act('update_status', job=operation['job'])
            if status != 202:
                break
            time.sleep(0.05)
        assert result['state'] == 'succeeded', result
        assert result['settings']['executable'] == str(target)
        assert result['settings']['version'] == '2.0.0'
        assert external.read_text(encoding='utf-8') == 'original'
        assert calls == [release]
        if source == 'no-catalog':
            assert result['settings']['catalog_error']


def test_snapshot_does_not_probe_executable_or_catalog(tmp_path, monkeypatch):
    gateway = gateway_for(tmp_path)
    def unexpected(*args, **kwargs):
        raise AssertionError('A carga básica não deve iniciar o Codex')
    monkeypatch.setattr(codex_configuration, 'probe_executable', unexpected)
    monkeypatch.setattr(codex_configuration, 'cli_model_catalog', unexpected)
    with closing(gateway.database):
        status, result = codex_configuration.WebCodexConfiguration(gateway).execute({'action': 'snapshot'})
        assert status == 200 and result['settings']['revision']
