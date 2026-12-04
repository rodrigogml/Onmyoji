"""Estados de conversas fechadas e leitura da resposta no navegador."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import time
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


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
                    const excerptStyle = getComputedStyle(excerpt);
                    const center = rect => (rect.top + rect.bottom) / 2;
                    return {
                        secondLine: title.bottom <= text.top + 1 && title.right >= menu.right - 1 && text.height > 0,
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
            await waitFor(previewStartsWith('.chat-thread-unread'), 'O bullet deve preceder a prévia da resposta não lida.');
            await waitFor(recentOrder, 'A lista Recentes deve ordenar os cartões da última atividade mais recente à mais antiga.');
            await checkCard(1440);
            await evaluate(`(() => {
                window.catalogState = 'running';
                const original = window.fetch;
                window.fetch = async (path, options) => {
                    const response = await original(path, options);
                    if (!String(path).startsWith('/api/conversations?')) return response;
                    const body = await response.json();
                    for (const record of body.conversations) {
                        if (record.id === ${JSON.stringify(target)}) record.last_message_state = window.catalogState;
                    }
                    return new Response(JSON.stringify(body), {status: response.status, headers: {'Content-Type':'application/json'}});
                };
            })()`);
            await waitFor(`(${previewStartsWith('[data-state=running]')}) && document.querySelector(${JSON.stringify(preview + ' [data-chat-context-active]')})`,
                'O estado em execução deve aparecer antes da prévia do chat fechado.');
            await evaluate("window.catalogState = 'failed'");
            await waitFor(`(${previewStartsWith('[data-state=failed]')}) && document.querySelector(${JSON.stringify(preview + ' [data-state=failed]')})?.textContent === 'Falhou'`,
                'A falha deve aparecer antes da prévia do chat fechado.');
            await resize(360, 800);
            await evaluate("document.querySelector('[data-chat-show=threads]').click()");
            await evaluate("window.catalogState = 'completed'");
            await waitFor(previewStartsWith('.chat-thread-unread'), 'O bullet deve reaparecer antes da prévia da resposta não lida.');
            await checkCard(360);
            const pin = `document.querySelector(${JSON.stringify(thread)}).closest('[data-chat-item]').querySelector('[data-chat-live-pin]')`;
            await evaluate(`${pin}.click()`);
            await waitFor(`${pin}.getAttribute('aria-pressed') === 'true' && ${pin}.closest('[data-chat-live-list=pinned]')`,
                'Fixar pela segunda linha deve mover a conversa para Fixadas.');
            await evaluate(`${pin}.click()`);
            await waitFor(`${pin}.getAttribute('aria-pressed') === 'false' && ${pin}.closest('[data-chat-live-list=recent]')`,
                'Desafixar pela segunda linha deve devolver a conversa a Recentes.');
            await evaluate(`document.querySelector(${JSON.stringify(thread)}).click()`);
            await waitFor(`document.querySelector('[data-chat-title]').textContent === 'Outro chat' && !document.querySelector(${JSON.stringify(preview + ' .chat-thread-unread')})`, 'Abrir a resposta não marcou leitura.');
            await command('Page.reload');
            await waitFor(previewStartsWith('[data-chat-thread-snippet]'), 'A prévia deve permanecer sem bullet após a recarga da resposta lida.');
            await evaluate("document.querySelector('[data-chat-show=threads]').click()");
            await evaluate(`document.querySelector('[data-chat-thread="${limited}"]').click()`);
            await waitFor("document.querySelector('[data-chat-message-state][data-state=failed]')?.textContent.includes('Confira os créditos e limites do workspace')",
                'A falha de limite de uso não explicou onde conferir os créditos.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)
