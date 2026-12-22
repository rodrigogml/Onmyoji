from concurrent.futures import ThreadPoolExecutor
from threading import Event, RLock, local
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_app_server import CodexServerRequestClosed
from onmyoji_daemon.execution_gateway.execution import ExecutionGateway
from onmyoji_daemon.telegram import AppServerTurn
from onmyoji_daemon.web_conversations.repository import WebConversationError


_PARAMS = {
    "threadId": "thread", "turnId": "turn", "itemId": "item", "isBlocking": True,
    "questions": [
        {"id": "target", "header": "Destino", "question": "Qual destino?",
         "options": [{"label": "Web", "description": "Interface Web"}]},
        {"id": "scope", "header": "Escopo", "question": "Qual escopo?", "options": None},
    ],
}
_EVENT = {"process_epoch": "epoch", "request_id": 17}


@pytest.fixture
def planning_gateway():
    gateway = ExecutionGateway()
    active = AppServerTurn(0, "thread", Event(), turn_id="turn", conversation_id="web:chat",
                           generation=3, process_epoch="epoch", channel_type="web", origin="web", source_trust="WEB_OPERATOR")
    active.web_planning = True

    def owned(owner, conversation):
        if owner != "owner" or conversation != "chat":
            raise WebConversationError("not_found", "Conversa não encontrada.")
        return "web:chat", 3

    gateway.store = SimpleNamespace(lock=RLock(), web=SimpleNamespace(_owned=owned, _thread=lambda _: "thread"))
    gateway.settings = SimpleNamespace(turn_timeout=2)
    gateway.app_server_lock = RLock()
    gateway.app_server = SimpleNamespace(process_epoch="epoch", running=lambda: True)
    gateway.app_turns = {"thread": active}
    gateway.stop_event = Event()
    gateway._tool_local = local()
    gateway._generation = lambda _: 3
    return gateway, active


def _request(gateway):
    return gateway._app_request_event("item/tool/requestUserInput", _PARAMS, _EVENT)


def _wait_for_prompt(gateway):
    deadline = monotonic() + 1
    while monotonic() < deadline:
        if prompt := gateway.web_planning_questions("owner", "chat"):
            return prompt
        sleep(0.01)
    pytest.fail("O gateway não apresentou as perguntas do Codex.")


def test_web_planning_answers_original_rpc_and_checks_owner(planning_gateway):
    gateway, _ = planning_gateway
    with ThreadPoolExecutor(max_workers=1) as worker:
        callback = worker.submit(_request, gateway)
        prompt = _wait_for_prompt(gateway)
        assert prompt == gateway.web_planning_questions("owner", "chat")
        assert [question["id"] for question in prompt["questions"]] == ["target", "scope"]
        assert prompt["questions"][1]["options"] == []
        valid_answers = {"target": {"answers": ["Web"]}, "scope": {"answers": ["Fluxo de fila"]}}
        with pytest.raises(WebConversationError) as wrong_owner:
            gateway.answer_web_planning_questions("someone-else", "chat", prompt["id"], valid_answers)
        assert wrong_owner.value.code == "not_found"
        with pytest.raises(WebConversationError) as invalid_answer:
            gateway.answer_web_planning_questions("owner", "chat", prompt["id"],
                                                  {**valid_answers, "target": {"answers": ["Outro"]}})
        assert invalid_answer.value.code == "invalid_request"
        assert gateway.answer_web_planning_questions("owner", "chat", prompt["id"], valid_answers) == {"answered": True}
        assert callback.result(1) == {"answers": {"target": {"answers": ["Web"]}, "scope": {"answers": ["user_note: Fluxo de fila"]}}}
        assert gateway.web_planning_questions("owner", "chat") is None
        with pytest.raises(WebConversationError) as duplicate:
            gateway.answer_web_planning_questions("owner", "chat", prompt["id"], valid_answers)
        assert duplicate.value.code == "planning_question_stale"


@pytest.mark.parametrize("ending", ["resolved", "cancelled", "process_changed", "process_lost"])
def test_web_planning_closes_questions_when_rpc_or_turn_ends(planning_gateway, ending):
    gateway, active = planning_gateway
    with ThreadPoolExecutor(max_workers=1) as worker:
        callback = worker.submit(_request, gateway)
        _wait_for_prompt(gateway)
        if ending == "resolved":
            gateway._app_event("serverRequest/resolved", {"threadId": "thread", "requestId": 17}, _EVENT)
        elif ending == "cancelled":
            active.cancel_requested = True
        elif ending == "process_changed":
            gateway.app_server.process_epoch = "next"
        else:
            gateway.app_server.running = lambda: False
        with pytest.raises(CodexServerRequestClosed):
            callback.result(1)
        assert gateway.web_planning_questions("owner", "chat") is None


def test_web_planning_drops_rpc_when_resolution_arrives_before_request_worker(planning_gateway):
    gateway, _ = planning_gateway
    gateway._app_event("serverRequest/resolved", {"threadId": "thread", "requestId": 17}, _EVENT)
    with pytest.raises(CodexServerRequestClosed):
        _request(gateway)
    assert gateway.web_planning_questions("owner", "chat") is None


@pytest.mark.parametrize("extend_before_prompt", [True, False])
def test_questions_keep_the_effective_turn_deadline_after_limits_return(planning_gateway, extend_before_prompt):
    from onmyoji_daemon.execution_gateway.runtime_limits import TurnDeadline

    gateway, active = planning_gateway
    active.deadline = TurnDeadline(30)
    if extend_before_prompt:
        active.deadline.extend(None)
    gateway.settings.turn_timeout = 0
    with ThreadPoolExecutor(max_workers=1) as worker:
        callback = worker.submit(_request, gateway)
        try:
            prompt = _wait_for_prompt(gateway)
            with gateway.app_server_lock:
                if not extend_before_prompt:
                    active.deadline.extend(None)
                active.deadline.start -= 60
            assert gateway.web_planning_questions("owner", "chat") == prompt
        finally:
            active.cancel_requested = True
        with pytest.raises(CodexServerRequestClosed):
            callback.result(1)


def test_web_planning_question_expires_with_turn_deadline(planning_gateway):
    gateway, _ = planning_gateway
    gateway.settings.turn_timeout = 0
    with pytest.raises(TimeoutError):
        _request(gateway)
    assert gateway.web_planning_questions("owner", "chat") is None
