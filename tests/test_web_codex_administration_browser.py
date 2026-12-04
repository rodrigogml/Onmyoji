"""Exercita o diagnóstico e a edição de permissões do Codex no portal."""

from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


ADMINISTRATION_CHECK = r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const portalFetch = window.fetch.bind(window);
        let revision = 'initial-revision';
        let permissions = {
            sandbox_mode:'read-only', approval_policy:'on-request', additional_writable_directories:[],
            allowed_sandbox_modes:['read-only', 'workspace-write', 'danger-full-access'],
            allowed_approval_policies:['on-request', 'never'],
        };
        window.permissionPosts = [];
        window.diagnosticReads = 0;
        window.fetch = async (resource, options) => {
            const {pathname, search} = new URL(resource, location.href);
            if (pathname === '/api/codex/settings' && search === '?diagnostics=1') {
                if (options.method) throw Error('O diagnóstico deve ser uma leitura.');
                diagnosticReads++;
                return Response.json({ok:true, checks:[
                    {id:'binary', label:'Executável configurado', status:'ok', detail:'C:/Codex/codex.exe'},
                    {id:'runtime', label:'App Server em uso', status:'warning', detail:'Troca pendente'},
                ]});
            }
            if (pathname !== '/api/codex/settings') return portalFetch(resource, options);
            if (!options.method) return Response.json({ok:true, settings:{
                revision, permissions, executable:'C:/Codex/codex.exe', version:'2.0.0',
                default_model:'fixture', model:'fixture', reasoning_effort:'low',
                models:[{id:'fixture', label:'Fixture', efforts:[{id:'low', label:'Baixo'}], default_effort:'low'}],
            }});
            const body = JSON.parse(options.body);
            if (body.action === 'snapshot') return Response.json({ok:true, settings:{
                revision, permissions, executable:'C:/Codex/codex.exe', version:'', models:[],
                model:'fixture', reasoning_effort:'low', default_model:'',
            }});
            if (!options.headers['X-CSRF-Token'] || body.action !== 'save_permissions' || body.revision !== revision) {
                throw Error('A gravação precisa da ação, revisão e sessão corretas.');
            }
            permissionPosts.push(body);
            revision = 'saved-' + permissionPosts.length;
            const {sandbox_mode, approval_policy, additional_writable_directories} = body;
            permissions = {...permissions, sandbox_mode, approval_policy, additional_writable_directories};
            return Response.json({ok:true, settings:{revision, permissions}});
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=codex'});
    await waitFor("document.querySelector('[data-codex-permissions] [name=sandbox_mode]:enabled')?.value === 'read-only'", 'As permissões gravadas não foram carregadas.');
    if (!await evaluate(`(() => {
        const details = document.querySelector('#details');
        const workspace = [...details.querySelectorAll('dt')].find(label => label.textContent === 'Workspace');
        return workspace?.nextElementSibling.tagName === 'DD' && !workspace.nextElementSibling.querySelector('input, select, textarea')
            && document.querySelector('[data-codex-permissions] button[type=submit]').disabled;
    })()`)) throw Error('Workspace deve permanecer somente leitura e o botão deve aguardar uma edição.');

    await click('[data-codex-run-diagnostics]');
    await waitFor(`document.querySelector('#codex-diagnostics').open && diagnosticReads === 1 && permissionPosts.length === 0
        && document.querySelector('[data-codex-diagnostics-state=ok]')?.textContent === 'OK'
        && document.querySelector('[data-codex-diagnostics-state=warning]')?.parentElement.textContent.includes('Troca pendente')`,
    'O diálogo não exibiu o resultado de diagnóstico.');
    await click('#codex-diagnostics button[type=submit]');
    await evaluate(`(() => {
        const form = document.querySelector('[data-codex-permissions]');
        form.elements.sandbox_mode.value = 'workspace-write';
        form.elements.additional_writable_directories.value = 'C:/dados/compartilhados\\nC:/dados/saidas';
        form.elements.additional_writable_directories.dispatchEvent(new Event('input', {bubbles:true}));
    })()`);
    await click('[data-codex-permissions] button[type=submit]:enabled');
    await waitFor(`permissionPosts.length === 1 && permissionPosts[0].sandbox_mode === 'workspace-write'
        && permissionPosts[0].additional_writable_directories.join('|') === 'C:/dados/compartilhados|C:/dados/saidas'
        && document.querySelector('[data-codex-permissions] button[type=submit]').disabled`,
    'As permissões ou os diretórios não foram salvos no formato esperado.');
    await evaluate(`(() => {
        const select = document.querySelector('[data-codex-permissions] [name=approval_policy]');
        select.value = 'never';
        select.dispatchEvent(new Event('change', {bubbles:true}));
    })()`);
    await click('[data-codex-permissions] button[type=submit]:enabled');
    await waitFor("permissionPosts.length === 2 && permissionPosts[1].revision === 'saved-1' && permissionPosts[1].approval_policy === 'never'",
        'Salvar de novo deve usar a revisão devolvida pela primeira gravação.');
"""


def test_codex_diagnostics_and_execution_permissions(tmp_path: Path, monkeypatch):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, ADMINISTRATION_CHECK)
