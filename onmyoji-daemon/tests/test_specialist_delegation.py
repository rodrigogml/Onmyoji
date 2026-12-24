"""Cadeia MCP real no Gateway com o transporte do modelo controlado pelo teste."""
import asyncio
from dataclasses import replace
import json
import secrets
import sys
from threading import Thread
import time
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.specialists.transport import SERVER_NAME, _post
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import _LocalServer
from onmyoji_daemon.web_conversations.turn_control import resume_queue, stop

from .test_specialist_catalog import _publish
from .test_specialist_contracts import _reviewer
from .test_web_gateway_execution import web_gateway, _wait_active_web_turn, wait_idle

OWNER = "e" * 64
SUCCESS = {"summary": "Pronto.", "result": {"status": "completed", "outcome": "approved"}}
ASK = {"summary": "Proposta.", "result": {"status": "needs_creator", "message_to_creator": "Aprovar o arquivo?"}}


def _args(slug="alpha", **inputs):
    return {"source_id": "global", "specialist_id": slug, "work_id": "review",
            "inputs": {"subject": "Avaliar", **inputs}}


def _token(params):
    return params["config"]["mcp_servers"][SERVER_NAME]["env"]["ONMYOJI_SPECIALISTS_TOKEN"]


def _complete(gateway, thread, turn, output):
    gateway._app_event("turn/completed", {"threadId": thread, "turn": {
        "id": turn, "status": "completed", "items": [{"id": "final", "type": "agentMessage", "text": output}]}},
        {"process_epoch": gateway.app_server.process_epoch})


def _call(runtime, token, args, *, key=None, name="call_specialist"):
    key = key or secrets.token_hex(32)
    reply = runtime.dispatch(token, {"request_id": key, "tool": name, "arguments": args})
    end = time.monotonic() + 5
    while reply.get("pending"):
        assert time.monotonic() < end
        time.sleep(0.01)
        reply = runtime.dispatch(token, {"request_id": key})
    return reply["response"]


@pytest.fixture
def chain(web_gateway, tmp_path, monkeypatch):
    gateway, app = web_gateway
    gateway.settings = replace(gateway.settings, turn_timeout=30)
    gateway.work.resize(1)
    gateway.app_server = app
    app.hold_turn = True
    server = _LocalServer(gateway, True)
    gateway._web_conversations = SimpleNamespace(server=server)
    for slug in ("alpha", "beta", "gamma"):
        _reviewer(tmp_path / "catalog" / slug)
    _publish(server.specialists, tmp_path / "catalog")
    chat = gateway.store.web_create(OWNER)["id"]
    destination = "web:" + chat
    gateway.store.web_submit(OWNER, chat, "a" * 16, "INFORMACAO_PRIVADA_DO_SOLICITANTE")
    gateway._wake_worker(destination)
    _wait_active_web_turn(gateway, destination)
    runtime = server.delegations
    active = gateway._slots[destination].active
    original = app.request
    case = SimpleNamespace(gateway=gateway, app=app, active=active, server=server, runtime=runtime, chat=chat,
                           token=_token(next(p for m, p in app.calls if m == "thread/start")), address=destination,
                           response=SUCCESS, hook=None, starts=[], private=[], missing=False)

    def simulate(method, params, **kwargs):
        if method == "thread/unsubscribe":
            return {"status": "notLoaded"}
        if method == "thread/resume" and case.missing and params["threadId"] in case.private:
            raise CodexProtocolError("thread not found")
        result = original(method, params)
        if method == "thread/start" and params.get("serviceName") == "onmyoji_specialist":
            case.private.append(result["thread"]["id"])
        if method == "turn/start" and params["threadId"] in case.private:
            thread = params["threadId"]
            turn = result["turn"]["id"]
            case.starts.append(params)
            if len(case.starts) > 1 and case.starts[-2]["threadId"] == thread:
                previous = runtime.children[thread][1].previous_turn
                gateway._app_event("thread/tokenUsage/updated", {"threadId": thread, "turnId": previous}, None)
                _complete(gateway, thread, previous, "Resposta atrasada")
            gateway._app_event("turn/started", {"threadId": thread, "turn": {"id": turn}}, None)
            if case.hook:
                case.hook(thread)
            if case.response is not None:
                _complete(gateway, thread, turn, json.dumps(case.response))
        return result

    monkeypatch.setattr(app, "request", simulate)
    yield case
    for turn in list(gateway.app_turns.values()):
        turn.cancel_requested = True
    wait_idle(gateway)
    server.server_close()


def test_catalog_http_authority_validation_and_replayed_results(chain):
    server, runtime, token = chain.server, chain.runtime, chain.token
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        result = _post(runtime.port, token, {"request_id": "0" * 64, "tool": "list_specialists", "arguments": {}})
        assert {s["specialist_id"] for s in result["response"]["specialists"]} == {"alpha", "beta", "gamma"}
    finally:
        server.shutdown()
        worker.join()
    with pytest.raises(PermissionError):
        _call(runtime, "a" * 43, {})
    assert _call(runtime, token, {"source_id": "global", "specialist_id": "alpha"},
                 name="get_specialist")["works"][0]["delegatable"]
    assert _call(runtime, token, {**_args(), "conversation": "other"})["error"]["code"] == "invalid_request"
    assert _call(runtime, token, {**_args(), "source_id": "other"})["error"]["code"] == "specialist_unavailable"
    deadline = chain.active.deadline.timestamp
    assert _call(runtime, token, _args(subject="x"))["error"]["code"] == "invalid_input"
    assert chain.active.deadline.timestamp == deadline and not chain.private
    chain.response = {"result": {"status": "completed", "outcome": "published"}, "summary": "erro"}
    key = "f" * 64
    failed = _call(runtime, token, _args(), key=key)
    assert failed["error"]["code"] == "invalid_output"
    renewed = chain.active.deadline.timestamp
    assert renewed > deadline and _call(runtime, token, _args(), key=key) == failed
    assert chain.active.deadline.timestamp == renewed and len(chain.starts) == 1
    assert _call(runtime, token, _args(subject="outro"), key=key)["error"]["code"] == "request_conflict"
    assert json.loads(chain.starts[0]["input"][0]["text"]) == _args()["inputs"]
    private = next(p for m, p in chain.app.calls if p.get("serviceName") == "onmyoji_specialist")
    assert "INFORMACAO_PRIVADA_DO_SOLICITANTE" not in json.dumps(private)
    assert "dynamicTools" not in private and "SHIKIGAMI — IDENTIDADE" not in private["developerInstructions"]
    assert _token(private) != token and "outputSchema" not in chain.starts[0]
    with pytest.raises(PermissionError):
        _call(runtime, _token(private), _args("beta"))


def test_nested_calls_share_limits_and_one_slot(chain):
    runtime = chain.runtime
    catalog = chain.server.specialists
    catalog.save({"enabled": True, "roots": catalog.settings()["roots"], "revision": catalog.settings()["revision"],
                  "max_depth": 2, "max_calls": 3})
    results = []

    def delegate(thread):
        token = runtime.children[thread][0]
        if len(chain.starts) == 1:
            results.append(_call(runtime, token, _args())["error"]["code"])
            results.append(_call(runtime, token, _args("beta")))
        elif len(chain.starts) == 2:
            results.append(_call(runtime, token, _args("gamma"))["error"]["code"])

    chain.hook = delegate
    assert _call(runtime, chain.token, _args()) == SUCCESS
    assert results == ["specialist_cycle", "specialist_depth", SUCCESS]
    assert _call(runtime, chain.token, _args()) == SUCCESS
    assert _call(runtime, chain.token, _args())["error"]["code"] == "specialist_limit"
    assert len(set(chain.private)) == 3
    history = chain.gateway.store.web_history(OWNER, chain.chat)
    events = [m["interaction"] for m in history["messages"] if m["role"] == "specialist_interaction"]
    assert [e["phase"] for e in events] == ["request", "request", "response", "response", "request", "response"]
    assert events[0]["call_id"] == events[3]["call_id"]


@pytest.mark.parametrize("missing", [True, False])
def test_continue_preserves_only_its_private_session(chain, missing):
    chain.response = {"summary": "Progresso", "result": {"status": "continue"}}
    assert _call(chain.runtime, chain.token, _args()) == chain.response
    chain.response, chain.missing = SUCCESS, missing
    assert _call(chain.runtime, chain.token, _args()) == SUCCESS
    assert (chain.starts[0]["threadId"] != chain.starts[1]["threadId"]) is missing
    restored = [p for m, p in chain.app.calls if m == "thread/inject_items"]
    assert bool(restored) is missing
    if missing:
        assert len(restored[0]["items"]) == 2 and "INFORMACAO_PRIVADA_DO_SOLICITANTE" not in str(restored)
    assert _call(chain.runtime, chain.token, _args()) == SUCCESS
    assert chain.starts[2]["threadId"] != chain.starts[1]["threadId"]


@pytest.mark.parametrize("decision", ["approve", "cancel", "decline", "manual_pause"])
def test_decision_prioritizes_linked_reply_and_keeps_other_chats_free(chain, decision):
    gateway, store = chain.gateway, chain.gateway.store
    chain.response = ASK
    assert _call(chain.runtime, chain.token, _args()) == ASK
    store.web_submit(OWNER, chain.chat, "b" * 16, "Teste depois")
    _complete(gateway, chain.active.thread_id, chain.active.turn_id, "Confirme a proposta.")
    wait_idle(gateway)
    history = store.web_history(OWNER, chain.chat)
    assert history["queue_paused"] and history["turn_control"]["state"] == "waiting_for_user"
    message = next(m for m in history["messages"] if m["role"] == "assistant")
    question = next(b for b in message["blocks"] if b["type"] == "question")
    reply = {"message_id": message["id"], "block_id": question["id"], "value": {"selected": [], "text": "Aprovado"}}
    other = store.web_create(OWNER)["id"]
    store.web_submit(OWNER, other, "c" * 16, "Outra conversa")
    chain.app.hold_turn = False
    gateway._wake_worker("web:" + other)
    wait_idle(gateway)
    assert store.web_history(OWNER, other)["messages"][-1]["role"] == "assistant"
    if decision == "cancel":
        state = stop(gateway, OWNER, chain.chat, history["turn_control"]["token"])
        assert state["queue_paused"] and not state["turn_control"]
        with pytest.raises(WebConversationError):
            store.web_submit(OWNER, chain.chat, "d" * 16, "", block_reply=reply)
        resume_queue(gateway, OWNER, chain.chat, state["queue_revision"])
    else:
        chain.app.hold_turn = True
        if decision == "decline":
            reply["value"]["text"] = "Recusado"
        if decision == "manual_pause":
            with gateway.database_lock, gateway.database:
                gateway.database.execute("INSERT INTO web_queue_pauses VALUES (?,?,?,?)",
                                         (chain.address, chain.active.generation, "p" * 18, "previous"))
        store.web_submit(OWNER, chain.chat, "d" * 16, "", block_reply=reply)
        with pytest.raises(WebConversationError):
            store.web_submit(OWNER, chain.chat, "e" * 16, "", block_reply=reply)
        gateway._wake_worker(chain.address)
        _wait_active_web_turn(gateway, chain.address)
        active = gateway._slots[chain.address].active
        assert reply["value"]["text"] in [p for m, p in chain.app.calls if m == "turn/start"][-1]["input"][0]["text"]
        if decision != "decline":
            chain.response = SUCCESS
            assert _call(chain.runtime, chain.token, _args(subject="Aprovado")) == SUCCESS
            assert chain.starts[0]["threadId"] == chain.starts[1]["threadId"]
            assert gateway.database.execute("SELECT used FROM web_delegation_roots").fetchone() == (2,)
        chain.app.hold_turn = False
        _complete(gateway, active.thread_id, active.turn_id, "Concluído")
        if decision == "manual_pause":
            wait_idle(gateway)
            assert store.web_history(OWNER, chain.chat)["queue_paused"]
            assert store.next_input(chain.address, chain.active.generation) is None
            resume_queue(gateway, OWNER, chain.chat, "p" * 18)
    wait_idle(gateway)
    assert [p for m, p in chain.app.calls if m == "turn/start"][-1]["input"][0]["text"] == "Teste depois"


def test_mcp_stdio_publishes_three_tools_and_structured_results(chain):
    pytest.importorskip("mcp")
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    definition = chain.runtime.public[chain.active.thread_id][SERVER_NAME]
    params = StdioServerParameters(command=sys.executable, args=definition["args"], env=definition["env"])

    async def exercise():
        async with stdio_client(params) as (incoming, outgoing):
            async with ClientSession(incoming, outgoing, read_timeout_seconds=10) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                assert [tool.name for tool in tools] == ["list_specialists", "get_specialist", "call_specialist"]
                catalog = await session.call_tool("list_specialists", {})
                assert len(catalog.structured_content["specialists"]) == 3
                raw = await session.call_tool("call_specialist", _args(subject="x"))
                assert raw.is_error and raw.structured_content["error"]["code"] == "invalid_input"
                result = await session.call_tool("call_specialist", _args())
                assert not result.is_error and result.structured_content == SUCCESS

    worker = Thread(target=chain.server.serve_forever, daemon=True)
    worker.start()
    try:
        asyncio.run(exercise())
    finally:
        chain.server.shutdown()
        worker.join()


def test_stop_interrupts_private_turn_and_revokes_its_token(chain):
    chain.response = None
    chain.runtime.dispatch(chain.token, {"tool": "call_specialist", "request_id": "9" * 64, "arguments": _args()})
    deadline = time.monotonic() + 3
    while not chain.starts:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    private = chain.private[0]
    child_token = chain.runtime.children[private][0]
    stop(chain.gateway, OWNER, chain.chat, chain.active.execution_id)
    wait_idle(chain.gateway)
    while chain.runtime.children:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert {p["threadId"] for m, p in chain.app.calls if m == "turn/interrupt"} == {chain.active.thread_id, private}
    with pytest.raises(PermissionError):
        _call(chain.runtime, child_token, _args("beta"))
    with pytest.raises(PermissionError):
        _call(chain.runtime, chain.token, _args("beta"))


def test_catalog_change_does_not_transfer_a_pending_approval(chain, tmp_path):
    chain.response = ASK
    assert _call(chain.runtime, chain.token, _args()) == ASK
    (tmp_path / "catalog/alpha/ref.md").write_text("Nova versão", encoding="utf-8")
    assert _call(chain.runtime, chain.token, _args())["error"]["code"] == "scope_changed"
    assert len(chain.starts) == 1


def test_recover_confirmed_private_result_without_repeating_work(chain):
    assert _call(chain.runtime, chain.token, _args()) == SUCCESS
    gateway = chain.gateway
    with gateway.database_lock, gateway.database:
        turn, = gateway.database.execute("SELECT turn FROM web_delegation_calls").fetchone()
        gateway.database.execute("UPDATE web_delegation_calls SET status='running',response=NULL")
        gateway.database.execute("DELETE FROM web_specialist_interactions WHERE phase='response'")
    assert _call(chain.runtime, chain.token, _args())["error"]["code"] == "outcome_unknown"
    chain.app.history = [{"id": turn, "status": "completed", "items": [
        {"type": "agentMessage", "text": json.dumps(SUCCESS)}]}]
    assert _call(chain.runtime, chain.token, _args()) == SUCCESS
    assert len(chain.starts) == 1
    assert gateway.database.execute("SELECT used FROM web_delegation_roots").fetchone() == (1,)
    assert gateway.database.execute("SELECT COUNT(*) FROM web_specialist_interactions").fetchone() == (2,)


def test_planning_is_discovery_only_and_child_inherits_active_policy(chain):
    chain.active.web_planning = True
    assert _call(chain.runtime, chain.token, {}, name="list_specialists")["enabled"]
    assert _call(chain.runtime, chain.token, _args())["error"]["code"] == "planning_only"
    chain.active.web_planning = False
    chain.active.specialist_policy = ("never", "read-only", {"type": "readOnly", "networkAccess": False})
    assert _call(chain.runtime, chain.token, _args()) == SUCCESS
    turn = chain.starts[0]
    assert turn["sandboxPolicy"] == {"type": "readOnly", "networkAccess": False}
    assert turn["approvalPolicy"] == "never"


def test_replacing_the_public_session_revokes_the_previous_capability(chain):
    _complete(chain.gateway, chain.active.thread_id, chain.active.turn_id, "Pronto.")
    wait_idle(chain.gateway)
    chain.gateway.store.web_submit(OWNER, chain.chat, "f" * 16, "Pedido ao revisor", specialist_id="alpha",
        resolve_specialist=lambda sid, work: chain.server.specialists.resolve(sid, work).metadata())
    chain.gateway._wake_worker(chain.address)
    _wait_active_web_turn(chain.gateway, chain.address)
    token = _token([p for m, p in chain.app.calls if m == "thread/start"][-1])
    assert token != chain.token
    with pytest.raises(PermissionError):
        _call(chain.runtime, chain.token, _args("beta"))
    assert _call(chain.runtime, token, _args())["error"]["code"] == "specialist_cycle"
    assert _call(chain.runtime, token, _args("beta")) == SUCCESS
