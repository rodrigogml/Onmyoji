"""Exercita a fila do compositor no Chromium com respostas controladas da API."""
from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


QUEUE_CHECK = r"""
    function installQueueFixture(id) {
        const originalFetch = window.fetch.bind(window);
        const messages = `/api/conversations/${id}/messages`;
        let now = Date.UTC(2026, 10, 20, 12);
        const timestamp = () => new Date(now += 1000).toISOString();
        const message = (id, sequence, text, state) => ({
            id, sequence, text, state, role: 'user', attachments: [], created_at: timestamp(), updated_at: timestamp(),
        });
        const history = Array.from({length: 16}, (_, index) => message(`old-${index}`, index + 1, `Mensagem anterior ${index}`, 'completed'));
        let active = message('active', 17, 'Mensagem em execução', 'running');
        history.push(active);
        const removed = new Map();
        const posts = [];
        const actions = [];
        const retries = [];
        let queued = null;
        let sequence = active.sequence;
        let nextSubmitFails = false;
        let nextSendUnavailable = false;
        let nextActionFails = false;

        const observed = () => 1700000000 + performance.now() / 1000;
        let started = observed() - 3723;
        let record;
        const snapshot = () => ({...record, last_message_state: queued ? 'pending' : active.state,
            ...(active.state === 'running' ? {execution_started_at: started, execution_observed_at: observed()} : {})});
        const composerStatus = ({id, sequence, state, failure_code}) => ({id, sequence, state, failure_code});
        const update = (item, fields) => Object.assign(item, fields, {updated_at: timestamp()});
        const fail = (code) => update(active, {state: 'failed', failure_code: code, resume_token: 'execution-token'});
        window.queueFixture = {
            posts, actions, retries,
            finishSteer() {
                update(active, {state: 'completed'});
                delete queued.queue_routing;
                active = update(queued, {state: 'running'});
                history.push(active);
                queued = null;
            },
            fail,
            rejectNextSubmit() { nextSubmitFails = true; },
            failNextSend() { nextSendUnavailable = true; },
            rejectNextAction(status = 503) { nextActionFails = status; },
            finishQueued() {
                started = observed();
                update(active, {state: 'completed'});
                history.push({...message('previous-reply', ++sequence, 'Resposta anterior concluída', 'completed'),
                    role: 'assistant', in_reply_to: active.id});
                delete queued.queue_revision;
                active = update(queued, {state: 'running', sequence: ++sequence, created_at: timestamp()});
                history.push(active);
                queued = null;
            },
        };

        window.fetch = async (resource, options) => {
            const url = new URL(resource, location.href);
            if (url.pathname === '/api/conversations' && options?.method === 'GET') {
                const body = await (await originalFetch(resource, options)).json();
                record = body.conversations.find(item => item.id === id);
                return Response.json({...body, conversations: [snapshot()]});
            }
            if (url.pathname === messages && !url.searchParams.has('goal')) {
                if (options?.method === 'POST') {
                    const payload = JSON.parse(options.body);
                    if (payload.resume_message_id) {
                        retries.push(payload);
                        delete active.resume_token;
                        delete active.failure_code;
                        return Response.json({message: update(active, {state: 'running'})});
                    }
                    posts.push(payload);
                    if (nextSendUnavailable) {
                        nextSendUnavailable = false;
                        return Response.json({error: {code: 'service_unavailable'}}, {status: 503});
                    }
                    if (nextSubmitFails) {
                        nextSubmitFails = false;
                        active = message('failed-before-send', ++sequence, payload.text, 'running');
                        fail('input_not_sent');
                        history.push(active);
                        return Response.json({message: active});
                    }
                    queued = queued ? update(queued, {text: `${queued.text}\n\n${payload.text}`, queue_revision: queued.queue_revision + 1})
                        : {...message(`queued-${++sequence}`, sequence, payload.text, 'accepted'), queue_revision: 1,
                            planning: payload.planning};
                    return Response.json({message: queued});
                }
                const after = Number(url.searchParams.get('after'));
                const items = [...history, ...(queued ? [queued] : [])].filter(item => item.sequence > after);
                return Response.json({conversation: snapshot(), messages: items, queued_message: queued, composer_status: composerStatus(active),
                    next_cursor: items.at(-1)?.sequence ?? after, previous_cursor: null, has_newer: false});
            }
            if (!url.pathname.startsWith(`${messages}/`)) return originalFetch(resource, options);
            const [messageId, endpoint] = url.pathname.slice(messages.length + 1).split('/');
            if (endpoint === 'queue' && options?.method === 'POST') {
                if (nextActionFails) {
                    const status = nextActionFails;
                    nextActionFails = false;
                    if (status === 404) return new Response('<h1>Not Found</h1>', {status, headers: {'Content-Type': 'text/html'}});
                    return Response.json({error: {code: 'service_unavailable'}}, {status: 503});
                }
                const payload = JSON.parse(options.body);
                actions.push({path: url.pathname, payload, csrf: options.headers['X-CSRF-Token']});
                if (queued?.id !== messageId || queued.queue_revision !== payload.revision) {
                    return Response.json({error: {code: 'revision_conflict'}}, {status: 409});
                }
                delete queued.queue_revision;
                if (payload.action === 'steer') {
                    return Response.json({message: update(queued, {queue_routing: true})});
                }
                const result = update(queued, {state: 'removed', queue_removed: true, queue_removal: payload.action});
                removed.set(messageId, result);
                queued = null;
                return Response.json({message: result});
            }
            if (endpoint) return originalFetch(resource, options);
            const current = queued?.id === messageId ? queued : history.find(item => item.id === messageId) ?? removed.get(messageId);
            return current ? Response.json({message: current}) : Response.json({error: {code: 'not_found'}}, {status: 404});
        };
    }

    const node = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const input = node('[data-chat-input]');
    const send = node('[data-chat-send]');
    const state = node('[data-chat-composer-status]');
    const label = node('[data-chat-composer-status-label]');
    const timer = node('[data-chat-composer-status] [data-chat-elapsed]');
    const queue = node('[data-chat-queued]');
    const preview = node('[data-chat-queued-preview]');
    const menu = node('[data-chat-queued-menu]');
    const popover = node('[data-chat-queue-popover]');
    const timeline = node('[data-chat-timeline]');
    const historyText = `${node('[data-chat-live-history]')}.textContent`;
    const click = element => evaluate(`${element}.click()`);
    const setText = text => evaluate(`(() => {
        ${input}.focus();
        ${input}.value = ${JSON.stringify(text)};
        ${input}.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    const sendText = async (text, expectedPreview) => {
        await waitFor(`!${input}.readOnly`, 'O compositor precisa liberar a edição depois da ação na fila.');
        await setText(text);
        await waitFor(`!${send}.disabled`, 'O compositor precisa liberar o envio do texto digitado.');
        await click(send);
        await waitFor(`!${queue}.hidden && ${preview}.textContent === ${JSON.stringify(expectedPreview)}
            && !${menu}.disabled && !${input}.value`, `A fila não apresentou a prévia ${JSON.stringify(expectedPreview)}.`);
    };
    const openQueue = async () => {
        await click(menu);
        await waitFor(`${popover}.matches(':popover-open')`, 'As opções da mensagem na fila não abriram.');
    };
    const action = name => node(`[data-chat-queue-action="${name}"]`);

    await command('Emulation.setDeviceMetricsOverride', {width: 375, height: 640, deviceScaleFactor: 1, mobile: false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(${installQueueFixture.toString()})(${JSON.stringify(conversationId)})`});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    const thread = node(`[data-chat-thread="${conversationId}"]`);
    await waitFor(`${thread}`, 'A conversa de teste não foi listada.');
    await click(thread);
    await waitFor(`!${state}.hidden && ${label}.textContent === 'Executando…' && !${input}.disabled`,
        'O estado da execução não apareceu sobre o compositor.');
    await waitFor(`${timer}?.textContent.trim().startsWith('1h 2m ')`, 'A contagem não recuperou o turno em andamento.');

    const first = 'Primeira mensagem na fila';
    const second = 'Complemento da mensagem na fila';
    await sendText(first, first);
    await sendText(second, `${first}…`);
    if (!await evaluate(`!${historyText}.includes(${JSON.stringify(first)}) && !${historyText}.includes(${JSON.stringify(second)})
        && !document.querySelector('[data-chat-message-state]') && window.queueFixture.posts.length === 2
        && window.queueFixture.posts[0].text === ${JSON.stringify(first)} && window.queueFixture.posts[1].text === ${JSON.stringify(second)}
        && window.queueFixture.posts[0].client_message_id !== window.queueFixture.posts[1].client_message_id`)) {
        throw Error('As duas mensagens pendentes devem aparecer em uma única prévia, fora do histórico.');
    }
    if (!await evaluate(`(() => {
        const status = ${state};
        const queued = ${queue};
        const area = status.closest('.chat-composer-area');
        const scroll = ${timeline};
        const original = scroll.scrollTop;
        const originalStatus = status.getBoundingClientRect();
        const originalQueue = queued.getBoundingClientRect();
        scroll.scrollTop = original > 0 ? 0 : scroll.scrollHeight;
        const stays = scroll.scrollTop !== original && status.getBoundingClientRect().top === originalStatus.top
            && queued.getBoundingClientRect().top === originalQueue.top;
        scroll.scrollTop = original;
        return status.scrollWidth <= status.clientWidth && queued.scrollWidth <= queued.clientWidth
            && area && queued.closest('.chat-composer-area') === area && !scroll.contains(status) && !scroll.contains(queued)
            && originalStatus.right < originalQueue.left && originalQueue.right <= innerWidth && stays;
    })()`)) throw Error('Estado e fila devem ficar, respectivamente, à esquerda e à direita fora da rolagem.');

    const draft = 'Rascunho que já estava no campo';
    await setText(draft);
    await openQueue();
    if (!await evaluate(`(() => {
        const rect = ${popover}.getBoundingClientRect();
        return rect.left >= 0 && rect.right <= innerWidth
            && [${action('edit')}, ${action('discard')}, ${action('steer')}].map(button => button.textContent.trim()).join('|')
                === 'Editar|Descartar|Direcionar';
    })()`)) throw Error('O menu da fila perdeu ações ou ultrapassou a viewport.');
    await click(action('edit'));
    await waitFor(`${queue}.hidden && ${input}.value === ${JSON.stringify([first, second, draft].join('\n\n'))} && document.activeElement === ${input}`,
        'Editar deve juntar a mensagem agregada e o rascunho já digitado.');

    const discarded = 'Mensagem que será descartada';
    await sendText(discarded, discarded);
    await openQueue();
    await click(action('discard'));
    await waitFor(`${queue}.hidden && !${input}.value && !${popover}.matches(':popover-open')
        && !${historyText}.includes(${JSON.stringify(discarded)})`, 'Descartar deve retirar a mensagem da fila.');

    const directed = 'Mensagem direcionada';
    await sendText(directed, directed);
    await openQueue();
    await click(action('steer'));
    await waitFor(`!${queue}.hidden && ${queue}.dataset.state === 'routing' && ${menu}.hidden
        && !${historyText}.includes(${JSON.stringify(directed)})`, 'O encaminhamento deve ficar visível enquanto aguarda confirmação.');
    if (!await evaluate(`(() => {
        const root = '/api/conversations/' + ${JSON.stringify(conversationId)} + '/messages/';
        const expected = [['queued-18', 'edit', 2], ['queued-19', 'discard', 1], ['queued-20', 'steer', 1]];
        const {actions} = window.queueFixture;
        return actions.length === expected.length && expected.every(([id, action, revision], index) => {
            const request = actions[index];
            return request.path === root + id + '/queue' && request.payload.action === action
                && request.payload.revision === revision && Boolean(request.csrf);
        });
    })()`)) throw Error('As ações devem enviar o ID, a revisão e o token da mensagem selecionada.');

    await evaluate(`${timeline}.scrollTop = ${timeline}.scrollHeight; window.queueFixture.finishSteer()`);
    await waitFor(`${queue}.hidden && ${historyText}.includes(${JSON.stringify(directed)})`,
        'A confirmação deve mover a mensagem da fila para o histórico.');
    if (!await evaluate(`${timer}?.textContent.trim().startsWith('1h 2m ')`)) throw Error('Direcionar reiniciou o relógio do turno.');
    if (!await evaluate("document.querySelectorAll('[data-chat-message=\"queued-20\"]').length === 1")) {
        throw Error('A confirmação da mensagem duplicou a entrada no histórico.');
    }
    await evaluate("window.queueFixture.fail('usage_limit_exceeded')");
    await waitFor(`!${state}.hidden && ${label}.textContent === 'Falhou' && !${timer} && ${historyText}.includes('Limite de uso do Codex atingido')`,
        'A falha deve atualizar o estado do compositor e informar a causa no histórico.');
    const retryTurn = node('[data-chat-turn-error] [data-chat-turn-resume]:not([hidden])');
    await waitFor(`${retryTurn}?.textContent.includes('Tentar novamente')`, 'O erro deve oferecer uma retentativa.');
    await setText('Rascunho separado da retentativa');
    await click(retryTurn);
    await waitFor(`!${retryTurn} && ${input}.value === 'Rascunho separado da retentativa'
        && JSON.stringify(queueFixture.retries[0]) === '{"resume_message_id":"queued-20","resume_token":"execution-token"}'`,
        'Retentar deve identificar o turno original e preservar o rascunho.');

    await evaluate('window.queueFixture.rejectNextSubmit()');
    await setText('Mensagem não entregue');
    await click(send);
    await waitFor(`${queue}.hidden && ${label}.textContent === 'Não enviada'
        && ${node('[data-chat-message-retry="failed-before-send"]')}?.hidden === false`,
        'Uma mensagem não entregue deve indicar o estado e permitir a recuperação do rascunho.');

    await sendText('Descartar após falha', 'Descartar após falha');
    await evaluate('window.queueFixture.rejectNextAction()');
    await openQueue();
    await click(action('discard'));
    await waitFor(`document.querySelector('[data-portal-notification="error"]') && !${menu}.disabled`,
        'A falha da fila deve usar a notificação do portal.');
    if (!await evaluate(`!${node('[data-chat-composer-feedback]')}.textContent && !${queue}.hidden`)) {
        throw Error('A falha não pode deixar texto persistente no compositor nem perder a fila.');
    }
    await click(node('[data-portal-notification-close]'));
    await waitFor(`!document.querySelector('[data-portal-notification="error"]')`, 'A notificação deve poder ser fechada.');
    await setText('Rascunho preservado durante a falha');
    for (const name of ['edit', 'steer']) {
        await evaluate('window.queueFixture.rejectNextAction()');
        await openQueue();
        await click(action(name));
        await waitFor(`document.querySelector('[data-portal-notification="error"]') && !${menu}.disabled && !${input}.readOnly`,
            `A falha de ${name} deve notificar e liberar os controles.`);
        if (!await evaluate(`!${node('[data-chat-composer-feedback]')}.textContent && !${queue}.hidden
            && ${input}.value === 'Rascunho preservado durante a falha'`)) {
            throw Error(`A falha de ${name} não pode perder a fila, alterar o rascunho nem deixar um erro no layout.`);
        }
        await click(node('[data-portal-notification-close]'));
    }
    for (const name of ['edit', 'discard', 'steer']) {
        await evaluate('window.queueFixture.rejectNextAction(404)');
        await openQueue();
        await click(action(name));
        await waitFor(`document.querySelector('[data-portal-notification="error"]')?.textContent.includes('Reinicie o serviço Web do portal')
            && !${menu}.disabled && !${input}.readOnly`, `A rota antiga deve orientar a reabertura do serviço Web em ${name}.`);
        if (!await evaluate(`!${node('[data-chat-composer-feedback]')}.textContent && !${queue}.hidden
            && ${input}.value === 'Rascunho preservado durante a falha'`)) {
            throw Error('O erro de rota não pode alterar a fila nem o rascunho.');
        }
        await click(node('[data-portal-notification-close]'));
    }
    await openQueue();
    await click(action('discard'));
    await waitFor(`${queue}.hidden && !${input}.readOnly`, 'Uma nova tentativa deve descartar a fila.');
    await sendText('Processar depois da resposta', 'Processar depois da resposta');
    await evaluate('window.queueFixture.finishQueued()');
    await waitFor(`${queue}.hidden && ${historyText}.includes('Processar depois da resposta')
        && ${historyText}.includes('Resposta anterior concluída')`, 'O processamento deve retirar a mensagem da fila.');
    await waitFor(`/^[0-9]+s$/.test(${timer}?.textContent.trim())`, 'Uma nova execução deve ter a própria contagem.');
    if (!await evaluate(`(() => {
        const text = ${historyText};
        return text.indexOf('Resposta anterior concluída') < text.indexOf('Processar depois da resposta');
    })()`)) throw Error('A mensagem da fila precisa entrar depois da resposta anterior.');

    const planning = node('[data-chat-planning-toggle]');
    await click(planning);
    await sendText('Planejar a próxima etapa', 'Planejar a próxima etapa');
    if (!await evaluate(`queueFixture.posts.at(-1).planning === true && ${planning}.getAttribute('aria-pressed') === 'false'`)) {
        throw Error('Só a mensagem enfileirada deve manter o modo Planejamento.');
    }
    await openQueue();
    await click(action('edit'));
    await waitFor(`${queue}.hidden && !${input}.readOnly && ${input}.value === 'Planejar a próxima etapa'
        && ${planning}.getAttribute('aria-pressed') === 'false'`, 'Editar uma mensagem não deve reativar Planejamento.');
    await evaluate('window.queueFixture.failNextSend()');
    await click(send);
    const retrySend = node('[data-portal-notification="error"] .portal-notification-retry:not([hidden])');
    await waitFor(`${retrySend}?.textContent === 'Tentar novamente'`, 'Um envio sem confirmação deve oferecer retentativa.');
    await click(retrySend);
    await waitFor(`!${queue}.hidden && !${input}.value
        && JSON.stringify(queueFixture.posts.at(-1)) === JSON.stringify(queueFixture.posts.at(-2))`,
        'A retentativa deve enviar o mesmo corpo e a mesma chave de idempotência.');
"""


def test_chat_composer_queue_stays_outside_history_and_offers_queue_actions(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: True)
    browser, cookies = new_browser()

    with closing(gateway.database):
        conversation = gateway.store.web_create(owner, "Fila do compositor")
        scenario = f"const conversationId = {json.dumps(conversation['id'])};\n" + QUEUE_CHECK
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, scenario)
