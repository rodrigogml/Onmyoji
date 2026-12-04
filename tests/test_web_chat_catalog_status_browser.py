"""Estados de conversas fechadas e leitura da resposta no navegador."""
from contextlib import closing
import json
from pathlib import Path
import shutil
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
        gateway.store.save_terminal_output(execution, "completed", "Resposta pronta", "item", "text", False)
        limited = gateway.store.web_create(owner, "Limite de uso")["id"]
        gateway.store.web_submit(owner, limited, uuid4().hex, "Pergunta sem resposta")
        inbox = gateway.store.next_input("web:" + limited, 0)["id"]
        execution = gateway.store.reserve("web:" + limited, 0, inbox, 30)
        gateway.store.save_terminal_output(execution, "failed", None, "", "text", False, web_failure_code="usage_limit_exceeded")
        gateway.store.web_create(owner, "Chat aberto")
        browser, cookies = new_browser()
        script = f"const target = {json.dumps(target)}, limited = {json.dumps(limited)};\n" + r"""
            await command('Page.navigate', {url: base + '/?section=conversas'});
            const preview = `[data-chat-thread="${target}"] [data-chat-thread-preview]`;
            await waitFor(`document.querySelector(${JSON.stringify(preview)})?.textContent.includes('Resposta pronta')`, 'Faltou a prévia.');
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
            await waitFor(`document.querySelector(${JSON.stringify(preview + ' [data-chat-context-active]')})`, 'Chat fechado não atualizou para execução.');
            await evaluate("window.catalogState = 'failed'");
            await waitFor(`document.querySelector(${JSON.stringify(preview + ' [data-state=failed]')})?.textContent === 'Falhou'`, 'Falha não apareceu no catálogo.');
            await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: false});
            await evaluate("document.querySelector('[data-chat-show=threads]').click()");
            await evaluate("window.catalogState = 'completed'");
            await waitFor(`document.querySelector(${JSON.stringify(preview + ' .chat-thread-unread')})`, 'Faltou o bullet da resposta não lida.');
            await evaluate(`document.querySelector('[data-chat-thread="${target}"]').click()`);
            await waitFor(`document.querySelector('[data-chat-title]').textContent === 'Outro chat' && !document.querySelector(${JSON.stringify(preview + ' .chat-thread-unread')})`, 'Abrir a resposta não marcou leitura.');
            await command('Page.reload');
            await waitFor(`document.querySelector(${JSON.stringify(preview)})?.textContent === 'Resposta pronta'`, 'Leitura não persistiu após recarga.');
            await evaluate("document.querySelector('[data-chat-show=threads]').click()");
            await evaluate(`document.querySelector('[data-chat-thread="${limited}"]').click()`);
            await waitFor("document.querySelector('[data-chat-message-state][data-state=failed]')?.textContent.includes('Confira os créditos e limites do workspace')",
                'A falha de limite de uso não explicou onde conferir os créditos.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)
