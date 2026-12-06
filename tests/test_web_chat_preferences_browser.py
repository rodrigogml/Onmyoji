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
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const portalFetch = window.fetch.bind(window);
        window.preferenceWrites = [];
        window.fetch = (resource, options) => {
            if (options?.method === 'PATCH' && new URL(resource, location.href).pathname.startsWith('/api/conversations/')) {
                window.preferenceWrites.push(JSON.parse(options.body));
            }
            return portalFetch(resource, options);
        };
    })()`});
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile:false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Primeira' && !document.querySelector('[data-chat-input]').disabled", 'O chat não abriu.');
    for (const width of [320, 1440]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        if (!await evaluate(`(() => {
            const rect = selector => document.querySelector(selector).getBoundingClientRect();
            const goal = rect('[data-chat-goal-open]'), model = rect('[data-chat-model-open]');
            const attach = rect('[data-chat-attach]'), mic = rect('[data-chat-record]'), send = rect('[data-chat-send]');
            const row = rect('.chat-compose-row');
            return goal.right <= model.left && model.right <= attach.left && attach.right <= mic.left
                && mic.right <= send.left && Math.abs(send.right - row.right) < 2
                && [model, attach, mic, send].every(item => Math.abs(item.top + item.height / 2 - goal.top - goal.height / 2) < 2)
                && document.documentElement.scrollWidth <= innerWidth
                && document.querySelector('[data-chat-model-open] svg').innerHTML === document.querySelector('[data-chat-model-settings] svg').innerHTML;
        })()`)) throw Error('Os atalhos devem caber na linha: meta e modelo à esquerda; anexos, microfone e enviar à direita.');
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile: false});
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
    const deletionVisibility = await evaluate(`(() => {
        const menu = document.querySelector('[data-chat-menu]');
        const remove = menu.querySelector('[data-chat-delete]');
        const archive = menu.querySelector('[data-chat-archive]');
        const bounds = menu.getBoundingClientRect(), rect = remove.getBoundingClientRect();
        const visible = [...menu.querySelectorAll('[role=menuitem]:not([hidden])')];
        return { belowArchive: visible[visible.indexOf(archive) + 1] === remove,
            visible: rect.top >= bounds.top && rect.bottom <= bounds.bottom && rect.bottom <= innerHeight,
            menuHeight: bounds.height, deleteBottom: rect.bottom, menuBottom: bounds.bottom };
    })()`);
    if (!deletionVisibility.belowArchive || !deletionVisibility.visible) {
        throw Error('Excluir deve aparecer abaixo de Arquivar sem ficar escondido: ' + JSON.stringify(deletionVisibility));
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 400, deviceScaleFactor: 1, mobile: false});
    await waitFor("document.querySelector('[data-chat-menu]:not([hidden])')?.getBoundingClientRect().bottom <= innerHeight - 7", 'O menu não acompanhou a redução da janela.');
    await evaluate("document.querySelector('[data-chat-delete]').scrollIntoView({block: 'nearest'})");
    const deletePoint = await evaluate(`(() => {
        const button = document.querySelector('[data-chat-delete]'), rect = button.getBoundingClientRect();
        const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
        return { x, y, reachable: button.contains(document.elementFromPoint(x, y)) };
    })()`);
    if (!deletePoint.reachable) throw Error('Excluir não ficou acessível ao rolar o menu em janela baixa.');
    for (const type of ['mousePressed', 'mouseReleased']) {
        await command('Input.dispatchMouseEvent', {type, x: deletePoint.x, y: deletePoint.y, button: 'left', clickCount: 1});
    }
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog][open]') && document.querySelector('[data-chat-lifecycle-title]').textContent === 'Excluir conversa?'", 'Excluir não abriu a confirmação.');
    await click('[data-chat-lifecycle-cancel]');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile: false});
    await click('[data-chat-conversation-menu]');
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
    if (!await evaluate(`(() => {
        const menu = document.querySelector('[data-chat-menu]');
        return menu.querySelector('[data-chat-model-settings]').textContent.trim() === 'Modelo'
            && menu.querySelector('[data-chat-customize-settings]').textContent.trim() === 'Personalizar conversa'
            && !menu.textContent.includes('Mostrar comentários do agente');
    })()`)) throw Error('O menu deve ter entradas para Modelo e Personalizar conversa, com comentários na personalização.');
    await click('[data-chat-customize-settings]');
    if (!await evaluate(`(() => {
        const dialog = document.querySelector('[data-chat-customize-dialog]');
        return dialog.open && dialog.querySelectorAll('select').length === 3
            && !dialog.querySelector('[data-chat-model-select]')
            && catalogRequests.length === 0;
    })()`)) throw Error('Personalizar deve abrir apenas os controles de atividade sem consultar modelos.');
    await choose('[data-chat-comments-select]', 'true');
    await choose('[data-chat-summary-select]', 'concise');
    await click('[data-chat-customize-save]');
    await waitFor("!document.querySelector('[data-chat-customize-dialog]').open", 'A personalização não foi salva.');
    if (!await evaluate(`preferenceWrites.length === 1 && preferenceWrites[0].show_activity === true
        && preferenceWrites[0].reasoning_summary === 'concise'
        && !['model', 'reasoning_effort', 'service_tier'].some(key => key in preferenceWrites[0])`)) {
        throw Error('Personalizar deve salvar apenas as preferências de atividade.');
    }
    await evaluate('preferenceWrites.length = 0');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("document.querySelector('[data-chat-model-loading]:not([hidden])') && document.querySelector('[data-chat-model-select]').disabled", 'A consulta precisa aparecer dentro do diálogo.');
    await waitFor("document.querySelector('[data-chat-model-dialog]').open && [...document.querySelector('[data-chat-model-select]').options].some(o => o.value === 'rapido')", 'O diálogo não carregou o catálogo.');
    if (!await evaluate(`(() => {
        const dialog = document.querySelector('[data-chat-model-dialog]');
        return dialog.querySelector('h2').textContent === 'Modelo'
            && dialog.querySelectorAll('select').length === 3
            && !dialog.querySelector('[data-chat-comments-select]');
    })()`)) throw Error('Modelo deve conter apenas modelo, esforço e velocidade.');
    if (!await evaluate(`window.catalogRequests.length >= 2 && catalogRequests[0] === '1'
        && catalogRequests.slice(1).every(value => value === null)
        && JSON.stringify([...document.querySelector('[data-chat-model-select]').options].map(option => option.value))
            === JSON.stringify(['', 'fixture', 'rapido', 'sem-esforco'])`)) throw Error('A abertura deve renovar o catálogo, consultar todas as páginas e manter os modelos visíveis em ordem.');
    if (!await evaluate(`(() => {
        const speed = document.querySelector('[data-chat-speed-select]');
        const options = [...speed.options].map(option => [option.value, option.textContent]);
        return !speed.disabled && speed.value === '' && JSON.stringify(options) === JSON.stringify([
            ['', 'Herdar padrão (Rápida)'], ['default', 'Padrão'], ['standard', 'Normal'], ['fast', 'Rápida'],
        ]);
    })()`)) throw Error('A conversa deve mostrar a velocidade herdada e as velocidades anunciadas pelo modelo.');
    await choose('[data-chat-speed-select]', 'standard');
    await choose('[data-chat-model-select]', 'sem-esforco');
    if (!await evaluate("document.querySelector('[data-chat-effort-select]').options.length === 1")) throw Error('Um modelo sem esforços anunciados deve usar o padrão.');
    if (!await evaluate(`(() => {
        const speed = document.querySelector('[data-chat-speed-select]');
        return speed.disabled && speed.value === '' && [...speed.options].every(option => !['fast', 'standard'].includes(option.value));
    })()`)) throw Error('Trocar para um modelo sem velocidades deve descartar a escolha incompatível.');
    await choose('[data-chat-model-select]', 'rapido');
    if (!await evaluate(`[...document.querySelector('[data-chat-effort-select]').options].some(o => o.value === 'low')
        && ![...document.querySelector('[data-chat-effort-select]').options].some(o => o.value === 'high')`)) throw Error('O esforço não acompanhou a escolha do modelo.');
    await choose('[data-chat-effort-select]', 'low');
    await click('[data-chat-model-save]');
    await waitFor("!document.querySelector('[data-chat-model-dialog]').open", 'As escolhas não foram salvas.');
    if (!await evaluate("preferenceWrites.length === 1 && preferenceWrites[0].service_tier === null && !['show_activity', 'reasoning_summary', 'show_execution'].some(key => key in preferenceWrites[0])")) {
        throw Error('O ajuste incompatível deve voltar à herança no pedido de gravação.');
    }
    await waitFor(`(() => {
        const history = document.querySelector('.chat-model-change')?.textContent ?? '';
        const [previous, selected] = history.split(' → ');
        return previous.includes('fixture / medium') && selected?.includes('rapido / low');
    })()`, 'A troca deve aparecer no histórico como cápsula.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("window.catalogRequests.at(-1) === '1' && document.querySelector('[data-chat-model-save]:enabled')", 'Reabrir o diálogo deve consultar o catálogo novamente.');
    await click('[data-chat-model-cancel]');
    await evaluate("document.querySelector('[data-chat-model-open]').focus()");
    await click('[data-chat-model-open]');
    await waitFor("document.querySelector('[data-chat-model-dialog]').open && document.querySelector('[data-chat-model-save]:enabled')", 'O atalho deve abrir as mesmas preferências de modelo.');
    await click('[data-chat-model-cancel]');
    await waitFor("document.activeElement.matches('[data-chat-model-open]')", 'Fechar o diálogo deve devolver o foco ao atalho.');
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Primeira' && !document.querySelector('[data-chat-conversation-menu]').disabled", 'A thread não reabriu.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-customize-settings]');
    if (!await evaluate(`document.querySelector('[data-chat-customize-dialog]').open
        && document.querySelector('[data-chat-comments-select]').value === 'true'
        && document.querySelector('[data-chat-summary-select]').value === 'concise'`)) {
        throw Error('As preferências de comentários e raciocínio não persistiram.');
    }
    await click('[data-chat-customize-cancel]');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("document.querySelector('[data-chat-model-select]').value === 'rapido' && document.querySelector('[data-chat-effort-select]').value === 'low'", 'As preferências não sobreviveram à recarga.');
    await waitFor("document.querySelectorAll('.chat-model-change').length === 1", 'A cápsula deve persistir sem duplicação após a recarga.');
    await waitFor("!document.querySelector('[data-chat-model-loading]:not([hidden])')", 'O catálogo não concluiu a leitura.');
    await choose('[data-chat-model-select]', 'fixture');
    await choose('[data-chat-speed-select]', 'fast');
    await click('[data-chat-model-save]');
    await waitFor("!document.querySelector('[data-chat-model-dialog]').open && preferenceWrites[0]?.service_tier === 'fast'",
        'A gravação precisa enviar a velocidade rápida anunciada.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("document.querySelector('[data-chat-speed-select]:enabled')?.value === 'fast'", 'A velocidade explícita não reapareceu.');
    await choose('[data-chat-speed-select]', 'default');
    await click('[data-chat-model-save]');
    await waitFor("!document.querySelector('[data-chat-model-dialog]').open && preferenceWrites[1]?.service_tier === 'default'",
        'Selecionar Padrão precisa substituir explicitamente o Fast da instância.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-model-settings]');
    await waitFor("document.querySelector('[data-chat-speed-select]:enabled')?.value === 'default'", 'A escolha explícita Padrão não reapareceu.');
    await choose('[data-chat-speed-select]', '');
    await click('[data-chat-model-save]');
    await waitFor("!document.querySelector('[data-chat-model-dialog]').open && preferenceWrites[2]?.service_tier === null",
        'Voltar a herdar precisa limpar a velocidade explícita.');
    await click('[data-chat-show=threads]');
    await click('[data-chat-new]');
    await waitFor("document.querySelector('[data-chat-model-open]:enabled') && document.querySelector('[data-chat-conversation-menu]:disabled')",
        'O atalho de modelo deve estar disponível no rascunho da conversa.');
    await click('[data-chat-model-open]');
    await waitFor("document.querySelector('[data-chat-model-dialog][open] [data-chat-model-select]:enabled')",
        'O catálogo deve carregar antes da primeira mensagem.');
    await choose('[data-chat-model-select]', 'rapido');
    await choose('[data-chat-effort-select]', 'low');
    await click('[data-chat-model-save]');
    await waitFor("!document.querySelector('[data-chat-model-dialog]').open", 'A escolha do rascunho deve ser salva.');
    await evaluate(`(() => {
        const fetchChat = window.fetch.bind(window);
        window.fetch = async (url, options) => {
            const response = await fetchChat(url, options);
            if (options?.method === 'POST' && new URL(url, location.href).pathname === '/api/conversations') {
                window.creationResponse = {status: response.status, body: await response.clone().json(), sent: JSON.parse(options.body)};
            }
            return response;
        };
        const input = document.querySelector('[data-chat-input]');
        input.value = 'Primeira mensagem com modelo escolhido';
        input.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await click('[data-chat-send]');
    await waitFor("Boolean(window.creationResponse)", 'O primeiro envio deve criar a conversa.');
    const created = await evaluate("creationResponse.body.conversation");
    if (created?.model !== 'rapido' || created.reasoning_effort !== 'low') {
        throw Error('A conversa deve ser criada com as preferências escolhidas antes do envio: ' +
            JSON.stringify(await evaluate("({status: creationResponse.status, error: creationResponse.body.error?.code, sent: creationResponse.sent})")));
    }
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
    gateway.apply_codex_defaults("fixture", "medium", "fast")
    catalog_client = gateway._app_client()
    catalog_client.process_epoch = None
    model_list = catalog_client.request

    def model_list_with_speeds(method, params, **kwargs):
        if method == "account/read":
            return {"account": None}
        if method == "account/rateLimits/read":
            return {}
        catalog = model_list(method, params, **kwargs)
        for model in catalog["data"]:
            if model["model"] == "fixture":
                model["serviceTiers"] = [{"id": "standard", "name": "Normal"}, {"id": "fast", "name": "Rápida"}]
        return catalog

    monkeypatch.setattr(catalog_client, "request", model_list_with_speeds)
    monkeypatch.setattr(gateway, "_app_client", lambda: catalog_client)
    with closing(gateway.database):
        gateway.store.web_create(owner, "Segunda")
        first = gateway.store.web_create(owner, "Primeira")
        gateway.store.web_update_preferences(owner, first["id"], revision=first["revision"], pinned=True)
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, PREFERENCES_CHECK)
