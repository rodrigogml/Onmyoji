"""Exercita o compositor e as preferências no navegador, com catálogo do App Server simulado."""
from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, install_model_catalog, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


PREFERENCES_CHECK = r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const key = async (key, code) => {
        for (const type of ['keyDown', 'keyUp']) await command('Input.dispatchKeyEvent', {type, key, code});
    };
    const choose = (selector, value) => evaluate(`(() => {
        const select = document.querySelector(${JSON.stringify(selector)});
        select.value = ${JSON.stringify(value)};
        select.dispatchEvent(new Event('change', {bubbles:true}));
    })()`);
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile:false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Primeira' && !document.querySelector('[data-chat-input]').disabled", 'O chat não abriu.');
    await evaluate(`window.draft = document.querySelector('[data-chat-input]');
        window.single = draft.clientHeight;
        window.typeDraft = value => { draft.value = value; draft.dispatchEvent(new Event('input', {bubbles:true})); };
        typeDraft('Linha 1\\nLinha 2\\nLinha 3')`);
    await waitFor("draft.clientHeight >= single + 2 * parseFloat(getComputedStyle(draft).lineHeight) - 2", 'O compositor não cresceu com as linhas.');
    await evaluate("typeDraft('palavra '.repeat(2000))");
    await waitFor("Math.abs(draft.clientHeight - document.querySelector('[data-chat]').clientHeight * .35) < 2 && draft.scrollHeight > draft.clientHeight", 'O texto com quebra automática deve rolar dentro do limite de 35%.');
    await click('[data-chat-show=threads]');
    await evaluate("[...document.querySelectorAll('[data-chat-thread]')].find(b => b.textContent.includes('Segunda')).click()");
    await waitFor("draft.value === '' && draft.clientHeight === single", 'A troca de thread não recolheu o campo vazio.');
    await click('[data-chat-show=threads]');
    await evaluate("[...document.querySelectorAll('[data-chat-thread]')].find(b => b.textContent.includes('Primeira')).click()");
    await waitFor("draft.value.startsWith('palavra') && draft.clientHeight > single * 2", 'A thread perdeu o rascunho ou sua altura.');
    await evaluate("typeDraft('curto')");
    await waitFor("draft.clientHeight === single", 'O campo deve recolher ao apagar linhas.');

    await click('[data-chat-conversation-menu]');
    await waitFor("document.querySelector('[data-chat-menu]').getBoundingClientRect().width > 0", 'O menu não abriu.');
    if (!await evaluate(`(() => {
        const m = document.querySelector('[data-chat-menu]'), rect = m.getBoundingClientRect();
        return m.querySelector('button').hasAttribute('data-chat-rename') && rect.left >= 0 && rect.right <= innerWidth;
    })()`)) throw Error('A primeira ação ou a posição do menu móvel está incorreta.');
    await key('Escape', 'Escape');
    await waitFor("document.activeElement.matches('[data-chat-conversation-menu]') && document.querySelector('[data-chat-conversation-menu]').getAttribute('aria-expanded') === 'false'", 'Escape deve fechar o menu e devolver o foco.');
    await evaluate(`window.catalogRequests = [];
        const fetchPanel = window.fetch.bind(window);
        window.fetch = (url, options) => {
            const path = new URL(url, location.href);
            if (path.pathname === '/api/conversations/options') {
                window.catalogRequests.push(path.searchParams.get('refresh'));
                if (window.catalogRequests.length === 1) {
                    return Promise.resolve(Response.json({available:false, loading:true, editable:true, models:[]}));
                }
            }
            return fetchPanel(url, options);
        };`);
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("document.querySelector('[data-chat-model-loading]:not([hidden])') && document.querySelector('[data-chat-model-select]').disabled", 'A consulta precisa aparecer dentro do diálogo.');
    await waitFor("document.querySelector('[data-chat-model-dialog]').open && [...document.querySelector('[data-chat-model-select]').options].some(o => o.value === 'rapido')", 'O diálogo não carregou o catálogo.');
    if (!await evaluate(`window.catalogRequests.length >= 2 && catalogRequests[0] === '1'
        && catalogRequests.slice(1).every(value => value === null)
        && JSON.stringify([...document.querySelector('[data-chat-model-select]').options].map(option => option.value))
            === JSON.stringify(['', 'fixture', 'rapido', 'sem-esforco'])`)) throw Error('A abertura deve renovar o catálogo, consultar todas as páginas e manter os modelos visíveis em ordem.');
    await choose('[data-chat-model-select]', 'sem-esforco');
    if (!await evaluate("document.querySelector('[data-chat-effort-select]').options.length === 1")) throw Error('Um modelo sem esforços anunciados deve usar o padrão.');
    await choose('[data-chat-model-select]', 'rapido');
    if (!await evaluate(`[...document.querySelector('[data-chat-effort-select]').options].some(o => o.value === 'low')
        && ![...document.querySelector('[data-chat-effort-select]').options].some(o => o.value === 'high')`)) throw Error('O esforço não acompanhou a escolha do modelo.');
    await choose('[data-chat-effort-select]', 'low');
    await click('[data-chat-model-save]');
    await waitFor("!document.querySelector('[data-chat-model-dialog]').open", 'As escolhas não foram salvas.');
    await waitFor("document.querySelector('.chat-model-change')?.textContent.includes('fixture / medium → rapido / low')", 'A troca deve aparecer no histórico como cápsula.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("window.catalogRequests.at(-1) === '1' && document.querySelector('[data-chat-model-save]:enabled')", 'Reabrir o diálogo deve consultar o catálogo novamente.');
    await click('[data-chat-model-cancel]');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-activity-toggle]');
    await waitFor("document.querySelector('[data-chat-activity-toggle]').getAttribute('aria-checked') === 'true'", 'O acompanhamento de atividade não foi habilitado.');
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Primeira' && !document.querySelector('[data-chat-conversation-menu]').disabled", 'A thread não reabriu.');
    await click('[data-chat-conversation-menu]');
    if (!await evaluate("document.querySelector('[data-chat-activity-toggle]').getAttribute('aria-checked') === 'true'")) throw Error('A opção de atividade não persistiu.');
    await click('[data-chat-model-settings]');
    await waitFor("document.querySelector('[data-chat-model-select]').value === 'rapido' && document.querySelector('[data-chat-effort-select]').value === 'low'", 'As preferências não sobreviveram à recarga.');
    await waitFor("document.querySelectorAll('.chat-model-change').length === 1", 'A cápsula deve persistir sem duplicação após a recarga.');
"""


def test_composer_and_per_conversation_menu_on_mobile(tmp_path: Path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    gateway = gateway_for(tmp_path)
    install_model_catalog(gateway, monkeypatch)
    with closing(gateway.database):
        gateway.store.web_create(owner, "Segunda")
        first = gateway.store.web_create(owner, "Primeira")
        gateway.store.web_update_preferences(owner, first["id"], revision=first["revision"], pinned=True)
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, PREFERENCES_CHECK)
