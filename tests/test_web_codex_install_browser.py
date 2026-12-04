"""Mantém descoberta e instalação utilizáveis quando o catálogo falha."""
from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


INSTALL_CHECK = r"""
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        let settings = {revision:'before', executable:'', version:'', models:[], model:'fixture', reasoning_effort:'', default_model:''};
        window.installStarts = 0;
        window.fetch = async (resource, options) => {
            if (new URL(resource, location.href).pathname !== '/api/codex/settings') return originalFetch(resource, options);
            if (!options.method) throw Error('Catálogo indisponível neste teste.');
            const data = JSON.parse(options.body);
            if (!options.headers['X-CSRF-Token']) throw Error('CSRF ausente');
            if (data.action === 'snapshot') return Response.json({ok:true, settings});
            if (data.revision !== settings.revision) throw Error('Revisão incorreta');
            if (data.action === 'discover') return Response.json({ok:true, candidates:[{path:'/external/codex', version:'1.0.0'}]});
            if (data.action === 'install_plan') return Response.json({ok:true, plan:{id:'plan', managed_install:true, can_update:true,
                current_path:'', current_version:'', target_path:'/managed/codex', target_version:'2.0.0', message:'A instalação externa será preservada.'}});
            if (data.action === 'update_start') {
                installStarts++;
                settings = {...settings, revision:'after', executable:'/managed/codex', version:'2.0.0', resolved_executable:'/managed/codex', catalog_error:'Entre no Codex.'};
                return Response.json({ok:true, state:'succeeded', settings, message:'Codex CLI instalado.'});
            }
            throw Error('Ação inesperada: ' + data.action);
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=codex'});
    await waitFor("document.querySelector('[data-codex-discover]:enabled') && document.querySelector('[data-codex-install]:enabled')", 'A falha do catálogo bloqueou instalação ou descoberta.');
    await evaluate("document.querySelector('[data-codex-discover]').click()");
    await waitFor("document.querySelector('[data-codex-executables]:enabled')?.options.length === 2", 'A descoberta não liberou o combo sem catálogo.');
    await evaluate("document.querySelector('[data-codex-install]').click()");
    await waitFor("document.querySelector('[data-codex-update-submit]:enabled')", 'O plano de instalação não abriu.');
    if (!await evaluate(`document.querySelector('#codex-update-confirmation h2').textContent.includes('Instalar')
        && document.querySelector('[data-codex-update-submit]').textContent.includes('Confirmar instalação')
        && document.querySelector('[data-codex-update-row=target_version] dd').textContent === '2.0.0'`)) throw Error('A confirmação não distingue instalação de atualização.');
    await evaluate("document.querySelector('#codex-update-confirmation button[value=cancel]').click()");
    if (await evaluate('installStarts !== 0')) throw Error('Cancelar iniciou a instalação.');
    await evaluate("document.querySelector('[data-codex-install]').click()");
    await waitFor("document.querySelector('[data-codex-update-submit]:enabled')", 'A confirmação não reabriu.');
    await evaluate("document.querySelector('[data-codex-update-submit]').click()");
    await waitFor("document.querySelector('[data-codex-active-version]').textContent === '2.0.0' && document.querySelector('[data-codex-install]:enabled')", 'A conclusão não atualizou a página.');
    if (!await evaluate("installStarts === 1 && document.querySelector('[data-codex-executables]').value === '/managed/codex'")) throw Error('Instalação duplicada ou seleção incorreta.');
"""


def test_install_and_discover_without_catalog(tmp_path, monkeypatch):
    php = shutil.which('php')
    if not php:
        pytest.skip('PHP indisponível')
    shutil.copytree(Path(__file__).resolve().parents[1] / 'webui', tmp_path / 'webui')
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, INSTALL_CHECK)
