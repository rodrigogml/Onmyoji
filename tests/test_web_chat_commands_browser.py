"""Exercita os comandos no compositor autenticado em uma tela estreita."""
from contextlib import closing
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


COMMAND_CHECK = r"""
    const node = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const click = selector => evaluate(node(selector) + '.click()');
    const input = '[data-chat-input]';
    const goal = node('[data-chat-goal-panel]');
    const goalText = node('[data-chat-goal-input]');
    const goalStatus = node('[data-chat-goal-status]');
    const confirm = node('[data-chat-goal-confirm-submit]');
    const enter = '[data-chat-send]';
    const setText = (selector, text, caret = text.length) => evaluate(`(() => {
        const field = ${node(selector)};
        field.focus();
        field.value = ${JSON.stringify(text)};
        field.setSelectionRange(${caret}, ${caret});
        field.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 620, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`${node('[data-chat-title]')}?.textContent === 'Revisão de juros' && !${node(input)}.disabled`,
        'O compositor não abriu a conversa do teste.');

    const suggestions = node('[data-chat-skill-panel]');
    const slashOptions = 'document.querySelectorAll("[data-chat-command-option]")';
    const key = (name, code) => command('Input.dispatchKeyEvent', {type: 'keyDown', key: name, windowsVirtualKeyCode: code});
    const mainOption = `${slashOptions}.length === 1 && ${slashOptions}[0].querySelector('strong').textContent === '/goal'`;
    await setText(input, '/');
    await waitFor(`!${suggestions}.hidden && ${mainOption}`, 'Digitar / deve mostrar só o comando principal.');
    if (!await evaluate(`${suggestions}.getBoundingClientRect().width <= innerWidth`)) throw Error('O menu excedeu a largura do celular.');
    await key('Escape', 27);
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/' && document.activeElement === ${node(input)}`,
        'Fechar o menu deve preservar o rascunho e o foco.');
    await setText(input, '/go');
    await waitFor(`${slashOptions}.length === 1`, 'O prefixo deve oferecer o comando principal.');
    await key('ArrowDown', 40);
    await key('Enter', 13);
    const submenu = `${slashOptions}.length === 5 && [...${slashOptions}].map(option => option.querySelector('strong').textContent).join('|')
        === '/goal [meta]|/goal edit|/goal pause|/goal resume|/goal clear'`;
    await waitFor(`${submenu} && ${node(input)}.value === '/goal ' && !${node(input)}.hasAttribute('aria-activedescendant') && ${goal}.hidden`,
        'Selecionar o comando com Enter deve abrir seus parâmetros sem enviar.');
    await setText(input, '/goal  ', '/goal'.length);
    await waitFor(`${mainOption}`, 'O menu deve permanecer no comando enquanto o cursor estiver antes do espaço.');
    await key('Enter', 13);
    await waitFor(`${submenu} && ${node(input)}.value === '/goal  ' && ${node(input)}.selectionStart === ${node(input)}.value.length`,
        'Confirmar deve avançar pelos espaços existentes e abrir os parâmetros.');
    await setText(input, '/goal');
    await waitFor(`${mainOption}`, 'Digitar apenas o nome completo deve manter o menu principal.');
    await command('Input.insertText', {text: 'x'});
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/goalx'`, 'Acrescentar letras deve continuar a busca por comandos.');
    await setText(input, '/goal');
    await command('Input.insertText', {text: ' '});
    await waitFor(`${submenu}`, 'O espaço após o comando deve abrir o submenu.');
    await key('ArrowDown', 40);
    await key('Enter', 13);
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/goal '
        && ${node(input)}.selectionStart === ${node(input)}.value.length && ${goal}.hidden`,
        'A opção de meta deve deixar o cursor pronto para escrever o objetivo.');
    await setText(input, '/goal Re');
    if (!await evaluate(`${suggestions}.hidden`)) throw Error('O submenu voltou enquanto o usuário escrevia o objetivo.');
    await setText(input, '/goal');
    await waitFor(`${mainOption}`, 'Apagar o separador deve voltar ao menu principal.');
    await setText(input, '/goal pa');
    await waitFor(`${slashOptions}.length === 1 && ${slashOptions}[0].textContent.includes('/goal pause')`, 'O menu não filtrou a ação.');
    await key('ArrowDown', 40);
    await key('Enter', 13);
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/goal pause' && ${goal}.hidden`,
        'Selecionar com o teclado deve preencher o rascunho sem enviar o comando.');
    await setText(input, '/go Validar juros', '/go'.length);
    await waitFor(`${slashOptions}.length === 1 && ${slashOptions}[0].querySelector('strong').textContent === '/goal'`,
        'Completar o comando deve preservar o objetivo já digitado.');
    const position = await evaluate(`(() => {
        const rect = ${slashOptions}[0].getBoundingClientRect();
        return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
    })()`);
    await command('Input.dispatchMouseEvent', {type: 'mousePressed', ...position, button: 'left', clickCount: 1});
    await command('Input.dispatchMouseEvent', {type: 'mouseReleased', ...position, button: 'left', clickCount: 1});
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/goal Validar juros' && document.activeElement === ${node(input)}`,
        'Selecionar com o ponteiro deve completar somente o comando.');
    await setText(input, 'Abra /docs/guia');
    if (!await evaluate(`${suggestions}.hidden`)) throw Error('Uma barra no meio do texto abriu o menu.');

    await setText(input, 'Confira $revi hoje', 'Confira $revi'.length);
    await waitFor(`${node('[data-chat-skill-option]')}?.textContent.includes('revisao')`, 'As skills do Codex não apareceram ao digitar $.');
    await click('[data-chat-skill-option]');
    await waitFor(`${node(input)}.value === 'Confira $revisao hoje' && document.activeElement === ${node(input)}`,
        'A seleção deve completar a menção no cursor e preservar o restante do rascunho.');
    await click(enter);
    await waitFor("document.querySelector('.chat-message-user')?.textContent.includes('Confira $revisao hoje')", 'O envio da skill não chegou ao histórico.');

    await setText(input, 'Rascunho preservado');
    await click('[data-chat-goal-open]');
    await waitFor(`!${goal}.hidden && !${node('[data-chat-goal-form]')}.hidden`, 'O botão Meta não abriu o editor.');
    if (!await evaluate(`${goal}.getBoundingClientRect().width <= innerWidth && document.documentElement.scrollWidth <= innerWidth`)) {
        throw Error('O popover ultrapassou a largura do celular.');
    }
    await click('[data-chat-goal-close]');
    if (!await evaluate(`${node(input)}.value === 'Rascunho preservado'`)) throw Error('O editor alterou o rascunho do chat.');

    await setText(input, '/goal Validar juros e vencimento');
    await click(enter);
    await waitFor(`${confirm}.getClientRects().length && !${confirm}.disabled`, 'O comando de meta não ofereceu a confirmação.');
    await click('[data-chat-goal-confirm-submit]');
    await waitFor(`${goalStatus}.textContent === 'Ativa' && ${goalText}.value === 'Validar juros e vencimento' && !${node(input)}.value`,
        'A meta não foi confirmada no mesmo popover.');
    await waitFor("document.querySelector('[data-chat-goal-open]').dataset.chatGoalActive === 'true'", 'A meta ativa não ligou o fundo do botão.');
    await evaluate(`(() => {
        const button = document.querySelector('[data-chat-goal-open]');
        window.goalActiveBackground = getComputedStyle(button).backgroundColor;
        window.goalOpenBorder = getComputedStyle(button).borderColor;
        document.querySelector('[data-chat-goal-close]').click();
    })()`);
    if (!await evaluate(`(() => {
        const button = document.querySelector('[data-chat-goal-open]');
        return button.dataset.chatGoalActive === 'true' && button.getAttribute('aria-expanded') === 'false'
            && getComputedStyle(button).backgroundColor === goalActiveBackground
            && getComputedStyle(button).borderColor !== goalOpenBorder;
    })()`)) throw Error('Meta ativa e painel aberto precisam de destaques independentes.');
    await click('[data-chat-goal-open]');
    await click('[data-chat-goal-action=pause]');
    await waitFor(`${goalStatus}.textContent === 'Pausada' && ${node('[data-chat-goal-action=resume]')}.getClientRects().length`,
        'Pausar deve apresentar o controle Retomar.');
    if (!await evaluate("document.querySelector('[data-chat-goal-open]').dataset.chatGoalActive === 'false' && document.querySelector('[data-chat-goal-open]').getAttribute('aria-expanded') === 'true'")) throw Error('Pausar deve desligar somente a indicação de meta ativa.');
    await click('[data-chat-goal-action=resume]');
    await waitFor(`${goalStatus}.textContent === 'Ativa'`, 'A meta não retomou.');
    await waitFor(`${node('[data-chat-goal-input]')}.value === 'Validar juros e vencimento'`, 'O editor não trouxe o objetivo atual.');
    await setText('[data-chat-goal-input]', 'Validar juros e testar o atraso');
    await click('[data-chat-goal-save]');
    await waitFor(`${confirm}.getClientRects().length && !${confirm}.disabled`, 'Editar deve permitir revisar o objetivo antes de enviá-lo.');
    await click('[data-chat-goal-confirm-submit]');
    await waitFor(`${goalText}.value === 'Validar juros e testar o atraso' && ${node('[data-chat-goal-confirm]')}.hidden
        && !${node('[data-chat-goal-save]')}.disabled`, 'A edição não atualizou o objetivo.');
    await click('[data-chat-goal-action=clear]');
    await waitFor(`${confirm}.getClientRects().length && ${goalText}.value === 'Validar juros e testar o atraso'`, 'Remover deve pedir confirmação.');
    await click('[data-chat-goal-confirm-submit]');
    await waitFor(`!${node('[data-chat-goal-form]')}.hidden && !${goalText}.value`, 'O editor não refletiu a remoção.');
    if (await evaluate("document.querySelector('[data-chat-goal-open]').dataset.chatGoalActive !== 'false'")) throw Error('Remover deve desligar a indicação de meta ativa.');
    if (!await evaluate("document.querySelectorAll('.chat-message-user').length === 1")) throw Error('Um comando de meta foi enviado como mensagem comum.');
"""


PREFETCH_CHECK = r"""
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        window.goalReads = [];
        window.historyReceived = false;
        window.releaseGoalRefresh = null;
        window.fetch = async (resource, options) => {
            const url = new URL(resource, location.href);
            if (url.searchParams.get('goal') === '1') {
                goalReads.push({priority:options.priority, historyReceived, panelOpen:!document.querySelector('[data-chat-goal-panel]').hidden});
                if (goalReads.length > 1) await new Promise(resolve => { window.releaseGoalRefresh = resolve; });
            }
            const response = await originalFetch(resource, options);
            if (url.pathname.endsWith('/messages') && url.searchParams.get('goal') !== '1' && (!options.method || options.method === 'GET')) historyReceived = true;
            return response;
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor("goalReads.length === 1", 'A meta não foi consultada automaticamente.');
    if (!await evaluate("goalReads[0].priority === 'low' && goalReads[0].historyReceived && !goalReads[0].panelOpen")) {
        throw Error('O pré-carregamento deve ocorrer depois do histórico, com baixa prioridade e popover fechado.');
    }
    // Abre durante a consulta; a consulta interativa deve compartilhar a requisição em andamento.
    await evaluate("document.querySelector('[data-chat-goal-open]').click()");
    await waitFor("document.querySelector('[data-chat-goal-input]').value === 'Meta pré-carregada'", 'A meta automática não chegou ao editor.');
    await evaluate("document.querySelector('[data-chat-goal-close]').click()");
    await evaluate("document.querySelector('[data-chat-goal-open]').click()");
    await waitFor("window.releaseGoalRefresh !== null", 'A abertura não conferiu o estado atual.');
    if (!await evaluate("document.querySelector('[data-chat-goal-input]').value === 'Meta pré-carregada' && !document.querySelector('[data-chat-goal-form]').hidden && !document.querySelector('[data-chat-goal-input]').readOnly")) {
        throw Error('A abertura deve exibir os dados já carregados sem esperar a nova consulta.');
    }
    await evaluate('releaseGoalRefresh()');
"""


PREFETCH_CANCEL_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:1280, height:800, deviceScaleFactor:1, mobile:false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        window.goalIdle = new Map();
        window.goalReads = [];
        let sequence = 0;
        window.requestIdleCallback = callback => { goalIdle.set(++sequence, callback); return sequence; };
        window.cancelIdleCallback = id => goalIdle.delete(id);
        const originalFetch = window.fetch.bind(window);
        window.fetch = (resource, options) => {
            if (new URL(resource, location.href).searchParams.get('goal') === '1') goalReads.push(resource);
            return originalFetch(resource, options);
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor("goalIdle.size === 1 && document.querySelectorAll('[data-chat-thread]').length === 2", 'A meta não foi agendada após o histórico.');
    await evaluate(`(() => {
        window.firstGoalIdle = [...goalIdle.keys()][0];
        const next = [...document.querySelectorAll('[data-chat-thread]')].find(row => row.getAttribute('aria-current') !== 'true');
        window.nextGoalConversation = next.dataset.chatThread;
        next.click();
    })()`);
    await waitFor("goalIdle.size === 1 && !goalIdle.has(firstGoalIdle)", 'Trocar de conversa não cancelou a carga anterior.');
    if (await evaluate('goalReads.length !== 0')) throw Error('A carga iniciou antes do momento ocioso.');
    await evaluate('for (const callback of goalIdle.values()) callback(); goalIdle.clear();');
    await waitFor("goalReads.length === 1", 'A meta da conversa selecionada não foi consultada.');
    if (!await evaluate("goalReads[0].includes('/' + nextGoalConversation + '/messages?goal=1')")) throw Error('Consultou a meta da conversa anterior.');
"""


EDITOR_LOADING_CHECK = r"""
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        let first = true;
        window.fetch = async (resource, options) => {
            if (new URL(resource, location.href).searchParams.get('goal') === '1' && first) {
                first = false;
                await new Promise(resolve => { window.releaseGoalRead = resolve; });
            }
            return originalFetch(resource, options);
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor("typeof window.releaseGoalRead === 'function'", 'A meta não foi pré-carregada.');
    if (!await evaluate(`(() => {
        document.querySelector('[data-chat-goal-open]').click();
        const field = document.querySelector('[data-chat-goal-input]');
        return !document.querySelector('[data-chat-goal-form]').hidden && !field.readOnly && field.value === ''
            && document.activeElement === field && !document.querySelector('[data-chat-goal-feedback]').textContent;
    })()`)) throw Error('O clique deve abrir diretamente o campo editável mesmo antes da resposta.');
    await evaluate(`(() => {
        const field = document.querySelector('[data-chat-goal-input]');
        field.value = 'Meu rascunho de meta';
        field.dispatchEvent(new Event('input', {bubbles:true}));
        releaseGoalRead();
    })()`);
    await waitFor("!document.querySelector('[data-chat-goal-save]').disabled", 'A consulta não habilitou a confirmação.');
    if (!await evaluate("document.querySelector('[data-chat-goal-input]').value === 'Meu rascunho de meta'")) throw Error('A resposta atrasada apagou a edição do usuário.');
    await evaluate(`document.querySelector('[data-chat-goal-close]').click(); document.querySelector('[data-chat-goal-open]').click();`);
    if (!await evaluate(`!document.querySelector('[data-chat-goal-form]').hidden && document.querySelector('[data-chat-goal-input]').value === __EXPECTED__`)) throw Error('A reabertura não mostrou a meta atual no campo.');
"""


@pytest.mark.parametrize('scenario', ['commands', 'prefetch', 'prefetch-fallback', 'prefetch-cancel', 'editor-loading-active', 'editor-loading-empty'])
def test_skill_picker_and_goal_popover_on_mobile(tmp_path, monkeypatch, scenario):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    workspace = gateway.settings.project
    skill = workspace / ".agents" / "skills" / "revisao" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: revisao\ndescription: Revisão de regras\n---\nConfira os testes.\n", encoding="utf-8")
    state = {"goal": None, "revision": 0}
    if scenario not in ('commands', 'editor-loading-empty'):
        state['goal'] = {'threadId': 'goal-test-thread', 'objective': 'Meta pré-carregada', 'status': 'paused', 'updatedAt': 1}
        if scenario == 'editor-loading-active':
            state['goal']['status'] = 'active'
    actions = []

    def rpc(method, params, **_kwargs):
        if method == "experimentalFeature/list":
            return {"data": [{"name": "goals", "enabled": True}]}
        if method == "skills/list":
            assert params["cwds"] == [str(workspace)]
            return {"data": [{"cwd": str(workspace), "errors": [], "skills": [
                {"name": "revisao", "description": "Revisão de regras", "enabled": True, "scope": "repo", "path": str(skill)},
            ]}]}
        assert method == "thread/goal/get" and params == {"threadId": "goal-test-thread"}
        return {"goal": state["goal"]}

    def admit(_owner, _conversation, action, objective, _expected, confirm, **_kwargs):
        actions.append(action)
        state["revision"] += 1
        if action == "clear":
            assert confirm
            state["goal"] = None
        else:
            status = "paused" if action == "pause" else "active"
            state["goal"] = {"threadId": "goal-test-thread", "objective": objective or state["goal"]["objective"],
                             "status": status, "updatedAt": state["revision"]}
        return {"pending": False, "goal": state["goal"]}

    client = SimpleNamespace(request=rpc, process_epoch="commands-fixture", running=lambda: True)
    monkeypatch.setattr(gateway, "_app_client", lambda: client)
    monkeypatch.setattr(gateway, "app_server", client)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    monkeypatch.setattr(gateway, "web_goal_admit", admit)
    browser, cookies = new_browser()
    with closing(gateway.database):
        conversation = gateway.store.web_create(owner, "Revisão de juros")["id"]
        if scenario == 'prefetch-cancel':
            other = gateway.store.web_create(owner, 'Outra conversa')["id"]
            with gateway.store.lock, gateway.database:
                gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                         ('goal-test-thread', 'web:' + other))
        with gateway.store.lock, gateway.database:
            gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                     ("goal-test-thread", "web:" + conversation))
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            script = COMMAND_CHECK if scenario == 'commands' else PREFETCH_CHECK
            if scenario == 'prefetch-cancel':
                script = PREFETCH_CANCEL_CHECK
            if scenario.startswith('editor-loading-'):
                script = EDITOR_LOADING_CHECK.replace('__EXPECTED__', json.dumps(state['goal']['objective'] if state['goal'] else ''))
            if scenario == 'prefetch-fallback':
                script = "await command('Page.addScriptToEvaluateOnNewDocument', {source:'window.requestIdleCallback = undefined'});\n" + script
            run_browser_check(tmp_path, url, cookies, script)
        if scenario == 'commands':
            message, = gateway.store.web_history(owner, conversation)["messages"]
            assert message["text"] == "Confira $revisao hoje" and len(message["skill_ids"]) == 1
            assert actions == ["start", "pause", "resume", "edit", "clear"]
        else:
            assert actions == []
