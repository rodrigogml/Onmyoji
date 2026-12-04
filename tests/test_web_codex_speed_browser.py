"""Verifica velocidades e preferências do log nos padrões do Codex CLI."""

from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


SPEED_CHECK = r"""
    const choose = (selector, value) => evaluate(`(() => {
        const select = document.querySelector(${JSON.stringify(selector)});
        select.value = ${JSON.stringify(value)};
        select.dispatchEvent(new Event('change', {bubbles:true}));
    })()`);
    const save = () => evaluate("document.querySelector('[data-codex-defaults] button[type=submit]').click()");
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const portalFetch = window.fetch.bind(window);
        const models = [
            {id:'fixture', label:'Fixture', efforts:[], service_tiers:[{id:'standard', label:'Normal'}, {id:'fast', label:'Rápida'}]},
            {id:'sem-velocidade', label:'Sem velocidades', efforts:[], service_tiers:[]},
        ];
        let settings = {revision:'initial', executable:'/local/codex', version:'1.0.0', default_model:'fixture',
            model:'fixture', reasoning_effort:'', service_tier:'fast', models};
        window.speedWrites = [];
        window.fetch = async (resource, options) => {
            const {pathname} = new URL(resource, location.href);
            if (pathname !== '/api/codex/settings') return portalFetch(resource, options);
            if (!options.method) {
                await new Promise(resolve => { window.finishCatalog = resolve; });
                return Response.json({ok:true, settings});
            }
            const data = JSON.parse(options.body);
            if (data.action === 'snapshot') return Response.json({ok:true, settings:{...settings, models:[]}});
            if (data.action !== 'save_defaults' || data.revision !== settings.revision
                || !options.headers['X-CSRF-Token']) throw Error('Gravação de padrões inválida.');
            speedWrites.push(data);
            const {action, revision, ...fields} = data;
            settings = {...settings, ...fields, revision:'saved-' + speedWrites.length};
            if (speedWrites.length === 2) settings = {...settings, models:[], catalog_error:'Catálogo fora do ar.'};
            if (!Object.hasOwn(fields, 'model')) return Response.json({ok:true, settings:{...fields, revision:settings.revision}});
            return Response.json({ok:true, settings});
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=codex'});
    await waitFor("window.finishCatalog && document.querySelector('[name=reasoning_summary]:enabled')",
        'Os controles do log devem estar disponíveis antes do catálogo de modelos.');
    await choose('[name=reasoning_summary]', 'auto');
    await evaluate('window.finishCatalog()');
    await waitFor("document.querySelector('[name=service_tier]:enabled')?.value === 'fast'", 'O padrão Fast existente não apareceu.');
    if (!await evaluate("document.querySelector('[name=reasoning_summary]').value === 'auto'")) {
        throw Error('O catálogo substituiu o resumo escolhido enquanto carregava.');
    }
    if (!await evaluate(`(() => {
        const select = document.querySelector('[name=service_tier]');
        return JSON.stringify([...select.options].map(option => [option.value, option.textContent]))
            === JSON.stringify([['', 'Padrão'], ['standard', 'Normal'], ['fast', 'Rápida']]);
    })()`)) throw Error('Os padrões devem oferecer somente Padrão e as velocidades anunciadas.');

    await choose('[name=service_tier]', 'standard');
    await save();
    await waitFor(`speedWrites[0]?.service_tier === 'standard' && speedWrites[0]?.reasoning_summary === 'auto'
        && document.querySelector('[data-codex-defaults] button[type=submit]').disabled`,
        'O formulário não enviou a velocidade normal e o resumo automático ao salvar.');

    await choose('[data-codex-defaults] [name=model]', 'sem-velocidade');
    if (!await evaluate(`(() => {
        const select = document.querySelector('[name=service_tier]');
        return select.disabled && select.value === '' && select.options.length === 1;
    })()`)) throw Error('O formulário padrão conservou a velocidade incompatível ao trocar de modelo.');
    await save();
    await waitFor("speedWrites[1]?.model === 'sem-velocidade' && speedWrites[1]?.service_tier === ''"
        + " && speedWrites[1]?.revision === 'saved-1' && document.querySelector('[data-codex-defaults] button[type=submit]').disabled",
    'Salvar o modelo sem opções precisa enviar a velocidade padrão e usar a nova revisão.');
    await choose('[name=show_comments]', 'true');
    await choose('[name=reasoning_summary]', 'concise');
    await choose('[name=show_execution]', 'true');
    await save();
    await waitFor(`speedWrites[2]?.show_comments === true && speedWrites[2]?.reasoning_summary === 'concise'
        && speedWrites[2]?.show_execution === true && !Object.hasOwn(speedWrites[2], 'model')
        && document.querySelector('[name=reasoning_summary]').value === 'concise'
        && document.querySelector('[data-codex-defaults] button[type=submit]').disabled`,
        'Os padrões do log devem salvar sem o catálogo e sem alterar o modelo.');
"""


def test_codex_default_speed_tracks_the_configured_model(tmp_path: Path, monkeypatch):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, SPEED_CHECK)
