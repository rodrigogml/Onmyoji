"""Execução e recuperação do canal Web sobre o ledger e o escalonador comuns."""
from __future__ import annotations

import json

import pytest

from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.telegram import Gateway, Settings


class AppServer:
    process_epoch = "web-fixture"

    def __init__(self, gateway):
        self.gateway = gateway
        self.calls = []
        self.threads = 0
        self.turns = 0
        self.history = []
        self.withhold_start = False

    def request_tracked(self, method, params, *, observer):
        observer({"method": method, "process_epoch": self.process_epoch, "rpc_id": str(self.turns + 1)})
        return self.request(method, params)

    def request(self, method, params, timeout=45):
        self.calls.append((method, params))
        if method == "thread/start":
            self.threads += 1
            return {"thread": {"id": f"thread-{self.threads}"}}
        thread = params["threadId"]
        if method == "thread/resume":
            return {"thread": {"id": thread}}
        if method == "thread/read":
            return {"thread": {"id": thread, "turns": self.history}}
        assert method == "turn/start"
        self.turns += 1
        if self.withhold_start:
            raise CodexProtocolError("Confirmação de início perdida.", kind="uncertain")
        turn = f"turn-{self.turns}"
        event = {"process_epoch": self.process_epoch}
        context = {"threadId": thread, "turnId": turn}
        for phase, text in (("commentary", "Comentário privado"), ("final_answer", f"Resposta {self.turns}")):
            self.gateway._app_event("item/completed", {
                **context, "item": {"id": phase, "type": "agentMessage", "phase": phase, "text": text},
            }, event)
        self.gateway._app_event("turn/completed", {**context, "turn": {"id": turn, "status": "completed"}}, event)
        return {"turn": {"id": turn}}


@pytest.fixture
def web_gateway(tmp_path, monkeypatch):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    directory = root / "configs" / "daemon" / "services" / "telegram"
    directory.mkdir(parents=True)
    (root / "configs" / "onmyoji-system.toml").write_text(
        '[codex]\nexecutable="codex"\nmodel="probe"\nproject_directory=' + json.dumps(workspace.as_posix()) + "\n", encoding="utf-8"
    )
    (root / "configs" / "daemon" / "daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    (directory / "config.toml").write_text("schema_version=1\n[agent]\nturn_timeout_seconds=3\n", encoding="utf-8")
    NotificationConfiguration(root).configure({"telegram_receiver_enabled": False})
    gateway = Gateway(Settings.load(root, directory))
    app = AppServer(gateway)

    def reject_telegram(*_args, **_kwargs):
        pytest.fail("Um turno Web não pode resolver endereço, estado ou preferências do Telegram.")

    monkeypatch.setattr(gateway, "_app_client", lambda: app)
    monkeypatch.setattr(gateway, "_telegram_address", reject_telegram)
    monkeypatch.setattr(gateway, "_channel_state", reject_telegram)
    monkeypatch.setattr(gateway, "_conversation_settings", reject_telegram)
    monkeypatch.setattr(gateway, "_execution_preferences", reject_telegram)
    yield gateway, app
    gateway.stop_event.set()
    with gateway.workers_changed:
        gateway.workers_changed.notify_all()
        assert gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=3)
    gateway.deliveries._executor.shutdown(wait=True)
    gateway.database.close()


def wait_idle(gateway):
    with gateway.workers_changed:
        assert gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=3)


def test_web_resumes_same_thread_and_commits_only_final_outputs(web_gateway):
    gateway, app = web_gateway
    owner = "a" * 64
    first = gateway.store.web_create(owner)["id"]
    second = gateway.store.web_create(owner)["id"]
    assert gateway.api is None

    for conversation, token, text in ((first, "1" * 16, "Primeira"), (first, "2" * 16, "Segunda"), (second, "3" * 16, "Outra conversa")):
        gateway.store.web_submit(owner, conversation, token, text)
        gateway._wake_worker("web:" + conversation)
        wait_idle(gateway)
    receipt = gateway.store.web_submit(owner, first, "1" * 16, "Primeira")

    threads = [(method, params) for method, params in app.calls if method.startswith("thread/")]
    assert [method for method, _ in threads] == ["thread/start", "thread/resume", "thread/start"]
    assert threads[1][1]["threadId"] == "thread-1"
    assert threads[0][1]["serviceName"] == "onmyoji_web"
    assert all(params["dynamicTools"] == [] and gateway.identity in params["developerInstructions"] for _, params in threads)
    assert all("[TELEGRAM — CONTRATO DE CANAL]" not in params["developerInstructions"] for _, params in threads)
    turns = [params for method, params in app.calls if method == "turn/start"]
    assert [params["threadId"] for params in turns] == ["thread-1", "thread-1", "thread-2"]
    assert [params["input"] for params in turns] == [[{"type": "text", "text": text}] for text in ("Primeira", "Segunda", "Outra conversa")]
    assert len({params["clientUserMessageId"] for params in turns}) == 3
    assert gateway.database.execute("SELECT state FROM input_operations").fetchall() == [("accepted",)] * 3
    first_history = gateway.store.web_history(owner, first)["messages"]
    assert [(item["role"], item["text"], item["state"]) for item in first_history] == [
        ("user", "Primeira", "completed"), ("assistant", "Resposta 1", "completed"),
        ("user", "Segunda", "completed"), ("assistant", "Resposta 2", "completed"),
    ]
    assert receipt["id"] == first_history[0]["id"] and receipt["state"] == "completed"
    assert gateway.database.execute("SELECT 1 FROM gateway_deliveries").fetchall() == []


def test_web_recovers_terminal_output_without_a_second_start(web_gateway):
    gateway, app = web_gateway
    owner = "b" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Trabalho de teste")
    internal = "web:" + conversation
    item = gateway.store.next_input(internal, 0)
    execution = gateway.store.reserve(internal, 0, item["id"], 3)
    gateway.store.bind(execution, app.process_epoch, "known-thread", "known-turn")
    operation = gateway.store.operation(item["id"], execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    gateway.store.recover()
    assert gateway.store.web_message(owner, conversation, public["id"])["state"] == "uncertain"

    app.history = [{"id": "known-turn", "status": "completed", "items": [
        {"type": "agentMessage", "phase": "final_answer", "id": "final", "text": "Resposta recuperada"},
        {"type": "agentMessage", "phase": "commentary", "text": "Comentário privado"},
    ]}]
    gateway._reconcile_conversation(internal)
    gateway._reconcile_conversation(internal)
    wait_idle(gateway)

    assert [method for method, _ in app.calls] == ["thread/read"]
    history = gateway.store.web_history(owner, conversation)["messages"]
    assert [(item["role"], item["text"]) for item in history] == [("user", "Trabalho de teste"), ("assistant", "Resposta recuperada")]
    assert gateway.store.web_message(owner, conversation, public["id"])["state"] == "completed"


def test_web_preserves_uncertain_start_without_replaying_input(web_gateway):
    gateway, app = web_gateway
    app.withhold_start = True
    owner = "c" * 64
    conversation = gateway.store.web_create(owner)["id"]
    text, token = "Solicitação com confirmação perdida", "b" * 16
    public = gateway.store.web_submit(owner, conversation, token, text)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    gateway.store.recover()
    repeated = gateway.store.web_submit(owner, conversation, token, text)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    assert repeated["id"] == public["id"]
    assert repeated["state"] == "uncertain" and repeated["failure_code"] == "outcome_unknown"
    assert [method for method, _ in app.calls] == ["thread/start", "turn/start"]
    assert gateway.database.execute("SELECT state FROM input_operations").fetchall() == [("uncertain",)]
