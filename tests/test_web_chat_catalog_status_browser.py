"""Estados no catálogo e falhas registradas no histórico das conversas."""
from contextlib import closing
import json
from pathlib import Path
import shutil
from threading import Event
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.outbound import handle_web_outbound
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


def test_web_email_event_reuses_mcp_icon_and_filters_with_search(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    with closing(gateway.database):
        destination = "email-event:browser"
        gateway._ensure_conversation(destination)
        inbox = gateway.store.enqueue(destination, 0, "Conteúdo interno do e-mail", [], {}, origin="event")
        event = {"response_channel": {"type": "web_new", "value": owner}, "thread_policy": "reuse",
                 "event_type": "email.received", "event_source": "mcp.email",
                 "execution": {"model": "", "reasoning_effort": "", "service_tier": ""}}
        with gateway.database_lock, gateway.database:
            assert gateway.store.web.publish_event(inbox, event, "O fornecedor precisa de aprovação.", None) == "confirmed"
        target = gateway.store.web_list(owner)[0]["id"]
        regular = gateway.store.web_create(owner, "Conversa comum sobre o fornecedor")["id"]
        other_inbox = gateway.store.enqueue(destination, 0, "Alerta interno", [], {}, origin="event")
        with gateway.database_lock, gateway.database:
            generic_event = {key: value for key, value in event.items() if key not in {"event_type", "event_source"}}
            assert gateway.store.web.publish_event(other_inbox, generic_event, "Alerta de fornecedor.", None) == "confirmed"
        generic = gateway.database.execute("SELECT conversation_id FROM web_messages WHERE inbox_id=?", (other_inbox,)).fetchone()[0]
        browser, cookies = new_browser()
        script = f"const {{target, regular, generic}} = {json.dumps(dict(target=target, regular=regular, generic=generic))};\n" + r"""
            const thread = `[data-chat-thread="${target}"]`;
            const preview = thread + ' [data-chat-thread-preview]';
            const unread = thread + ' .chat-thread-unread';
            const regularThread = `[data-chat-thread="${regular}"]`;
            const genericThread = `[data-chat-thread="${generic}"]`;
            const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
            const chooseFilter = async value => {
                const option = `[data-chat-project-filter]:popover-open button[value="${value}"]`;
                await click('[data-chat-filter-open]');
                await waitFor(`document.querySelector(${JSON.stringify(option)})`, `O menu deve oferecer ${value}.`);
                await click(option);
            };
            const searchFor = value => evaluate(`(() => {
                const input = document.querySelector('[data-chat-search]');
                input.value = ${JSON.stringify(value)};
                input.dispatchEvent(new Event('input', {bubbles: true}));
            })()`);
            await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
            await command('Page.navigate', {url: base + '/?section=conversas'});
            await waitFor(`document.querySelector(${JSON.stringify(preview)})?.textContent.includes('E-mail · O fornecedor')
                && document.querySelector(${JSON.stringify(unread)})
                && document.querySelector(${JSON.stringify(thread + ' [data-chat-thread-email-icon]:not([hidden]) svg')})
                && document.querySelector(${JSON.stringify(regularThread)})`, 'O evento de e-mail deve usar o envelope e aparecer como não lido.');
            await chooseFilter('events');
            await waitFor(`!document.querySelector(${JSON.stringify(regularThread)}) && document.querySelector(${JSON.stringify(genericThread)})`,
                'Todos os eventos deve incluir o evento genérico.');
            await chooseFilter('email-events');
            await waitFor(`document.querySelector(${JSON.stringify(thread)}) && !document.querySelector(${JSON.stringify(genericThread)})`,
                'O filtro de e-mail deve excluir eventos genéricos.');
            await click('[data-chat-search-open]');
            await searchFor('sem correspondência');
            await waitFor(`!document.querySelector(${JSON.stringify(thread)})`, 'A busca deve excluir o chat quando não houver correspondência.');
            await searchFor('fornecedor');
            await waitFor(`document.querySelector(${JSON.stringify(thread)}) && !document.querySelector(${JSON.stringify(regularThread)})`,
                'A busca deve operar dentro do filtro de e-mail.');
            await click(thread);
            await waitFor(`document.querySelector('[data-chat-message-text]')?.textContent.includes('O fornecedor precisa de aprovação.')
                && document.querySelector('[data-chat-input]') && !document.querySelector('[data-chat-input]').disabled`, 'O chat deve ter histórico e permitir resposta.');
            await waitFor(`!document.querySelector(${JSON.stringify(unread)})`, 'Abrir a notificação deve marcar a leitura.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)


def test_catalog_polls_background_threads_and_remembers_visible_reply(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    with closing(gateway.database):
        target = gateway.store.web_create(owner, "Outro chat")["id"]
        gateway.store.web_submit(owner, target, uuid4().hex, "Pergunta")
        inbox = gateway.store.next_input("web:" + target, 0)["id"]
        execution = gateway.store.reserve("web:" + target, 0, inbox, 30)
        answer = "Resposta pronta. " + "Detalhe da resposta para a prévia da conversa. " * 5
        gateway.store.save_terminal_output(execution, "completed", answer, "item", "text", False)
        limited = gateway.store.web_create(owner, "Limite de uso")["id"]
        gateway.store.web_submit(owner, limited, uuid4().hex, "Pergunta sem resposta")
        inbox = gateway.store.next_input("web:" + limited, 0)["id"]
        execution = gateway.store.reserve("web:" + limited, 0, inbox, 30)
        gateway.store.save_terminal_output(execution, "failed", None, "", "text", False, web_failure_code="usage_limit_exceeded")
        opened = gateway.store.web_create(owner, "Chat aberto")["id"]
        timestamp = time.time()
        with gateway.database:
            gateway.database.executemany(
                "UPDATE web_conversations SET updated_at = ? WHERE id = ?",
                [(timestamp - 120, target), (timestamp - 60, limited), (timestamp, opened)],
            )
        browser, cookies = new_browser()
        script = f"const target = {json.dumps(target)}, limited = {json.dumps(limited)};\n" + r"""
            const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
            const thread = `[data-chat-thread="${target}"]`;
            const preview = thread + ' [data-chat-thread-preview]';
            const snippet = preview + ' [data-chat-thread-snippet]';
            const unread = `document.querySelector(${JSON.stringify(thread + ' .chat-thread-unread')})`;
            const previewStartsWith = selector => `document.querySelector(${JSON.stringify(preview)})?.firstElementChild?.matches(${JSON.stringify(selector)})
                && document.querySelector(${JSON.stringify(snippet)})?.textContent.startsWith('Resposta pronta.')`;
            const recentOrder = `Array.from(document.querySelectorAll('[data-chat-live-list=recent] [data-chat-thread-title]'), node => node.textContent).join('|')
                === 'Chat aberto|Limite de uso|Outro chat'`;
            const checkCard = async width => {
                await waitFor(`innerWidth === ${width} && document.querySelector(${JSON.stringify(thread)})?.getBoundingClientRect().width > 0`,
                    `O cartão não ficou visível aos ${width}px.`);
                const layout = await evaluate(`(() => {
                    const card = document.querySelector(${JSON.stringify(thread)}).closest('[data-chat-item]');
                    const bounds = selector => card.querySelector(selector).getBoundingClientRect();
                    const title = bounds('[data-chat-thread-title]');
                    const icon = bounds('.chat-thread-avatar');
                    const excerpt = card.querySelector('[data-chat-thread-snippet]');
                    const text = excerpt.getBoundingClientRect();
                    const pin = bounds('[data-chat-live-pin]');
                    const menu = bounds('[data-chat-thread-menu-toggle]');
                    const dot = bounds('.chat-thread-unread');
                    const excerptStyle = getComputedStyle(excerpt);
                    const titleStyle = getComputedStyle(card.querySelector('[data-chat-thread-title]'));
                    const center = rect => (rect.top + rect.bottom) / 2;
                    return {
                        secondLine: title.bottom <= text.top + 1 && title.right >= menu.right - 1 && text.height > 0,
                        unreadAboveMenu: dot.width >= 9 && dot.width === dot.height
                            && Math.abs(dot.left + dot.right - menu.left - menu.right) <= 2
                            && Math.abs(center(dot) - center(title)) <= 1 && dot.bottom <= menu.top
                            && title.right - parseFloat(titleStyle.paddingInlineEnd) < dot.left,
                        iconSpansBothLines: icon.right <= Math.min(text.left, title.left) + 1
                            && icon.top <= center(title) && icon.bottom >= center(text),
                        actionsInline: text.right <= pin.left + 1 && pin.right <= menu.left + 1
                            && menu.right <= card.getBoundingClientRect().right + 1
                            && [pin, menu].every(action => center(action) >= text.top && center(action) <= text.bottom),
                        actionsClickable: [[pin, '[data-chat-live-pin]'], [menu, '[data-chat-thread-menu-toggle]']].every(
                            ([rect, selector]) => document.elementFromPoint((rect.left + rect.right) / 2, center(rect))?.closest(selector)),
                        clipped: excerpt.scrollWidth > excerpt.clientWidth && excerptStyle.textOverflow === 'ellipsis'
                            && excerptStyle.whiteSpace === 'nowrap' && excerptStyle.overflowX === 'hidden',
                        withoutTime: !card.querySelector('time, [data-chat-thread-time]'),
                    };
                })()`);
                if (!Object.values(layout).every(Boolean)) {
                    throw new Error(`Disposição incorreta do cartão aos ${width}px. ${JSON.stringify(layout)}`);
                }
            };
            await resize(1440, 900);
            await command('Page.navigate', {url: base + '/?section=conversas'});
            await waitFor(`${unread}?.getAttribute('aria-label') === 'Resposta não lida'`, 'O indicador deve identificar a resposta não lida.');
            await waitFor(recentOrder, 'A lista Recentes deve ordenar os cartões da última atividade mais recente à mais antiga.');
            await checkCard(1440);
            await evaluate(`(() => {
                window.catalogState = 'running';
                window.catalogRetry = 0;
                const original = window.fetch;
                window.fetch = async (path, options) => {
                    if (options?.method === 'GET' && String(path).startsWith('/api/conversations?') && ++window.catalogRetry === 1) {
                        return new Response('{"error":{"code":"service_unavailable"}}', {status: 503});
                    }
                    const response = await original(path, options);
                    if (!String(path).startsWith('/api/conversations?')) return response;
                    const body = await response.json();
                    for (const record of body.conversations) {
                        if (record.id === ${JSON.stringify(target)}) record.last_message_state = window.catalogState;
                    }
                    return new Response(JSON.stringify(body), {status: response.status, headers: {'Content-Type':'application/json'}});
                };
            })()`);
            await waitFor(`window.catalogRetry >= 2 && (${previewStartsWith('[data-state=running]')}) && document.querySelector(${JSON.stringify(preview + ' [data-chat-context-active]')})`,
                'A consulta deve se recuperar da primeira falha e mostrar o estado em execução.');
            await evaluate("window.catalogState = 'failed'");
            await waitFor(`(${previewStartsWith('[data-state=failed]')}) && document.querySelector(${JSON.stringify(preview + ' [data-state=failed]')})?.textContent === 'Falhou'`,
                'A falha deve aparecer antes da prévia do chat fechado.');
            await resize(360, 800);
            await evaluate("document.querySelector('[data-chat-show=threads]').click()");
            await evaluate("window.catalogState = 'completed'");
            await waitFor(unread, 'O indicador da resposta não lida deve reaparecer após o fim da execução.');
            await checkCard(360);
            const pin = `document.querySelector(${JSON.stringify(thread)}).closest('[data-chat-item]').querySelector('[data-chat-live-pin]')`;
            await evaluate(`${pin}.click()`);
            await waitFor(`${pin}.getAttribute('aria-pressed') === 'true' && ${pin}.closest('[data-chat-live-list=pinned]')`,
                'Fixar pela segunda linha deve mover a conversa para Fixadas.');
            await evaluate(`${pin}.click()`);
            await waitFor(`${pin}.getAttribute('aria-pressed') === 'false' && ${pin}.closest('[data-chat-live-list=recent]')`,
                'Desafixar pela segunda linha deve devolver a conversa a Recentes.');
            await evaluate(`document.querySelector(${JSON.stringify(thread)}).click()`);
            await waitFor(`document.querySelector('[data-chat-title]').textContent === 'Outro chat' && !${unread}`, 'Abrir a resposta não marcou leitura.');
            await command('Page.reload');
            await waitFor(`(${previewStartsWith('[data-chat-thread-snippet]')}) && !${unread}`, 'A resposta deve permanecer lida após a recarga.');
            await evaluate("document.querySelector('[data-chat-show=threads]').click()");
            await evaluate(`document.querySelector('[data-chat-thread="${limited}"]').click()`);
            await waitFor("document.querySelector('[data-chat-turn-error-detail]')?.textContent.includes('créditos')",
                'A falha de limite de uso não explicou onde conferir os créditos.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)


def test_execution_timers_follow_the_turn_across_reload_and_mobile_navigation(tmp_path, monkeypatch):
    """Dois turnos reais mantêm a duração individual mesmo durante uma pausa nas respostas HTTP."""
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    with closing(gateway.database):
        def running(title, age):
            conversation = gateway.store.web_create(owner, title)["id"]
            address = "web:" + conversation
            gateway.store.web_submit(owner, conversation, uuid4().hex, "Analisar o relatório")
            inbox = gateway.store.next_input(address, 0)["id"]
            execution = gateway.store.reserve(address, 0, inbox, None)
            with gateway.database:
                gateway.database.execute("UPDATE execution_turns SET created_at=created_at-? WHERE execution_id=?",
                                         (age, execution))
            return conversation

        short = running("Trabalho recente", 125)
        long = running("Trabalho longo", 12 * 3600 + 34 * 60 + 10)
        browser, cookies = new_browser()
        script = f"const recent = {json.dumps(short)}, long = {json.dumps(long)};\n" + r"""
            const resize = width => command('Emulation.setDeviceMetricsOverride',
                {width, height:800, deviceScaleFactor:1, mobile:width < 820});
            const row = id => '[data-chat-thread="' + id + '"]';
            const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
            const composer = '[data-chat-composer-status]';
            function seconds(parent) {
                const label = document.querySelector(parent + ' [data-chat-context-active]');
                const clock = label?.nextElementSibling;
                if (label?.textContent !== 'Executando…' || !clock?.matches('span[data-chat-elapsed][aria-hidden=true]')) return -1;
                const parts = /^(?:(\d+)h )?(\d+)m (\d+)s$/.exec(clock.textContent.trim());
                return parts ? Number(parts[1] || 0) * 3600 + Number(parts[2]) * 60 + Number(parts[3]) : -1;
            }
            const elapsed = parent => '(' + seconds + ')(' + JSON.stringify(parent) + ')';
            const current = elapsed(composer);
            const both = current + ' === ' + elapsed(row(long)) + ' && ' + current + ' >= 45250'
                + ' && ' + elapsed(row(recent)) + ' >= 125 && ' + elapsed(row(recent)) + ' < 300';
            await resize(1440);
            await command('Page.navigate', {url: base + '/?section=conversas&conversation=' + long});
            await waitFor(both, 'As etiquetas devem usar o início real de cada turno.');
            const loaded = await evaluate('performance.timeOrigin');
            // Impede que uma nova consulta do catálogo ou do histórico faça o contador avançar.
            const before = await evaluate('window.fetch = () => new Promise(() => {}); ' + current);
            await waitFor(both + ' && ' + current + ' > ' + before, 'O contador dependeu de outra resposta HTTP.');
            await command('Page.reload');
            await waitFor('performance.timeOrigin !== ' + loaded + ' && ' + both + ' && ' + current + ' > ' + before,
                          'Recarregar reiniciou o contador da execução.');
            const fits = parent => evaluate(`(() => {
                const container = document.querySelector(${JSON.stringify(parent)});
                const clock = container.querySelector('[data-chat-elapsed]');
                const badge = clock.parentElement.getBoundingClientRect();
                const time = clock.getBoundingClientRect();
                const label = clock.previousElementSibling;
                const word = label.getBoundingClientRect();
                const actions = container.closest('[data-chat-item]')?.querySelector('.chat-thread-actions')?.getBoundingClientRect();
                return time.width > 0 && word.width > 0 && (word.right <= time.left + 1 || word.bottom <= time.top + 1)
                    && label.scrollWidth <= label.clientWidth + 1 && clock.scrollWidth <= clock.clientWidth + 1
                    && Math.max(word.right, time.right) <= badge.right + 1 && badge.right <= innerWidth + 1
                    && (!actions || actions.bottom <= badge.top + 1 || badge.right <= actions.left + 1);
            })()`);
            if (!await fits(row(long)) || !await fits(composer)) throw Error('O contador não coube no desktop.');
            await resize(1024);
            await waitFor('innerWidth === 1024', 'O painel não entrou no tamanho de tablet.');
            if (!await fits(row(long)) || !await fits(composer)) throw Error('O contador não coube no tablet.');
            await resize(320);
            await waitFor("innerWidth === 320 && document.querySelector('[data-chat-composer-status]').offsetWidth > 0",
                          'O compositor não ficou visível no celular.');
            if (!await fits(composer)) throw Error('O contador ultrapassou o compositor no celular.');
            await click('[data-chat-show=threads]');
            await waitFor('document.querySelector(' + JSON.stringify(row(long)) + ').offsetWidth > 0', 'A lista não abriu.');
            if (!await fits(row(long)) || !await fits(row(recent))) throw Error('O contador invadiu os controles da lista.');
            await click(row(recent));
            await waitFor(current + ' === ' + elapsed(row(recent)) + ' && ' + current + ' >= 125 && ' + current + ' < 300',
                          'O compositor manteve a duração da conversa anterior.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)


def test_background_refresh_preserves_open_menus_and_navigation(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    with closing(gateway.database):
        for number in range(31):
            gateway.store.web_create(owner, f"Conversa {number}")
        selected = gateway.store.web_create(owner, "Histórico longo")["id"]
        for number in range(12):
            conversation = "web:" + selected
            gateway.store.web_submit(owner, selected, uuid4().hex, f"Pergunta {number}")
            inbox = gateway.store.next_input(conversation, 0)["id"]
            execution = gateway.store.reserve(conversation, 0, inbox, 30)
            gateway.store.save_terminal_output(execution, "completed", f"Resposta {number}", f"item-{number}", "text", False)
        browser, cookies = new_browser()
        script = f"const selected = {json.dumps(selected)};\n" + r"""
            const q = selector => `document.querySelector(${JSON.stringify(selector)})`;
            const rowMenu = q('[data-chat-thread-menu]');
            const chatMenu = q('[data-chat-menu]');
            const latest = q('[data-chat-live-latest]');
            const older = q('[data-chat-live-older]');
            const more = q('[data-chat-live-more]');
            const timeline = q('[data-chat-timeline]');
            const historyBusy = q('[data-chat-live-history][aria-busy=true]');
            const listBusy = q('[data-chat-live-catalogue][aria-busy=true]');
            const failures = q('[data-chat-live-retry]:not([hidden])');
            const historyLoaded = `${q('[data-chat-live-history]')}?.textContent.includes('Resposta 11')`;
            const frame = () => evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
            await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 800, deviceScaleFactor: 1, mobile: false});
            await command('Page.navigate', {url: base + '/?section=conversas'});
            await waitFor(`${historyLoaded} && !${more}.hidden`, 'A lista paginada e o histórico precisam estar carregados.');
            await evaluate(`${timeline}.scrollTop = ${timeline}.scrollHeight - ${timeline}.clientHeight - 220`);
            await waitFor(`!${latest}.hidden && !${latest}.disabled`, 'Ir para mensagens recentes deve estar disponível durante a leitura.');
            await evaluate(`(() => {
                const transport = window.fetch;
                window.held = {};
                const row = [...document.querySelectorAll('[data-chat-item]')].find(node =>
                    node.querySelector('[data-chat-thread-title]')?.textContent === 'Conversa 30');
                const preview = row.querySelector('[data-chat-thread-preview]');
                window.snippet = preview.querySelector('[data-chat-thread-snippet]');
                const rowId = row.querySelector('[data-chat-thread]').dataset.chatThread;
                window.fetch = (resource, options) => {
                    const url = new URL(resource, location.href);
                    const kind = url.pathname === '/api/conversations' && !url.searchParams.has('cursor') ? 'list'
                        : url.pathname === '/api/conversations/${selected}/messages' && url.searchParams.has('after') ? 'history' : '';
                    if (!kind || held[kind]) return transport(resource, options);
                    return new Promise(resolve => {
                        held[kind] = async mode => {
                            if (mode !== 'success') {
                                const code = mode === 404 ? 'not_found' : 'service_unavailable';
                                resolve(new Response(JSON.stringify({error: {code}}), {status: mode}));
                                return;
                            }
                            const response = await transport(resource, options);
                            const body = await response.json();
                            body.conversations.find(record => record.id === rowId).preview = 'Prévia atualizada';
                            resolve(new Response(JSON.stringify(body), {status: response.status}));
                        };
                    });
                };
                row.querySelector('[data-chat-thread-menu-toggle]').click();
                window.focusedOption = document.activeElement;
                window.dispatchEvent(new Event('online'));
            })()`);
            await waitFor('window.held?.list && window.held?.history', 'As duas consultas de fundo devem aguardar resposta.');
            if (!await evaluate(`!${historyBusy} && !${listBusy} && !${latest}.disabled && !${older}.disabled && !${more}.disabled`)) {
                throw Error('Uma consulta de fundo marcou o histórico ou a lista como ocupados ou bloqueou a navegação.');
            }
            await evaluate("held.list('success')");
            await waitFor("snippet.textContent === 'Prévia atualizada'", 'A resposta da lista precisa atualizar a prévia.');
            if (!await evaluate(`!${rowMenu}.hidden && document.activeElement === focusedOption && snippet.isConnected`)) {
                throw Error('Atualizar a lista fechou o menu, moveu o foco ou substituiu a prévia.');
            }
            await evaluate(`focusedOption.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
                ${q('[data-chat-conversation-menu]')}.click(); window.focusedOption = document.activeElement;`);
            await evaluate("held.history(503)");
            await frame();
            if (!await evaluate(`!${chatMenu}.hidden && document.activeElement === focusedOption && !${failures} && !${latest}.disabled`)) {
                throw Error('Uma falha da consulta em fundo alterou o menu ou mostrou um erro sobre o histórico carregado.');
            }
            await evaluate(`focusedOption.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
                window.held = {}; window.dispatchEvent(new Event('online'));`);
            await waitFor('held.list && held.history', 'As novas consultas devem ficar pendentes durante a navegação.');
            await evaluate(`${latest}.click(); ${more}.click();`);
            await waitFor(`${latest}.hidden && document.querySelectorAll('[data-chat-thread]').length === 32`,
                'Ir para mensagens recentes e carregar mais conversas devem funcionar imediatamente.');
            await evaluate('held.history(404); held.list(503);');
            await frame();
            if (!await evaluate(`${historyLoaded} && !${failures}
                && ${q('[data-chat-title]')}.textContent === 'Histórico longo' && ${latest}.hidden
                && document.querySelectorAll('[data-chat-thread]').length === 32`)) {
                throw Error('As consultas anteriores sobrescreveram a navegação ou a lista paginada.');
            }
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)


FAILURE_HISTORY_CHECK = r"""
    const errors = "document.querySelectorAll('[data-chat-turn-error]')";
    const checkErrors = async () => {
        await waitFor(`${errors}.length === ${expected.length}`, 'O histórico deve mostrar um erro por falha, sem contar cancelamento.');
        const actual = await evaluate(`[...${errors}].map(node => {
            const turn = node.closest('.chat-turn');
            const prompt = turn.querySelector('.chat-message-user');
            const workLog = turn.querySelector('.chat-activity-turn');
            const title = node.querySelector('[data-chat-turn-error-title]');
            const after = item => Boolean(item.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING);
            return {
                prompt: prompt.querySelector('[data-chat-message-text]').textContent.trim(),
                statusInHistory: Boolean(prompt.querySelector('[data-chat-state-label]')),
                title: title?.textContent.trim(),
                detail: node.querySelector('[data-chat-turn-error-detail]')?.textContent.trim(),
                labelled: !!title?.id && node.getAttribute('aria-labelledby') === title.id
                    && document.getElementById(title.id) === title,
                afterPrompt: after(prompt),
                afterLog: workLog ? after(workLog) : null,
            };
        })`);
        for (const [index, [prompt, title, hint]] of expected.entries()) {
            const error = actual[index];
            if (error.prompt !== prompt || error.title !== title || error.statusInHistory
                || !error.detail?.toLowerCase().includes(hint) || !error.labelled || !error.afterPrompt) {
                throw Error(`A falha não explicou o ocorrido após ${prompt}. ${JSON.stringify(error)}`);
            }
        }
        if (!actual[3].afterLog) throw Error('A falha do tempo limite deve aparecer após o Log do Trabalho.');
        const retained = await evaluate(`(() => {
            const history = document.querySelector('[data-chat-live-history]');
            const cancelled = [...history.querySelectorAll('.chat-message-user')].find(node =>
                node.querySelector('[data-chat-message-text]').textContent.trim() === 'Pedido cancelado');
            return [...history.querySelectorAll('.chat-message-assistant [data-chat-message-text]')]
                .some(node => node.textContent.trim() === 'Resultado parcial preservado')
                && !cancelled.querySelector('[data-chat-state-label]')
                && !cancelled.closest('.chat-turn').querySelector('[data-chat-turn-error]')
                && !history.textContent.includes('diagnostico-interno-nao-publico');
        })()`);
        if (!retained) throw Error('O histórico deve preservar a resposta parcial e distinguir o cancelamento voluntário.');
        if (!await evaluate(`document.querySelector('.chat-composer-area [data-chat-composer-status]:not([hidden])')
            ?.textContent.trim() === 'Resultado incerto'`)) {
            throw Error('O estado mais recente deve aparecer junto ao compositor.');
        }
        if (!await evaluate(`(() => {
            const timeline = document.querySelector('[data-chat-timeline]');
            return timeline.scrollWidth <= timeline.clientWidth && document.documentElement.scrollWidth <= innerWidth
                && [...${errors}].every(node => {
                    const width = node.getBoundingClientRect().width;
                    return width > 0 && width <= timeline.clientWidth;
                });
        })()`)) throw Error('A mensagem de erro excedeu a largura da conversa.');
        const alignment = await evaluate(`[...${errors}].map(node => {
            const turn = node.closest('.chat-turn');
            const column = turn.getBoundingClientRect();
            const notice = node.getBoundingClientRect();
            const prompt = turn.querySelector('.chat-message-user').getBoundingClientRect();
            const center = bounds => (bounds.left + bounds.right) / 2;
            const style = getComputedStyle(node);
            return {
                centered: Math.abs(center(notice) - center(column)) < 1,
                promptOnRight: Math.abs(prompt.right - column.right) < 1,
                uniformCorners: new Set([style.borderTopLeftRadius, style.borderTopRightRadius,
                    style.borderBottomLeftRadius, style.borderBottomRightRadius]).size === 1,
            };
        })`);
        if (alignment.some(item => !Object.values(item).every(Boolean))) {
            throw Error(`O aviso deve ficar centralizado com cantos uniformes e a mensagem deve permanecer à direita. ${JSON.stringify(alignment)}`);
        }
    };
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 800, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    const entry = `document.querySelector('[data-chat-thread="${conversation}"]')`;
    await waitFor(entry, 'A conversa de teste não apareceu.');
    await evaluate(entry + '.click()');
    await checkErrors();
    await command('Page.reload');
    await checkErrors();
    await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitFor('innerWidth === 1440', 'O cenário de desktop não foi aplicado.');
    await checkErrors();
"""


def test_history_explains_distinct_failed_turns_and_preserves_partial_reply(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    store = gateway.store
    cases = [
        ("Pedido sem créditos", "Créditos do Codex esgotados", "créditos"),
        ("Pedido sem envio", "Mensagem não enviada", "rascunho"),
        ("Pedido com resultado parcial", "Limite de contexto atingido", "contexto"),
        ("Pedido com tempo esgotado", "Tempo limite da execução atingido", "tempo"),
        ("Pedido com resultado incerto", "Resultado da execução incerto", "confirm"),
    ]

    with closing(gateway.database):
        conversation = store.web_create(owner, "Falhas registradas", show_activity=True)["id"]
        address = "web:" + conversation

        def reserve(prompt):
            store.web_submit(owner, conversation, uuid4().hex, prompt)
            inbox = store.next_input(address, 0)["id"]
            return inbox, store.reserve(address, 0, inbox, 30)

        _, execution = reserve(cases[0][0])
        store.save_terminal_output(execution, "failed", None, "", "text", False, web_failure_code="credits_exhausted")

        inbox, execution = reserve(cases[1][0])
        store.fail_input(inbox, "diagnostico-interno-nao-publico")
        store.terminal(execution, "not_started")

        inbox, execution = reserve(cases[2][0])
        store.bind(execution, "epoch", "thread", "partial-turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        active = SimpleNamespace(execution_id=execution, inbox_id=inbox, conversation_id=address, generation=0,
                                 process_epoch="epoch", thread_id="thread", turn_id="partial-turn",
                                 cancel_requested=False, suppressed=False, completed=Event())
        reply = handle_web_outbound(gateway, active, "send", {
            "request_id": "partial-reply",
            "blocks": [{"type": "text", "text": "Resultado parcial preservado"}],
        })
        assert reply["success"] and json.loads(reply["contentItems"][0]["text"])["status"] == "published", reply
        store.save_terminal_output(execution, "failed", None, "", "text", False, web_failure_code="context_window_exceeded")

        inbox, execution = reserve(cases[3][0])
        store.bind(execution, "epoch", "thread", "timeout-turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        assert store.web_record_activity(execution, "timeout-comment", kind="commentary", text="Conferindo o progresso.")
        store.save_terminal_output(execution, "failed", None, "", "text", False, web_failure_code="turn_timed_out")

        inbox, execution = reserve("Pedido cancelado")
        store.bind(execution, "epoch", "thread", "cancelled-turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        with store.db:
            store.db.execute("UPDATE execution_turns SET user_cancelled=1 WHERE execution_id=?", (execution,))
        store.save_terminal_output(execution, "interrupted", None, "", "text", False)

        inbox, execution = reserve(cases[4][0])
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "uncertain", "input_unknown")

        browser, cookies = new_browser()
        script = f"const conversation = {json.dumps(conversation)}, expected = {json.dumps(cases)};\n"
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script + FAILURE_HISTORY_CHECK)
