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
                if (payload.action === 'open' && payload.mode === 'search' && !window.failedOnce) {
                    window.failedOnce = true;
                    return new Response('{}', {status:503});
                }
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
    await wait(`${el('.memory-picker [data-items] input:not(:checked)')}?.checkVisibility()`, 'A mensagem anterior não apareceu.');
    await click('.memory-picker [data-items] input:not(:checked)');
    await click('.memory-picker .primary-button:not(.secondary-button)');
    await wait(`${transcript}?.includes('trecho selecionado')`, 'Não importou o trecho selecionado.');
    await click(box + ' [data-close]');
    const query = '/memoria consultar relatórios sobre senhas e permissões';
    await fill(source, query);
    await click('[data-chat-send]');
    await wait(`${el(retry)}?.hidden === false && ${el(box + ' [role=alert]')}.textContent`, 'Não explicou a falha ao abrir o diálogo.');
    if (!await evaluate(`${el(source)}.value === ${JSON.stringify(query)}`)) throw Error('A falha apagou o comando.');
    await click(retry);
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


CONVERSATION = ACTIONS + r"""
    const learning = '[data-chat-learning-open]';
    const menu = '.chat-learning[open]';
    const source = '[data-chat-composer] [data-chat-input]';
    const openMenu = async () => {
        await click(learning);
        await wait(`${el(menu + ' [data-analysis=full]')}?.disabled === false`, 'A análise da conversa não apareceu.');
    };
    const closeAssistant = async () => {
        await click(box + ' [data-close]');
        await wait(`!${el(box)} && !history.state?.memoryAssistant && ${el(learning)}?.disabled === false`,
            'Não voltou à conversa principal.');
    };
    await resize(375);
    await command('Page.navigate', {url:base + '/?section=conversas&conversation=__CONVERSATION__'});
    await wait(`${el(learning)}?.checkVisibility() && ${el('[data-chat-live-history]')}.textContent.includes('Conferência concluída.')`,
        'A conversa não carregou a última resposta.');
"""


ANALYSIS = CONVERSATION + r"""
    await fill(source, 'Rascunho durante a análise');
    await openMenu();
    for (const width of [320,768,1366]) {
        await resize(width);
        await wait(`(() => {
            const dialog = ${el(menu)};
            return dialog.scrollWidth <= dialog.clientWidth + 1 && dialog.getBoundingClientRect().right <= innerWidth + 1
                && dialog.getBoundingClientRect().left >= 0 && document.documentElement.scrollWidth <= innerWidth;
        })()`, 'Menu de aprendizado cortado em ' + width);
    }
    await click(menu + ' [data-analysis=full]');
    const card = el(box + ' .ma-proposal');
    await wait(`${card}?.textContent.includes('Agrupe os relatórios por projeto.')`, 'A análise completa não iniciou sozinha.');
    await wait(`${el(box + ' [data-analysis-context]')}?.textContent.includes('52')`, 'O diálogo não informou o tamanho do contexto.');
    if (await evaluate(`${el(box)}.textContent.includes('Dados sensíveis ocultados')`)) {
        throw Error('A análise marcou dados da conversa como ocultos.');
    }
    await closeAssistant();
    if (!await evaluate(`${el(source)}.value === 'Rascunho durante a análise'`)) throw Error('A análise apagou o rascunho.');
    await openMenu();
    await wait(`${el(menu + ' [data-continue]')}?.checkVisibility() && !${el(menu + ' [data-continue]')}.disabled`,
        'Não ofereceu retomar a análise da conversa.');
    await click(menu + ' [data-continue]');
    await wait(`${card}?.textContent.includes('Agrupe os relatórios por projeto.')`, 'A proposta da análise não foi retomada.');
    const correction = 'Agrupe por cliente e encaminhe o original para financeiro+cedro@example.org.';
    await message(correction);
    await wait(`${card}?.textContent.includes('Agrupe os relatórios por cliente. Encaminhe o original para financeiro+cedro@example.org.')`,
        'Não preservou o endereço na proposta corrigida.');
    if (!await evaluate(`${transcript}.includes(${JSON.stringify(correction)}) &&
        ${transcript}.includes('A proposta indica o destino financeiro+cedro@example.org.')`)) {
        throw Error('O endereço foi alterado no diálogo.');
    }
    await click(box + ' [data-approve]');
    await wait(`${transcript}?.includes('Alteração salva')`, 'Não confirmou a gravação.');
    await closeAssistant();
    await fill(source, 'Acrescente os totais do período.');
    await click('[data-chat-send]');
    await wait(`${el(source)}.value === '' && !${el(learning)}.disabled`, 'O novo envio não foi confirmado.');
    await command('Page.reload');
    await wait(`${el(learning)}?.checkVisibility() && ${el('[data-chat-live-history]')}.textContent.includes('Totais calculados.')`,
        'A conversa não recuperou o novo turno.');
    await openMenu();
    const since = menu + ' [data-analysis=since]';
    await wait(`${el(since)}?.disabled === false`, 'A análise incremental não ficou disponível para as novas mensagens.');
    await click(since);
    await wait(`${transcript}?.includes('Analisei os totais.')`, 'Não analisou as mensagens novas.');
"""


SELECTION = CONVERSATION + r"""
    const fromMessage = '[data-chat-live-history] [aria-label="Ensinar a partir desta mensagem"]';
    const fromReply = '[data-chat-live-history] [aria-label="Ensinar a partir desta resposta"]';
    if (!await evaluate(`(() => {
        const icon = button => button.querySelector('svg')?.innerHTML;
        const memory = icon(${el(learning)});
        return memory && memory !== icon(${el('[data-chat-model-open]')})
            && icon(${el(fromReply)}) === memory && icon(${el(fromMessage)}) === memory;
    })()`)) throw Error('As mensagens não usam o ícone de memória separado do ícone do modelo.');
    await evaluate(`Array.from(document.querySelectorAll('${fromMessage}')).at(-1).click()`);
    const picker = '.memory-picker[open]';
    const checked = picker + ' [data-items] input:checked';
    await wait(`${el(checked)}?.closest('label').textContent.includes('financeiro+cedro@example.org')`,
        'A seleção não preservou a mensagem de origem e seu endereço.');
    await click(picker + ' .primary-button:not(.secondary-button)');
    await wait(`${transcript}?.includes('trecho selecionado') && !${el(box + ' [role=alert]')}.textContent`,
        'Referências a senhas e permissões bloquearam o ensino a partir da mensagem.');
    await message('Como tratar os campos de senha nos relatórios?');
    await wait(`${transcript}?.includes('Evite reproduzir os valores.')`, 'Não foi possível discutir o trecho selecionado.');
    await closeAssistant();
    await openMenu();
    await click(menu + ' [data-analysis=selection]');
    const items = picker + ' [data-items] input';
    const count = selector => 'document.querySelectorAll(' + JSON.stringify(selector) + ').length';
    await wait(`${count(items)} === 50`, 'Não carregou a primeira página de mensagens.');
    await evaluate(`Array.from(document.querySelectorAll('${items}')).at(-1).click()`);
    await click(picker + ' [data-older]');
    await wait(`${count(items)} === 52 && ${count(checked)} === 1`, 'O seletor perdeu a seleção ao buscar mensagens antigas.');
    await click(picker + ' [data-toggle-all]');
    if (!await evaluate(`${count(checked)} === 52 && !${el(picker + ' [data-analyze-selection]')}.disabled`)) {
        throw Error('A seleção manual não admite todo o histórico carregado.');
    }
    await click(picker + ' [data-toggle-all]');
    await click(items);
    await evaluate(`Array.from(document.querySelectorAll('${items}')).at(-1).click()`);
    await click(picker + ' [data-analyze-selection]');
    await wait(`${transcript}?.includes('Dois trechos analisados.')`, 'A análise do trecho não partiu da seleção.');
"""


def complete_turn(gateway, chat, reply):
    store = gateway.store
    inbox = store.next_input(chat, 0)["id"]
    execution = store.reserve(chat, 0, inbox, 60)
    store.bind(execution, "p", "t", uuid4().hex)
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", reply, uuid4().hex, "text", False)


@pytest.fixture
def conversation_analysis(site, tmp_path, monkeypatch):
    gateway, owner, project, php = site
    conversation = gateway.store.web_create(owner, "Relatórios", project_id=project)["id"]
    for index in range(1, 27):
        question, reply = f"Confira o relatório {index}.", f"Relatório {index} conferido."
        if index == 26:
            question = ("Explique os campos de senhas e permissões nos relatórios. Indique ações proibidas sem autorização. "
                        "Envie para financeiro+cedro@example.org.")
            reply = "Conferência concluída."
        gateway.store.web_submit(owner, conversation, uuid4().hex, question)
        complete_turn(gateway, "web:" + conversation, reply)

    def run(script):
        browser, cookies = new_browser()
        with panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script.replace('__CONVERSATION__', conversation), timeout=90)

    gateway.learning.assistant.start()
    try:
        yield run, gateway, project
    finally:
        gateway.stop_event.set()
        gateway.learning.assistant.wake.set()


def test_full_analysis_resume_refine_approve_and_analyze_only_new_messages(conversation_analysis, tmp_path, monkeypatch):
    run, gateway, project = conversation_analysis
    calls = []

    def respond(_gateway, payload, _model):
        calls.append(payload)
        if len(calls) == 3:
            return {"reply": "Analisei os totais.", "lookup": "", "changes": []}
        if len(calls) == 1:
            reply, instruction = "Confira a proposta.", "Agrupe os relatórios por projeto."
        else:
            reply = "A proposta indica o destino financeiro+cedro@example.org."
            instruction = "Agrupe os relatórios por cliente. Encaminhe o original para financeiro+cedro@example.org."
        return {"reply": reply, "lookup": "", "changes": [{
            "action": "create", "scope": "project", "target": "", "applies_when": "Quando listar relatórios.",
            "instruction": instruction, "keywords": ["listar", "relatórios", "encaminhar"]}]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    monkeypatch.setattr(gateway, "_wake_worker", lambda chat: complete_turn(gateway, chat, "Totais calculados."))
    run(ANALYSIS)
    full, correction, delta = calls
    assert len(full["context"]) == 52
    assert full["context"][0]["text"] == "Confira o relatório 1."
    assert full["context"][-2]["text"].endswith("Envie para financeiro+cedro@example.org.")
    assert full["context"][-1]["text"] == "Conferência concluída."
    assert "redacted" not in full["analysis"]
    assert correction["context"] == full["context"]
    assert correction["dialogue"][-1]["text"] == "Agrupe por cliente e encaminhe o original para financeiro+cedro@example.org."
    assert correction["proposals"][0]["instruction"] == "Agrupe os relatórios por projeto."
    assert [m["text"] for m in delta["context"]] == ["Acrescente os totais do período.", "Totais calculados."]
    rule, = MemoryStore(tmp_path, project=project).list(10, 0)["instructions"]
    assert rule["instruction"] == "Agrupe os relatórios por cliente. Encaminhe o original para financeiro+cedro@example.org."
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 0


def test_mobile_memory_icon_and_selection_across_history_pages(conversation_analysis, monkeypatch):
    run, _, _ = conversation_analysis
    calls = []

    def respond(_gateway, payload, _model):
        calls.append(payload["context"])
        reply = "Evite reproduzir os valores." if len(calls) == 1 else "Dois trechos analisados."
        return {"reply": reply, "lookup": "", "changes": []}

    monkeypatch.setattr(assistant_model, "respond", respond)
    run(SELECTION)
    selected, pages = calls
    assert len(selected) == 1
    assert "senhas e permissões" in selected[0]["text"]
    assert "financeiro+cedro@example.org" in selected[0]["text"]
    assert [m["text"] for m in pages] == ["Confira o relatório 1.", "Conferência concluída."]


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
