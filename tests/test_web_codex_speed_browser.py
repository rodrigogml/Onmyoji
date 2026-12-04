"""Verifica as velocidades anunciadas para os padrões do Codex CLI."""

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
            if (!options.method) return Response.json({ok:true, settings});
            const data = JSON.parse(options.body);
            if (data.action === 'snapshot') return Response.json({ok:true, settings});
            if (data.action !== 'save_defaults' || data.revision !== settings.revision
                || !options.headers['X-CSRF-Token']) throw Error('Gravação de padrões inválida.');
            speedWrites.push(data);
            settings = {...settings, revision:'saved-' + speedWrites.length, model:data.model, service_tier:data.service_tier};
            return Response.json({ok:true, settings});
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=codex'});
    await waitFor("document.querySelector('[name=service_tier]:enabled')?.value === 'fast'", 'O padrão Fast existente não apareceu.');
    if (!await evaluate(`(() => {
        const select = document.querySelector('[name=service_tier]');
        return JSON.stringify([...select.options].map(option => [option.value, option.textContent]))
            === JSON.stringify([['', 'Padrão'], ['standard', 'Normal'], ['fast', 'Rápida']]);
    })()`)) throw Error('Os padrões devem oferecer somente Padrão e as velocidades anunciadas.');

    await choose('[name=service_tier]', 'standard');
    await save();
    await waitFor("speedWrites[0]?.service_tier === 'standard' && document.querySelector('[data-codex-defaults] button[type=submit]').disabled",
        'O formulário não enviou a velocidade normal ao salvar.');

    await choose('[data-codex-defaults] [name=model]', 'sem-velocidade');
    if (!await evaluate(`(() => {
        const select = document.querySelector('[name=service_tier]');
        return select.disabled && select.value === '' && select.options.length === 1;
    })()`)) throw Error('O formulário padrão conservou a velocidade incompatível ao trocar de modelo.');
    await save();
    await waitFor("speedWrites[1]?.model === 'sem-velocidade' && speedWrites[1]?.service_tier === ''"
        + " && speedWrites[1]?.revision === 'saved-1' && document.querySelector('[data-codex-defaults] button[type=submit]').disabled",
    'Salvar o modelo sem opções precisa enviar a velocidade padrão e usar a nova revisão.');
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
