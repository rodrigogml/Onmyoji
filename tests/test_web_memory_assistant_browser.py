"""Diálogo privado, propostas e administração exercitados em Chromium com o Gateway local."""

from uuid import uuid4

import pytest

from onmyoji_daemon.mcp.memory import assistant_model
from onmyoji_daemon.mcp.memory.store import MemoryStore
from tests.test_web_conversations_http import panel
from tests.test_web_learning import site
from tests.web_admin_http import new_browser, sign_in
from tests.web_chromium import run_browser_check


ACTIONS = r"""
    const el = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const click = selector => evaluate(el(selector) + '.click()');
    const fill = (selector, value) => evaluate(`(() => {
        const field = ${el(selector)};
        field.value = ${JSON.stringify(value)};
        field.dispatchEvent(new Event('input', {bubbles:true}));
    })()`);
    const resize = width => command('Emulation.setDeviceMetricsOverride', {width,height:820,deviceScaleFactor:1,mobile:false});
    const box = '.memory-assistant[open]';
    const text = box + ' textarea';
    const send = box + ' button[type=submit]';
    const transcript = el(box + ' .ma-timeline') + '?.textContent';
    const wait = (expression, detail) => waitFor(expression, detail).catch(async failure => {
        throw Error(failure.message + ' ' + await evaluate("document.querySelector('.memory-assistant[open]')?.textContent?.trim()?.slice(0, 800)"));
    });
    const message = async value => { await fill(text, value); await click(send); };
"""


DIALOGUE = ACTIONS + r"""
    await resize(320);
    await command('Page.navigate', {url:base + '/?section=conversas&conversation=__CONVERSATION__'});
    const source = '[data-chat-composer] [data-chat-input]';
    const learning = '[data-chat-learning-open]';
    await wait(`${el(learning)}?.checkVisibility() && ${el('[data-chat-title]')}.textContent === 'Teste de memória'`, 'Aprendizado indisponível.');
    await fill(source, 'Rascunho da conversa principal');
    await click(learning);
    const teach = '.chat-learning [data-mode="teach"]';
    await wait(`${el(teach)}?.disabled === false`, 'O menu não ficou disponível.');
    await click(teach);
    await wait(`${el(text)}?.readOnly === false && ${el(box + ' [data-scope]')}.textContent.includes('Cedro')`, 'Faltou o escopo do projeto.');
    await message('Sempre ordene relatórios por projeto.');
    const card = el(box + ' .ma-proposal');
    await wait(`${card}?.textContent.includes('Ordene os relatórios por projeto')`, 'Faltou a proposta.');
    if (!await evaluate(`getComputedStyle(${card}).backgroundColor === '__SURFACE__'`)) throw Error('O cartão não seguiu o tema.');
    for (const width of [320,375,768,1024,1440]) {
        await resize(width);
        await wait(`(() => {
            const panel = ${el(box)}, chat = document.querySelector('[data-chat]');
            const bounds = panel?.getBoundingClientRect();
            return bounds && bounds.width > 250 && bounds.left >= 0 && bounds.right <= window.innerWidth + 1
                && panel.scrollWidth <= panel.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth
                && panel.hasAttribute('data-docked') === (chat.clientWidth >= 1060);
        })()`, 'Painel cortado ou mal posicionado em ' + width);
    }
    await message('Na verdade, por cliente.');
    await wait(`${card}?.textContent.includes('Ordene os relatórios por cliente')`, 'O ajuste não criou outra proposta.');
    await evaluate(`(() => {
        navigator.mediaDevices.getUserMedia = async () => {
            const context = new AudioContext(), destination = context.createMediaStreamDestination();
            const tone = context.createOscillator();
            tone.connect(destination);
            tone.start();
            await context.resume();
            return destination.stream;
        };
        window.testConfirmations = [];
        const transport = window.fetch.bind(window);
        window.fetch = async (resource, options) => {
            const path = new URL(resource, location.href).pathname;
            if (path.endsWith('/draft-transcription/attachments')) return Response.json({text:'Pode salvar assim.'});
            if (options?.method === 'POST' && path.endsWith('/memory-sessions')) {
                const payload = JSON.parse(options.body);
                if (payload.text === 'Pode salvar assim.' && !payload.voice) {
                    testConfirmations.push(payload.client_id);
                    const reply = await transport(resource, options);
                    if (reply.ok && testConfirmations.length === 1) return new Response('{}', {status:503});
                    return reply;
                }
            }
            return transport(resource, options);
        };
    })()`);
    await command('Runtime.evaluate', {expression: el(box + ' [data-chat-record]') + '.click()', userGesture:true});
    const finish = box + ' [data-chat-recording-finish]';
    await wait(`!${el(finish)}.hidden`, 'Não iniciou a gravação.');
    await wait(`${el(box + ' [data-chat-recording-time]')}.textContent !== '0:00'`, 'Gravação breve demais.');
    await click(finish);
    await wait(`${el(text)}.value === 'Pode salvar assim.' && !${el(send)}.disabled`, 'Não transcreveu no rascunho.');
    await fill(text, 'Pode salvar assim!');
    await click(send);
    await wait(`${el(box + ' [role=alert]')}.textContent.includes('por escrito') && ${card}`, 'O áudio confirmou a proposta.');
    await fill(text, '');
    await message('Pode salvar assim.');
    const retry = box + ' [data-reload]';
    await wait(`!${el(retry)}.hidden && ${el(send)}.disabled`, 'Não ofereceu nova tentativa após perder a confirmação.');
    await click(retry);
    await wait(`${transcript}?.includes('Alteração salva') && !${card}`, 'O aceite pelo diálogo não gravou a proposta.');
    if (!await evaluate('testConfirmations.length === 2 && new Set(testConfirmations).size === 1')) {
        throw Error('O reenvio não preservou o identificador da confirmação.');
    }
    await click(box + ' [data-close]');
    await wait(`!${el(box)} && ${el(source)}.value === 'Rascunho da conversa principal'`, 'Perdeu o rascunho da conversa original.');
    const fromReply = '[data-chat-message] [aria-label="Ensinar a partir desta resposta"]';
    await wait(`${el(fromReply)}?.checkVisibility()`, 'Não há ação de aprendizado na resposta.');
    await click(fromReply);
    await click('.memory-picker [data-items] input:not(:checked)');
    await click('.memory-picker .primary-button:not(.secondary-button)');
    await wait(`${transcript}?.includes('trecho selecionado')`, 'Não importou o trecho selecionado.');
    await click(box + ' [data-close]');
    const rejected = '/memoria ensinar Minha senha é um exemplo fictício.';
    await fill(source, rejected);
    await click('[data-chat-send]');
    await wait(`${el(box + ' [role=alert]')}?.textContent.includes('sensíveis')`, 'Não explicou a recusa do pedido.');
    await click(box + ' [data-close]');
    if (!await evaluate(`${el(source)}.value === ${JSON.stringify(rejected)}`)) throw Error('A recusa apagou o comando.');
    await fill(source, '/memoria consultar relatórios');
    await click('[data-chat-send]');
    await wait(`${transcript}?.includes('orientação localizada') && !${card} && ${el(source)}.value === ''`, 'A consulta virou envio normal ou alteração.');
"""


@pytest.mark.parametrize("light", [False, True], ids=["dark", "light"])
def test_assistant_dialogue_preserves_chat_and_applies_only_latest_version(site, tmp_path, monkeypatch, light):
    gateway, owner, project, php = site
    if light:
        (tmp_path / "configs/web-ui/appearance.toml").write_text(
            'schema_version = 1\n[palette]\nbackground = "#fcfcfc"\nheader = "#f2f4f8"\nsidebar = "#f5f5f5"\n'
            'surface = "#ffffff"\nsurface_hover = "#e5e8ed"\nfield = "#ffffff"\ntext = "#111111"\n'
            'text_muted = "#303030"\nprimary = "#005670"\naccent = "#005698"\n', encoding="utf-8")
    conversation = gateway.store.web_create(owner, "Teste de memória", project_id=project)["id"]
    chat = "web:" + conversation
    gateway.store.web_submit(owner, conversation, uuid4().hex, "Liste os relatórios.")
    inbox = gateway.store.next_input(chat, 0)["id"]
    execution = gateway.store.reserve(chat, 0, inbox, 60)
    gateway.store.bind(execution, "p", "t", "turn")
    gateway.store.operation_result(gateway.store.operation(inbox, execution, "turn/start", None), "accepted")
    gateway.store.save_terminal_output(execution, "completed", "Relatórios por cliente.", "out", "text", False)

    calls = []

    def respond(*args):
        calls.append(True)
        order = "projeto" if len(calls) == 1 else "cliente"
        return {"reply": "Uma orientação localizada.", "lookup": "", "changes": [{
            "action": "create", "scope": "project", "target": "", "applies_when": "Quando listar relatórios.",
            "instruction": f"Ordene os relatórios por {order}.", "keywords": ["listar", "relatórios", order]}]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    gateway.learning.assistant.start()
    try:
        browser, cookies = new_browser()
        with panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            expected = "rgb(255, 255, 255)" if light else "rgb(18, 27, 42)"
            script = DIALOGUE.replace('__CONVERSATION__', conversation).replace('__SURFACE__', expected)
            run_browser_check(tmp_path, url, cookies, script, timeout=90)
        assert len(calls) == 3
        assert len(gateway.store.web_history(owner, conversation)["messages"]) == 2
        rule, = MemoryStore(tmp_path, project=project).list(10, 0)["instructions"]
        assert rule["instruction"] == "Ordene os relatórios por cliente."
        assert MemoryStore(tmp_path).list(10, 0)["total"] == 0
    finally:
        gateway.stop_event.set()
        gateway.learning.assistant.wake.set()


ADMIN = ACTIONS + r"""
    await resize(375);
    await command('Page.navigate', {url:base + '/?section=mcp-memory&tab=assistente'});
    const root = '#memory-panel-assistente';
    const start = root + ' [data-ma-open="teach"]';
    await wait(`${el(start)}?.disabled === false`, 'A aba Assistente não abriu.');
    await fill(root + ' select', '__PROJECT__');
    await click(start);
    await wait(`${el(text)}?.readOnly === false && ${el(box + ' [data-scope]')}.textContent.includes('Cedro')`, 'Projeto perdido.');
    await message('Sempre apresente os relatórios por ano.');
    await wait(`${el(box + ' .ma-proposal')}?.textContent.includes('Ordene os relatórios por ano')`, 'A proposta não apareceu.');
    await click(box + ' .ma-timeline .primary-button:not(.secondary-button)');
    await wait(`${transcript}?.includes('Alteração salva')`, 'O botão não confirmou a proposta.');
    await click(box + ' [data-close]');
    const saved = '#memory-sessions button';
    await wait(`${el(saved)}?.textContent.includes('relatórios por ano')`, 'Não listou a sessão.');
    await click(saved);
    await wait(`${transcript}?.includes('Alteração salva')`, 'Não retomou a sessão.');
    await evaluate('window.confirm = () => true');
    await click(box + ' [data-remove]');
    await wait(`${transcript}?.includes('ainda não tem conversas')`, 'O diálogo excluído ainda está listado.');
    await click(box + ' [data-close]');
    await click('#memory-tab-memorias');
    await wait(`${el('[data-memory-open]')}?.checkVisibility()`, 'Excluir o diálogo apagou a regra.');
    await click('[data-memory-open]');
    await wait(`${el('#memory-discuss')}?.checkVisibility()`, 'Não abriu o detalhe da regra.');
    await click('#memory-discuss');
    await wait(`${transcript}?.includes('Ordene os relatórios por ano')`, 'Não levou a regra para o agente.');
    await click(box + ' [data-close]');
    await click('#memory-tab-diagnostico');
    const simulate = '#memory-panel-diagnostico [data-ma-open="simulate"]';
    await wait(`${el(simulate)}?.disabled === false && ${el('#memory-assistant-metrics')}.textContent.includes('Aprovações')`,
        'O diagnóstico não exibiu a atividade.');
    await fill('#memory-panel-diagnostico select', '__PROJECT__');
    await click(simulate);
    await wait(`${el(text)}?.readOnly === false`, 'A simulação não abriu.');
    await message('Como organizaria os relatórios?');
    await wait(`${transcript}?.includes('Por ano') && !${el(box + ' .ma-proposal')}`, 'A simulação preparou uma gravação.');
    await click(box + ' [data-close]');
    await click('#memory-tab-configuracoes');
    await wait(`${el('#memory-agent-model')}?.disabled === false`, 'Não abriu as preferências.');
    await fill('#memory-agent-model', 'fixture');
    await fill('#memory-telegram-project', '__PROJECT__');
    await fill('#memory-telegram-owner', '4117');
    await click('#memory-agent-options button');
    await wait(`${el('#memory-agent-options [data-ma-status]')}.textContent.includes('salvas')`, 'Não salvou o vínculo e modelo.');
    if (!await evaluate('document.documentElement.scrollWidth <= innerWidth')) throw Error('Tela com rolagem horizontal.');
"""


def test_assistant_admin_resume_and_delete_dialogue_without_removing_rule(site, tmp_path, monkeypatch):
    gateway, _, project, php = site
    monkeypatch.setattr(gateway.contacts, "owners", lambda: {4117})

    def respond(*args):
        return {"reply": "Por ano.", "lookup": "", "changes": [{
            "action": "create", "scope": "project", "target": "", "applies_when": "Quando listar relatórios.",
            "instruction": "Ordene os relatórios por ano.", "keywords": ["listar", "relatórios", "ano"]}]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    gateway.learning.assistant.start()
    try:
        browser, cookies = new_browser()
        with panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, ADMIN.replace('__PROJECT__', project), timeout=90)
        assert MemoryStore(tmp_path, project=project).list(10, 0)["total"] == 1
    finally:
        gateway.stop_event.set()
        gateway.learning.assistant.wake.set()
