"""Valida navegação, concorrência e leitura pelo chat publicado pelo PHP."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import shutil
from types import SimpleNamespace
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check
from webui import start


CHAT_CHECK = r"""
    await command('Emulation.setFocusEmulationEnabled', {enabled: true});
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {
        width, height, deviceScaleFactor: 1, mobile: false
    });
    const click = (selector) => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const type = (selector, value) => evaluate(`(() => {
        const field = document.querySelector(${JSON.stringify(selector)});
        field.value = ${JSON.stringify(value)};
        field.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await resize(3840, 2160);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-thread]') && document.querySelector('[data-chat-title]').textContent === 'Sessão longa'", 'A conversa mais recente não abriu.');
    await waitFor("document.querySelectorAll('.chat-message').length === 20", 'A abertura deve trazer somente a página recente.');
    if (await evaluate("document.querySelector('[data-chat-live-history]').textContent.includes('Etapa inicial 1.')")) throw Error('A primeira página exibiu mensagens antigas.');
    if (!await evaluate("document.querySelector('.chat-code code').textContent === '<b>texto</b>\\n' && !document.querySelector('.chat-code b') && document.querySelector('[data-chat-message-text] strong')?.textContent === 'Exemplo' && document.querySelector('[data-chat-live-history] li > code')")) throw Error('Formatação da mensagem ou escape de HTML incorretos.');
    if (!await evaluate("document.querySelector('[data-chat-message-text] a')?.href === 'https://example.org/guia' && document.querySelectorAll('[data-chat-message-text] a').length === 1")) throw Error('O histórico deve abrir apenas links HTTP e HTTPS.');
    if (!await evaluate(`(() => {
        const body = document.querySelector('.chat-message-assistant [data-chat-message-text] h2')?.parentElement;
        return body?.querySelector('h2')?.textContent === 'Acompanhamento'
            && body.querySelector('blockquote em')?.textContent === 'Em revisão'
            && body.querySelector('del')?.textContent === 'antigo'
            && body.querySelector('td[align=right]')?.textContent === '42'
            && body.querySelector('td[rowspan="2"] b')?.textContent === 'Concluído'
            && !body.querySelector('img, [style], [id], .classe-da-mensagem');
    })()`)) throw Error('Títulos, citação, tabelas ou formatação HTML incorretos.');
    await resize(320, 568);
    await waitFor(`document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.chat-table-scroll')]
        .some(region => region.scrollWidth > region.clientWidth)`, 'A tabela larga deve rolar dentro da mensagem no celular.');
    if (!await evaluate(`(() => {
        const block = document.querySelector('.chat-code');
        const wrap = block.querySelector('[data-chat-wrap]');
        const copy = block.querySelector('[data-chat-copy]');
        const pre = block.querySelector('pre');
        pre.firstElementChild.append('x'.repeat(200));
        const scrolls = () => pre.scrollWidth > pre.clientWidth;
        if (wrap.nextElementSibling !== copy || wrap.textContent.trim() || copy.textContent.trim()
            || wrap.getAttribute('aria-pressed') !== 'false' || !scrolls()) return false;
        wrap.click();
        return wrap.getAttribute('aria-pressed') === 'true' && !scrolls();
    })()`)) throw Error('O botão deve quebrar palavras longas dentro do bloco e aparecer à esquerda de copiar.');
    await evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: async text => { window.fixtureClipboard = text; }}})");
    await click('[data-chat-live-history] [data-chat-copy]');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=success] p')?.textContent === 'Código copiado.'", 'O bloco de código não confirmou a cópia.');
    if (!await evaluate("window.fixtureClipboard === '<b>texto</b>\\n' + 'x'.repeat(200)")) throw Error('A quebra visual alterou o conteúdo copiado.');
    await click('[data-chat-live-history] [data-chat-wrap]');
    if (!await evaluate(`(() => {
        const block = document.querySelector('.chat-code');
        const pre = block.querySelector('pre');
        const restored = block.querySelector('[data-chat-wrap]').getAttribute('aria-pressed') === 'false'
            && pre.scrollWidth > pre.clientWidth;
        pre.firstElementChild.lastChild.remove();
        return restored;
    })()`)) throw Error('Desativar a quebra deve restaurar a rolagem horizontal.');
    const userCopy = '.chat-message-user:has(h2) [data-chat-message-action="copy"]';
    await waitFor(`document.querySelector(${JSON.stringify(userCopy)})?.getBoundingClientRect().width > 0`,
        'A ação de cópia da mensagem não apareceu no celular.');
    await click(userCopy);
    await waitFor(`[...document.querySelectorAll('#portal-notifications [data-portal-notification=success] p')]
        .some(node => node.textContent === 'Mensagem copiada.')`, 'A cópia da mensagem não foi confirmada.');
    if (!await evaluate(`window.fixtureClipboard === ${JSON.stringify('## Etapa inicial 14.\n\n  - Café\n  - Chá')}`)) {
        throw Error('A cópia da mensagem deve preservar a sintaxe Markdown, a indentação e as quebras de linha.');
    }
    await resize(3840, 2160);
    await evaluate(`window.prompt = (_question, suggestedTitle) => suggestedTitle;
        window.fixtureFetch = window.fetch;
        window.fetch = (path, options) => {
            if (!String(path).includes('/fork/')) return window.fixtureFetch(path, options);
            return new Promise(resolve => {
                window.finishFork = () => resolve(new Response('{"error":{"code":"fork_unavailable"}}', {status:409}));
            });
        };`);
    if (!await evaluate(`(() => {
        const button = document.querySelector('[data-chat-message-action=fork]:enabled');
        return button?.getAttribute('aria-label') === 'Ramificar conversa a partir desta resposta'
            && button.querySelectorAll('svg circle').length === 3 && !!button.querySelector('svg path');
    })()`)) throw Error('O botão de fork deve usar o desenho de ramificação e manter seu nome acessível.');
    await click('[data-chat-message-action=fork]:enabled');
    await waitFor(`[...document.querySelectorAll('[data-chat-fork-status][role=status]')].some(node => node.textContent === 'Ramificando conversa…')
        && document.querySelector('[data-chat-message-action=fork][aria-busy=true]')
        && !document.querySelector('#portal-notifications').textContent.includes('Ramificando conversa')`, 'O andamento da ramificação não ficou na resposta.');
    await evaluate("window.finishFork(); window.fetch = window.fixtureFetch");
    await waitFor(`[...document.querySelectorAll('[data-chat-fork-status]')].some(node => node.textContent.includes('ainda não pode ser ramificada'))
        && !document.querySelector('[data-chat-message-action=fork][aria-busy=true]')`, 'O resultado da ramificação ficou fora da resposta de origem.');
    await click('[data-chat-live-older]');
    await waitFor("document.querySelectorAll('.chat-message').length === 28 && document.querySelector('[data-chat-live-history]').textContent.includes('Etapa inicial 1.')", 'Faltam mensagens anteriores.');
    await resize(1366, 768);
    await evaluate("document.querySelector('[data-chat-sequence=\"3\"]').scrollIntoView({block: 'start'})");
    await waitFor("Object.entries(sessionStorage).some(([k,v]) => k.startsWith('onmyoji.chat.anchor.') && JSON.parse(v).sequence <= 3)", 'A posição de leitura não foi registrada.');
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-sequence=\"3\"]') && document.querySelector('[data-chat-live-latest]:not([hidden])')", 'A recarga perdeu o ponto de leitura antes da última página.');
    if (!await evaluate("Math.abs(document.querySelector('[data-chat-sequence=\"3\"]').getBoundingClientRect().top - document.querySelector('[data-chat-timeline]').getBoundingClientRect().top) < 8")) throw Error('A mensagem reapareceu fora da posição de leitura.');
    await click('[data-chat-live-latest]');
    await waitFor("document.querySelector('[data-chat-sequence=\"28\"]') && document.querySelector('[data-chat-live-latest]').hidden", 'O retorno às mensagens recentes falhou.');
    await click('[data-chat-live-more]');
    await waitFor("[...document.querySelectorAll('[data-chat-thread-title]')].some(e => e.textContent === 'Primeiro tópico')", 'O catálogo não trouxe a próxima página.');
    const searchField = "document.querySelector('[data-chat-search]')";
    const searchButton = "document.querySelector('[data-chat-search-open]')";
    if (await evaluate(`${searchButton}.getAttribute('aria-expanded') !== 'false'`)) throw Error('A busca deve começar recolhida.');
    await click('[data-chat-search-open]');
    await waitFor(`document.activeElement === ${searchField}`, 'A lupa não colocou o foco na busca.');
    await evaluate(`${searchButton}.focus()`);
    await waitFor(`${searchButton}.getAttribute('aria-expanded') === 'false'`, 'A busca vazia não fechou ao perder o foco.');
    await click('[data-chat-search-open]');
    await type('[data-chat-search]', 'projecao');
    await waitFor("document.querySelectorAll('[data-chat-thread]').length === 1 && document.querySelector('[data-chat-thread-title]').textContent === 'Primeiro tópico'", 'A busca não encontrou o conteúdo antigo.');
    await evaluate(`${searchButton}.focus()`);
    if (await evaluate(`${searchButton}.getAttribute('aria-expanded') !== 'true'`)) throw Error('A busca preenchida deve continuar aberta.');
    await click('[data-chat-search-clear]');
    await waitFor(`${searchField}.value === '' && document.activeElement === ${searchField} && document.querySelectorAll('[data-chat-thread]').length > 1`, 'Limpar busca não restaurou a lista nem o foco.');
    await type('[data-chat-search]', 'projecao');
    await waitFor("document.querySelectorAll('[data-chat-thread]').length === 1 && document.querySelector('[data-chat-thread-title]').textContent === 'Primeiro tópico'", 'Não foi possível buscar novamente.');
    await click('[data-chat-live-pin]');
    await waitFor("document.querySelector('[data-chat-live-list=pinned] [data-chat-live-pin]')?.getAttribute('aria-pressed') === 'true'", 'A conversa não foi fixada.');
    await click('[data-chat-thread]');
    await waitFor("document.querySelector('[data-chat-title]').textContent === 'Primeiro tópico'", 'A busca não abriu a conversa selecionada.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-rename]');
    await type('[data-chat-rename-input]', 'Revisão no celular');
    const concurrent = await evaluate(`(async () => {
        const id = document.querySelector('[data-chat-thread]').dataset.chatThread;
        const path = '/api/conversations/' + id;
        const { conversation } = await (await fetch(path + '/messages')).json();
        return (await fetch(path, {method: 'PATCH', headers: {'Content-Type': 'application/json',
            'X-CSRF-Token': document.querySelector('[data-chat-live]').dataset.chatCsrf},
            body: JSON.stringify({revision: conversation.revision, title: 'Título de outra aba'})})).status;
    })()`);
    if (concurrent !== 200) throw Error('A edição concorrente da segunda aba falhou.');
    await click('[data-chat-rename-save]');
    await waitFor("document.querySelector('dialog[open] [data-portal-notification=warning]') && document.querySelector('[data-chat-rename-input]').value === 'Revisão no celular'", 'O conflito descartou o texto digitado.');
    await click('[data-chat-rename-save]');
    await waitFor("!document.querySelector('[data-chat-rename-dialog]').open && document.querySelector('[data-chat-title]').textContent === 'Revisão no celular'", 'Não foi possível confirmar a renomeação.');
    await resize(320, 568);
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Revisão no celular' && document.querySelector('[data-chat-live-list=pinned] [data-chat-thread-title]')?.textContent === 'Revisão no celular'", 'A conversa aberta e a fixação não sobreviveram à recarga.');
    await click('[data-chat-show=threads]');
    await waitFor("document.querySelector('[data-chat-live]').dataset.chatPanel === 'threads'", 'O menu de conversas não abriu no celular.');
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('[data-chat-region=messages]').inert")) throw Error('A lista móvel ultrapassou a tela ou reteve foco no painel fechado.');
    await click('[data-chat-live-list=pinned] [data-chat-thread]');
    await waitFor("document.querySelector('[data-chat-live]').dataset.chatPanel === 'messages' && document.querySelector('[data-chat-live-history]').textContent.includes('projeção')", 'A conversa não voltou à tela no celular.');
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('[data-chat-region=threads]').inert")) throw Error('O chat móvel ultrapassou a tela ou reteve foco no menu.');
    await click('[data-chat-show=threads]');
    await evaluate(`window.fixtureFetch = window.fetch; window.catalogueFailures = 0;
        window.fetch = (path, options) => {
            if (!String(path).startsWith('/api/conversations?')) return window.fixtureFetch(path, options);
            window.catalogueFailures++;
            const code = window.catalogueFailureCode || 'service_unavailable';
            return Promise.resolve(new Response(JSON.stringify({error:{code}}), {status: 503}));
        }`);
    await click('[data-chat-search-open]');
    await type('[data-chat-search]', 'projecao');
    const listFeedback = "document.querySelector('[data-chat-list-feedback][role=status]')";
    const listRetry = "document.querySelector('[data-chat-live-retry=list]')";
    const noToast = "!document.querySelector('#portal-notifications [data-portal-notification=error]')";
    await waitFor(`${listFeedback}?.textContent.includes('Gateway de Conversas indisponível') && !${listRetry}.hidden
        && !document.querySelector('[data-chat-new]').disabled && ${noToast}`, 'A falha temporária do catálogo deve aparecer junto à lista sem desabilitar Nova conversa.');
    await evaluate("window.previousFailures = window.catalogueFailures; window.dispatchEvent(new Event('online'))");
    await waitFor("window.catalogueFailures > window.previousFailures && !document.querySelector('[data-chat-live-catalogue]').hasAttribute('aria-busy')", 'A sondagem não consultou o Gateway novamente.');
    if (!await evaluate(`${noToast} && !${listRetry}.hidden`)) throw Error('A sondagem abriu um aviso global ou ocultou a nova tentativa.');
    await evaluate("window.catalogueFailureCode = 'execution_options_unavailable'");
    await click('[data-chat-live-retry=list]');
    await waitFor(`!${listFeedback}.textContent.includes('Gateway de Conversas') && ${listFeedback}.textContent.includes('Tente novamente')`,
        'Um erro específico da operação não deve indicar queda do Gateway de Conversas.');
    await evaluate("window.catalogueFailureCode = ''; window.previousFailures = window.catalogueFailures");
    await click('[data-chat-live-retry=list]');
    await waitFor(`window.catalogueFailures > window.previousFailures && ${listFeedback}.textContent.includes('indisponível')
        && ${noToast}`, 'A falha da nova tentativa explícita deve aparecer junto à lista.');
    await evaluate(`window.fetch = (path, options) => {
        if (path === '/api/conversations' && options?.method === 'POST') {
            window.pendingCreation = (window.pendingCreation || 0) + 1;
            return new Promise(resolve => {
                window.finishCreation = () => resolve(window.fixtureFetch(path, options));
            });
        }
        if (String(path).startsWith('/api/conversations?')) return Promise.resolve(new Response('{}', {status:503}));
        return window.fixtureFetch(path, options);
    }`);
    await click('[data-chat-new]');
    await waitFor("!document.querySelector('[data-chat]').hasAttribute('data-chat-has-conversation') && !document.querySelector('[data-chat-input]').disabled",
        'Nova conversa precisa deixar o compositor disponível sem abrir um cartão vazio.');
    if (await evaluate('Boolean(window.pendingCreation)')) throw Error('Abrir o compositor iniciou uma criação antes do envio.');
    await type('[data-chat-input]', 'Conferir agenda');
    await click('[data-chat-send]');
    await waitFor("typeof window.finishCreation === 'function' && document.querySelector('[data-chat-new]').disabled", 'A criação deve bloquear somente sua própria requisição pendente.');
    await click('[data-chat-send]');
    if (await evaluate('window.pendingCreation') !== 1) throw Error('O clique repetido duplicou a criação.');
    await evaluate("window.finishCreation()");
    await waitFor("document.querySelector('[data-chat]').hasAttribute('data-chat-has-conversation') && !document.querySelector('[data-chat-input]').disabled", 'O primeiro envio não abriu a conversa.');
    await waitFor("!document.querySelector('[data-chat-new]').disabled", 'A criação não reabilitou o botão com o catálogo indisponível.');
    await evaluate("window.fetch = window.fixtureFetch; window.dispatchEvent(new Event('online'))");
    await waitFor(`!${listFeedback}.textContent && ${listRetry}.hidden && !document.querySelector('[data-chat-new]').disabled`, 'O catálogo não se recuperou ao reconectar o celular.');
    await waitFor("document.querySelector('[data-chat-title]').textContent === 'Conferir agenda'"
        + " && document.querySelector('[data-chat-queued]:not([hidden]) [data-chat-queued-preview]')?.textContent === 'Conferir agenda'",
        'O primeiro envio não gerou o título da conversa e a mensagem na fila.');
"""


DRAWER_CHECK = r"""
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {
        width, height, deviceScaleFactor: 1, mobile: false
    });
    const select = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const click = selector => evaluate(`${select(selector)}.click()`);
    const drawer = select('[data-settings-drawer]');
    const edge = select('[data-settings-edge], .settings-edge');
    const preview = select('[data-settings-preview]');
    const brand = '[data-settings-toggle]';
    const next = '[data-settings-next]';
    const back = '[data-settings-back]';
    const title = select('[data-settings-title]');
    const mainMenu = select('nav[data-drawer-view=main]');
    const settingsMenu = select('nav[data-drawer-view=settings]');
    const footer = select('.sidebar-footer');
    const chat = select('[data-chat-live]');
    const input = select('[data-chat-input]');
    const activeTitle = `${select('[data-chat-title]')}?.textContent === 'Conversa escolhida'`;
    const selectedRow = `[data-chat-thread=${JSON.stringify(threadId)}]`;
    const mobileList = `${chat}?.dataset.chatPanel === 'threads'
        && ${drawer}.inert && !${select('[data-chat-region=threads]')}.inert
        && ${select('[data-chat-region=messages]')}.inert && document.querySelectorAll('[data-chat-thread]').length === 2`;

    const showsMain = `${drawer}.dataset.settingsView === 'main' && !${mainMenu}.hidden
        && ${settingsMenu}.hidden && !${footer}.hidden
        && ${title}.textContent.trim() === ${select('.brand-name')}.textContent.trim()`;
    const showsSettings = `${drawer}.dataset.settingsView === 'settings' && ${mainMenu}.hidden
        && !${settingsMenu}.hidden && ${footer}.hidden && ${title}.textContent.trim() === 'Configurações'`;

    async function openDrawer() {
        if (await evaluate(`${drawer}.inert`)) await click(brand);
        await waitFor(`!${drawer}.inert && getComputedStyle(${drawer}).visibility === 'visible'`, 'O menu do Shikigami não abriu.');
    }

    async function showSettings() {
        await openDrawer();
        if (await evaluate(`!${mainMenu}.hidden`)) await click(next);
        await waitFor(`(${showsSettings}) && ${settingsMenu}.getClientRects().length && !${mainMenu}.getClientRects().length`,
            'Configurações precisa substituir o menu principal.');
    }

    async function openSection(section) {
        if (section === 'codex' || section === 'skills') await showSettings();
        else {
            await openDrawer();
            if (await evaluate(`!${settingsMenu}.hidden`)) await click(back);
            await waitFor(showsMain, 'O menu principal não abriu.');
        }
        await click(`[data-settings-drawer] a[href="?section=${section}"]`);
        await waitFor(`${select(`[data-portal-view="${section}"]:not([aria-busy=true])`)}`,
            'O menu não abriu ' + section + '.');
    }

    await resize(1366, 768);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`${select(`${selectedRow}:enabled`)} && ${select('[data-settings-toggle]:enabled')}`,
        'A lista inicial não carregou.');
    await click(selectedRow);
    const chosenHistory = `${activeTitle}
        && ${select('[data-chat-live-history] [data-chat-message-text]')}?.textContent === 'Histórico da conversa escolhida'`;
    await waitFor(chosenHistory, 'A conversa escolhida não abriu seu histórico no desktop.');
    if (await evaluate(edge)) throw Error('O gesto não deve depender de uma alça no desktop.');

    await command('Page.navigate', {url: base + '/'});
    await waitFor(`!location.search && ${select(`${selectedRow}:enabled`)}
        && ${select('[data-chat-live-catalogue]:not([aria-busy=true])')}
        && !${select('[data-chat-has-conversation], [data-chat-thread][aria-current], [data-chat-live-history] [data-chat-message-text]')}`,
        'A raiz deve mostrar o catálogo sem abrir a conversa usada anteriormente.');
    await click(selectedRow);
    await waitFor(chosenHistory, 'Selecionar uma conversa na raiz deve abrir seu histórico.');
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(chosenHistory, 'A rota explícita deve restaurar a conversa escolhida.');

    await openDrawer();
    await waitFor(showsMain, 'O logotipo precisa abrir o menu com o nome do Shikigami.');
    await evaluate(`window.initialDrawer = ${drawer}; window.initialDestination = location.href`);
    if (!await evaluate(`(() => {
        const gear = ${select(next)};
        const logout = ${select('.sidebar-footer .admin-logout')};
        return gear.closest('.sidebar-footer') === ${footer} && !gear.closest('.sidebar-scroll')
            && gear.textContent.trim() === 'Configurações' && gear.querySelector('svg')
            && Boolean(gear.compareDocumentPosition(logout) & Node.DOCUMENT_POSITION_FOLLOWING);
    })()`)) throw Error('A engrenagem precisa ficar no rodapé acima da ação de sair.');
    await showSettings();
    if (!await evaluate(`(() => {
        const links = Array.from(${settingsMenu}.querySelectorAll('.section-link'));
        const sections = links.map(link => new URL(link.href).searchParams.get('section'));
        const expected = ['keepass', 'codex', 'cloudflare', 'skills', 'git'];
        return ${drawer} === window.initialDrawer && location.href === window.initialDestination
            && document.activeElement === ${select(back)} && !${footer}.getClientRects().length
            && ${settingsMenu}.querySelector('.navigation-group p').textContent.trim() === 'Geral'
            && sections.filter(section => expected.includes(section)).join(',') === expected.join(',');
    })()`)) throw Error('O menu de configurações precisa abrir Geral, focalizar Voltar e usar o mesmo painel.');
    await click(back);
    await waitFor(`(${showsMain}) && document.activeElement === ${select(next)}`, 'Voltar precisa devolver o foco à engrenagem.');
    await click(brand);

    await resize(360, 740);
    await waitFor(`${chat}.dataset.chatPanel === 'messages' && ${drawer}.inert && ${select('[data-chat-region=threads]')}.inert`,
        'O chat não abriu no celular.');
    await evaluate(`${input}.value = 'Rascunho de navegação'; ${input}.dispatchEvent(new Event('input', {bubbles: true}))`);

    if (await evaluate(edge)) throw Error('O gesto deve funcionar sem alça na borda do celular.');
    const reply = select('.chat-message-assistant [data-chat-message-text]');
    const selectionAllowed = await evaluate(`(() => {
        const text = ${reply}.querySelector('p').firstChild;
        const range = document.createRange();
        range.setStart(text, 0);
        range.setEnd(text, 'Resposta'.length);
        const rect = range.getBoundingClientRect();
        const x = rect.left + rect.width / 2;
        const y = rect.top + rect.height / 2;
        return x > 40 && ${reply}.contains(document.elementFromPoint(x, y))
            && getComputedStyle(text.parentElement).userSelect !== 'none'
            && text.parentElement.dispatchEvent(new Event('selectstart', {bubbles: true, cancelable: true}));
    })()`);
    if (!selectionAllowed) throw Error('O texto fora da área do gesto deve continuar selecionável.');

    await command('Emulation.setTouchEmulationEnabled', {enabled: true});
    const touch = (type, point) => command('Input.dispatchTouchEvent', {type, touchPoints: point ? [{...point, id: 1}] : []});
    const point = (fraction, delta = 0, origin = 25) => ({x: origin + delta, y: Math.round(740 * fraction)});
    const closed = `${drawer}.inert && ${drawer}.getAttribute('aria-hidden') === 'true'
        && ${select(brand)}.getAttribute('aria-expanded') === 'false'
        && !document.documentElement.hasAttribute('data-settings-modal') && !${select('#main-content')}.inert`;
    const revealed = `(${preview}) && getComputedStyle(${drawer}).visibility === 'visible' && ${drawer}.getBoundingClientRect().right`;
    const waitClosed = detail => waitFor(`(${closed}) && !${preview}`, detail);
    const holdEdge = async fraction => {
        const start = point(fraction);
        if (!await evaluate(`(() => {
            const text = ${select('#fixture-edge-text')};
            text.style.top = '${start.y - 8}px';
            return document.elementFromPoint(${start.x}, ${start.y}) === text;
        })()`)) throw Error('O ponto do gesto precisa atingir o texto junto à borda.');
        await touch('touchStart', start);
        await waitFor(`(${closed}) && (${revealed}) >= 24 && (${revealed}) <= 32 && !getSelection().toString()`,
            'Pressionar a borda deve revelar parte da barra lateral sem selecionar texto ou abrir o modal.');
        if (!await evaluate(`(() => {
            const text = ${select('#fixture-edge-text')};
            return getComputedStyle(text).userSelect === 'none'
                && !text.dispatchEvent(new Event('selectstart', {bubbles: true, cancelable: true}));
        })()`)) throw Error('O toque sustentado precisa impedir seleção no texto atingido pela borda.');
    };
    const pullDrawer = async fraction => {
        for (const delta of [30, 65, 95]) await touch('touchMove', point(fraction, delta));
        await waitFor(`(${closed}) && (${revealed}) >= 75 && !getSelection().toString()`,
            'O arrasto deve ampliar a prévia sem selecionar texto nem abrir o menu antes de soltar.');
    };

    const backToList = select('[data-chat-show=threads]');
    const tapPoint = await evaluate(`(() => {
        const button = ${backToList};
        const rect = button.getBoundingClientRect();
        const x = (rect.left + Math.min(rect.right, 40)) / 2;
        const y = rect.top + rect.height / 2;
        return x < 40 && button.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
    })()`);
    if (!tapPoint) throw Error('O botão de voltar à lista deve ser alcançável perto da borda.');
    await touch('touchStart', tapPoint);
    await touch('touchEnd');
    await waitFor(`(${mobileList}) && !${preview}`, 'Um toque rápido perto da borda deve continuar acionando o botão de voltar.');
    await click(selectedRow);
    await waitFor(`(${chosenHistory}) && ${chat}.dataset.chatPanel === 'messages'`, 'A conversa não reabriu após testar o toque.');

    await touch('touchStart', point(1 / 3));
    await touch('touchMove', point(1 / 3, 95));
    await touch('touchEnd');
    await waitClosed('Um arrasto rápido não deve abrir o menu.');
    // O navegador pode interpretar o primeiro arrasto como voltar no histórico.
    if (await evaluate(`${chat}.dataset.chatPanel === 'threads'`)) await click(selectedRow);
    await waitFor(`${chat}.dataset.chatPanel === 'messages'`, 'A conversa precisa estar aberta para testar o próximo gesto.');
    await touch('touchStart', point(1 / 3, 0, 65));
    await new Promise(resolve => setTimeout(resolve, 420));
    await waitClosed('Pressionar fora dos primeiros 40 px não deve revelar o menu.');
    await touch('touchMove', point(1 / 3, 95, 65));
    await touch('touchEnd');
    await waitClosed('Um gesto iniciado fora da faixa não deve abrir o menu.');
    await evaluate(`(() => {
        const text = document.createElement('span');
        text.id = 'fixture-edge-text';
        text.textContent = 'Texto junto à borda';
        Object.assign(text.style, {position: 'fixed', left: '18px', zIndex: '3'});
        document.querySelector('#main-content').appendChild(text);
    })()`);
    await holdEdge(1 / 3);
    await touch('touchEnd');
    await waitClosed('Soltar após a prévia, sem arrastar, deve manter o menu fechado.');
    await holdEdge(2 / 3);
    await pullDrawer(2 / 3);
    await touch('touchCancel');
    await waitClosed('Cancelar o toque depois de arrastar deve recolher a prévia.');
    await holdEdge(1 / 3);
    await pullDrawer(1 / 3);
    await touch('touchEnd');
    await waitFor(`!${drawer}.inert && ${drawer}.getAttribute('aria-modal') === 'true' && ${select(brand)}.getAttribute('aria-expanded') === 'true'
        && ${select('#main-content')}.inert && !${preview}
        && ${drawer}.contains(document.activeElement)`, 'O gesto completo deve abrir o mesmo menu modal e transferir o foco.');
    await evaluate(`${select('#fixture-edge-text')}.remove()`);
    await command('Emulation.setTouchEmulationEnabled', {enabled: false});

    await openSection('conversas');
    await waitFor(mobileList, 'Clicar em Conversas dentro de um chat móvel não abriu a lista.');
    await click(selectedRow);
    await waitFor(`${chat}.dataset.chatPanel === 'messages' && ${activeTitle} && ${input}.value === 'Rascunho de navegação'`,
        'Voltar à lista no chat móvel descartou o rascunho da conversa escolhida.');

    await showSettings();
    await waitFor(`${drawer}.getAttribute('aria-modal') === 'true' && document.activeElement === ${select(back)}`,
        'Configurações no celular precisa manter o menu modal e focalizar Voltar.');
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await waitFor(`${drawer}.inert && document.activeElement === ${select(brand)}`, 'Escape precisa fechar Configurações e devolver o foco ao logotipo.');
    await openDrawer();
    await waitFor(showsMain, 'Reabrir pelo logotipo deve mostrar o menu principal.');
    await openSection('codex');
    await waitFor(`!${chat} && ${drawer}.inert && ${drawer} === window.initialDrawer`,
        'Abrir Codex no celular precisa trocar a seção e fechar o mesmo menu.');
    await openSection('conversas');
    await waitFor(mobileList, 'Voltar das configurações ao chat móvel não abriu a lista.');
    await click(selectedRow);
    await waitFor(`${chat}.dataset.chatPanel === 'messages' && ${activeTitle} && ${input}.value === 'Rascunho de navegação'`,
        'A conversa perdeu o rascunho ao ser fechada pelo menu.');

    await resize(1366, 768);
    await waitFor(`${select(selectedRow)}.getAttribute('aria-current') === 'true'`, 'A versão desktop não marcou a seleção.');
    await openSection('skills');
    await openSection('conversas');
    await waitFor(`${activeTitle} && ${select(selectedRow)}.getAttribute('aria-current') === 'true'`,
        'Voltar a Conversas no desktop perdeu a seleção anterior.');
"""


SEND_CHECK = r"""
    const intercept = function (initialThread) {
        const transport = window.fetch.bind(window);
        sessionStorage.setItem('onmyoji.chat.active', initialThread);
        window.failHistory = true;
        window.sendRequests = [];
        window.fetch = (resource, options) => {
            if (new URL(resource, location.href).pathname.endsWith('/messages')) {
                if (options?.method === 'GET' && failHistory) {
                    return Promise.resolve(new Response('{"error":{"code":"service_unavailable"}}', {status:503}));
                }
                if (options?.method === 'POST') {
                    sendRequests.push(JSON.parse(options.body));
                    if (sendRequests.length === 1) return new Promise(resolve => {
                        window.failSend = () => resolve(new Response('{}', {status:503}));
                    });
                    if (sendRequests.length === 2) return new Promise((_, reject) => {
                        options.signal.addEventListener('abort', () => reject(options.signal.reason), {once:true});
                    });
                }
            }
            return transport(resource, options);
        };
    };
    const select = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const click = selector => evaluate(`${select(selector)}.click()`);
    const send = '[data-chat-send]';
    const input = select('[data-chat-input]');
    const editable = `!${input}.readOnly`;
    const enabled = select(`${send}:enabled`);
    const draft = '  Rascunho não enviado.\n\n  Segunda linha.  ';
    const type = value => evaluate(`${input}.value = ${JSON.stringify(value)};
        ${input}.dispatchEvent(new Event('input', {bubbles:true}));`);
    const preserved = `${input}.value === ${JSON.stringify(draft)}`;
    const notice = (kind, text) => `${select(`#portal-notifications [data-portal-notification=${kind}]`)}?.textContent.includes(${JSON.stringify(text)})`;
    const historyFeedback = select('[data-chat-history-feedback][role=status]');
    const composerFeedback = select('[data-chat-composer-feedback][role=status]');
    const historyError = `${historyFeedback}?.textContent.includes('Gateway de Conversas indisponível')`;
    const pendingToast = `${select('#portal-notifications')}.textContent.includes('Enviando mensagem')`;
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source:`(${intercept})(${JSON.stringify(initialThread)})`});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor(`${select('[data-chat-title]')}?.textContent === 'Teste de envio' && ${historyError}
        && !${select('[data-chat-live-retry=history]')}.hidden && !(${notice('error', 'Gateway de Conversas indisponível')}) && ${enabled}`,
        'A falha inicial deve aparecer junto ao histórico e manter a nova tentativa.');
    await type(draft);
    await click(send);
    await waitFor(`${historyError} && ${preserved} && sendRequests.length === 0`, 'O clique deve explicar a indisponibilidade do histórico sem enviar nem limpar o texto.');
    await evaluate("window.failHistory = false");
    await waitFor(`${select('[data-chat-live-retry=history]:enabled')}`, 'A tentativa de histórico não ficou disponível.');
    await click('[data-chat-live-retry=history]');
    await waitFor(`${select('[data-chat-live-history]')}.textContent.includes('Escreva uma mensagem para começar.')`, 'O histórico não se recuperou.');

    await type('  ');
    await click(send);
    await waitFor(`${notice('warning', 'Digite uma mensagem ou anexe um arquivo.')} && sendRequests.length === 0`, 'A tentativa vazia não explicou o que falta para enviar.');
    await type(draft);
    await click(send);
    await waitFor(`window.failSend && ${enabled} && ${input}.readOnly && ${composerFeedback}.textContent === 'Enviando mensagem…'
        && !(${pendingToast})`, 'O andamento deveria aparecer somente no compositor enquanto o envio aguarda confirmação.');
    await click(send);
    if (!await evaluate(`${composerFeedback}.textContent === 'Enviando mensagem…' && ${preserved}
        && sendRequests.length === 1 && !(${notice('warning', 'Já existe um envio em andamento.')})`)) {
        throw Error('A segunda ativação deve manter o andamento sem abrir outro aviso ou disparar outro POST.');
    }
    const choose = (title) => evaluate(`[...document.querySelectorAll('[data-chat-thread]')]
        .find(button => button.querySelector('[data-chat-thread-title]').textContent === ${JSON.stringify(title)}).click()`);
    await choose('Outro assunto');
    await waitFor(`${select('[data-chat-title]')}.textContent === 'Outro assunto' && !${composerFeedback}.textContent && !(${pendingToast})`,
        'O envio em andamento vazou para outra conversa.');
    await choose('Teste de envio');
    await waitFor(`${select('[data-chat-title]')}.textContent === 'Teste de envio'
        && ${composerFeedback}.textContent === 'Enviando mensagem…' && ${preserved} && !(${pendingToast})`,
        'A volta deve restaurar o andamento no compositor sem reabrir um aviso global.');
    await evaluate('window.failSend()');
    await waitFor(`${notice('error', 'Tente enviar novamente sem editar o rascunho.')} && ${editable} && ${preserved} && ${enabled}`, 'A resposta de indisponibilidade não manteve o texto integral e o botão.');
    await waitFor(`${select('[data-chat-live-history]')}.textContent.includes('Escreva uma mensagem para começar.')`,
        'O histórico da conversa retomada não voltou após a tentativa de envio.');

    await evaluate(`(() => {
        const setTimer = window.setTimeout;
        window.setTimeout = (callback, milliseconds, ...args) => {
            if (milliseconds < 70000) return setTimer.call(window, callback, milliseconds, ...args);
            window.setTimeout = setTimer;
            return setTimer.call(window, callback, 100, ...args);
        };
    })()`);
    await click(send);
    await waitFor(`${notice('error', 'Envio sem confirmação.')} && sendRequests.length === 2 && ${editable} && ${preserved} && ${enabled}`, 'O tempo limite não informou a falha ou perdeu o rascunho.');
    await click(send);
    await waitFor(`${select('[data-chat-queued]:not([hidden]) [data-chat-queued-preview]')}?.textContent === 'Rascunho não enviado.…'
        && !${select('.chat-message-user [data-chat-message-text]')} && ${input}.value === ''`,
        'A confirmação do Gateway deve limpar o rascunho e manter a mensagem aguardando fora do histórico.');
    if (!await evaluate(`sendRequests.length === 3 && sendRequests.every(request =>
        request.text === ${JSON.stringify(draft.trim())} && request.client_message_id === sendRequests[0].client_message_id)`)) {
        throw Error('As tentativas mudaram o conteúdo ou a chave idempotente do envio.');
    }
"""


HISTORY_WINDOW_CHECK = r"""
    const messages = "[data-chat-live-history] [data-chat-sequence]";
    const list = "Array.from(document.querySelectorAll(" + JSON.stringify(messages) + "), item => Number(item.dataset.chatSequence))";
    const timeline = "document.querySelector('[data-chat-timeline]')";
    const first = list + ".at(0)";
    const last = list + ".at(-1)";
    const distanceToEnd = `${timeline}.scrollHeight - ${timeline}.scrollTop - ${timeline}.clientHeight`;
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const waitForTail = (sequence) => waitFor(`${last} === ${sequence} && (${distanceToEnd}) < 5`,
        'A conversa não abriu nas mensagens mais recentes.');
    const wheel = async deltaY => {
        const where = await evaluate(`(() => {
            const {left, top, width, height} = ${timeline}.getBoundingClientRect();
            return {x: Math.floor(left + width / 2), y: Math.floor(top + height / 2)};
        })()`);
        await command('Input.dispatchMouseEvent', {type: 'mouseWheel', ...where, deltaX: 0, deltaY});
    };
    const checkWindow = async () => {
        const sequences = await evaluate(list);
        if (!sequences.length || sequences.length > 60 || sequences.some((value, index) => index && sequences[index - 1] >= value)) {
            throw Error('O histórico ultrapassou o limite de 60 mensagens ou exibiu mensagens repetidas ou fora de ordem.');
        }
        return sequences;
    };
    const currentAnchor = () => evaluate(`(() => {
        const top = ${timeline}.getBoundingClientRect().top;
        const item = [...document.querySelectorAll('${messages}')].find(node => node.getBoundingClientRect().bottom > top);
        return {sequence: Number(item.dataset.chatSequence), offset: item.getBoundingClientRect().top - top};
    })()`);
    const assertAnchor = async ({sequence, offset}) => {
        const current = await evaluate(`document.querySelector('[data-chat-sequence="${sequence}"]')?.getBoundingClientRect().top
            - ${timeline}.getBoundingClientRect().top`);
        if (!Number.isFinite(current) || Math.abs(current - offset) > 6) {
            throw Error('O carregamento deslocou a mensagem ' + sequence + ' da posição de leitura.');
        }
    };

    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        window.historyReads = [];
        window.delayPage = JSON.parse(sessionStorage.getItem('fixture.delayedHistoryPage'));
        sessionStorage.removeItem('fixture.delayedHistoryPage');
        window.fetch = (resource, options) => {
            const url = new URL(resource, location.href);
            if (!url.pathname.match(/^\\/api\\/conversations\\/[^/]+\\/messages$/)
                || options?.method === 'POST' || url.searchParams.has('goal')) {
                return originalFetch(resource, options);
            }
            const before = url.searchParams.get('before');
            const after = url.searchParams.get('after');
            const read = {direction: before ? 'before' : after ? 'after' : 'tail',
                cursor: before || after, limit: Number(url.searchParams.get('limit') ?? 20)};
            window.historyReads.push(read);
            if (window.delayPage?.direction === read.direction && window.delayPage.cursor === read.cursor) {
                return new Promise(resolve => {
                    window.releasePage = async () => {
                        window.delayPage = window.releasePage = null;
                        const response = originalFetch(resource, options);
                        resolve(response);
                        try { await (await response).clone().arrayBuffer(); } catch { /* A navegação pode cancelar a consulta. */ }
                    };
                });
            }
            return originalFetch(resource, options);
        };
    })()`});
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 700, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor('Array.isArray(window.historyReads)', 'O navegador não registrou as consultas do histórico.');
    await waitForTail(120);
    const selectedId = await evaluate("sessionStorage.getItem('onmyoji.chat.active')");
    if (!selectedId) throw Error('A conversa ativa não foi persistida.');
    const selectedRow = '[data-chat-thread=' + JSON.stringify(selectedId) + ']';
    const initial = await checkWindow();
    if (initial.length !== 20 || initial[0] !== 101 || !await evaluate("window.historyReads.length === 1"
        + " && window.historyReads[0].direction === 'tail' && window.historyReads[0].limit === 20")) {
        throw Error('A abertura precisa solicitar somente a página das 20 mensagens finais.');
    }

    await evaluate("window.delayPage = {direction:'before', cursor:'101'}");
    await wheel(-30000);
    await waitFor(`window.releasePage && ${timeline}.scrollTop < 5`, 'A rolagem superior não buscou a página anterior.');
    await wheel(60);
    await waitFor(`${timeline}.scrollTop > 20`, 'A rolagem não saiu da borda superior.');
    await wheel(-60);
    await waitFor(`${timeline}.scrollTop < 5`, 'A rolagem não retornou à borda superior.');
    const olderAnchor = await currentAnchor();
    if (await evaluate("window.historyReads.filter(read => read.direction === 'before' && read.cursor === '101').length") !== 1) {
        throw Error('A borda superior repetiu a mesma consulta ainda em andamento.');
    }
    await evaluate('window.releasePage()');
    await waitFor(`${first} === 81`, 'A página anterior não chegou ao histórico.');
    await assertAnchor(olderAnchor);
    await checkWindow();

    for (let expected = 61; expected >= 1; expected -= 20) {
        await wheel(-30000);
        await waitFor(`${first} === ${expected}`, 'A rolagem não avançou até o começo do histórico.');
        await checkWindow();
    }
    const olderHistory = await checkWindow();
    const oldTail = olderHistory.at(-1);
    if (oldTail >= 120) throw Error('A janela de leitura manteve a cauda inteira fora de vista.');

    await evaluate(`window.delayPage = {direction:'after', cursor:'${oldTail}'}`);
    await wheel(30000);
    await waitFor(`window.releasePage && (${distanceToEnd}) < 5`, 'A rolagem inferior não buscou a página seguinte.');
    const newerAnchor = await currentAnchor();
    await evaluate('window.releasePage()');
    await waitFor(`${last} > ${oldTail}`, 'A página seguinte não chegou ao histórico.');
    await assertAnchor(newerAnchor);
    await checkWindow();

    const status = await evaluate(`(async () => {
        const id = ${JSON.stringify(selectedId)};
        return (await fetch('/api/conversations/' + id + '/messages', {
            method:'POST', headers:{'Content-Type':'application/json',
                'X-CSRF-Token':document.querySelector('[data-chat-live]').dataset.chatCsrf},
            body:JSON.stringify({client_message_id:crypto.randomUUID(), text:'Mensagem de outra aba'})
        })).status;
    })()`);
    if (status !== 202) throw Error('A segunda aba não registrou a mensagem de teste.');
    await evaluate("window.dispatchEvent(new Event('online'))");
    await waitFor("document.querySelector('[data-chat-queued]:not([hidden]) [data-chat-queued-preview]')?.textContent === 'Mensagem de outra aba'",
        'A fila da outra aba deve aparecer no compositor mesmo durante a leitura do histórico.');
    await assertAnchor(newerAnchor);

    await waitFor(`Object.entries(sessionStorage).some(([key, value]) => key.startsWith('onmyoji.chat.anchor.')
        && JSON.parse(value).sequence === ${newerAnchor.sequence})`, 'O navegador não registrou a posição de leitura.');
    await command('Page.reload');
    await waitFor(`document.querySelector('[data-chat-sequence="${newerAnchor.sequence}"]')
        && document.querySelector('[data-chat-live-latest]:not([hidden]):enabled')`, 'A recarga perdeu a janela de leitura.');
    await assertAnchor(newerAnchor);
    await click('[data-chat-live-latest]');
    await waitForTail(120);
    await checkWindow();

    const recent = await checkWindow();
    await wheel(-30000);
    await waitFor(`${first} < ${recent[0]}`, 'A leitura não alcançou o histórico a partir da nova cauda.');
    await click('[data-chat-show=threads]');
    await click(selectedRow);
    await waitForTail(120);
    if (JSON.stringify(await checkWindow()) !== JSON.stringify(recent)) {
        throw Error('Selecionar novamente a conversa precisa abrir a mesma página recente, sem a mensagem na fila.');
    }

    await wheel(-30000);
    await waitFor(`${first} < ${recent[0]}`, 'A janela anterior não carregou para testar a recarga concorrente.');
    await evaluate(`(() => {
        const anchor = Object.entries(sessionStorage).find(([key]) => key.startsWith('onmyoji.chat.anchor.'));
        const cursor = String(JSON.parse(anchor[1]).sequence - 1);
        sessionStorage.setItem('fixture.delayedHistoryPage', JSON.stringify({direction:'after', cursor}));
    })()`);
    await command('Page.reload');
    await waitFor(`window.releasePage && document.querySelector(${JSON.stringify(selectedRow)})`,
        'A consulta de restauração não ficou em andamento.');
    await click('[data-chat-show=threads]');
    await click(selectedRow);
    await waitForTail(120);
    await evaluate('window.releasePage()');
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    if ((await checkWindow()).at(0) !== recent[0] || !(await evaluate(`(${distanceToEnd}) < 5`))) {
        throw Error('A consulta antiga sobrescreveu a abertura explícita nas mensagens recentes.');
    }
"""


MOBILE_BACK_AFTER_RELOAD_CHECK = r"""
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {
        width, height, deviceScaleFactor: 1, mobile: false,
    });
    const draft = '  Rascunho ainda não enviado.\nSegunda linha  ';
    const input = "document.querySelector('[data-chat-input]')";
    const panel = "document.querySelector('[data-chat-live]')?.dataset.chatPanel";
    const selected = `[data-chat-thread=${JSON.stringify(threadId)}]`;
    const conversationOpen = `${panel} === 'messages' && document.querySelector('[data-chat-title]')?.textContent === 'Conversa do rascunho'
        && ${input} && !${input}.disabled && !${input}.readOnly`;
    const hasDraft = `${input}.value === ${JSON.stringify(draft)}`;
    const hasAttachment = "document.querySelector('[data-chat-draft-name]')?.textContent === 'rascunho.txt'";
    const tap = async selector => {
        const point = await evaluate(`(() => {
            const target = document.querySelector(${JSON.stringify(selector)});
            const box = target.getBoundingClientRect();
            const x = box.left + box.width / 2, y = box.top + box.height / 2;
            return target.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
        })()`);
        if (!point) throw Error('O controle móvel não está disponível para toque. ' + selector);
        await command('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [point]});
        await command('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    };

    await command('Page.enable');
    await resize(1366, 768);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`document.readyState === 'complete' && (${conversationOpen})`, 'A conversa inicial não abriu.');
    await evaluate(`${input}.focus()`);
    await command('Input.insertText', {text: draft});
    await waitFor(hasDraft, 'O campo não recebeu as duas linhas do rascunho.');

    await evaluate("history.replaceState({onmyojiChatPanel: 'messages'}, '')");
    const history = await command('Page.getNavigationHistory');
    if (history.currentIndex !== 1 || history.entries[0]?.url !== 'about:blank') {
        throw Error('A recarga de teste precisa partir de uma única entrada de conversas, sem lista anterior.');
    }
    const originalDocument = await evaluate('performance.timeOrigin');
    await resize(360, 740);
    await command('Emulation.setTouchEmulationEnabled', {enabled: true});
    const loaded = new Promise(resolve => {
        const onLoad = ({data}) => {
            if (JSON.parse(data).method !== 'Page.loadEventFired') return;
            socket.removeEventListener('message', onLoad);
            resolve();
        };
        socket.addEventListener('message', onLoad);
    });
    await command('Page.reload');
    await loaded;
    await waitFor(`innerWidth === 360 && performance.timeOrigin !== ${originalDocument} && (${conversationOpen})`,
        'A conversa não reapareceu após a recarga no celular.');
    const reloadedDraft = await evaluate(hasDraft);
    const sameDocument = `location.href === ${JSON.stringify(base + '/?section=conversas')}
        && performance.timeOrigin === ${await evaluate('performance.timeOrigin')}`;
    await waitFor("!document.querySelector('[data-chat-attach]').disabled", 'O compositor móvel não habilitou anexos.');
    await command('Page.setInterceptFileChooserDialog', {enabled: true});
    await tap('[data-chat-attach]');
    const documentNode = (await command('DOM.getDocument')).root;
    const picker = await command('DOM.querySelector', {nodeId: documentNode.nodeId, selector: '[data-chat-picker]'});
    await command('DOM.setFileInputFiles', {nodeId: picker.nodeId, files: [nativeFile]});
    await waitFor(hasAttachment, 'O anexo selecionado não apareceu no rascunho.');

    await tap('[data-chat-show=threads]');
    await waitFor(`!(${sameDocument}) || ${panel} === 'threads'`, 'O toque em Voltar não mostrou o catálogo de conversas.');
    if (!await evaluate(`(${sameDocument}) && !document.querySelector('[data-chat-region=threads]').inert`)) {
        throw Error('Voltar à lista não pode sair da página ou recarregar o documento.');
    }
    if (!reloadedDraft) throw Error('A recarga descartou o rascunho da conversa aberta.');
    await tap(selected);
    const intactDraft = `(${sameDocument}) && (${conversationOpen}) && (${hasDraft}) && (${hasAttachment})`;
    await waitFor(intactDraft, 'Resselecionar a conversa deve manter a página, o texto completo e o anexo.');
    await evaluate('setTimeout(() => history.back(), 0)');
    await waitFor(`(${sameDocument}) && ${panel} === 'threads'`, 'Voltar no navegador deve abrir a nova entrada da lista.');
    await evaluate('setTimeout(() => history.forward(), 0)');
    await waitFor(intactDraft, 'Avançar no navegador deve restaurar a conversa, o texto e o anexo.');

    const navigation = "document.querySelector('[data-chat-show=threads]')";
    const arrowVisible = `${navigation}.querySelector(':scope > svg').getClientRects().length > 0`;
    const menuVisible = `${navigation}.querySelector('span > svg').getClientRects().length > 0`;
    await waitFor(`(${arrowVisible}) && !(${menuVisible})`, 'Uma conversa aberta deve exibir a seta no celular.');
    await tap('[data-chat-show=threads]');
    await waitFor(`${panel} === 'threads'`, 'O toque na seta deve abrir o catálogo.');
    await tap('[data-chat-new]');
    await waitFor(`${panel} === 'messages' && (${menuVisible}) && !(${arrowVisible})`,
        'Nova conversa deve exibir o ícone de menu no celular.');
    await tap('[data-chat-show=threads]');
    await waitFor(`${panel} === 'threads'`, 'O toque no ícone de menu deve abrir o catálogo.');
"""


def test_mobile_back_to_list_after_reload_without_a_list_predecessor(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    browser, cookies = new_browser()
    attachment = tmp_path / "rascunho.txt"
    attachment.write_text("Arquivo para o rascunho.", encoding="utf-8")
    with closing(gateway.database):
        thread_id = gateway.store.web_create(owner, "Conversa do rascunho")["id"]
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            fixture = f"const threadId = {json.dumps(thread_id)}, nativeFile = {json.dumps(str(attachment))};\n"
            run_browser_check(tmp_path, url, cookies, fixture + MOBILE_BACK_AFTER_RELOAD_CHECK)


def test_catalogue_toolbar_filters_on_mobile(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    browser, cookies = new_browser()
    with closing(gateway.database):
        project = gateway.store.projects.create(owner, "Pesquisa")
        gateway.store.web_create(owner, "Revisar fontes", project_id=project["id"])
        gateway.store.web_create(owner, "Assunto geral")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            fixture = f"const project = {json.dumps(project['id'])};\n"
            run_browser_check(tmp_path, url, cookies, fixture + r"""
                const select = selector => `document.querySelector(${JSON.stringify(selector)})`;
                const click = selector => evaluate(`${select(selector)}.click()`);
                const catalogue = select('[data-chat-project-groups]');
                const filter = select('[data-chat-project-filter]');
                const option = `[data-chat-project-filter] button[value="${project}"]`;
                await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile: false});
                await command('Page.navigate', {url: base + '/'});
                await waitFor(`${catalogue}?.textContent.includes('Assunto geral') && ${catalogue}.textContent.includes('Revisar fontes')`, 'A lista inicial não carregou.');
                await click('[data-chat-filter-open]');
                await waitFor(`${filter}.matches(':popover-open') && ${select(option)}`, 'O popover não mostrou o projeto.');
                if (!await evaluate(`(() => {
                    const buttons = [...document.querySelectorAll('.chat-catalogue-toolbar > button:not([hidden])')];
                    const [archive, trigger, search] = buttons.map(button => button.getBoundingClientRect());
                    const popup = ${filter}.getBoundingClientRect();
                    return archive.top === trigger.top && trigger.top === search.top
                        && archive.right < trigger.left && trigger.right <= search.left
                        && popup.left >= 0 && popup.right <= innerWidth && popup.top >= trigger.bottom;
                })()`)) throw Error('A barra e o popover não couberam na tela móvel.');
                await click(option);
                await waitFor(`!${filter}.matches(':popover-open')
                    && ${catalogue}.textContent.includes('Revisar fontes') && !${catalogue}.textContent.includes('Assunto geral')
                    && document.activeElement.matches('[data-chat-filter-open][data-chat-filter-active]')`, 'O filtro não limitou a lista ao projeto ou perdeu o foco.');
                await click('[data-chat-filter-open]');
                await waitFor(`${filter}.matches(':popover-open') && ${select(option)}.getAttribute('aria-pressed') === 'true'`, 'O popover perdeu a seleção.');
                await click('[data-chat-project-filter] button[value="all"]');
                await waitFor(`${catalogue}.textContent.includes('Assunto geral')`, 'Todas as conversas não restaurou a lista.');
            """)


def test_drawer_opens_mobile_catalogue_and_preserves_desktop_selection(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    browser, cookies = new_browser()
    with closing(gateway.database):
        chosen = gateway.store.web_create(owner, "Conversa escolhida")
        address = "web:" + chosen["id"]
        gateway.store.web_submit(owner, chosen["id"], uuid4().hex, "Histórico da conversa escolhida")
        inbox = gateway.store.next_input(address, 0)["id"]
        execution = gateway.store.reserve(address, 0, inbox, 30)
        gateway.store.save_terminal_output(execution, "completed", "Resposta registrada", "item", "text", False)
        gateway.store.web_create(owner, "Conversa recente")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, f"const threadId = {json.dumps(chosen['id'])};\n" + DRAWER_CHECK)


def test_operator_creates_projects_and_sends_from_a_project_section(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    (tmp_path / "configs/web-ui/appearance.toml").write_text(
        'schema_version = 1\n[palette]\nprimary = "#ff5757"\n', encoding="utf-8"
    )
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    browser, cookies = new_browser()
    selected_workspace = tmp_path / "Pesquisa local"
    selected_workspace.mkdir()
    with closing(gateway.database):
        project = gateway.store.projects.create(owner, "Pesquisa", icon=6)
        gateway.store.web_create(owner, "Revisar fontes", project_id=project["id"])
        gateway.store.web_create(owner, "Assunto geral")
        for index in range(12):
            gateway.store.web_create(owner, f"Conversa geral {index + 1}")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            fixture = (
                f"const projectId = {json.dumps(project['id'])};\n"
                f"const fixtureRoot = {json.dumps(str(tmp_path))};\n"
                f"const selectedWorkspace = {json.dumps(str(selected_workspace))};\n"
            )
            run_browser_check(tmp_path, url, cookies, fixture + r"""
                const click = (selector) => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
                const input = (selector, value) => evaluate(`(() => {
                    const field = document.querySelector(${JSON.stringify(selector)});
                    field.value = ${JSON.stringify(value)};
                    field.dispatchEvent(new Event('input', {bubbles: true}));
                })()`);
                const select = (selector, value) => evaluate(`(() => {
                    const field = document.querySelector(${JSON.stringify(selector)});
                    field.value = ${JSON.stringify(value)};
                    field.dispatchEvent(new Event('change', {bubbles: true}));
                })()`);
                const projectButton = '[data-chat-project-open]';
                const projectPopup = "document.querySelector('[data-chat-project-panel]').matches(':popover-open')";
                const chooseProject = async (project) => {
                    await click(projectButton);
                    await waitFor(projectPopup, 'O botão de projeto não abriu o popover.');
                    await evaluate(`[...document.querySelectorAll('[data-chat-project-option]')].find(option => option.dataset.chatProjectOption === ${JSON.stringify(project)}).click()`);
                    await waitFor(`!(${projectPopup})`, 'Escolher um projeto deve fechar o popover.');
                };
                await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
                await command('Page.navigate', {url: base + '/?section=projetos'});
                await waitFor("document.querySelector('[data-projects-list]')?.textContent.includes('Pesquisa')", 'Gerenciador não carregou.');
                if (!await evaluate(`(() => {
                    const menu = document.querySelector('.section-link[href="?section=projetos"] svg');
                    const page = document.querySelector('.page-header svg');
                    const panel = document.querySelector('.content-panel[data-projects-workspace]');
                    const controls = [...panel.querySelectorAll('tbody tr:first-child .catalog-row-actions > :not([hidden])')];
                    const top = controls[0]?.getBoundingClientRect().top;
                    return menu?.innerHTML === page?.innerHTML && page?.querySelector('circle')
                        && panel.querySelector('table.catalog-table tbody th[scope=row]')
                        && controls.length >= 4 && controls.every(control => control.getBoundingClientRect().top === top);
                })()`)) throw Error('Projetos deve usar o ícone e os componentes de cadastro do portal.');
                await click('[data-projects-create]');
                await waitFor("document.querySelector('[data-projects-dialog][data-portal-dialog]').open && document.activeElement.name === 'name'", 'O formulário deve abrir no diálogo padrão com foco no nome.');
                await input('[data-projects-form] [name=name]', 'Administração');
                if (!await evaluate(`(() => {
                    const grid = document.querySelector('[data-projects-icon-options]');
                    const collection = [...grid.querySelectorAll('svg')].map(icon => icon.innerHTML);
                    const options = [...grid.querySelectorAll('[name=icon]')];
                    const names = options.map(input => input.getAttribute('aria-label'));
                    const system = [...document.querySelectorAll('svg:not([data-project-icon])')].map(icon => icon.innerHTML);
                    return collection.length === 207 && new Set(collection).size === 207
                        && collection.every(glyph => !system.includes(glyph))
                        && options.length === 207 && new Set(names).size === 207 && options[0].checked
                        && options.every((input, i) => names[i] && input.parentElement.title === names[i]
                            && Number(input.value) === i + 1
                            && input.parentElement.querySelector('svg').dataset.projectIcon === input.value)
                        && names[31] === 'Rinoceronte' && names[35] === 'Drive com chifre'
                        && names[76] === 'Selo Seimei' && names[116] === 'Setas BIS' && names[205] === 'Avião de papel'
                        && names[206] === 'MadHive';
                })()`)) throw Error('O catálogo deve oferecer 207 símbolos distintos com nomes acessíveis e posições estáveis.');
                if (!await evaluate(`(() => {
                    const icon = document.querySelector('[data-projects-icon-options] [data-project-icon="207"]');
                    const bee = icon.querySelector('path');
                    const style = getComputedStyle(bee);
                    const inheritsColor = style.fill === getComputedStyle(icon.parentElement).color;
                    icon.parentElement.style.color = 'rgb(17, 83, 149)';
                    const followsColor = style.fill === 'rgb(17, 83, 149)';
                    icon.parentElement.style.removeProperty('color');
                    const canvas = icon.viewBox.baseVal;
                    const bounds = bee.getBBox();
                    const margins = [bounds.x - canvas.x, bounds.y - canvas.y,
                        canvas.x + canvas.width - bounds.x - bounds.width,
                        canvas.y + canvas.height - bounds.y - bounds.height];
                    return inheritsColor && followsColor && style.fillRule === 'evenodd' && style.stroke === 'none'
                        && canvas.width === canvas.height && margins.every(margin => margin > 0 && margin < canvas.width * 0.1)
                        && !bee.isPointInFill(new DOMPoint(627, 725)) && bee.isPointInFill(new DOMPoint(627, 770));
                })()`)) throw Error('O ícone MadHive deve herdar a cor e exibir a abelha sem moldura, com margem reduzida e recortes visíveis.');
                await click('[name=icon][aria-label="Bobo da corte"][value="31"]');
                await select('[name=workspace_mode]', 'custom');
                const workspaceControlsFit = (stacked) => evaluate(`(() => {
                    const input = document.querySelector('[name=workspace]').getBoundingClientRect();
                    const browse = document.querySelector('[data-projects-browse-workspace]');
                    const icon = browse.getBoundingClientRect();
                    const verify = document.querySelector('[data-projects-validate]').getBoundingClientRect();
                    const row = browse.closest('.projects-workspace-actions').getBoundingClientRect();
                    return browse.textContent.trim() === '' && browse.getAttribute('aria-label') === 'Procurar pasta'
                        && Boolean(browse.querySelector('svg')) && Math.abs(input.right - icon.left) <= 2
                        && Math.abs(input.bottom - icon.bottom) <= 1 && Math.abs(verify.right - row.right) <= 1
                        && (${stacked} ? verify.top > icon.bottom : Math.abs(verify.bottom - icon.bottom) <= 1);
                })()`);
                if (!await workspaceControlsFit(false)) throw Error('A navegação deve ficar acoplada ao campo em desktop.');
                await click('[data-projects-browse-workspace]');
                await waitFor("document.querySelector('[data-projects-workspace-dialog]').open && document.querySelector('[data-projects-browser-list] button')", 'O seletor deve listar as raízes do servidor.');
                await evaluate(`new Promise(resolve => {
                    const dialog = document.querySelector('[data-projects-workspace-dialog]');
                    dialog.addEventListener('close', () => resolve(), {once: true});
                    dialog.querySelector('[value=cancel]').click();
                })`);
                await input('[name=workspace]', fixtureRoot);
                await click('[data-projects-browse-workspace]');
                await waitFor("document.querySelector('[data-projects-browser-list]').textContent.includes('Pesquisa local')", 'O seletor não listou a subpasta.');
                if (!await evaluate("document.querySelector('[data-projects-browser-confirm]').disabled && !document.querySelector('[data-projects-browser-list]').textContent.includes('configs')")) throw Error('O seletor deve filtrar os dados internos da instância.');
                await evaluate("[...document.querySelectorAll('[data-projects-browser-list] button')].find(button => button.textContent.trim() === 'Pesquisa local').click()");
                await waitFor(`document.querySelector('[data-projects-browser-path]').textContent === ${JSON.stringify(selectedWorkspace)} && !document.querySelector('[data-projects-browser-confirm]').disabled`, 'A subpasta deve poder ser escolhida.');
                await click('[data-projects-browser-confirm]');
                await waitFor(`!document.querySelector('[data-projects-workspace-dialog]').open && document.querySelector('[name=workspace]').value === ${JSON.stringify(selectedWorkspace)}`, 'O caminho escolhido não foi preenchido.');
                await click('[data-projects-form] [type=submit]');
                await waitFor(`[...document.querySelectorAll('[data-projects-list] tbody tr')].some(row => row.textContent.includes('Administração') && row.textContent.includes(${JSON.stringify(selectedWorkspace)}) && row.querySelector('[data-project-icon="31"]'))`, 'Projeto novo não exibiu a pasta e o ícone escolhidos.');
                await click('[data-projects-delete]:not([hidden])');
                await waitFor("document.querySelector('[data-projects-delete-dialog]').open && document.activeElement.value === 'cancel'", 'A confirmação deve abrir com foco em Cancelar.');
                await evaluate(`new Promise(resolve => {
                    const dialog = document.querySelector('[data-projects-delete-dialog]');
                    dialog.addEventListener('close', () => resolve(true), {once:true});
                    dialog.querySelector('[value=cancel]').click();
                })`);
                await waitFor("!document.querySelector('[data-projects-delete-dialog]').open && document.querySelector('[data-projects-list]').textContent.includes('Administração')", 'Cancelar deve preservar o projeto.');
                await click('[data-projects-delete]:not([hidden])');
                await click('[data-projects-delete-dialog] [value=delete]');
                await waitFor("!document.querySelector('[data-projects-list]').textContent.includes('Administração')", 'Confirmar deve remover o projeto vazio.');
                await command('Page.navigate', {url: base + '/'});
                await waitFor("document.querySelector('[data-chat-project-groups]')?.textContent.includes('Revisar fontes')", 'O catálogo não agrupou o projeto.');
                await waitFor("document.querySelector('[data-chat-project-groups]').textContent.includes('Assunto geral')", 'Faltou a seção Sem projeto.');
                const projectGroup = `[...document.querySelectorAll('.chat-project-group')].find(group => group.querySelector('[data-chat-project-group-name]').textContent === 'Pesquisa')`;
                const checkCatalogueIcons = async () => {
                    const iconsFit = await evaluate(`(() => {
                        const withProject = (${projectGroup}).querySelector('.chat-thread-avatar [data-project-icon]');
                        const withoutProject = document.querySelector('[data-chat-no-project] [data-chat-thread-default-icon] svg');
                        return [withProject, withoutProject].every(svg => {
                            const avatar = svg.closest('.chat-thread-avatar').getBoundingClientRect();
                            const card = svg.closest('[data-chat-thread]');
                            const title = card.querySelector('[data-chat-thread-title]').getBoundingClientRect();
                            const preview = card.querySelector('[data-chat-thread-preview]').getBoundingClientRect();
                            const drawingHeight = svg.getBBox().height * svg.getScreenCTM().d;
                            return getComputedStyle(svg).stroke === 'rgb(255, 87, 87)'
                                && avatar.top <= title.top + 1 && avatar.bottom >= preview.bottom - 1
                                && avatar.right <= title.left && drawingHeight >= 24 && drawingHeight <= 28;
                        });
                    })()`);
                    if (!iconsFit) throw Error('Os ícones da lista devem ter tamanho intermediário e usar a cor principal da skin.');
                };
                await checkCatalogueIcons();
                if (!await evaluate(`(() => {
                    const grouped = ${projectGroup};
                    const general = document.querySelector('[data-chat-no-project] .chat-thread-avatar');
                    return grouped.querySelector('summary [data-project-icon="6"]') &&
                        grouped.querySelector('.chat-thread-avatar [data-chat-thread-project-icon]:not([hidden]) [data-project-icon="6"]') &&
                        general.querySelector('[data-chat-thread-default-icon]:not([hidden]) svg') &&
                        general.querySelector('[data-chat-thread-project-icon][hidden]');
                })()`)) throw Error('O ícone do projeto deve substituir o balão apenas nas conversas vinculadas.');
                await evaluate(`${projectGroup}.querySelector('summary').click()`);
                await waitFor(`!(${projectGroup}).open`, 'O cabeçalho deve recolher sua seção.');
                if (!await evaluate(`(() => {
                    const group = ${projectGroup};
                    const start = group.querySelector('summary [data-chat-project-start]');
                    const count = group.querySelector('[data-chat-project-group-count]');
                    const chevron = group.querySelector('.chat-project-group-toggle');
                    const button = start?.getBoundingClientRect();
                    const icon = start?.querySelector('svg');
                    return button?.width > 0 && button.height > 0
                        && group.querySelector('[data-chat-project-group-name]').getBoundingClientRect().right <= button.left
                        && button.right <= count.getBoundingClientRect().left
                        && count.getBoundingClientRect().right <= chevron.getBoundingClientRect().left
                        && icon?.innerHTML === document.querySelector('[data-chat-new] svg').innerHTML
                        && icon.querySelectorAll('path').length === 3
                        && document.querySelector('[data-chat-no-project] [data-chat-project-start]').hidden;
                })()`)) throw Error('O botão no cabeçalho recolhido deve usar o ícone de composição e preceder o contador e o chevron.');
                const {nodes} = await command('Accessibility.getFullAXTree');
                if (!nodes.some(node => node.role?.value === 'button' && node.name?.value === 'Nova conversa em Pesquisa' && !node.ignored)) {
                    throw Error('O botão do projeto deve estar disponível na árvore de acessibilidade.');
                }
                await evaluate(`${projectGroup}.querySelector('[data-chat-project-start]').focus()`);
                await waitFor("document.activeElement.matches('[data-chat-project-start]')", 'O botão do cabeçalho deve aceitar foco.');
                const enter = {key:'Enter', code:'Enter', windowsVirtualKeyCode:13};
                await command('Input.dispatchKeyEvent', {...enter, type:'keyDown', text:'\r'});
                await command('Input.dispatchKeyEvent', {...enter, type:'keyUp'});
                const selected = `document.querySelector('[data-chat-project-open]')?.dataset.chatProjectSelected === ${JSON.stringify(projectId)}`;
                await waitFor(selected, 'A ação da seção não selecionou o projeto.');
                if (await evaluate(`(${projectGroup}).open`)) throw Error('Iniciar o rascunho deve preservar o cabeçalho recolhido.');
                await evaluate(`${projectGroup}.querySelector('summary').click()`);
                await waitFor("!document.querySelector('[data-chat-input]').readOnly", 'Rascunho do projeto não abriu.');
                if (!await evaluate(`(() => {
                    const trigger = document.querySelector('[data-chat-project-open]');
                    const specialists = document.querySelector('[data-specialist-open]');
                    const planning = document.querySelector('[data-chat-planning-toggle]');
                    const goal = document.querySelector('[data-chat-goal-open]');
                    const prior = goal.dataset.chatGoalActive;
                    goal.dataset.chatGoalActive = 'true';
                    const same = getComputedStyle(goal).backgroundColor === getComputedStyle(trigger).backgroundColor;
                    if (prior === undefined) delete goal.dataset.chatGoalActive;
                    else goal.dataset.chatGoalActive = prior;
                    return trigger.parentElement.firstElementChild === trigger && trigger.nextElementSibling === specialists
                        && specialists.hidden && specialists.nextElementSibling === planning
                        && planning.nextElementSibling === goal && same
                        && trigger.querySelector('[data-chat-project-button-icon]:not([hidden]) [data-project-icon="6"]')
                        && trigger.querySelector('[data-chat-project-button-default][hidden]')
                        && !document.querySelector('[data-chat-draft-project]');
                })()`)) throw Error('O projeto deve ocupar a primeira posição e usar o mesmo fundo da meta ativa.');
                await input('[data-chat-input]', 'Rascunho Pesquisa');
                await chooseProject('');
                await waitFor("!document.querySelector('[data-chat-input]').readOnly && !document.querySelector('[data-chat-input]').value", 'Rascunho vazou para Sem projeto.');
                if (!await evaluate("document.querySelector('[data-chat-project-open]').dataset.chatProjectSelected === '' && document.querySelector('[data-chat-project-button-default]:not([hidden]) svg') && document.querySelector('[data-chat-project-button-icon][hidden]')")) throw Error('Sem projeto deve exibir o ícone geral e limpar o destaque.');
                await chooseProject(projectId);
                await waitFor(`${selected} && document.querySelector('[data-chat-input]').value === 'Rascunho Pesquisa'`, 'Rascunho do projeto não voltou.');
                await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 1, mobile: false});
                await evaluate("document.querySelector('[data-chat-project-open]').focus()");
                await click(projectButton);
                await waitFor(`${projectPopup} && document.activeElement.matches('[data-chat-project-option][aria-pressed="true"]')`, 'O popover deve focar o projeto selecionado.');
                if (!await evaluate(`(() => {
                    const popup = document.querySelector('[data-chat-project-panel]').getBoundingClientRect();
                    const project = document.querySelector('[data-chat-project-open]').getBoundingClientRect();
                    const goal = document.querySelector('[data-chat-goal-open]').getBoundingClientRect();
                    return popup.left >= 0 && popup.right <= innerWidth && popup.bottom <= project.top
                        && project.right <= goal.left && document.documentElement.scrollWidth <= innerWidth;
                })()`)) throw Error('O popover e a barra do compositor devem caber em 320 px.');
                for (const type of ['keyDown', 'keyUp']) await command('Input.dispatchKeyEvent', {type, key:'Escape', code:'Escape'});
                await waitFor(`!(${projectPopup}) && document.activeElement.matches('[data-chat-project-open]')`, 'Escape deve fechar o popover e devolver o foco ao botão.');
                await click('[data-chat-send]');
                await waitFor("document.querySelector('[data-chat-has-conversation]') && document.querySelector('[data-chat-project-context]').textContent.includes('Pesquisa') && document.querySelector('[data-chat-title]').textContent === 'Rascunho Pesquisa'", 'O celular não abriu a conversa vinculada.');
                await click('[data-chat-show=threads]');
                await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'threads'", 'Voltar no celular não abriu a lista.');
                await checkCatalogueIcons();
                if (!await evaluate(`(() => {
                    const list = document.querySelector('[data-chat-live-catalogue]');
                    const filter = document.querySelector('[data-chat-project-filter]');
                    const pane = list.closest('.chat-threads');
                    return Boolean(filter.closest('.chat-catalogue-tools')) && !pane.querySelector('a[href="?section=projetos"]')
                        && list.scrollHeight > list.clientHeight
                        && list.getBoundingClientRect().bottom <= pane.getBoundingClientRect().bottom + 1;
                })()`)) throw Error('Os filtros devem preservar a região rolável de conversas.');
                await click('[data-chat-filter-open]');
                const filterOption = `[data-chat-project-filter]:popover-open button[value="${projectId}"]`;
                await waitFor(`document.querySelector(${JSON.stringify(filterOption)})`, 'O popover não mostrou o projeto.');
                await click(filterOption);
                await waitFor("!document.querySelector('[data-chat-project-filter]').matches(':popover-open') && document.activeElement.matches('[data-chat-filter-open][data-chat-filter-active]')", 'O filtro não fechou ou não indicou a seleção.');
                await waitFor("document.querySelector('[data-chat-project-groups]').textContent.includes('Rascunho Pesquisa') && !document.querySelector('[data-chat-project-groups]').textContent.includes('Assunto geral')", 'Filtro do projeto mostrou conversas de outro escopo.');
                await click('.section-link[href="?section=projetos"]');
                await waitFor("document.querySelector('[data-projects-list]')?.textContent.includes('Pesquisa')", 'Projetos não abriu pelo menu principal.');
                await waitFor("getComputedStyle(document.querySelector('[data-projects-list] tbody tr')).display === 'grid' && document.documentElement.scrollWidth <= 320", 'O catálogo deve reorganizar as ações em uma tela de 320 px.');
                await click('[data-projects-edit]');
                if (!await evaluate(`(() => {
                    const dialog = document.querySelector('[data-projects-dialog]');
                    const body = dialog.querySelector('.portal-dialog-body');
                    const footer = dialog.querySelector('.form-footer').getBoundingClientRect();
                    const grid = dialog.querySelector('[data-projects-icon-options]');
                    const bounds = grid.getBoundingClientRect();
                    const rows = new Set([...grid.children].map(option => option.getBoundingClientRect().top)
                        .filter(top => top < bounds.bottom));
                    return body.scrollHeight > body.clientHeight && footer.top >= body.getBoundingClientRect().bottom - 1
                        && footer.bottom <= dialog.getBoundingClientRect().bottom
                        && bounds.right <= body.getBoundingClientRect().right && grid.scrollWidth === grid.clientWidth
                        && grid.scrollHeight > grid.clientHeight && rows.size === 3;
                })()`)) throw Error('Em 320 px a grade deve rolar após três linhas sem alargar o diálogo.');
                await select('[name=workspace_mode]', 'custom');
                if (!await workspaceControlsFit(true)) throw Error('Em 320 px, a verificação deve ficar abaixo do campo e à direita.');
                await select('[name=workspace_mode]', 'inherit');
                await evaluate("document.querySelector('[name=icon][value=\"207\"]').focus()");
                await waitFor("document.querySelector('[data-projects-icon-options]').scrollTop > 0", 'O último ícone deve ser alcançável pelo teclado.');
                await click('[name=icon][value="207"]');
                await click('[data-projects-form] [type=submit]');
                await waitFor("document.querySelector('[data-projects-list] [data-project-icon=\"207\"]')", 'O ícone atualizado não apareceu no cadastro.');
                await click('[data-projects-create]');
                await waitFor("document.querySelector('[name=icon][value=\"1\"]:checked') && document.querySelector('[data-projects-icon-options]').scrollTop === 0",
                    'Um novo projeto deve voltar ao esquadro no início da grade.');
                await click('[data-projects-cancel]');
                await click('[data-projects-edit]');
                if (!await evaluate(`(() => {
                    const grid = document.querySelector('[data-projects-icon-options]');
                    const bounds = grid.getBoundingClientRect();
                    const selected = grid.querySelector('[name=icon][value="207"]:checked')?.getBoundingClientRect();
                    return selected && selected.top >= bounds.top && selected.bottom <= bounds.bottom
                        && document.activeElement.name === 'name';
                })()`)) throw Error('Ao editar, a grade deve mostrar o ícone salvo sem deslocar o foco do nome.');
                await click('[data-projects-cancel]');
                await click(`[data-projects-list] a[href$="project=${projectId}&new=1"]`);
                await waitFor(`${selected} && document.querySelector('[data-chat]').dataset.chatPanel === 'messages' && !document.querySelector('[data-chat-has-conversation]')`, 'O atalho não abriu o rascunho de projeto na navegação do portal.');
                await waitFor("document.querySelector('.chat-thread-avatar [data-project-icon=\"207\"]') && document.querySelector('[data-chat-project-button-icon]:not([hidden]) [data-project-icon=\"207\"]')", 'A lista de conversas e o botão retraído devem exibir o novo ícone.');
            """)
        linked = gateway.store.web_catalog(owner, project=project["id"])["conversations"]
        assert {record["title"] for record in linked} == {"Rascunho Pesquisa", "Revisar fontes"}


def test_submit_explains_failures_and_preserves_draft_until_gateway_confirms(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    browser, cookies = new_browser()
    with closing(gateway.database):
        gateway.store.web_create(owner, "Outro assunto")
        conversation = gateway.store.web_create(owner, "Teste de envio")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, f"const initialThread = {json.dumps(conversation['id'])};\n" + SEND_CHECK)


def test_resume_button_restores_response_in_the_original_conversation(tmp_path: Path, monkeypatch) -> None:
    """O aviso contém a ação à direita e o clique recupera a resposta pelo Gateway real."""
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    monkeypatch.setattr(gateway, "_diagnostic", lambda *_args, **_kwargs: None)
    # Reproduz o proxy antigo ainda ativo, que aceita a coleção mas bloqueia /resume.
    pattern = start.CONVERSATION_PATTERN.pattern.replace("queue|resume|read", "queue|read")
    assert not re.fullmatch(pattern, f"/api/conversations/{'a' * 24}/messages/{'b' * 24}/resume")
    monkeypatch.setattr(start, "CONVERSATION_PATTERN", re.compile(pattern))

    from onmyoji_daemon.telegram_process import ProcessRecoveryError

    failed_to_open = False

    def codex_request(method, params, **_options):
        nonlocal failed_to_open
        if method == "model/list":
            return {"data": []}
        if method in {"account/read", "account/rateLimits/read"}:
            return {}
        assert method == "thread/read" and params["threadId"] == "original-thread"
        if not failed_to_open:
            failed_to_open = True
            raise ProcessRecoveryError("process_checkpoint_changed")
        return {"thread": {"id": "original-thread", "turns": [{"id": "original-turn", "status": "completed", "items": [
            {"id": "final", "type": "agentMessage", "phase": "final_answer", "text": "Resposta recuperada."},
        ]}]}}

    monkeypatch.setattr(gateway, "_app_client", lambda: SimpleNamespace(request=codex_request, process_epoch="new-process"))
    browser, cookies = new_browser()
    with closing(gateway.database):
        store = gateway.store
        conversation = store.web_create(owner, "Teste de retomada")["id"]
        address = "web:" + conversation
        prompt = store.web_submit(owner, conversation, uuid4().hex, "Pedido original")
        inbox = store.next_input(address, 0)["id"]
        execution = store.reserve(address, 0, inbox, 30)
        store.bind(execution, "old-process", "original-thread", "original-turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.record_web_interrupt(execution, "gateway_stopped")
        store.save_terminal_output(execution, "interrupted", None, "interruption", "text", False)
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch, proxied=True) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, r"""
                await command('Page.navigate', {url: base + '/?section=conversas'});
                const button = "document.querySelector('[data-chat-turn-error] [data-chat-turn-resume]:not([hidden])')";
                await waitFor(button, 'O aviso não ofereceu a retomada.');
                for (const width of [1280, 360]) {
                    await command('Emulation.setDeviceMetricsOverride', {width, height: 820, deviceScaleFactor: 1, mobile: false});
                    if (!await evaluate(`(() => {
                        const action = ${button};
                        const card = action.closest('[data-chat-turn-error]');
                        const rect = action.getBoundingClientRect();
                        return rect.width > 0 && rect.right <= card.getBoundingClientRect().right
                            && rect.left >= card.querySelector('[data-chat-turn-error-title]').getBoundingClientRect().right;
                    })()`)) throw Error('O botão precisa ficar no lado direito do aviso.');
                }
                await evaluate(button + '.click()');
                const status = "document.querySelector('[data-chat-turn-resume-status]')";
                await waitFor(`${button} && !${button}.disabled && ${status}?.textContent`,
                    'A primeira tentativa deve exibir a falha.');
                const feedback = await evaluate(status + '.textContent');
                if (!feedback.includes('O Codex ainda não confirmou')) throw Error(feedback);
                await evaluate(button + '.click()');
                await waitFor("document.querySelector('.chat-message-assistant')?.textContent.includes('Resposta recuperada.')",
                    'A resposta recuperada não apareceu.');
                if (!await evaluate("document.querySelectorAll('.chat-message-user').length === 1 && !document.querySelector('[data-chat-turn-error]')")) {
                    throw Error('A retomada alterou a mensagem original ou manteve o aviso após recuperar a resposta.');
                }
            """)
        history = store.web_history(owner, conversation)["messages"]
        assert [message["text"] for message in history] == ["Pedido original", "Resposta recuperada."]
        assert history[-1]["in_reply_to"] == prompt["id"]


@pytest.mark.parametrize("windowed", [pytest.param(False, id="main-flows"), pytest.param(True, id="bidirectional-history")])
def test_operator_manages_and_reads_conversations_across_screen_sizes(tmp_path: Path, monkeypatch, windowed: bool) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    logo = Path("etc/ID Visual/logo_small.png")
    (tmp_path / logo.parent).mkdir(parents=True)
    shutil.copyfile(root / logo, tmp_path / logo)
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    store = gateway.store
    with closing(gateway.database):
        if not windowed:
            oldest = store.web_create(owner, "Primeiro tópico")["id"]
            store.web_submit(owner, oldest, uuid4().hex, "A projeção de novembro")
            inbox = store.next_input("web:" + oldest, 0)["id"]
            execution = store.reserve("web:" + oldest, 0, inbox, 30)
            store.save_terminal_output(execution, "completed", "Histórico registrado.", "item-oldest", "text", False)
            for index in range(54):
                store.web_create(owner, f"Conversa {index}")
        current = store.web_create(owner, "Sessão longa")["id"]
        for number in range(1, 61 if windowed else 15):
            prompt = "## Etapa inicial 14.\n\n  - Café\n  - Chá" if number == 14 and not windowed else f"Etapa inicial {number}."
            store.web_submit(owner, current, uuid4().hex, prompt)
            inbox = store.next_input("web:" + current, 0)["id"]
            execution = store.reserve("web:" + current, 0, inbox, 30)
            store.bind(execution, "fixture", "thread-fixture", f"turn-{number}")
            store.operation(inbox, execution, "turn/start", None)
            reply = ("**Exemplo**\n\n- `arquivo.txt`\n- [Guia](https://example.org/guia)\n"
                     "- [Entrada](data:text/plain,teste)\n\n~~~html\n<b>texto</b>\n~~~\n\n"
                     "## Acompanhamento\n\n> *Em revisão*\n\n~~antigo~~\n\n"
                     "| Chave | Valor |\n| --- | ---: |\n| " + "identificador" * 8 + " | 42 |\n\n"
                     '<table><tbody><tr><td rowspan="2"><b class="classe-da-mensagem" style="color:red">Concluído</b></td>'
                     '<td>Web</td></tr><tr><td>Telegram</td></tr></tbody></table>\n\n'
                     '<img alt="Ilustração" src="https://example.org/ilustracao.png">') if number == 14 and not windowed else f"Resposta {number}."
            store.save_terminal_output(execution, "completed", reply, f"item-{number}", "text", False)
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, HISTORY_WINDOW_CHECK if windowed else CHAT_CHECK)
