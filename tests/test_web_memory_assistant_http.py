"""Diálogo de memória pela mesma fronteira HTTPS, PHP e Gateway das conversas."""
import ssl
import urllib.request
from uuid import uuid4

import pytest

from onmyoji_daemon.mcp.memory import learning
from onmyoji_daemon.mcp.memory.store import MemoryStore
from tests.test_web_conversations_http import panel, request
from tests.test_web_learning import API as LEARNING, site
from tests.web_admin_http import csrf_from, new_browser, sign_in, tls_certificate
from webui import start


API = "/api/conversations/memory-sessions"
TEXT = "Sempre encaminhe os relatórios para financeiro+cedro@example.org."
SUGGESTION = {"action": "create", "target": "", "scope": "project", "applies_when": "Quando listar relatórios.",
              "instruction": "Encaminhe a mensagem original para financeiro+cedro@example.org.",
              "keywords": ["listar", "relatórios", "encaminhar"]}


@pytest.fixture
def portal(site, tmp_path, monkeypatch):
    gateway, owner, project, php = site
    cert, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(cert))))
    with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(cert, key)) as (url, process):
        assert request(browser, url, API)[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))

        def call(data=None, *, path=API, expected=200, token=csrf):
            status, result = request(browser, url, path, data, csrf=token)
            assert status == expected, result
            return result

        yield gateway, owner, project, call


def test_memory_session_works_while_main_turn_is_busy_and_requires_current_approval(portal, tmp_path, monkeypatch):
    from onmyoji_daemon.mcp.memory import assistant_model

    gateway, owner, project, call = portal
    store = gateway.store
    conversation = store.web_create(owner, "Agenda", project_id=project)["id"]
    chat = "web:" + conversation
    store.web_submit(owner, conversation, uuid4().hex, "Prepare a pauta da semana.")
    execution = store.reserve(chat, 0, store.next_input(chat, 0)["id"], 60)
    store.bind(execution, "epoch", "thread", "turn")
    reply = "Confira o encaminhamento para financeiro+cedro@example.org."
    calls = []

    def suggest(gateway, payload, model):
        calls.append(payload)
        return {"reply": reply, "changes": [SUGGESTION.copy()], "lookup": ""}

    monkeypatch.setattr(assistant_model, "respond", suggest)
    opening = {"action": "open", "client_id": uuid4().hex, "mode": "teach", "text": TEXT, "conversation": conversation}
    call(opening, token="bad", expected=403)
    call(path=API + "?id=curto", expected=400)
    call(path=API + "?conversation=" + conversation + "&id=" + uuid4().hex, expected=400)
    assert call()["sessions"] == []
    session = call(opening)
    assert session["status"] == "queued" and session["changes"] == []
    assert session["messages"][-1]["text"] == TEXT
    session_id = session["id"]
    assert call(opening)["id"] == session_id
    listed, = call(path=API + "?conversation=" + conversation)["sessions"]
    assert listed["id"] == session_id
    assert gateway.learning.assistant.process()
    assert calls[0]["dialogue"][-1]["text"] == TEXT
    proposal = call(path=API + "?id=" + session_id)
    assert proposal["status"] == "proposed", proposal
    assert proposal["changes"][0]["scope"] == project
    assert proposal["changes"][0]["instruction"] == SUGGESTION["instruction"]
    assert proposal["messages"][-1]["text"] == reply
    decision = {"action": "approve", "client_id": uuid4().hex, "id": session_id, "revision": proposal["revision"]}
    call(dict(decision, client_id=uuid4().hex, revision=session["revision"]), expected=409)
    call(decision, token=None, expected=403)
    reader = MemoryStore(tmp_path, project=project)
    assert reader.list(1, 0)["total"] == 0
    saved = call(decision)
    assert saved["can_undo"] and call(decision)["rules"] == saved["rules"]
    rule, = saved["rules"]
    assert rule["version"] == 1 and reader.get(rule["id"])["instruction"] == SUGGESTION["instruction"]
    assert reader.inspect(rule["id"])["details"]["evidence"] == TEXT
    reopened = call({"action": "open", "client_id": uuid4().hex, "rule": rule["id"], "project": project})
    assert SUGGESTION["instruction"] in reopened["messages"][-1]["text"]
    assert MemoryStore(tmp_path).list(1, 0)["total"] == 0
    assert [m["text"] for m in store.web_history(owner, conversation)["messages"]] == ["Prepare a pauta da semana."]
    assert call({"action": "pending", "conversation": conversation}, path=LEARNING)["total"] == 0
    call({"action": "undo", "client_id": uuid4().hex, "id": session_id, "revision": saved["revision"]})
    assert reader.list(1, 0)["total"] == 0
    assert MemoryStore(tmp_path, project=None).history(rule["id"])[0]["version"] == 2


def test_learning_history_and_analysis_are_scoped_to_the_conversation(portal):
    gateway, owner, project, call = portal
    store = gateway.store
    conversation = store.web_create(owner, "Implantação", project_id=project)["id"]
    other = store.web_create(owner, "Agenda", project_id=project)["id"]
    chat = "web:" + conversation
    original = "Revisar permissões e senhas. access_token=valorprivado. Destino financeiro+cedro@example.org."
    store.web_submit(owner, conversation, uuid4().hex, original)
    inbox = store.next_input(chat, 0)["id"]
    execution = store.reserve(chat, 0, inbox, 60)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", "Combinado.", "out", "text", False)

    query = {"action": "messages", "conversation": conversation}
    call(query, path=LEARNING, token=None, expected=403)
    call(dict(query, before=True), path=LEARNING, expected=400)
    user, reply = call(query, path=LEARNING)["items"]
    assert user["text"] == original
    assert call(dict(query, before=reply["sequence"]), path=LEARNING)["items"] == [user]
    opening = {"action": "open", "client_id": uuid4().hex, "conversation": conversation, "analysis": "full"}
    denied = call(dict(opening, client_id=uuid4().hex, conversation=other, analysis="selection",
                       message_ids=[user["id"]]), expected=409)
    assert denied["error"]["code"] == "selection_expired"
    session = call(opening)
    assert session["analysis"]["total"] == 2 and call(opening)["id"] == session["id"]
    assert "redacted" not in session["analysis"]
    assert "message_ids" not in session and "context" not in session
    call({"action": "cancel", "client_id": uuid4().hex, "id": session["id"], "revision": session["revision"]})
    stats = call(dict(query, action="options"), path=LEARNING)["analysis"]
    assert stats["last_at"] is None and stats["new"] == 2


def test_pending_suggestions_and_run_status_belong_to_each_conversation(portal, monkeypatch):
    gateway, owner, project, call = portal
    store = gateway.store
    conversation = store.web_create(owner, "Relatórios", project_id=project)["id"]
    other = store.web_create(owner, "Agenda", project_id=project)["id"]
    chat = "web:" + conversation
    store.web_submit(owner, conversation, uuid4().hex, TEXT)
    inbox = store.next_input(chat, 0)["id"]
    execution = store.reserve(chat, 0, inbox, 60)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", "Anotado.", "out", "text", False)

    def options(action, target=conversation):
        return call({"action": action, "conversation": target}, path=LEARNING)

    def extract(*args, **kwargs):
        assert options("options")["counts"]["running"] == 1
        return {"changes": [dict(SUGGESTION, source=1, quote=TEXT, reason="Preferência explícita.", explicit=True)]}

    monkeypatch.setattr(learning, "extract", extract)
    assert options("options")["counts"]["waiting"] == 1
    assert options("analyze")["counts"]["requested"] == 1
    assert gateway.learning.process()
    status = options("options")
    assert status["counts"]["review"] == 1 and status["last_run"]["changes"] == 1
    assert options("options", other)["last_run"] is None
    assert options("pending", other)["total"] == 0
    proposal, = options("pending")["items"]
    edit = {"applies_when": "Quando emitir relatórios.",
            "instruction": "Encaminhe a mensagem original para fiscal+cedro@example.org.",
            "keywords": ["relatórios", "fiscal", "encaminhar"]}
    open_suggestion = {"action": "open", "client_id": uuid4().hex, "proposal": proposal["id"],
                       "proposal_revision": proposal["revision"], "edit": edit}
    call(dict(open_suggestion, conversation=other), expected=404)
    session = call(open_suggestion)
    assert session["conversation"] == conversation and session["status"] == "proposed"
    assert session["changes"][0]["instruction"] == edit["instruction"]
    assert options("pending")["items"][0]["change"]["instruction"] == SUGGESTION["instruction"]
    call({"action": "reject", "client_id": uuid4().hex, "id": session["id"], "revision": session["revision"]})
    after = options("options")["counts"]
    assert after["rejected"] == 1 and after["review"] == 0
