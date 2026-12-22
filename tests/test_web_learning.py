"""Superfície autenticada de aprendizado e consulta da conversa."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import ssl
import sys
import threading
from types import SimpleNamespace
import urllib.request
from uuid import uuid4

import pytest

from onmyoji_daemon.mcp.memory import learning
from onmyoji_daemon.mcp.memory.store import MemoryStore
from onmyoji_daemon.mcp.memory.tools import MemoryToolRegistry
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, install_model_catalog, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start

API = "/api/conversations/learning"


@pytest.fixture
def site(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    shutil.copytree(root / "onmyoji-daemon/src", tmp_path / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    with (tmp_path / "configs/onmyoji-system.toml").open("a", encoding="utf-8") as output:
        output.write('[python]\nmode = "global"\nexecutable = ' + json.dumps(Path(sys.executable).as_posix()) + "\n")
    gateway.learning.queue.configuration.save_memory({"schema_version": 1, "enabled": True, "max_results": 9})
    monkeypatch.setattr(gateway, "_wake_worker", lambda chat: None)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    install_model_catalog(gateway, monkeypatch)
    catalog = gateway._app_client().request

    def rpc(method, params, **options):
        if method == "account/read":
            return {"account": None, "requiresOpenaiAuth": True}
        return catalog(method, params, **options)

    client = SimpleNamespace(request=rpc, process_epoch="learning-fixture", running=lambda: True)
    monkeypatch.setattr(gateway, "_app_client", lambda: client)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    project = gateway.store.projects.create(owner, "Cedro")["id"]
    with closing(gateway.database), closing(start_web_conversations(gateway)):
        yield gateway, owner, project, php


def test_manual_learning_through_tls_and_bound_mcp(site, tmp_path, monkeypatch):
    gateway, owner, project, php = site
    cert, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(cert))))
    with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(cert, key)) as (url, process):
        assert request(browser, url, API, {"action": "settings"})[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))
        assert request(browser, url, API, {"action": "settings"}, csrf="bad")[0] == 403

        def call(action, **fields):
            status, data = request(browser, url, API, {"action": action, **fields}, csrf=csrf)
            assert status == 200, data
            return data

        assert call("settings")["projects"][0]["name"] == "Cedro"
        result = call("save", project=project, revision=0, settings={"mode": "off"})
        assert result["projects"][0]["mode"] == "off"
        status, data = request(browser, url, "/api/conversations", {"project_id": project, "learning_mode": "manual"},
                               csrf=csrf)
        assert status == 201, data
        conversation = data["conversation"]["id"]
        chat = "web:" + conversation
        assert call("options", conversation=conversation)["mode"] == "manual"
        text = "Sempre agrupe relatórios por projeto."
        status, data = request(browser, url, "/api/conversations/" + conversation + "/messages",
                               {"text": text, "client_message_id": uuid4().hex}, csrf=csrf)
        assert status == 202, data
        store = gateway.store
        inbox = store.next_input(chat, 0)["id"]
        execution = store.reserve(chat, 0, inbox, 60)
        store.bind(execution, "p", "t", "turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.save_terminal_output(execution, "completed", "Certo.", "out", "text", False)
        assert call("options", conversation=conversation)["pending"] == 1
        result = {"action": "create", "target": "", "applies_when": "Quando listar relatórios.",
                  "instruction": "Agrupe relatórios por projeto.", "keywords": ["listar", "agrupar", "projeto"],
                  "source": 1, "quote": text, "reason": "Preferência explícita.", "scope": "project", "explicit": True}
        monkeypatch.setattr(learning, "extract", lambda *a, **kw: {"changes": [result]})
        call("analyze", conversation=conversation)
        assert gateway.learning.process()
        item, = call("pending")["items"]
        assert item["title"] and item["project_name"] == "Cedro"
        assert call("approve", id=item["id"], revision=item["revision"]) == {"saved": True}
        assert call("pending")["total"] == 0
        assert MemoryStore(tmp_path).list(1, 0)["total"] == 0
        config, _, _ = gateway.memory_sessions.prepare(chat, 0)
        gateway.app_turns["t"] = SimpleNamespace(
            source_trust="WEB_OPERATOR", origin="web", conversation_id=chat, generation=0, turn_id="test",
            completed=threading.Event(), cancel_requested=False, suppressed=False, process_epoch=getattr(gateway.app_server, "process_epoch", "legacy"))
        with monkeypatch.context() as env:
            for name, value in config["env"].items():
                env.setenv(name, value)
            registry = MemoryToolRegistry(gateway.store.learning.configuration)
            assert registry.call("memory.search_instructions", {"query": "relatórios"})["count"] == 1
            gateway.app_turns["t"].completed.set()
            with pytest.raises(ValueError):
                registry.call("memory.list_instructions", {})
        gateway.app_turns.clear()


def test_learning_ui_on_mobile_and_administration(site, tmp_path, monkeypatch):
    gateway, owner, project, php = site
    conversation = gateway.store.web_create(owner, "Aprendizado")["id"]
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, r"""
        const el = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
        const click = selector => evaluate(el(selector) + '.click()');
        const option = (selector, value) => evaluate("(() => { const el = " + el(selector) + "; el.value = " +
            JSON.stringify(value) + "; el.dispatchEvent(new Event('change', {bubbles:true})); })()");
        await command('Emulation.setDeviceMetricsOverride', {width:320,height:800,deviceScaleFactor:1,mobile:false});
        await command('Page.navigate', {url:base + '/?section=conversas&conversation=__ID__'});
        const button = '[data-chat-learning-open]';
        await waitFor(el('[data-chat-title]') + "?.textContent === 'Aprendizado' && " + el(button) +
            "?.dataset.mode === 'auto' && " + el(button) + ".checkVisibility() && !" + el(button) + ".disabled", 'O atalho não apareceu.');
        if (!await evaluate(el('[data-chat-model-open]') + ".getBoundingClientRect().right <= " +
            el('[data-chat-attach]') + ".getBoundingClientRect().left && document.documentElement.scrollWidth <= innerWidth"))
            throw Error('Barra sobreposta.');
        await click(button);
        await waitFor(el('.chat-learning[open] select') + "?.disabled === false", 'O diálogo não abriu.');
        await option('.chat-learning select', 'manual');
        await click('.chat-learning [data-save]');
        await waitFor(el(button) + "?.dataset.mode === 'manual'", 'A preferência não foi salva.');
        await click('.chat-learning [data-close]');
        await click('[data-chat-new]');
        await waitFor(el(button) + "?.dataset.mode === 'auto' && " + el(button) + ".checkVisibility()", 'Rascunho sem controle.');
        await click(button);
        await waitFor(el('.chat-learning[open] select') + "?.disabled === false", 'O modo do rascunho não abriu.');
        await option('.chat-learning select', 'off');
        await click('.chat-learning [data-save]');
        await waitFor(el(button) + "?.dataset.mode === 'off'", 'O rascunho perdeu o modo.');
        if (await evaluate("new URL(location.href).searchParams.has('conversation')")) throw Error('O rascunho manteve o vínculo anterior.');
        await evaluate("window.beforeLearningReload = true");
        await command('Page.reload');
        await waitFor("!window.beforeLearningReload && " + el('[data-chat-new]') + "?.disabled === false", 'A página não recarregou.');
        await click('[data-chat-new]');
        await waitFor(el(button) + "?.dataset.mode === 'off' && " + el(button) + ".checkVisibility()", 'Perdeu o modo ao recarregar.');
        await command('Page.navigate', {url:base + '/?section=mcp-memory&tab=aprendizado'});
        await waitFor(el('#memory-save-policy') + "?.disabled === false", 'As preferências não carregaram.');
        await option('#memory-delay', '10');
        await click('#memory-save-policy');
        await waitFor(el('#memory-learning-status') + ".textContent.includes('salvas')", 'O painel não salvou.');
        if (!await evaluate("document.documentElement.scrollWidth <= innerWidth")) throw Error('Painel maior que a tela.');
        """.replace("__ID__", conversation))
    assert gateway.store.learning.options("web:" + conversation)["mode"] == "manual"
    assert gateway.store.learning.policy("*")["delay"] == 10
