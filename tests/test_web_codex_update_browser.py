"""Exercita a confirmação e o acompanhamento da atualização do Codex no portal."""

from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


UPDATE_CHECK = r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const fetchPanel = window.fetch.bind(window);
        const original = {
            revision:'fixture-before', executable:'/configured/codex.exe', version:'1.0.0',
            model:'original', reasoning_effort:'low', default_model:'original',
            models:[{id:'original', label:'Original', efforts:[{id:'low', label:'Baixo'}], default_effort:'low'}],
        };
        const running = {ok:true, job:'fixture-job', state:'running', message:'Baixando pacote…'};
        const updated = {
            revision:'fixture-after', executable:'/managed/2.0.0/codex.exe', version:'2.0.0',
            model:'novo', reasoning_effort:'high', default_model:'novo',
            models:[{id:'novo', label:'Novo', efforts:[{id:'high', label:'Alto'}], default_effort:'high'}],
        };
        let settings = original;
        window.codexUpdateRequests = [];
        window.fetch = async (resource, options) => {
            if (new URL(resource, location.href).pathname !== '/api/codex/settings') return fetchPanel(resource, options);
            if (!options.method) return Response.json({ok:true, settings});
            const data = JSON.parse(options.body);
            if (data.action === 'snapshot') return Response.json({ok:true, settings});
            if (!options.headers['X-CSRF-Token'] || data.revision !== settings.revision) throw Error('Requisição sem CSRF ou revisão.');
            codexUpdateRequests.push(data.action);
            if (data.action === 'update_plan') {
                return Response.json({ok:true, plan:window.allowCodexUpdate ? {
                    id:'fixture-plan', can_update:true,
                    current_path:original.executable, current_version:original.version,
                    target_path:updated.executable, target_version:updated.version,
                } : {can_update:false, message:'A instalação atual já está na versão mais recente.'}});
            }
            if (data.action === 'update_start') {
                if (data.plan !== 'fixture-plan') throw Error('O plano deve ser confirmado.');
                settings = {...original, update_job:running};
                return Response.json(running, {status:202});
            }
            if (data.action === 'update_status' && data.job === running.job) {
                if (!window.finishCodexUpdate) return Response.json(running, {status:202});
                settings = updated;
                return Response.json({ok:true, job:running.job, state:'succeeded', message:'Codex CLI atualizado.'});
            }
            throw Error('Ação da configuração do Codex inesperada.');
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=visao-geral'});
    await waitFor("document.readyState === 'complete' && document.querySelector('[data-portal-view=visao-geral]')", 'A Visão geral não abriu.');
    await click('.section-link[href="?section=codex"]');
    await waitFor("document.querySelector('[data-codex-update]:enabled')", 'A atualização não ficou disponível.');

    await click('[data-codex-update]');
    await waitFor(`document.querySelector('#codex-update-confirmation').open
        && document.querySelector('[data-codex-update-status]').textContent.includes('mais recente')
        && document.querySelector('[data-codex-update-submit]').disabled`, 'O motivo para não atualizar não foi exibido.');
    await click('#codex-update-confirmation button[value=cancel]');
    await waitFor("!document.querySelector('#codex-update-confirmation').open", 'O diálogo não fechou.');

    await evaluate('window.allowCodexUpdate = true');
    await click('[data-codex-update]');
    await waitFor("document.querySelector('[data-codex-update-submit]:enabled')", 'O plano não pôde ser confirmado.');
    if (!await evaluate(`(() => {
        const modal = document.querySelector('#codex-update-confirmation');
        const rows = [...modal.querySelectorAll('[data-codex-update-row] dd')].map(item => item.textContent).join('|');
        const box = modal.getBoundingClientRect();
        return rows === '/configured/codex.exe|1.0.0|/managed/2.0.0/codex.exe|2.0.0' && box.left >= 0 && box.right <= innerWidth;
    })()`)) throw Error('O plano não mostra os executáveis e as versões dentro da largura móvel.');
    await click('#codex-update-confirmation button[value=cancel]');
    if (await evaluate("codexUpdateRequests.includes('update_start')")) throw Error('Cancelar iniciou a atualização.');

    await click('[data-codex-update]');
    await waitFor("document.querySelector('[data-codex-update-submit]:enabled')", 'O novo plano não ficou disponível.');
    await click('[data-codex-update-submit]');
    await waitFor(`(() => {
        const button = document.querySelector('[data-codex-update-submit]');
        return codexUpdateRequests.includes('update_status') && button.disabled
            && button.getAttribute('aria-busy') === 'true' && button.innerText.trim() === 'Confirmar atualização'
            && getComputedStyle(button.querySelector('[data-portal-busy-label]')).visibility === 'visible'
            && document.querySelector('[data-codex-update-status]').textContent.includes('Baixando');
    })()`, 'O diálogo não mostrou o andamento com o rótulo da ação.');

    await evaluate('history.back()');
    await waitFor("document.querySelector('[data-portal-view=visao-geral]')", 'O portal não voltou à Visão geral.');
    const pollsBefore = await evaluate("codexUpdateRequests.filter(action => action === 'update_status').length");
    await click('.section-link[href="?section=codex"]');
    await waitFor(`document.querySelector('[data-codex-update-progress]')?.textContent.includes('Baixando')
        && codexUpdateRequests.filter(action => action === 'update_status').length > ${pollsBefore}`, 'O painel não retomou o acompanhamento.');
    await evaluate('window.finishCodexUpdate = true');
    await waitFor(`document.querySelector('[data-codex-active-path]').textContent === '/managed/2.0.0/codex.exe'
        && document.querySelector('[data-codex-active-version]').textContent === '2.0.0'
        && document.querySelector('[data-codex-executables]').value === '/managed/2.0.0/codex.exe'
        && document.querySelector('[data-codex-defaults] [name=model]').value === 'novo'
        && document.querySelector('[data-codex-defaults] [name=reasoning_effort]').value === 'high'
        && document.querySelector('[data-codex-update]:enabled')`, 'A conclusão não atualizou a instalação e os padrões.');
    if (!await evaluate(`(() => {
        const button = document.querySelector('[data-codex-update]');
        return button.innerText.trim() === 'Atualizar Codex CLI'
            && getComputedStyle(button.querySelector('[data-portal-busy-label]')).display === 'none'
            && codexUpdateRequests.filter(action => action === 'update_start').length === 1;
    })()`)) throw Error('O botão não voltou ao estado inicial ou iniciou duas atualizações.');
"""


def test_codex_update_confirmation_and_resumption(tmp_path: Path, monkeypatch):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, UPDATE_CHECK)
