"""Valida opções de ciclo de vida e a prévia de conversas no navegador."""

from contextlib import ExitStack, closing
import json
from pathlib import Path
import shutil
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


POINTER_ACTIONS = r"""
    const pressElement = async (element, ...counts) => {
        const point = await evaluate(`(() => {
            const target = ${element};
            target.scrollIntoView({block: 'nearest'});
            const {left, top, width, height} = target.getBoundingClientRect();
            return {x: left + width / 2, y: top + height / 2};
        })()`);
        for (const clickCount of counts) {
            const mouse = {...point, button: 'left', clickCount};
            await command('Input.dispatchMouseEvent', {type: 'mousePressed', ...mouse});
            await command('Input.dispatchMouseEvent', {type: 'mouseReleased', ...mouse});
        }
    };
"""

BROWSER_ACTIONS = POINTER_ACTIONS + r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const row = name => `Array.from(document.querySelectorAll('[data-chat-thread]')).find(e => e.getClientRects().length && e.querySelector('[data-chat-thread-title]').textContent === ${JSON.stringify(name)})`;
    const pick = async name => {
        await waitFor(row(name), 'A conversa não apareceu no catálogo selecionado.');
        await evaluate(`${row(name)}.click()`);
        await waitFor(`document.querySelector('[data-chat-title]').textContent === ${JSON.stringify(name)} && document.querySelector('[data-chat]').dataset.chatPanel === 'messages'`, 'A conversa não abriu.');
    };
    const action = async type => {
        await click('[data-chat-conversation-menu]');
        if (!await evaluate(`document.querySelector('[data-chat-${type}]').getClientRects().length`)) throw Error('A ação deve estar visível no menu.');
        await click(`[data-chat-${type}]`);
        await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open", 'A ação deve pedir confirmação.');
    };
    const checkTitle = async () => {
        await click('[data-chat-conversation-menu]');
        await click('[data-chat-rename]');
        for (const invalid of ['', '   ']) {
            await evaluate(`window.field = document.querySelector('[data-chat-rename-input]'); field.value = ${JSON.stringify(invalid)};`);
            await click('[data-chat-rename-save]');
            await waitFor("field.getAttribute('aria-invalid') === 'true' && document.activeElement === field && document.querySelector('[data-chat-rename-dialog] [data-portal-notification=error]')", 'A validação do título deve notificar no diálogo e focar o campo.');
            await evaluate("field.value = 'Título válido'; field.dispatchEvent(new Event('input', {bubbles: true}));");
            await waitFor("!field.hasAttribute('aria-invalid') && !document.querySelector('[data-chat-rename-dialog] [data-portal-notification]')", 'Corrigir o título deve limpar o erro.');
        }
        await click('[data-chat-rename-cancel]');
    };
    const confirm = () => click('[data-chat-lifecycle-confirm]');
    const closed = "!document.querySelector('[data-chat-lifecycle-dialog]').open";
    const typeDraft = value => evaluate(`(() => {
        const draft = document.querySelector('[data-chat-input]');
        draft.value = ${JSON.stringify(value)};
        draft.dispatchEvent(new Event('input', {bubbles:true}));
    })()`);
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride',
        {width, height, deviceScaleFactor: 1, mobile: false});
    const catalogue = "document.querySelector('[data-chat]').dataset.chatPanel === 'threads'";
    const newConversation = "document.querySelector('[data-chat]').dataset.chatPanel === 'messages'"
        + " && !document.querySelector('[data-chat]').hasAttribute('data-chat-has-conversation')"
        + " && !document.querySelector('[data-chat-composer]').hidden && !document.querySelector('[data-chat-input]').disabled";
    const unreadDot = (name, label = 'Conversa não lida') => `${row(name)}?.querySelector('.chat-thread-unread')?.getAttribute('aria-label') === ${JSON.stringify(label)}`;
    const checkMobileBack = async (name, draft) => {
        const url = await evaluate('location.href');
        await evaluate('history.back()');
        await waitFor(catalogue, 'Voltar do navegador deve abrir a lista móvel de conversas.');
        if (await evaluate('location.href') !== url) throw Error('Voltar do chat saiu da página.');
        await evaluate('history.forward()');
        await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'messages'", 'Avançar deve reabrir a conversa.');
        if (!await evaluate(`document.querySelector('[data-chat-input]').value === ${JSON.stringify(draft)}`)) throw Error('Voltar perdeu o rascunho.');
        await click('[data-chat-show="threads"]');
        await waitFor(catalogue, 'O botão da conversa deve voltar à mesma lista.');
        await pick(name);
        await evaluate('history.back()');
        await waitFor(catalogue, 'Voltar deve continuar funcionando após reabrir a conversa.');
        await pick(name);
    };
    const rowToggle = name => `${row(name)}?.closest('[data-chat-item]').querySelector('[data-chat-thread-menu-toggle]')`;
    const rowMenu = async name => {
        await waitFor(`${rowToggle(name)}?.matches(':enabled')`, 'A conversa não tem menu disponível na lista.');
        await evaluate(`${rowToggle(name)}.click()`);
        await waitFor("document.querySelector('[data-chat-thread-menu]')?.getClientRects().length", 'O menu da linha não abriu.');
    };
    const rowAction = async (name, type) => {
        await rowMenu(name);
        await click(`[data-chat-thread-menu-action="${type}"]`);
    };
    const checkCatalogueMenu = async (current, target, draft, verifyFiles) => {
        const live = await evaluate("Boolean(document.querySelector('[data-chat]').dataset.chatCsrf)");
        await resize(1366, 768);
        await waitFor(`${row(current)}?.getAttribute('aria-current') === 'true'`, 'O desktop perdeu o destaque da conversa aberta.');
        await waitFor(row(target), 'A segunda conversa não apareceu na lista do desktop.');
        const usedContextMenu = await evaluate(`!${row(target)}.dispatchEvent(new MouseEvent('contextmenu', {bubbles:true, cancelable:true, button:2}))`);
        if (!usedContextMenu) throw Error('O clique direito não abriu o menu da conversa.');
        await click(`[data-chat-thread-menu-action="rename"]`);
        await waitFor(`document.querySelector('[data-chat-rename-dialog]').open && document.querySelector('[data-chat-rename-input]').value === ${JSON.stringify(target)}`,
            'O menu de desktop apontou para a conversa aberta em vez da linha.');
        await click('[data-chat-rename-cancel]');

        const rowTitle = `${row(target)}.querySelector('[data-chat-thread-title]')`;
        await pressElement(rowTitle, 1);
        await waitFor(`${row(target)}?.getAttribute('aria-current') === 'true' && !document.querySelector('[data-chat-rename-dialog]').open`,
            'Um clique deve selecionar a conversa sem abrir o diálogo de renomeação.');
        await pick(current);
        await pressElement(rowTitle, 1, 2);
        await waitFor(`document.querySelector('[data-chat-rename-dialog]').open && document.querySelector('[data-chat-rename-input]').value === ${JSON.stringify(target)}`,
            'O duplo clique deve abrir o diálogo com o título da conversa clicada.');
        await click('[data-chat-rename-cancel]');
        await pick(current);
        await resize(320, 568);
        await click('[data-chat-show="threads"]');
        await waitFor(`${catalogue} && !document.querySelector('[data-chat-thread][aria-current]')`,
            'A lista móvel deve abrir sem destacar uma conversa como selecionada.');

        await rowMenu(target);
        const correctMenu = await evaluate(`(() => {
            const toggle = ${rowToggle(target)};
            const row = toggle.closest('[data-chat-item]').getBoundingClientRect();
            const {left, right} = toggle.getBoundingClientRect();
            const dots = [...toggle.querySelectorAll('svg circle')];
            const menu = document.querySelector('[data-chat-thread-menu]');
            const actions = Array.from(menu.querySelectorAll('[data-chat-thread-menu-action]:not([hidden])'))
                .filter(item => item.getClientRects().length).map(item => item.dataset.chatThreadMenuAction);
            const bounds = menu.getBoundingClientRect();
            return toggle.getAttribute('aria-expanded') === 'true' && left > row.left + row.width / 2 && right <= row.right + 1
                && dots.length === 3 && new Set(dots.map(dot => dot.getAttribute('cx'))).size === 1
                && new Set(dots.map(dot => dot.getAttribute('cy'))).size === 3
                && ['rename', 'files', 'archive', 'delete'].every(action => actions.includes(action))
                && actions.includes('unread') === ${live}
                && !actions.some(action => ['restore', 'model', 'customize', 'voice'].includes(action))
                && bounds.left >= 0 && bounds.right <= innerWidth && bounds.top >= 0 && bounds.bottom <= innerHeight;
        })()`);
        if (!correctMenu) throw Error('O botão vertical ou as opções do menu móvel estão incorretos.');
        await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
        await waitFor(`${rowToggle(target)} === document.activeElement && ${rowToggle(target)}.getAttribute('aria-expanded') === 'false'`,
            'Escape deve devolver o foco à linha que abriu o menu.');

        const renamed = 'Conversa renomeada na lista';
        await rowAction(target, 'rename');
        await waitFor(`document.querySelector('[data-chat-rename-dialog]').open && document.querySelector('[data-chat-rename-input]').value === ${JSON.stringify(target)}`,
            'O diálogo de renomeação não recebeu a conversa da linha.');
        await evaluate(`document.querySelector('[data-chat-rename-input]').value = ${JSON.stringify(renamed)}`);
        await click('[data-chat-rename-save]');
        await waitFor(`${catalogue} && ${row(renamed)} && document.querySelector('[data-chat-title]').textContent === ${JSON.stringify(current)}`,
            'Renomear pela lista selecionou outra conversa ou alterou o título errado.');

        await verifyFiles(renamed);
        await click('[data-chat-close-files]');
        await waitFor(`${catalogue} && !document.querySelector('[data-chat-thread][aria-current]')
            && document.activeElement === ${rowToggle(renamed)}`,
            'Fechar os arquivos da linha deve voltar à lista móvel sem seleção e devolver o foco ao menu.');
        await pick(current);
        if (!await evaluate(`document.querySelector('[data-chat-input]').value === ${JSON.stringify(draft)}`)) throw Error('Consultar arquivos de outra conversa perdeu o rascunho atual.');
        await click('[data-chat-show="threads"]');

        if (live) {
            await rowAction(renamed, 'unread');
            await waitFor(newConversation, 'Marcar pela lista deve abrir o compositor de nova conversa.');
            await click('[data-chat-show="threads"]');
            await waitFor(unreadDot(renamed), 'Marcar pela lista deve sinalizar a conversa da linha, mesmo sem mensagens.');
        }

        const confirmRow = async type => {
            await rowAction(renamed, type);
            await waitFor(`!(${closed}) && document.querySelector('[data-chat-lifecycle-effect]').textContent.includes(${JSON.stringify(renamed)})`,
                'A confirmação não identificou a conversa da linha.');
            await confirm();
        };
        await confirmRow('archive');
        await waitFor(`${closed} && ${newConversation}`, 'Arquivar pela lista deve abrir o compositor de nova conversa.');
        await click('[data-chat-show="threads"]');
        await waitFor(`${row(current)} && !(${row(renamed)})`, 'Arquivar pela lista removeu a conversa errada.');
        await click('[data-chat-show-archived]');
        await confirmRow('restore');
        await waitFor(`${closed} && ${catalogue} && !(${row(renamed)})`, 'Restaurar pela lista não removeu a conversa arquivada.');
        await click('[data-chat-show-active]');
        await confirmRow('delete');
        await waitFor(`${closed} && ${catalogue} && !(${row(renamed)})`, 'Excluir pela lista não removeu a conversa confirmada.');
        await pick(current);
        if (!await evaluate(`document.querySelector('[data-chat-input]').value === ${JSON.stringify(draft)}`)) throw Error('As ações da lista perderam o rascunho da outra conversa.');
    };
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile:false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
"""

LIVE_CHECK = BROWSER_ACTIONS + r"""
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Primeira' && !document.querySelector('[data-chat-conversation-menu]').disabled", 'O chat ativo não abriu.');
    await waitFor("document.querySelector('[data-chat-new]:enabled')", 'A criação não ficou disponível após carregar a lista.');
    if (!await evaluate(`(() => {
        const module = document.querySelector('#portal-view').dataset.portalChatModule;
        return /^\\/assets\\/chat-live\\.js\\?v=[a-f0-9]{16}$/.test(module)
            && performance.getEntriesByType('resource').some(entry => entry.name === new URL(module, location.href).href);
    })()`)) throw Error('O chat deve carregar o módulo versionado pelo conteúdo publicado.');
    await evaluate(`(() => {
        const original = window.fetch.bind(window);
        window.restoreCatalogueFetch = () => { window.fetch = original; };
        window.fetch = async (resource, options) => {
            if (new URL(resource, location.href).pathname === '/api/conversations'
                && (!options?.method || options.method === 'GET')) {
                await new Promise(resolve => { window.releaseCatalogueRefresh = resolve; });
            }
            return original(resource, options);
        };
        window.dispatchEvent(new Event('online'));
    })()`);
    await waitFor("typeof window.releaseCatalogueRefresh === 'function'", 'A atualização da lista não iniciou.');
    const creationAvailableDuringRefresh = await evaluate("!document.querySelector('[data-chat-new]').disabled");
    await evaluate('window.restoreCatalogueFetch(); window.releaseCatalogueRefresh()');
    if (!creationAvailableDuringRefresh) throw Error('Atualizar a lista não deve desabilitar Nova conversa.');
    if (!await evaluate("!document.querySelector('.chat-thread-subtitle') && document.documentElement.scrollWidth <= innerWidth")) throw Error('O título manteve subtítulo ou o chat móvel excedeu a largura.');
    await checkTitle();
    await typeDraft('Rascunho preservado');
    await checkMobileBack('Primeira', 'Rascunho preservado');
    await checkCatalogueMenu('Primeira', 'Conversa secundária', 'Rascunho preservado', async name => {
        const id = await evaluate(`${row(name)}.dataset.chatThread`);
        await evaluate(`(() => {
            const original = window.fetch.bind(window);
            window.previewedFiles = [];
            window.fetch = (resource, options) => {
                const path = new URL(resource, location.href).pathname;
                if (path.endsWith('/attachments')) window.previewedFiles.push(path);
                return original(resource, options);
            };
        })()`);
        await rowAction(name, 'files');
        await waitFor(`document.querySelector('[data-chat]').dataset.chatPanel === 'files'
            && document.querySelector('#chat-files-title').textContent.includes(${JSON.stringify(name)})
            && window.previewedFiles.includes(${JSON.stringify('/api/conversations/' + id + '/attachments')})`,
            'Arquivos pela lista não consultaram a conversa da linha.');
    });
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-customize-settings]');
    await evaluate("document.querySelector('[data-chat-comments-select]').value = 'true'");
    await click('[data-chat-customize-save]');
    const preferencesNotice = '#portal-notifications [data-portal-notification=success] p';
    await waitFor(`document.querySelector(${JSON.stringify(preferencesNotice)})?.textContent === 'Preferências da conversa salvas.'`,
        'Salvar as preferências deve mostrar confirmação no topo.');
    if (!await evaluate("!document.querySelector('[data-chat-composer] [data-portal-notification], [data-chat-live-feedback]')")) throw Error('A confirmação ficou no compositor.');
    await click(preferencesNotice);
    await waitFor(`!document.querySelector(${JSON.stringify(preferencesNotice)})`, 'Tocar na confirmação do topo deve descartá-la.');

    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="unread"]');
    await waitFor(newConversation, 'Marcar a conversa aberta como não lida deve voltar ao compositor.');
    await command('Page.reload');
    await waitFor(`${newConversation} && document.querySelector('[data-chat-live-list=recent] [data-chat-thread]')`,
        'A recarga abriu outra conversa depois da marcação.');
    await click('[data-chat-show="threads"]');
    await waitFor(unreadDot('Primeira'), 'A marcação manual se perdeu na recarga.');
    const firstId = await evaluate(`${row('Primeira')}.dataset.chatThread`);
    await pick('Primeira');
    const firstDot = `[data-chat-thread="${firstId}"] .chat-thread-unread`;
    await waitFor(`!document.querySelector(${JSON.stringify(firstDot)})`, 'Reabrir a conversa deve limpar a marcação manual.');

    await action('archive');
    if (!await evaluate("document.activeElement.matches('[data-chat-lifecycle-cancel]')")) throw Error('O foco inicial da confirmação deve ficar em Cancelar.');
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await waitFor(closed + " && document.querySelector('[data-chat-title]').textContent === 'Primeira'", 'Cancelar alterou a conversa.');
    await action('archive');
    await evaluate(`(async () => {
        const dialog = document.querySelector('[data-chat-lifecycle-dialog]');
        const closedEvent = new Promise(resolve => dialog.addEventListener('close', resolve, {once:true}));
        document.querySelector('[data-chat-lifecycle-cancel]').click();
        document.querySelector('[data-chat-conversation-menu]').click();
        document.querySelector('[data-chat-archive]').click();
        await closedEvent;
    })()`);
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open", 'A confirmação não reabriu.');
    await confirm();
    await waitFor(`${closed} && ${newConversation}`, 'Arquivar a conversa aberta deve voltar ao compositor.');
    await command('Page.reload');
    await waitFor(`${newConversation} && document.querySelector('[data-chat-live-list=recent] [data-chat-thread]')`,
        'A recarga selecionou a primeira conversa depois do arquivamento.');
    await click('[data-chat-show="threads"]');
    await waitFor(`${row('Em fila')} && !(${row('Primeira')})`, 'A conversa arquivada ficou no catálogo ativo.');
    await click('[data-chat-show-archived]');
    await pick('Primeira');
    await waitFor("document.querySelector('[data-chat-composer]').hidden && !document.querySelector('[data-chat-restore-archived]').hidden && document.querySelector('[data-chat-live-history]').textContent.includes('Resposta preservada')", 'A conversa arquivada precisa manter histórico legível e compositor recolhido.');
    await action('restore');
    await confirm();
    await waitFor(closed + ' && !(' + row('Primeira') + ')', 'A conversa restaurada ficou no histórico arquivado.');
    await click('[data-chat-show-active]');
    await pick('Primeira');
    await waitFor("document.querySelector('[data-chat-send]:enabled') && document.querySelector('[data-chat-input]').placeholder.includes('Sincronizando')", 'O botão deve permitir consultar o motivo do bloqueio durante a sincronização.');
    await click('[data-chat-send]');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=warning]')?.textContent.includes('sincronizando com o Codex') && document.querySelector('[data-chat-input]').value === 'Rascunho preservado'", 'O envio durante a sincronização deve explicar o bloqueio e manter o rascunho.');
    if (!await evaluate("fetch('/api/conversations/' + sessionStorage.getItem('onmyoji.chat.active') + '/messages?limit=1').then(response => response.ok)")) throw Error('A consulta que libera a restauração falhou.');
    await waitFor("document.querySelector('[data-chat-input]').value === 'Rascunho preservado' && !document.querySelector('[data-chat-input]').placeholder.includes('Sincronizando')", 'A restauração não terminou ou perdeu o rascunho.');

    await evaluate(`window.removedId = sessionStorage.getItem('onmyoji.chat.active');
        sessionStorage.setItem('onmyoji.chat.pending.' + removedId, 'fixture');
        sessionStorage.setItem('onmyoji.chat.anchor.' + removedId, 'fixture');`);
    await action('delete');
    if (!await evaluate("document.querySelector('[data-chat-lifecycle-effect]').textContent.includes('definitivamente')")) throw Error('A confirmação de exclusão não informa o efeito.');
    const edited = await evaluate(`(async () => {
        const path = '/api/conversations/' + removedId;
        const { conversation } = await fetch(path + '/messages').then(response => response.json());
        const updated = await fetch(path, {method:'PATCH', headers:{'Content-Type':'application/json', 'X-CSRF-Token':document.querySelector('[data-chat]').dataset.chatCsrf},
            body: JSON.stringify({revision:conversation.revision, title:'Primeira revisada'})});
        return updated.ok;
    })()`);
    if (!edited) throw Error('A outra sessão não conseguiu alterar a revisão.');
    await confirm();
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open && document.querySelector('[data-chat-lifecycle-effect]').textContent.includes('Primeira revisada') && document.querySelector('[data-chat-lifecycle-dialog] [data-portal-notification=warning] p')?.textContent.includes('alterada')", 'A revisão concorrente deve pedir nova confirmação.');
    await confirm();
    await waitFor(closed + ' && !(' + row('Primeira revisada') + ')', 'A excluída voltou ao catálogo.');
    if (!await evaluate("sessionStorage.getItem('onmyoji.chat.pending.' + removedId) === null && sessionStorage.getItem('onmyoji.chat.anchor.' + removedId) === null")) throw Error('A exclusão manteve rascunho pendente ou posição de leitura.');

    await pick('Em fila');
    await action('delete');
    await confirm();
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open && document.querySelector('[data-chat-lifecycle-dialog] [data-portal-notification=warning] p')?.textContent.includes('andamento')", 'A exclusão de conversa ocupada deve manter o diálogo e explicar o bloqueio.');
    await click('[data-chat-lifecycle-dialog] [data-portal-notification=warning] p');
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open && !document.querySelector('[data-chat-lifecycle-dialog] [data-portal-notification]')", 'Descartar o aviso deve preservar a confirmação.');
    await click('[data-chat-lifecycle-cancel]');
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Em fila' && !(" + row('Primeira revisada') + ')', 'A recarga restabeleceu a conversa excluída ou perdeu a seleção.');
"""

DEMO_CHECK = BROWSER_ACTIONS + r"""
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Prévia do portal' && !document.querySelector('[data-chat-conversation-menu]').disabled", 'A prévia não abriu.');
    await waitFor(`(() => {
        const field = document.querySelector('[data-chat-input]').getBoundingClientRect();
        const attach = document.querySelector('[data-chat-attach]').getBoundingClientRect();
        const send = document.querySelector('[data-chat-send]').getBoundingClientRect();
        return field.width > 0 && field.bottom <= Math.min(attach.top, send.top)
            && Math.abs(field.left - attach.left) < 1 && Math.abs(field.right - send.right) < 1;
    })()`, 'O campo da prévia deve ocupar a linha acima das ferramentas e do envio.');
    if (!await evaluate("document.querySelector('[data-chat-send]:enabled')")) throw Error('A prévia desabilitou o envio vazio.');
    await click('[data-chat-send]');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=warning]')?.textContent.includes('Digite uma mensagem ou anexe um arquivo.')", 'A prévia não explicou o que falta para enviar.');
    if (!await evaluate(`document.querySelectorAll('.chat-header-actions [aria-controls="chat-details"]').length === 1
        && document.querySelector('[data-chat-menu] [data-chat-menu-action="files"]') !== null`)) {
        throw Error('Os arquivos da prévia devem ter uma única entrada no menu.');
    }
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="files"]');
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'files'", 'O menu não abriu os arquivos da prévia.');
    await click('[data-chat-close-files]');
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'messages' && document.activeElement.matches('[data-chat-conversation-menu]')", 'Fechar os arquivos da prévia não devolveu o foco ao botão de menu.');
    await checkTitle();
    await typeDraft('Rascunho local');
    const escape = () => command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    const total = await evaluate("document.querySelectorAll('[data-chat-thread]').length");
    const count = "document.querySelectorAll('[data-chat-thread]').length";
    const noThread = "!document.querySelector('[data-chat]').hasAttribute('data-chat-has-conversation') && document.querySelector('[data-chat]').dataset.chatPanel === 'messages'";
    const emptyComposer = `${noThread} && document.querySelector('[data-chat-input]').value === ''`;
    await resize(1440, 900);
    await click('[data-chat-conversation-menu]');
    await escape();
    await waitFor("document.querySelector('[data-chat-menu]').hidden && document.querySelector('[data-chat]').hasAttribute('data-chat-has-conversation')",
        'Escape deve fechar o menu antes de fechar a conversa.');
    await escape();
    await waitFor(`${emptyComposer} && document.activeElement.matches('[data-chat-input]')
        && !document.querySelector('[data-chat-title]').getClientRects().length && !document.querySelector('[data-chat-timeline]').getClientRects().length`,
        'Fechar a conversa no desktop deve manter apenas o compositor e focar o campo vazio.');
    await click('[data-chat-send]');
    await waitFor(`${count} === ${total} && document.querySelector('#portal-notifications [data-portal-notification=warning]')?.textContent.includes('Digite uma mensagem')`,
        'Enviar sem conteúdo deve avisar e manter a lista de conversas intacta.');
    await evaluate(`(() => {
        const picker = document.querySelector('[data-chat-picker]');
        const chosen = new DataTransfer();
        chosen.items.add(new File(['Prévia'], 'relatorio.txt', {type: 'text/plain'}));
        picker.files = chosen.files;
        picker.dispatchEvent(new Event('change', {bubbles: true}));
    })()`);
    await click('[data-chat-voice]');
    await waitFor("!document.querySelector('[data-chat-voice-preview]').hidden", 'O áudio de demonstração deve abrir mesmo sem conversa.');
    await click('[data-chat-add-voice]');
    const draftNames = "Array.from(document.querySelectorAll('[data-chat-draft-name]'), node => node.textContent).join('|')";
    await resize(360, 800);
    await click('[data-chat-show="threads"]');
    await click('[data-chat-new]');
    await waitFor(`${emptyComposer} && ${count} === ${total} && ${draftNames} === 'relatorio.txt|Áudio de demonstração'
        && document.querySelector('[data-chat-show="threads"]').getClientRects().length`,
        'Nova conversa deve abrir o compositor no celular e manter o rascunho independente, sem criar um cartão.');
    await click('[data-chat-send]');
    await waitFor(`${count} === ${total + 1} && document.querySelector('[data-chat-thread^="demo-"] [data-chat-thread-title]')?.textContent === 'relatorio.txt'
        && document.querySelector('[data-chat-title]').textContent === 'relatorio.txt'
        && Array.from(document.querySelectorAll('[data-chat-history]:not([hidden]) [data-chat-message-files] .chat-message-file'), node => node.textContent)
            .join('|') === 'relatorio.txt|Áudio de demonstração'`,
        'O primeiro envio com anexos deve criar a conversa local e incluir o arquivo e o áudio.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="files"]');
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'files'", 'Os arquivos da nova conversa não abriram.');
    await escape();
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'messages' && document.querySelector('[data-chat-title]').textContent === 'relatorio.txt'",
        'O primeiro Escape deve fechar os arquivos e manter a conversa no celular.');
    await escape();
    await waitFor(emptyComposer, 'O segundo Escape deve voltar à área de mensagens com o compositor vazio.');
    await click('[data-chat-show="threads"]');
    await pick('Prévia do portal');
    if (!await evaluate("document.querySelector('[data-chat-input]').value === 'Rascunho local'")) throw Error('Fechar a conversa perdeu seu rascunho.');
    await checkMobileBack('Prévia do portal', 'Rascunho local');
    await checkCatalogueMenu('Prévia do portal', 'Gateway e integrações', 'Rascunho local', async name => {
        await rowAction(name, 'files');
        await waitFor(`document.querySelector('[data-chat]').dataset.chatPanel === 'files'
            && [...document.querySelectorAll('[data-chat-region="files"] [data-chat-files]')]
                .some(panel => panel.getClientRects().length && panel.textContent.includes('verificacao-integracoes.txt'))`,
            'Arquivos pela lista mostraram outra conversa na prévia.');
    });
    await action('archive');
    await confirm();
    await waitFor(`${closed} && ${newConversation}`, 'Arquivar na prévia deve voltar ao compositor.');
    await click('[data-chat-show="threads"]');
    await waitFor(`!(${row('Prévia do portal')})`, 'A prévia arquivada ficou no catálogo ativo.');
    await click('[data-chat-show-archived]');
    await pick('Prévia do portal');
    if (!await evaluate("document.querySelector('[data-chat-composer]').hidden")) throw Error('A prévia arquivada aceitou edição.');
    await action('restore');
    await confirm();
    await waitFor(closed + ' && !(' + row('Prévia do portal') + ')', 'A prévia restaurada ficou no catálogo arquivado.');
    await click('[data-chat-show-active]');
    await pick('Prévia do portal');
    if (!await evaluate("document.querySelector('[data-chat-input]').value === 'Rascunho local'")) throw Error('A prévia perdeu o rascunho.');
    await action('delete');
    await confirm();
    await waitFor(closed + ' && !(' + row('Prévia do portal') + ')', 'A conversa excluída continuou na prévia.');
    await click('[data-chat-show-archived]');
    if (await evaluate(row('Prévia do portal'))) throw Error('A conversa excluída voltou no arquivo da prévia.');
"""


@pytest.mark.parametrize("live", [True, False], ids=["real", "previa"])
def test_double_click_renames_conversation_from_list_and_title(tmp_path, monkeypatch, live):
    """A lista e o cabeçalho abrem o diálogo com o título da conversa clicada."""
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with ExitStack() as resources:
        if live:
            owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
            (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
            gateway = gateway_for(tmp_path)
            resources.enter_context(closing(gateway.database))
            monkeypatch.setattr(gateway, "_app_client", lambda: SimpleNamespace(
                request=lambda *_args, **_kwargs: {}, process_epoch="fixture"))
            gateway.store.web_create(owner, "Conversa secundária")
            gateway.store.web_create(owner, "Primeira")
            resources.enter_context(closing(start_web_conversations(gateway)))
        url, process = resources.enter_context(panel(php, tmp_path, monkeypatch))
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, POINTER_ACTIONS + r"""
            await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
            await command('Page.navigate', {url: base + '/?section=conversas'});
            const title = "document.querySelector('[data-chat-title]')";
            const rowTitle = `Array.from(document.querySelectorAll('[data-chat-thread]:not([aria-current]) [data-chat-thread-title]'))
                .find(item => item.getClientRects().length)`;
            const dialog = "document.querySelector('[data-chat-rename-dialog]')";
            const input = "document.querySelector('[data-chat-rename-input]')";
            const checkDialog = (name, detail) => waitFor(`${dialog}.open && ${input}.value === ${JSON.stringify(name)}`, detail);
            await waitFor(`document.querySelector('[data-chat-conversation-menu]:enabled') && ${rowTitle}`, 'O catálogo não abriu com duas conversas.');
            const target = await evaluate(`${rowTitle}.textContent`);
            await pressElement(rowTitle, 1, 2);
            await checkDialog(target, 'O duplo clique na lista deve identificar a conversa da linha.');
            await evaluate("document.querySelector('[data-chat-rename-cancel]').click()");

            await pressElement(title, 1);
            if (await evaluate(`${dialog}.open`)) throw Error('Um clique no título não deve abrir o diálogo.');
            await pressElement(title, 1, 2);
            await checkDialog(target, 'O duplo clique no título deve identificar a conversa aberta.');
            await evaluate(`${input}.value = 'Título atualizado'; document.querySelector('[data-chat-rename-save]').click()`);
            await waitFor(`!${dialog}.open && ${title}.textContent === 'Título atualizado'
                && document.querySelector('[data-chat-thread][aria-current] [data-chat-thread-title]').textContent === 'Título atualizado'`,
                'Salvar pelo título deve atualizar o cabeçalho e a lista.');
        """)


@pytest.mark.parametrize("live", [True, False], ids=["real", "previa"])
def test_conversation_lifecycle_on_mobile(tmp_path, monkeypatch, live):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    if not live:
        with panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, DEMO_CHECK)
        return

    gateway = gateway_for(tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    let_restore_finish = Event()
    codex_folder = "sessions"

    def codex_request(method, params, **_kwargs):
        nonlocal codex_folder
        thread_id = params["threadId"]
        assert thread_id == "thread-fixture"
        if method == "thread/read":
            return {"thread": {
                "id": thread_id,
                "path": str(codex_home(tmp_path) / codex_folder / "rollout-fixture.jsonl"),
                "status": {"type": "idle"},
            }}
        if method == "thread/unarchive":
            assert codex_folder == "archived_sessions"
            assert let_restore_finish.wait(12), "O navegador não consultou a restauração pendente."
            codex_folder = "sessions"
            return {"thread": {"id": thread_id}}
        if method == "thread/archive":
            assert codex_folder == "sessions"
            codex_folder = "archived_sessions"
            return {}
        assert method == "thread/delete" and codex_folder == "sessions"
        return {}

    monkeypatch.setattr(gateway, "_app_client", lambda: SimpleNamespace(request=codex_request))
    store = gateway.store
    with closing(gateway.database):
        busy = store.web_create(owner, "Em fila")
        store.web_submit(owner, busy["id"], uuid4().hex, "Aguardando execução")
        store.web_create(owner, "Conversa secundária")
        initial = store.web_create(owner, "Primeira")
        store.web_update_preferences(owner, initial["id"], revision=initial["revision"], pinned=True)
        store.web_submit(owner, initial["id"], uuid4().hex, "Mensagem preservada")
        conversation = "web:" + initial["id"]
        inbox = store.next_input(conversation, 0)["id"]
        execution = store.reserve(conversation, 0, inbox, 30)
        store.bind(execution, "fixture", "thread-fixture", "turn-fixture")
        operation = store.operation(inbox, execution, "turn/start", None)
        store.operation_result(operation, "accepted")
        store.save_terminal_output(execution, "completed", "Resposta preservada", "item-fixture", "text", False)
        with gateway.database:
            gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", ("thread-fixture", conversation))
        web_history = store.web_history

        def history(*args, **kwargs):
            result = web_history(*args, **kwargs)
            record = result["conversation"]
            if kwargs.get("limit") == 1 and record["id"] == initial["id"] and record.get("sync_pending") and not record.get("archived"):
                let_restore_finish.set()
            return result

        monkeypatch.setattr(store, "web_history", history)
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            try:
                sign_in(browser, url, server=process)
                run_browser_check(tmp_path, url, cookies, LIVE_CHECK)
                assert let_restore_finish.is_set()
            finally:
                let_restore_finish.set()
