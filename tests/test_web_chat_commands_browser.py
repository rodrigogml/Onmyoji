"""Exercita os comandos no compositor autenticado em uma tela estreita."""
from contextlib import closing
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.test_web_execution_controls import execution_panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


COMMAND_ACTIONS = r"""
    const node = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const click = selector => evaluate(node(selector) + '.click()');
    const input = '[data-chat-input]';
    const goal = node('[data-chat-goal-panel]');
    const goalText = node('[data-chat-goal-input]');
    const goalStatus = node('[data-chat-goal-status]');
    const confirm = node('[data-chat-goal-confirm-submit]');
    const enter = '[data-chat-send]';
    const highlighted = option => `${option}?.getAttribute('aria-selected') === 'true'
        && ${node(input)}.getAttribute('aria-activedescendant') === ${option}.id`;
    const setText = (selector, text, caret = text.length) => evaluate(`(() => {
        const field = ${node(selector)};
        field.focus();
        field.value = ${JSON.stringify(text)};
        field.setSelectionRange(${caret}, ${caret});
        field.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
"""


def test_project_shortcut_routes_only_new_conversations(tmp_path, monkeypatch):
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        workspace = root / "Pesquisa local"
        workspace.mkdir()
        projects = gateway.store.projects
        project = projects.create(owner, "Área de pesquisa", workspace=str(workspace), icon=31)
        projects.create(owner, "Workspace herdado", icon=6)
        projects.create(owner, "Workspace padrão", workspace=str(gateway.settings.project), icon=7)
        archived = projects.create(owner, "Projeto arquivado")
        projects.update(owner, archived["id"], revision=archived["revision"], changes={"archived": True})
        fixture = f"const projectId = {json.dumps(project['id'])}, workspace = {json.dumps(str(workspace))};\n"
        run_browser_check(tmp_path, url, cookies, COMMAND_ACTIONS + fixture + r"""
    const menu = node('[data-chat-skill-panel]');
    const options = '[data-chat-project-mention-option]';
    const option = index => node(`[data-chat-project-mention-option="${index}"]`);
    const projectButton = node('[data-chat-project-open]');
    const selected = `${projectButton}.dataset.chatProjectSelected === ${JSON.stringify(projectId)}`;
    const ready = `!${node(input)}.disabled && !${node(input)}.readOnly`;
    const key = (name, code) => command('Input.dispatchKeyEvent', {type: 'keyDown', key: name, windowsVirtualKeyCode: code});
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`${node('[data-chat-new]')}?.matches(':enabled')`, 'O botão de nova conversa não ficou disponível.');
    await click('[data-chat-new]');
    await waitFor(`${ready} && !${projectButton}.hidden`, 'O rascunho de nova conversa não abriu.');
    await setText(input, 'Rascunho geral\n#');
    await waitFor(`(() => {
        const entries = [...document.querySelectorAll(${JSON.stringify(options)})];
        const target = entries.find(option => option.querySelector('strong').textContent === 'Área de pesquisa');
        const standard = entries.filter(option => option.querySelector('strong').textContent.startsWith('Workspace'));
        return !${menu}.hidden && ${node('[data-chat-skill-options]')}.getAttribute('aria-label') === 'Sugestões de projetos'
            && target?.querySelector('[data-project-icon="31"]') && target.querySelector('p')?.textContent === ${JSON.stringify(workspace)}
            && standard.length === 2 && standard.every(option => option.querySelector('svg') && !option.querySelector('p'))
            && entries.length === 4 && ${menu}.getBoundingClientRect().right <= innerWidth + 1;
    })()`, 'O menu deve mostrar os projetos ativos, seus ícones e apenas o diretório personalizado.');
    await waitFor(highlighted(option(0)), 'A primeira opção de projeto deve abrir destacada.');
    await key('Enter', 13);
    await waitFor(`${menu}.hidden && ${node(input)}.value === 'Rascunho geral\\n' && !(${selected})`,
        'Enter após # deve confirmar a primeira opção, Sem projeto.');
    await setText(input, '#workspace');
    await waitFor(`${highlighted(option(0))} && ${option(1)}`, 'A busca deve destacar o primeiro projeto.');
    await key('ArrowDown', 40);
    await waitFor(highlighted(option(1)), 'A seta para baixo deve avançar para a segunda opção.');
    await key('ArrowUp', 38);
    await waitFor(highlighted(option(0)), 'A seta para cima deve voltar à primeira opção.');
    await key('Escape', 27);
    await waitFor(`${menu}.hidden && ${node(input)}.value === '#workspace'`, 'Escape alterou o rascunho.');
    for (const [prefix, punctuation] of [['#', ','], ['#Área de pesquisa', '.'], ['#Área', '!'], ['#Área', '—']]) {
        await setText(input, prefix);
        await waitFor(`!${menu}.hidden && ${node(options)}`, `O menu não abriu para ${prefix}.`);
        await command('Input.insertText', {text: punctuation});
        await waitFor(`${menu}.hidden && ${node(input)}.value === ${JSON.stringify(prefix + punctuation)}`,
            `A pontuação ${punctuation} deve fechar o menu e permanecer no rascunho.`);
    }
    await setText(input, 'Rascunho geral\n#area de pesq');
    await waitFor(`document.querySelectorAll(${JSON.stringify(options)}).length === 1 && ${node(options)}.textContent.includes('Área de pesquisa')`,
        'A busca por nome composto e sem acento falhou.');
    await waitFor(highlighted(option(0)), 'A busca deve destacar o primeiro resultado.');
    await key('Enter', 13);
    await waitFor(`${selected} && ${ready} && ${menu}.hidden && ${node(input)}.value === ''`, 'O projeto não abriu seu próprio rascunho.');
    await setText(input, '#sem projeto');
    await waitFor(`${node(options)}?.textContent.trim() === 'Sem projeto'`, 'O menu não permitiu voltar a Sem projeto.');
    await click(options);
    await waitFor(`${ready} && !(${selected}) && ${node(input)}.value === 'Rascunho geral\\n'`,
        'O rascunho anterior voltou com o comando ou perdeu o texto.');
    await setText(input, '# Título Markdown');
    if (!await evaluate(`${menu}.hidden`)) throw Error('O título Markdown acionou o menu de projeto.');
    await setText(input, '#Área de pesquisa');
    await waitFor(`${node(options)}?.textContent.includes('Área de pesquisa')`, 'O nome completo não encontrou o projeto.');
    await key('Enter', 13);
    await waitFor(`${selected} && ${ready} && ${node(input)}.value === '' && !${node('[data-chat-has-conversation]')}`,
        'A seleção deve apontar o projeto sem criar nem enviar uma conversa.');
    await setText(input, 'Revisar as fontes');
    await click(enter);
    await waitFor(`${node('[data-chat-has-conversation]')} && ${ready} && ${node(input)}.value === ''`, 'O envio não criou a conversa.');
    await setText(input, '#Área de pesquisa');
    if (!await evaluate(`${menu}.hidden && ${projectButton}.hidden`)) throw Error('O # apareceu em uma conversa existente.');
""")
        conversation, = gateway.store.web_catalog(owner)["conversations"]
        assert conversation["project_id"] == project["id"]
        message, = gateway.store.web_history(owner, conversation["id"])["messages"]
        assert message["text"] == "Revisar as fontes"


COMMAND_CHECK = COMMAND_ACTIONS + r"""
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
    await command('Input.insertText', {text: '.'});
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/.'`, 'O ponto deve fechar o menu de comandos.');
    await setText(input, '/');
    await waitFor(`${mainOption}`, 'Remover o ponto deve voltar ao menu de comandos.');
    if (!await evaluate(`${suggestions}.getBoundingClientRect().width <= innerWidth`)) throw Error('O menu excedeu a largura do celular.');
    await key('Escape', 27);
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '/' && document.activeElement === ${node(input)}`,
        'Fechar o menu deve preservar o rascunho e o foco.');
    await setText(input, '/go');
    await waitFor(`${slashOptions}.length === 1`, 'O prefixo deve oferecer o comando principal.');
    await key('Enter', 13);
    const submenu = `${slashOptions}.length === 5 && [...${slashOptions}].map(option => option.querySelector('strong').textContent).join('|')
        === '/goal [meta]|/goal edit|/goal pause|/goal resume|/goal clear'`;
    await waitFor(`${submenu} && ${node(input)}.value === '/goal ' && ${highlighted(`${slashOptions}[0]`)} && ${goal}.hidden`,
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

    await setText(input, '$:');
    if (!await evaluate(`${suggestions}.hidden`)) throw Error('Dois-pontos após $ abriu o menu sem um nome.');
    await setText(input, '$plugin:');
    if (!await evaluate(`!${suggestions}.hidden`)) throw Error('Dois-pontos deve permitir um prefixo de plugin.');
    await setText(input, '$revi');
    await waitFor(`${node('[data-chat-skill-option]')}`, 'O menu de skills não abriu.');
    await command('Input.insertText', {text: ','});
    await waitFor(`${suggestions}.hidden && ${node(input)}.value === '$revi,'`, 'A vírgula deve fechar o menu de skills.');
    await setText(input, 'Confira $revi hoje', 'Confira $revi'.length);
    const skillOption = node('[data-chat-skill-option]');
    await waitFor(`${skillOption}?.textContent.includes('revisao') && ${highlighted(skillOption)}`,
        'A primeira skill deve abrir destacada.');
    await key('Enter', 13);
    await waitFor(`${node(input)}.value === 'Confira $revisao hoje' && document.activeElement === ${node(input)}`,
        'A seleção deve completar a menção no cursor e preservar o restante do rascunho.');
    await click(enter);
    await waitFor(`!${node('[data-chat-queued]')}.hidden && ${node('[data-chat-queued-preview]')}.textContent === 'Confira $revisao hoje'`,
        'O envio da skill não entrou na fila do compositor.');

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
    if (!await evaluate(`!document.querySelector('.chat-message-user')
        && ${node('[data-chat-queued-preview]')}.textContent === 'Confira $revisao hoje'`)) {
        throw Error('A fila da conversa foi alterada por um comando de meta.');
    }
"""


DRAFT_GOAL_CHECK = COMMAND_ACTIONS + r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 620, deviceScaleFactor: 1, mobile: false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        window.conversationPosts = [];
        window.fetch = (resource, options) => {
            const url = new URL(resource, location.href);
            if (options?.method === 'POST' && url.pathname.startsWith('/api/conversations')) {
                window.conversationPosts.push({ path: url.pathname, goal: url.searchParams.get('goal') });
            }
            return originalFetch(resource, options);
        };
    })()`});
    await command('Page.navigate', {url: base + '/?section=conversas'});

    const button = node('[data-chat-goal-open]');
    const form = node('[data-chat-goal-form]');
    const noConversation = `${node('[data-chat]')} && !${node('[data-chat]')}.hasAttribute('data-chat-has-conversation') && !${node('[data-chat-thread]')}`;
    const noCreation = `(${noConversation}) && window.conversationPosts?.length === 0`;
    const editor = `!${goal}.hidden && !${form}.hidden && !${goalText}.readOnly && document.activeElement === ${goalText}`;
    await waitFor(`(${noCreation}) && !${button}.disabled && ${button}.getBoundingClientRect().width > 0
        && getComputedStyle(${button}).visibility === 'visible'`,
        'O botão Meta deve estar visível e disponível no compositor sem conversa.');
    await setText(input, 'Meu rascunho no compositor');
    await click('[data-chat-goal-open]');
    await waitFor(`(${editor}) && (${noCreation})`, 'O botão deve abrir o editor da meta sem criar uma conversa.');
    await setText('[data-chat-goal-input]', 'Uma meta ainda não confirmada');
    await click('[data-chat-goal-close]');
    await waitFor(`${goal}.hidden && ${node(input)}.value === 'Meu rascunho no compositor' && (${noCreation})`,
        'Editar e fechar a meta deve preservar o rascunho do compositor, sem criar uma conversa.');

    await setText(input, '/goal');
    await waitFor(`!${node(enter)}.disabled`, 'O compositor não terminou de recuperar o rascunho.');
    await click(enter);
    await waitFor(`(${editor}) && (${noCreation}) && ${node(input)}.value === '/goal'
        && ${goalText}.value === 'Uma meta ainda não confirmada'`,
        'Enviar /goal deve reabrir a edição do objetivo, sem enviar uma mensagem ou criar uma conversa.');
    await setText('[data-chat-goal-input]', 'Revisar a meta no compositor');
    await waitFor(`!${node('[data-chat-goal-save]')}.disabled`, 'A consulta de disponibilidade da meta não liberou a confirmação.');
    await click('[data-chat-goal-save]');
    await waitFor(`${confirm}.getClientRects().length && !${confirm}.disabled
        && ${confirm}.textContent.trim() === 'Criar conversa e iniciar meta' && (${noCreation})`,
        'A criação da conversa deve depender da confirmação explícita.');
    await click('[data-chat-goal-confirm-submit]');
    const started = `${node('[data-chat]')}.hasAttribute('data-chat-has-conversation') && ${goalStatus}.textContent === 'Ativa'
        && ${goalText}.value === 'Revisar a meta no compositor' && ${button}.dataset.chatGoalActive === 'true'`;
    await waitFor(started, 'Confirmar deve abrir a nova conversa com a meta ativa.').catch(async error => {
        const state = await evaluate(`({posts: window.conversationPosts, hidden: ${goal}.hidden,
            status: ${goalStatus}.textContent, objective: ${goalText}.value, feedback: ${node('[data-chat-goal-feedback]')}.textContent,
            active: ${button}.dataset.chatGoalActive})`);
        throw new Error(error.message + ' ' + JSON.stringify(state));
    });
    if (!await evaluate(`(() => {
        const rows = document.querySelectorAll('[data-chat-thread]');
        const [create, goal] = window.conversationPosts;
        return rows.length === 1 && window.conversationPosts.length === 2 && create.path === '/api/conversations'
            && goal.path === '/api/conversations/' + rows[0].dataset.chatThread + '/messages' && goal.goal === '1';
    })()`)) throw Error('A confirmação deve criar uma conversa e chamar apenas a API nativa de meta.');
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


PLANNING_CHECK = COMMAND_ACTIONS + r"""
    const toggle = node('[data-chat-planning-toggle]');
    const goalButton = node('[data-chat-goal-open]');
    const questions = node('[data-chat-planning-questions]');
    const status = node('[data-chat-composer-status-label]');
    const timer = node('[data-chat-composer-status] [data-chat-elapsed]');
    const questionMarker = node('[data-chat-thread="__CONVERSATION__"] .chat-thread-question');
    const listStatus = node('[data-chat-thread="__CONVERSATION__"] .chat-live-message-state');
    const waiting = `${status}.textContent === 'Interação' && !${status}.hasAttribute('data-chat-context-active')
        && ${questionMarker}?.getAttribute('aria-label') === 'Pergunta pendente'
        && ${listStatus}?.dataset.state === 'waiting_for_user' && !!${timer}`;
    const open = `${node('[data-chat-title]')}?.textContent === 'Revisão de juros' && ${toggle}.getAttribute('aria-disabled') === 'false'`;
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 620, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas&conversation=__CONVERSATION__'});
    await waitFor(open, 'O modo de planejamento deveria estar disponível.').catch(async error => {
        const state = await evaluate(`({title: ${node('[data-chat-title]')}?.textContent,
            disabled: ${toggle}?.getAttribute('aria-disabled'), composer: ${node(input)}?.readOnly})`);
        throw new Error(error.message + ' ' + JSON.stringify(state));
    });
    if (!await evaluate(`(() => {
        const planning = ${toggle};
        const meta = ${goalButton};
        const model = ${node('[data-chat-model-open]')};
        const attachment = ${node('[data-chat-attach]')};
        return planning.nextElementSibling === meta
            && planning.getBoundingClientRect().right <= meta.getBoundingClientRect().left
            && model.getBoundingClientRect().right <= attachment.getBoundingClientRect().left
            && document.documentElement.scrollWidth <= innerWidth;
    })()`)) throw Error('A barra do compositor não coube com Planejamento à esquerda de Meta.');

    const appearance = control => evaluate(`(() => {
        const style = getComputedStyle(${control});
        return {background: style.backgroundColor, outline: style.outlineStyle,
            width: parseFloat(style.outlineWidth), offset: parseFloat(style.outlineOffset)};
    })()`);
    const hasOutline = ({outline, width, offset}) => outline === 'solid' && width >= 2 && offset > 0;
    const press = async (key, code, windowsVirtualKeyCode) => {
        for (const type of ['keyDown', 'keyUp']) {
            await command('Input.dispatchKeyEvent', {type, key, code, windowsVirtualKeyCode});
        }
    };
    await command('Input.dispatchMouseEvent', {type: 'mouseMoved', x: 0, y: 0});
    const resting = await appearance(toggle);
    const center = await evaluate(`(() => {
        const bounds = ${toggle}.getBoundingClientRect();
        return {x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height / 2};
    })()`);
    await command('Input.dispatchMouseEvent', {type: 'mouseMoved', ...center});
    await waitFor(`${toggle}.matches(':hover')`, 'O ponteiro deve passar sobre Planejamento.');
    const hovered = await appearance(toggle);
    await command('Input.dispatchMouseEvent', {type: 'mouseMoved', x: 0, y: 0});
    await setText(input, 'Planeje a revisão de juros');
    await press('Tab', 'Tab', 9);
    await waitFor(`document.activeElement === ${toggle} && ${toggle}.matches(':focus-visible')`,
        'Tab deve dar foco visível ao botão Planejamento.');
    const focused = await appearance(toggle);
    if (focused.background !== resting.background || !hasOutline(focused)) {
        throw Error('Planejamento desativado deve ganhar contorno sem mudar seu fundo ao receber foco.');
    }
    await press(' ', 'Space', 32);
    await waitFor(`${toggle}.getAttribute('aria-pressed') === 'true' && ${node(input)}.value === 'Planeje a revisão de juros'`,
        'Ativar pelo teclado deve preservar o rascunho.');
    const activeFocused = await appearance(toggle);
    if (activeFocused.background === focused.background || activeFocused.background === hovered.background || !hasOutline(activeFocused)) {
        throw Error('Planejamento ativo deve ter preenchimento próprio e conservar o contorno de foco.');
    }
    await press('Tab', 'Tab', 9);
    await waitFor(`document.activeElement === ${goalButton}`, 'Tab deve avançar do Planejamento para Meta.');
    const active = await appearance(toggle);
    if (active.background !== activeFocused.background || hasOutline(active) || !hasOutline(await appearance(goalButton))) {
        throw Error('O preenchimento deve permanecer em Planejamento quando o contorno passar para Meta.');
    }
    await click(enter);
    await waitFor(`!${questions}.hidden && ${node(input)}.value === ''`, 'As perguntas do planejamento não apareceram.');
    await waitFor(waiting, 'A pergunta deve mostrar Interação no chat e na lista, com o cronômetro ativo.');
    const catalogue = await evaluate("fetch('/api/conversations?limit=7', {cache:'no-store', headers:{Accept:'application/json'}}).then(response => response.json())");
    const catalogueItem = catalogue.conversations.find(item => item.id === '__CONVERSATION__');
    if (!catalogueItem?.planning_question_pending) {
        throw Error('O catálogo precisa indicar a pergunta antes de abrir o histórico. ' + JSON.stringify({
            listed: Boolean(catalogueItem), state: catalogueItem?.last_message_state, clock: Boolean(catalogueItem?.execution_started_at),
        }));
    }
    const clockOrigin = await evaluate(`${timer}.dataset.chatElapsed`);
    const elapsed = await evaluate(`${timer}.textContent`);
    await waitFor(`${timer}.textContent !== ${JSON.stringify(elapsed)}`, 'O cronômetro parou durante a interação.');
    if (!await evaluate(`Math.abs(Number(${timer}.dataset.chatElapsed) - ${Number(clockOrigin)}) < 500`)) {
        throw Error('A interação alterou a origem do cronômetro.');
    }
    const normalMode = `${toggle}.getAttribute('aria-pressed') === 'false'`;
    if (!await evaluate(normalMode)) throw Error('O envio deve desligar Planejamento antes de responder às perguntas.');

    const loaded = await evaluate('performance.timeOrigin');
    await command('Page.reload');
    await waitFor(`performance.timeOrigin !== ${loaded} && ${open} && !${questions}.hidden && ${normalMode} && ${waiting}`,
        'Recarregar deve restaurar a pergunta pendente sem reativar Planejamento.');
    const restoredClockOrigin = await evaluate(`${timer}.dataset.chatElapsed`);
    await evaluate(`(() => {
        const panel = ${questions};
        panel.querySelector('input[type="radio"]').click();
        panel.querySelector('input[type="password"]').value = 'Resposta livre';
        const button = panel.querySelector('button[type="submit"]');
        button.click();
        button.click();
    })()`);
    await waitFor(`${questions}.hidden`, 'O painel não fechou depois que o Codex aceitou as respostas.');
    await waitFor(`${status}.textContent === 'Executando…' && !${questionMarker} && ${listStatus}?.dataset.state === 'running'
        && Math.abs(Number(${timer}?.dataset.chatElapsed) - ${Number(restoredClockOrigin)}) < 500`,
        'Responder deve remover o indicador e retomar a etiqueta de execução com o mesmo cronômetro.');

    await setText(input, 'Revise normalmente');
    await click(enter);
    await waitFor(`${node(input)}.value === '' && ${normalMode}`,
        'A mensagem seguinte deve sair no modo normal sem outro clique.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await waitFor(`${toggle}.getBoundingClientRect().right <= ${goalButton}.getBoundingClientRect().left
        && ${toggle}.getClientRects().length`, 'Planejamento deve continuar à esquerda de Meta no desktop.');
"""


@pytest.mark.parametrize('scenario', ['commands', 'draft-goal', 'prefetch', 'prefetch-fallback', 'prefetch-cancel', 'editor-loading-active', 'editor-loading-empty', 'planning'])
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
    if scenario not in ('commands', 'draft-goal', 'editor-loading-empty'):
        state['goal'] = {'threadId': 'goal-test-thread', 'objective': 'Meta pré-carregada', 'status': 'paused', 'updatedAt': 1}
        if scenario == 'editor-loading-active':
            state['goal']['status'] = 'active'
    actions = []
    admissions = []

    def rpc(method, params, **_kwargs):
        if method == "account/read":
            assert params == {"refreshToken": False}
            return {"account": None, "requiresOpenaiAuth": True}
        if method == "experimentalFeature/list":
            return {"data": [{"name": "goals", "enabled": True}]}
        if method == "collaborationMode/list":
            assert params == {}
            return {"data": [{"mode": "plan"}, {"mode": "default"}] if scenario == 'planning' else []}
        if method == "skills/list":
            assert params["cwds"] == [str(workspace)]
            return {"data": [{"cwd": str(workspace), "errors": [], "skills": [
                {"name": "revisao", "description": "Revisão de regras", "enabled": True, "scope": "repo", "path": str(skill)},
            ]}]}
        assert method == "thread/goal/get" and params == {"threadId": "goal-test-thread"}
        return {"goal": state["goal"]}

    def admit(_owner, _conversation, action, objective, _expected, confirm, **_kwargs):
        actions.append(action)
        admissions.append((_owner, _conversation, objective, confirm))
        if scenario == 'draft-goal':
            with gateway.store.lock, gateway.database:
                gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                         ("goal-test-thread", "web:" + _conversation))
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
    answers = []
    if scenario == 'planning':
        def start_planning(address):
            item = gateway.store.next_input(address, 0)
            if item is not None:
                gateway.store.reserve(address, 0, item["id"], 300)

        def questions(_owner, conversation_id):
            messages = gateway.store.web_history(_owner, conversation_id)["messages"]
            if answers or not any(message.get("planning") for message in messages):
                return None
            return {"id": "planning-question-fixture", "questions": [
                {"id": "approach", "question": "Qual abordagem?", "options": [
                    {"label": "Incremental", "description": "Comece pelo cálculo."}], "isOther": True},
                {"id": "note", "question": "Alguma observação?", "options": [], "isSecret": True},
            ]}

        def answer(_owner, _conversation, question_id, values):
            assert question_id == "planning-question-fixture"
            answers.append(values)
            return {"answered": True}

        monkeypatch.setattr(gateway, "_wake_worker", start_planning)
        monkeypatch.setattr(gateway, "web_planning_questions", questions)
        monkeypatch.setattr(gateway, "answer_web_planning_questions", answer)
    browser, cookies = new_browser()
    with closing(gateway.database):
        conversation = None if scenario == 'draft-goal' else gateway.store.web_create(owner, "Revisão de juros")["id"]
        if scenario == 'prefetch-cancel':
            other = gateway.store.web_create(owner, 'Outra conversa')["id"]
            with gateway.store.lock, gateway.database:
                gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                         ('goal-test-thread', 'web:' + other))
        if conversation is not None:
            with gateway.store.lock, gateway.database:
                gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                         ("goal-test-thread", "web:" + conversation))
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            script = COMMAND_CHECK if scenario == 'commands' else PREFETCH_CHECK
            if scenario == 'planning':
                script = PLANNING_CHECK.replace('__CONVERSATION__', conversation)
            if scenario == 'draft-goal':
                script = DRAFT_GOAL_CHECK
            if scenario == 'prefetch-cancel':
                script = PREFETCH_CANCEL_CHECK
            if scenario.startswith('editor-loading-'):
                script = EDITOR_LOADING_CHECK.replace('__EXPECTED__', json.dumps(state['goal']['objective'] if state['goal'] else ''))
            if scenario == 'prefetch-fallback':
                script = "await command('Page.addScriptToEvaluateOnNewDocument', {source:'window.requestIdleCallback = undefined'});\n" + script
            run_browser_check(tmp_path, url, cookies, script)
        if scenario == 'planning':
            planned, normal = gateway.store.web_history(owner, conversation)["messages"]
            assert planned["text"] == "Planeje a revisão de juros" and planned["planning"] is True
            assert normal["text"] == "Revise normalmente" and not normal.get("planning")
            assert answers == [{"approach": {"answers": ["Incremental"]}, "note": {"answers": ["Resposta livre"]}}]
        elif scenario == 'commands':
            message, = gateway.store.web_history(owner, conversation)["messages"]
            assert message["text"] == "Confira $revisao hoje" and len(message["skill_ids"]) == 1
            assert actions == ["start", "pause", "resume", "edit", "clear"]
        elif scenario == 'draft-goal':
            created, = gateway.store.web_catalog(owner)["conversations"]
            assert gateway.store.web_history(owner, created["id"])["messages"] == []
            assert actions == ["start"]
            assert admissions == [(owner, created["id"], "Revisar a meta no compositor", True)]
        else:
            assert actions == []
