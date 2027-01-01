"""Execução e recuperação do canal Web sobre o ledger e o escalonador comuns."""
from __future__ import annotations

import base64
from dataclasses import replace
from contextlib import closing
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path, PureWindowsPath
import sqlite3
import threading
import time
from types import SimpleNamespace
from uuid import uuid4
import wave

import pytest

from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.execution_gateway.execution_policy import DEFAULTS
from onmyoji_daemon.execution_gateway.runtime_limits import apply_policy
from onmyoji_daemon.execution_gateway.turn_telemetry import MAX_DIFF_TEXT, normalize_context_usage, normalize_turn_diff
from onmyoji_daemon.execution_gateway.web_attachments import stage_web_attachment, web_execution_staging
from onmyoji_daemon.telegram import ConversationExecution, Gateway, Settings
from onmyoji_daemon.web_conversations.attachments import WebAttachmentFiles
from onmyoji_daemon.web_conversations.goals import goal_revision
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import WebConversationsServer, _ExecutionOptions, _LocalServer
from onmyoji_daemon.web_conversations.turn_control import resume_queue, stop
from onmyoji_daemon.telegram_persistence import GatewayPersistenceError, GatewayStore
from onmyoji_daemon.web_conversations.titles import WebConversationTitles


class AppServer:
    process_epoch = "web-fixture"

    def __init__(self, gateway):
        self.gateway = gateway
        self.calls = []
        self.threads = 0
        self.turns = 0
        self.request_sequence = 0
        self.history = []
        self.thread_status = None
        self.withhold_start = False
        self.hold_turn = False
        self.catalogue_unavailable = False
        self.before_completion = None
        self.final_response = None
        self.terminal_error = None
        self.steer_error = None
        self._running = True

    def running(self):
        return self._running

    def stop(self):
        self._running = False

    def request_tracked(self, method, params, *, observer):
        self.request_sequence += 1
        observer({"method": method, "process_epoch": self.process_epoch, "rpc_id": str(self.request_sequence)})
        return self.request(method, params)

    def request(self, method, params, timeout=45):
        self.calls.append((method, params))
        if method == "model/list":
            if self.catalogue_unavailable:
                raise CodexProtocolError("Catálogo fora do ar.")
            if params.get("cursor") == "next-page":
                return {"data": [{"model": "no-effort", "supportedReasoningEfforts": []}], "nextCursor": None}
            return {"data": [
                {"model": "probe", "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
                 "serviceTiers": [{"id": "fast", "name": "Fast"}]},
                {"model": "alternate", "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}],
                 "defaultReasoningEffort": "high", "serviceTiers": [{"id": "fast", "name": "Fast"}]},
                {"model": "hidden-model", "hidden": True, "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]},
            ], "nextCursor": "next-page"}
        if method == "thread/start":
            self.threads += 1
            return {"thread": {"id": f"thread-{self.threads}", "cwd": params.get("cwd")}}
        thread = params["threadId"]
        if method == "thread/resume":
            return {"thread": {"id": thread, "cwd": params.get("cwd")}}
        if method == "thread/read":
            return {"thread": {"id": thread, "turns": self.history, "status": self.thread_status}}
        if method == "thread/inject_items":
            return {}
        if method == "turn/interrupt":
            self.gateway._app_event("turn/completed", {"threadId": thread, "turn": {
                "id": params["turnId"], "status": "interrupted",
            }}, {"process_epoch": self.process_epoch})
            return {}
        if method == "turn/steer":
            if self.steer_error:
                raise self.steer_error
            return {"turnId": params["expectedTurnId"]}
        assert method == "turn/start"
        self.turns += 1
        if self.withhold_start:
            raise CodexProtocolError("Confirmação de início perdida.", kind="uncertain")
        turn = f"turn-{self.turns}"
        if self.hold_turn:
            return {"turn": {"id": turn}}
        event = {"process_epoch": self.process_epoch}
        context = {"threadId": thread, "turnId": turn}
        if self.before_completion is not None:
            self.before_completion(context, event)
        if self.terminal_error is not None:
            self.gateway._app_event("turn/completed", {**context, "turn": {
                "id": turn, "status": "failed", "error": self.terminal_error,
            }}, event)
            return {"turn": {"id": turn}}
        for phase, text in (("commentary", "Comentário público"), ("final_answer", self.final_response or f"Resposta {self.turns}")):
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
    monkeypatch.setattr(gateway, "_stage_attachment", reject_telegram)
    yield gateway, app
    gateway.stop_event.set()
    with gateway.workers_changed:
        gateway.workers_changed.notify_all()
        assert gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=3)
    with gateway.app_server_lock:
        slots = list(gateway._slots.values())
    for slot in slots:
        assert slot.done.wait(3)
    gateway.deliveries._executor.shutdown(wait=True)
    gateway.database.close()


def wait_idle(gateway):
    with gateway.workers_changed:
        assert gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=3)


def test_web_recovers_transport_lost_while_resuming_thread_before_submitting_turn(web_gateway, monkeypatch):
    gateway, app = web_gateway
    owner = "b" * 64
    store = gateway.store
    conversation = store.web_create(owner)["id"]
    destination = "web:" + conversation
    store.web_submit(owner, conversation, "a" * 16, "Primeira mensagem")
    gateway._wake_worker(destination)
    wait_idle(gateway)
    assert app.turns == 1

    request = app.request

    def lose_transport(method, params, **kwargs):
        if method != "thread/resume":
            return request(method, params, **kwargs)
        app.stop()
        raise CodexProtocolError("Conexão perdida.", kind="transport_lost", method=method)

    replacement = AppServer(gateway)
    replacement.process_epoch = "web-recovered"
    replacement.turns = app.turns
    monkeypatch.setattr(app, "request", lose_transport)
    monkeypatch.setattr(gateway, "_app_client", lambda: app if app.running() else replacement)
    store.web_submit(owner, conversation, "b" * 16, "Mensagem com a conexão recuperada")
    gateway._wake_worker(destination)
    wait_idle(gateway)

    assert [method for method, _ in replacement.calls] == ["thread/resume", "turn/start"]
    assert replacement.calls[-1][1]["input"][0]["text"] == "Mensagem com a conexão recuperada"
    assert store.web_history(owner, conversation)["messages"][-1]["text"] == "Resposta 2"


def _wait_active_web_turn(gateway, destination):
    def started():
        with gateway.app_server_lock:
            slot = gateway._slots.get(destination)
            return slot and slot.active and slot.active.turn_id

    with gateway.workers_changed:
        assert gateway.workers_changed.wait_for(started, timeout=3)


def test_stop_web_only_interrupts_displayed_turn_and_resume_preserves_the_queue(web_gateway, monkeypatch):
    gateway, app = web_gateway
    gateway.app_server = app
    gateway.settings = replace(gateway.settings, turn_timeout=None)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    app.hold_turn = True
    owner = "b" * 64
    store = gateway.store
    conversation = store.web_create(owner)["id"]
    other = store.web_create(owner)["id"]
    destination = "web:" + conversation
    store.web_submit(owner, conversation, "a" * 16, "Revisar o relatório")
    gateway._wake_worker(destination)
    _wait_active_web_turn(gateway, destination)
    first = store.web_submit(owner, conversation, "b" * 16, "Conferir os totais")
    with _LocalServer(gateway, conversations_enabled=True) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def request(action, fields=None, *, principal=owner, target=conversation):
            with closing(HTTPConnection("127.0.0.1", server.server_address[1], timeout=3)) as connection:
                connection.request("GET" if fields is None else "POST", f"/api/conversations/{target}/{action}",
                                   json.dumps(fields) if fields is not None else None,
                                   {"Authorization": "Bearer " + server.token, "X-Onmyoji-Principal": principal,
                                    "Content-Type": "application/json"})
                with connection.getresponse() as response:
                    return response.status, json.loads(response.read())

        try:
            status, history = request("messages")
            assert status == 200 and not history["queue_paused"] and not history["queue_revision"]
            control = history["turn_control"]
            assert control["state"] == "running" and control["kind"] == "turn"
            command = {"token": control["token"]}
            assert request("stop")[0] == 405
            assert request("stop", {})[0] == 400
            assert request("stop", {"token": None})[0] == 400
            assert request("stop", command, principal="d" * 64)[0] == 404
            assert request("stop", command, target=other)[0] == 409
            assert request("stop", {"token": "z" * 18})[0] == 409
            assert not request("messages")[1]["queue_paused"]
            status, paused = request("stop", command)
            assert status == 200 and paused["queue_paused"] and paused["turn_control"]["state"] == "stopping"
            wait_idle(gateway)
            revision = {"revision": paused["queue_revision"]}
            assert request("stop", command)[1]["queue_revision"] == revision["revision"]
            assert [params for method, params in app.calls if method == "turn/interrupt"] == [
                {"threadId": "thread-1", "turnId": "turn-1"}]
            assert request("resume-queue", revision, principal="d" * 64)[0] == 404
            assert request("resume-queue", {"revision": "z" * 18})[0] == 409
            assert request("resume-queue", {"revision": 1})[0] == 400
            for index, text in enumerate(("Gerar o PDF", "Acrescentar um resumo", "Validar o resultado")):
                fields = {"client_message_id": str(index) * 16, "text": text}
                status, receipt = request("messages", fields)
                assert status == 202 and request("messages", fields) == (status, receipt)
            current = request("messages")[1]
            assert current["turn_control"] is None and current["queue_paused"]
            assert current["messages"][0]["failure_code"] == "cancelled"
            assert current["queued_count"] == 4 and current["queued_messages"][0] == current["queued_message"] == first
            assert [entry["text"] for entry in current["queued_messages"]] == [
                "Conferir os totais", "Gerar o PDF", "Acrescentar um resumo", "Validar o resultado"]
            assert store.next_input(destination, 0) is None and destination not in store.candidates()
            inbox = gateway.database.execute("SELECT inbox_id FROM web_messages WHERE id=?", (first["id"],)).fetchone()[0]
            with pytest.raises(GatewayPersistenceError):
                store.reserve(destination, 0, inbox, None)
            with closing(sqlite3.connect(gateway.settings.state_dir / "gateway.sqlite3")) as db:
                reopened = GatewayStore(db, threading.RLock())
                assert reopened.web_history(owner, conversation)["queue_revision"] == revision["revision"]
                assert destination not in reopened.candidates()
            app.hold_turn = False
            store.web_submit(owner, other, "x" * 16, "Outra conversa")
            gateway._wake_worker("web:" + other)
            wait_idle(gateway)
            assert app.turns == 2 and store.web_history(owner, other)["messages"][-1]["text"] == "Resposta 2"
            app.hold_turn = True
            assert request("resume-queue", revision)[0] == 200
            _wait_active_web_turn(gateway, destination)
            assert request("stop", command)[0] == 409 and not request("messages")[1]["queue_paused"]
            first_after = store.web_submit(owner, conversation, "y" * 16, "Ainda")
            last_after = store.web_submit(owner, conversation, "z" * 16, "mais")
            assert first_after["id"] == last_after["id"] and last_after["text"] == "Ainda\n\nmais"
            assert request("messages")[1]["queued_count"] == 4
            next_token = request("messages")[1]["turn_control"]["token"]
            next_revision = request("stop", {"token": next_token})[1]["queue_revision"]
            wait_idle(gateway)
            assert next_revision != revision["revision"] and request("resume-queue", revision)[0] == 409
            app.hold_turn = False
            assert request("resume-queue", {"revision": next_revision})[0] == 200
            wait_idle(gateway)
            assert [params["input"][0]["text"] for method, params in app.calls if method == "turn/start"] == [
                "Revisar o relatório", "Outra conversa", "Conferir os totais", "Gerar o PDF",
                "Acrescentar um resumo", "Validar o resultado", "Ainda\n\nmais"]
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_stop_unknown_keeps_the_queue_and_permit_until_late_confirmation(web_gateway):
    gateway, app = web_gateway
    gateway.app_server = app
    gateway.settings = replace(gateway.settings, interrupt_grace_seconds=0.01)
    app.hold_turn = True
    request = app.request

    def without_confirmation(method, params, **kwargs):
        if method == "turn/interrupt":
            return {}
        return request(method, params, **kwargs)

    app.request = without_confirmation
    owner = "b" * 64
    conversation = gateway.store.web_create(owner)["id"]
    destination = "web:" + conversation
    gateway.store.web_submit(owner, conversation, "c" * 16, "Uma mensagem")
    gateway._wake_worker(destination)
    _wait_active_web_turn(gateway, destination)
    token = gateway.store.web_history(owner, conversation)["turn_control"]["token"]
    revision = stop(gateway, owner, conversation, token)["queue_revision"]
    wait_idle(gateway)
    current = gateway.store.web_history(owner, conversation)
    assert current["turn_control"]["state"] == "uncertain" and current["queued_count"] == 0
    assert current["queue_paused"] and token in gateway._uncertain_permits
    with pytest.raises(WebConversationError) as error:
        resume_queue(gateway, owner, conversation, revision)
    assert error.value.code == "turn_busy"
    gateway._app_event("turn/completed", {"threadId": "thread-1", "turn": {"id": "turn-1", "status": "interrupted"}},
                       {"process_epoch": app.process_epoch})
    assert token not in gateway._uncertain_permits
    current = gateway.store.web_history(owner, conversation)
    assert current["turn_control"] is None and current["messages"][0]["failure_code"] == "cancelled"
    assert current["queue_paused"] and not resume_queue(gateway, owner, conversation, revision)["queue_paused"]


def test_stop_before_turn_start_survives_restart_without_replaying_the_stopped_message(web_gateway):
    gateway, app = web_gateway
    store = gateway.store
    owner = "b" * 64
    conversation = store.web_create(owner)["id"]
    destination = "web:" + conversation
    store.web_submit(owner, conversation, "a" * 16, "Reservada")
    item = store.next_input(destination, 0)
    token = store.reserve(destination, 0, item["id"], None)
    slot = gateway._slots[destination] = ConversationExecution(token, destination, 0, item)
    revision = stop(gateway, owner, conversation, token)["queue_revision"]
    assert slot.cancel_requested and not app.calls
    slot.done.set()
    for index in range(3):
        store.web_submit(owner, conversation, str(index) * 16, f"Pendente {index}")
    with closing(sqlite3.connect(gateway.settings.state_dir / "gateway.sqlite3")) as db:
        reopened = GatewayStore(db, threading.RLock())
        reopened.recover()
        current = reopened.web_history(owner, conversation)
        assert current["turn_control"] is None and current["queue_revision"] == revision
        assert current["messages"][0]["failure_code"] == "cancelled"
        assert [item["text"] for item in current["queued_messages"]] == ["Pendente 0", "Pendente 1", "Pendente 2"]
        assert destination not in reopened.candidates()
    resume_queue(gateway, owner, conversation, revision)
    wait_idle(gateway)
    assert app.turns == 3


@pytest.mark.parametrize("delay", [None, "continuation", "confirmation"])
def test_stop_goal_and_messages_resume_independently(web_gateway, delay):
    gateway, app = web_gateway
    gateway.app_server = app
    gateway.settings = replace(gateway.settings, interrupt_grace_seconds=0.5)
    owner = "b" * 64
    conversation = gateway.store.web_create(owner)["id"]
    destination = "web:" + conversation
    request = app.request
    objective = "Preparar o fechamento"
    started = threading.Event()
    goal = None
    changes = []
    event = {"process_epoch": app.process_epoch}

    def native_request(method, params, **kwargs):
        nonlocal goal
        if method == "thread/goal/get":
            return {"goal": goal}
        if method == "thread/goal/set":
            thread, status = params["threadId"], params["status"]
            changes.append((status, params["origin"]))
            goal = {"threadId": thread, "status": status, "updatedAt": len(changes),
                    "objective": params.get("objective") if goal is None else goal["objective"]}
            gateway._app_event("thread/goal/updated", {"threadId": thread, "goal": goal}, event)
            if status == "active":
                gateway._app_event("turn/started", {"threadId": thread, "turn": {"id": f"goal-{len(changes)}"}}, event)
                started.set()
            elif delay == "continuation" and len(changes) == 2:
                gateway._app_event("turn/completed", {"threadId": thread, "turn": {"id": "goal-1", "status": "completed"}}, event)
                gateway._app_event("turn/started", {"threadId": thread, "turn": {"id": "continuation"}}, event)
                # Esgota a graça dentro da confirmação da pausa, com outro turno já iniciado.
                time.sleep(0.07)
            return {"goal": goal}
        if method == "thread/unsubscribe":
            return {"status": "notLoaded"}
        if method == "thread/loaded/list":
            return {"data": []}
        if method == "thread/settings/update":
            return {}
        if method == "turn/interrupt" and delay == "confirmation" and len(changes) == 2:
            return {}
        return request(method, params)

    app.request = native_request
    gateway.web_goal_admit(owner, conversation, "start", objective, None, False)
    assert started.wait(3)
    started.clear()
    control = gateway.store.web_history(owner, conversation)["turn_control"]
    assert control["kind"] == "goal" and control["state"] == "running"
    gateway.store.web_submit(owner, conversation, "a" * 16, "Aguardar na fila")
    if delay == "continuation":
        gateway.settings = replace(gateway.settings, interrupt_grace_seconds=0.05,
                                   max_pending_items=1, max_global_pending_items=1)
    revision = stop(gateway, owner, conversation, control["token"])["queue_revision"]
    wait_idle(gateway)
    assert goal["status"] == "paused" and goal["objective"] == objective
    if delay == "confirmation":
        assert gateway.store.web_history(owner, conversation)["turn_control"]["state"] == "uncertain"
        assert control["token"] in gateway._uncertain_permits
        request("turn/interrupt", {"threadId": goal["threadId"], "turnId": "goal-1"})
        assert control["token"] not in gateway._uncertain_permits
    assert [params["turnId"] for method, params in app.calls if method == "turn/interrupt"] == [
        "continuation" if delay == "continuation" else "goal-1"]
    assert gateway.store.web_history(owner, conversation)["turn_control"] is None
    if delay == "continuation":
        apply_policy(gateway, DEFAULTS)
    gateway.web_goal_admit(owner, conversation, "resume", None, goal_revision(goal), False)
    assert started.wait(3)
    current = gateway.store.web_history(owner, conversation)
    assert current["queued_count"] == 1 and current["queue_revision"] == revision and app.turns == 0
    assert current["turn_control"]["token"] != control["token"]
    assert stop(gateway, owner, conversation, control["token"]) == {
        "queue_paused": True, "queue_revision": revision, "turn_control": current["turn_control"]}
    new_revision = stop(gateway, owner, conversation, current["turn_control"]["token"])["queue_revision"]
    wait_idle(gateway)
    assert new_revision != revision
    resume_queue(gateway, owner, conversation, new_revision)
    wait_idle(gateway)
    assert changes == [("active", "user"), ("paused", "automatic")] * 2
    assert goal["status"] == "paused" and goal["objective"] == objective and app.turns == 1
    current = gateway.store.web_history(owner, conversation)
    assert current["messages"][-1]["text"] == "Resposta 1" and not current["queue_paused"]


def test_delegated_task_uses_project_workspace_and_one_conversation(web_gateway, tmp_path, monkeypatch):
    gateway, app = web_gateway
    owner = "a" * 64
    project_workspace = tmp_path / "project"
    project_workspace.mkdir()
    project = gateway.store.projects.create(owner, name="Financeiro", workspace=str(project_workspace))
    service = WebConversationsServer(gateway)
    gateway._web_conversations = service
    tasks = service.server.tasks
    try:
        item = tasks.repository.create(owner, uuid4().hex, {
            "title": "Revisar orçamento", "responsible": "agent", "project": project["id"],
            "instructions": "Confira os valores.", "acceptance": "Compare com a previsão.",
        })
        run_id = uuid4().hex
        tasks.run(owner, item["id"], run_id)
        tasks.tick()
        wait_idle(gateway)
        tasks.tick()
        tasks.run(owner, item["id"], run_id)
        tasks.tick()

        history = tasks.repository.get(owner, item["id"])
        assert history["execution_state"] == "finished"
        assert history["completions"] == []
        assert len(history["attempts"]) == 1
        turn = next(fields for method, fields in app.calls if method == "turn/start")
        assert Path(turn["cwd"]) == project_workspace
        assert "Regras de aceite\nCompare com a previsão." in turn["input"][0]["text"]
        start = next(fields for method, fields in app.calls if method == "thread/start")
        token = start["developerInstructions"].split("run_token: ", 1)[1].splitlines()[0]
        assert token not in turn["input"][0]["text"]
        monkeypatch.setattr("onmyoji_daemon.agent_notification.monitor.web_recipient", lambda _root: {"id": owner})
        preview = gateway.handle("telegram.instructions.preview", {"channel": "web", "conversation": history["attempts"][0]["conversation"]})
        assert preview["redacted"] is True
        assert token not in json.dumps(preview)
        assert preview["text"] == start["developerInstructions"].replace(f"run_token: {token}", "run_token: [oculto]")
        assert tasks.rpc("tasks.complete", {"run_token": token, "summary": "Conferi os valores."}) == {"state": "completed"}
        assert tasks.repository.get(owner, item["id"])["closed_at"]
        assert app.turns == 1
    finally:
        service.close()


def test_project_workspace_is_applied_to_thread_turn_and_sandbox(web_gateway, tmp_path, monkeypatch):
    gateway, app = web_gateway
    owner = "a" * 64
    original, updated = tmp_path / "original", tmp_path / "updated"
    original.mkdir()
    updated.mkdir()
    project = gateway.store.projects.create(owner, "Projeto", workspace=str(original), instructions="Use a pasta indicada.")
    conversation = gateway.store.web_create(owner, project_id=project["id"])["id"]
    gateway.store.web_update_preferences(owner, conversation, revision=1, instructions="Confira as datas.")
    gateway_id = "web:" + conversation
    initial_request = app.request
    unloads = []

    def request(method, params, **kwargs):
        if method == "thread/unsubscribe":
            unloads.append(params["threadId"])
            return {"status": "notLoaded"}
        return initial_request(method, params)

    app.request = request
    gateway.store.web_submit(owner, conversation, "0" * 16, "Primeiro pedido")
    gateway.store.projects.update(owner, project["id"], revision=1, changes={"workspace": str(updated)})
    gateway.store.web_submit(owner, conversation, "1" * 16, "Próximo pedido")
    gateway._wake_worker(gateway_id)
    wait_idle(gateway)

    starts = [params for method, params in app.calls if method in ("thread/start", "thread/resume")]
    turns = [params for method, params in app.calls if method == "turn/start"]
    assert [Path(params["cwd"]) for params in starts] == [original, updated]
    assert [Path(params["cwd"]) for params in turns] == [original, updated]
    assert [Path(params["sandboxPolicy"]["writableRoots"][0]) for params in turns] == [original, updated]
    assert str(original) not in turns[1]["sandboxPolicy"]["writableRoots"]
    assert "[PROJETO" in starts[1]["developerInstructions"]
    assert "Use a pasta indicada." in starts[1]["developerInstructions"]
    monkeypatch.setattr("onmyoji_daemon.agent_notification.monitor.web_recipient", lambda _root: {"id": owner})
    preview = gateway.handle("telegram.instructions.preview", {"channel": "web", "conversation": conversation})
    assert "Confira as datas." in preview["text"]
    assert all(params["developerInstructions"] == preview["text"] for params in starts)
    assert turns[0]["threadId"] == turns[1]["threadId"] and unloads == [turns[0]["threadId"]]
    history = gateway.store.web_history(owner, conversation)["messages"]
    assert [record["text"] for record in history] == ["Primeiro pedido", "Resposta 1", "Próximo pedido", "Resposta 2"]


def test_project_output_accepts_a_relative_file_in_the_effective_workspace(web_gateway, tmp_path):
    gateway, app = web_gateway
    owner = "a" * 64
    workspace = gateway.settings.root / "repositorio"
    workspace.mkdir()
    (workspace / "relatorio.txt").write_text("Relatório do projeto", encoding="utf-8")
    project = gateway.store.projects.create(owner, "Projeto", workspace=str(workspace))
    conversation = gateway.store.web_create(owner, project_id=project["id"])["id"]

    def during_turn(context, event):
        for request_id, name, published in (("output", "relatorio.txt", True),
                                            ("private", "../configs/onmyoji-system.toml", False)):
            response = gateway._app_request_event("item/tool/call", {**context, "namespace": "web_gateway", "tool": "send",
                "arguments": {"request_id": request_id, "blocks": [{"type": "file", "file_path": name}]}}, event)
            receipt = json.loads(response["contentItems"][0]["text"])
            assert (receipt.get("status") == "published") is published

    app.before_completion = during_turn
    gateway.store.web_submit(owner, conversation, "p" * 16, "Publique o relatório")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    history = gateway.store.web_history(owner, conversation)["messages"]
    assert [item["name"] for message in history for item in message.get("attachments", [])] == ["relatorio.txt"]


def test_web_publishes_ordered_media_during_turn_and_preserves_it_in_fork(web_gateway, monkeypatch):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    files = WebAttachmentFiles(gateway.settings.root, gateway.settings.project)
    sticker = gateway.settings.project / "sample.webp"
    sticker.write_bytes(base64.b64decode("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA"))
    monkeypatch.setattr(gateway, "_stickers", lambda: SimpleNamespace(stickers=[
        SimpleNamespace(path=sticker, identifier="ok", context="Confirmação"),
    ]))
    sent = []

    def during_turn(context, event):
        def call(tool, **arguments):
            response = gateway._app_request_event("item/tool/call", {
                **context, "namespace": "web_gateway", "tool": tool, "arguments": arguments,
            }, event)
            return json.loads(response["contentItems"][0]["text"])

        outbox = Path(call("get_outbox")["outbox"])
        (outbox / "relatorio.txt").write_text("Anexo do assistente", encoding="utf-8")
        (outbox / "imagem.webp").write_bytes(sticker.read_bytes())
        with wave.open(str(outbox / "voz.wav"), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", ""))
            stream.writeframes(b"\0" * 256)
        invalid = call("send", request_id="invalido", blocks=[
            {"type": "file", "file_name": "relatorio.txt"}, {"type": "image", "file_name": "voz.wav"}])
        assert invalid["code"] == "unsupported_media"
        assert call("get_delivery", request_id="invalido") == {"status": "not_found"}
        content = [
            [{"type": "file", "file_name": "relatorio.txt"}],
            [{"type": "sticker", "sticker_id": "ok"}],
            [{"type": "image", "file_name": "imagem.webp"}, {"type": "text", "text": "Legenda em outro bloco"}],
            [{"type": "voice", "file_name": "voz.wav"}],
            [{"type": "table", "columns": ["Item", "Estado"], "rows": [["Relatório", "Pronto"]]}],
        ]
        for number, blocks in enumerate(content):
            key = f"envio-{number}"
            receipt = call("send", request_id=key, blocks=blocks)
            assert receipt["status"] == "published", receipt
            assert call("send", request_id=key, blocks=blocks) == receipt
            assert call("get_delivery", request_id=key) == receipt
            sent.append(receipt["message_id"])
        assert call("send", request_id="envio-0", blocks=[{"type": "text", "text": "Outro"}])["code"] == "delivery_conflict"
        interim = gateway.store.web_history(owner, conversation)["messages"]
        assert [item["id"] for item in interim[1:]] == sent
        assert all(item["intermediate"] for item in interim[1:])
        assert interim[0]["state"] == "running"
        assert call("complete_with_delivery", request_id="envio-4")["completion_requested"]
        assert call("send", request_id="tarde", blocks=[{"type": "text", "text": "Depois"}])["code"] == "turn_closed"

    app.before_completion = during_turn
    gateway.store.web_submit(owner, conversation, "o" * 16, "Envie os resultados")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    records = gateway.store.web_history(owner, conversation)["messages"]
    assert [item["id"] for item in records[1:]] == sent
    assert [item["blocks"][0]["type"] for item in records[1:]] == ["file", "sticker", "image", "voice", "table"]
    assert records[0]["state"] == "completed" and records[0]["media_final_id"] == sent[-1]
    assert "intermediate" not in records[-1]
    file_id = records[1]["attachments"][0]["id"]
    original = gateway.store.web.attachments.get(owner, conversation, file_id)
    with files.open(original) as stream:
        assert stream.read() == b"Anexo do assistente"
    with pytest.raises(WebConversationError):
        gateway.store.web.attachments.get("b" * 64, conversation, file_id)
    assert gateway.store.web.fork_source(owner, conversation, sent[-1])[2] == "turn-1"
    forked = gateway.store.web.create_fork(owner, conversation, sent[-1], "fork-thread", files=files)["id"]
    forked_records = gateway.store.web_history(owner, forked)["messages"]
    forked_id = forked_records[1]["blocks"][0]["attachment_id"]
    assert forked_id != file_id
    assert forked_records[-1]["blocks"] == records[-1]["blocks"]
    copied = gateway.store.web.attachments.get(owner, forked, forked_id)
    with files.open(copied) as stream:
        assert stream.read() == b"Anexo do assistente"


def test_web_upgrades_legacy_thread_with_visible_context_and_preserves_fork_boundary(web_gateway):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner, "Conversa anterior")["id"]
    destination = "web:" + conversation
    gateway.store.web_submit(owner, conversation, "l" * 16, "Contexto anterior")
    gateway._wake_worker(destination)
    wait_idle(gateway)
    legacy = gateway.store.web_history(owner, conversation)["messages"][-1]
    with gateway.database:
        gateway.database.execute("UPDATE conversations SET instruction_baseline_hash='prior:web-input-v4' WHERE chat_id=?",
                                 (destination,))
    for index in range(2):
        gateway.store.web_submit(owner, conversation, str(index) * 16, "Continue")
        gateway._wake_worker(destination)
        wait_idle(gateway)
    threads = [(method, args) for method, args in app.calls if method.startswith("thread/")]
    assert [method for method, _ in threads] == ["thread/start", "thread/start", "thread/inject_items", "thread/resume"]
    assert threads[2][1]["threadId"] == threads[3][1]["threadId"] == "thread-2"
    assert [(item["role"], item["content"][0]["text"]) for item in threads[2][1]["items"]] == [
        ("user", "Contexto anterior"), ("assistant", "Resposta 1"),
    ]
    assert gateway.store.web.fork_source(owner, conversation, legacy["id"]) == (destination, "thread-1", "turn-1")
    gateway.store.web.delete(owner, conversation, revision=1)
    for thread in ("thread-2", "thread-1"):
        operation, _, action, target, _ = gateway.store.web.next_thread_operation()
        assert (action, target) == ("delete", thread)
        gateway.store.web.finish_thread_operation(operation)
    assert gateway.store.web.next_thread_operation() is None


@pytest.mark.parametrize("existing_thread", [None, "default", "plan"])
def test_web_goal_reserves_and_projects_native_turns_without_manually_starting_turns(web_gateway, existing_thread):
    gateway, app = web_gateway
    gateway.app_server = app
    owner = "5" * 64
    conversation = gateway.store.web_create(owner)["id"]
    gateway_id = "web:" + conversation
    request = app.request
    app.running = lambda: True
    goal = None
    loaded = set()
    known_goal_mode = {}
    lifecycle = []
    collaboration_mode = None

    def app_request(method, params=None, **kwargs):
        nonlocal goal, collaboration_mode
        params = params or {}
        thread = params.get("threadId")
        if method == "collaborationMode/list":
            return {"data": [{"mode": "plan"}, {"mode": "default"}]}
        if method in ("thread/start", "thread/resume"):
            result = request(method, params)
            thread = result["thread"]["id"]
            loaded.add(thread)
            known_goal_mode[thread] = params["config"]["features"]["goals"]
            return {**result, "collaborationMode": {"mode": collaboration_mode}}
        if method == "thread/settings/update":
            lifecycle.append((method, thread))
            collaboration_mode = params["collaborationMode"]["mode"]
            return {}
        if method == "thread/unsubscribe":
            lifecycle.append((method, thread))
            loaded.discard(thread)
            return {"status": "unsubscribed"}
        if method == "thread/loaded/list":
            cursor = params.get("cursor")
            lifecycle.append((method, cursor))
            if cursor is None:
                return {"data": ["unrelated-telegram-thread"], "nextCursor": "remaining"}
            return {"data": list(loaded)}
        if method == "thread/goal/get":
            return {"goal": goal}
        if method != "thread/goal/set":
            if method == "turn/start":
                collaboration_mode = params.get("collaborationMode", {}).get("mode")
            return request(method, params)

        assert collaboration_mode != "plan"
        assert params["origin"] == "user" and known_goal_mode[thread]
        lifecycle.append((method, thread))
        assert gateway.store.web._busy(gateway_id)
        assert gateway._slots[gateway_id].active.turn_id is None
        event = {"process_epoch": app.process_epoch}
        goal = {"threadId": thread, "objective": params["objective"], "status": "active", "updatedAt": 1}
        gateway._app_event("thread/goal/updated", {"threadId": thread, "goal": goal}, event)
        for index in (1, 2):
            turn = f"native-goal-turn-{index}"
            apply_policy(gateway, DEFAULTS | {"turn_timeout_enabled": index == 2, "turn_timeout_seconds": 120})
            gateway._app_event("turn/started", {"threadId": thread, "turn": {"id": turn}}, event)
            clock = gateway.app_turns[thread].deadline
            assert clock.duration == (None if index == 1 else 120)
            gateway._app_event("item/completed", {"threadId": thread, "turnId": turn, "item": {
                "id": "answer-" + turn, "type": "agentMessage", "phase": "final_answer", "text": f"Resposta nativa {index}",
            }}, event)
            gateway._app_event("turn/completed", {"threadId": thread, "turn": {"id": turn, "status": "completed"}}, event)
            assert gateway.store.web._busy(gateway_id)
        goal = {**goal, "updatedAt": 2, "status": "complete"}
        gateway._app_event("thread/goal/updated", {"threadId": thread, "goal": goal}, event)
        return {"goal": {**goal, "updatedAt": 1, "status": "active"}}

    app.request = app_request
    if existing_thread:
        gateway.store.web_submit(owner, conversation, "1" * 16, "Mensagem anterior", planning=existing_thread == "plan")
        gateway._wake_worker(gateway_id)
        wait_idle(gateway)
        assert collaboration_mode == ("plan" if existing_thread == "plan" else None)
    prior_turns = app.turns
    result = gateway.web_goal_admit(owner, conversation, "start", "Concluir o roteiro", None, False)
    assert result == {"pending": True}
    wait_idle(gateway)

    assert app.turns == prior_turns
    assert gateway.web_goal_error(conversation) is None
    assert gateway.web_goal_pending(conversation) is False
    assert gateway.store.web._busy(gateway_id) is False
    history = gateway.store.web_history(owner, conversation)["messages"]
    assert [(item["role"], item["text"]) for item in history[-4:]] == [
        ("user", "Meta: Concluir o roteiro"), ("assistant", "Resposta nativa 1"),
        ("user", "Continuação da meta"), ("assistant", "Resposta nativa 2"),
    ]
    assert gateway.database.execute("""SELECT turn_id,state FROM execution_turns WHERE conversation_id=?
        AND turn_id LIKE 'native-goal-turn-%' ORDER BY turn_id""", (gateway_id,)).fetchall() == [
        ("native-goal-turn-1", "terminal"), ("native-goal-turn-2", "terminal"),
    ]
    mode_switch_calls = ["thread/unsubscribe", "thread/loaded/list", "thread/loaded/list"]
    reset = ["thread/settings/update"] if existing_thread == "plan" else []
    assert [method for method, _ in lifecycle] == (mode_switch_calls if existing_thread else []) + reset + ["thread/goal/set"]

    gateway.store.web_submit(owner, conversation, "2" * 16, "Outra mensagem comum")
    gateway._wake_worker(gateway_id)
    wait_idle(gateway)
    assert app.turns == prior_turns + 1
    assert [method for method, _ in lifecycle][-3:] == mode_switch_calls
    assert set(known_goal_mode.values()) == {False}


@pytest.mark.parametrize("manual_stop", [False, True])
def test_reconfiguring_project_resumes_a_native_goal_unless_stopped(web_gateway, tmp_path, manual_stop):
    gateway, app = web_gateway
    owner = "5" * 64
    original, updated = tmp_path / "before", tmp_path / "after"
    original.mkdir()
    updated.mkdir()
    project = gateway.store.projects.create(owner, "Projeto", workspace=str(original))
    conversation = gateway.store.web_create(owner, project_id=project["id"])["id"]
    gateway_id = "web:" + conversation
    ordinary = app.request
    started = threading.Event()
    paused = threading.Event()
    resumed = threading.Event()
    event = {"process_epoch": app.process_epoch}
    goal = None
    contexts = []

    def report_goal(thread, status):
        nonlocal goal
        goal = {"threadId": thread, "objective": "Concluir o roteiro", "status": status,
                "updatedAt": (goal or {}).get("updatedAt", 0) + 1}
        gateway._app_event("thread/goal/updated", {"threadId": thread, "goal": goal}, event)
        return {"goal": goal}

    def complete_turn(thread, turn, text):
        gateway._app_event("item/completed", {"threadId": thread, "turnId": turn, "item": {
            "id": "final-" + turn, "type": "agentMessage", "phase": "final_answer", "text": text,
        }}, event)
        gateway._app_event("turn/completed", {"threadId": thread, "turn": {"id": turn, "status": "completed"}}, event)

    def request(method, params, **_kwargs):
        thread = params.get("threadId")
        if method in ("thread/start", "thread/resume"):
            contexts.append(params)
            return ordinary(method, params)
        if method == "thread/unsubscribe":
            return {"status": "notLoaded"}
        if method == "thread/goal/get":
            return {"goal": goal}
        if method == "thread/goal/set" and params["status"] == "paused":
            response = report_goal(thread, "paused")
            paused.set()
            return response
        if method == "thread/goal/set" and params["status"] == "active":
            response = report_goal(thread, "active")
            if len(contexts) == 1:
                gateway._app_event("turn/started", {"threadId": thread, "turn": {"id": "before"}}, event)
                started.set()
            else:
                gateway._app_event("turn/started", {"threadId": thread, "turn": {"id": "after"}}, event)
                active = gateway._goal_runs()[gateway_id].active
                assert active.workspace == updated
                workspace_roots = contexts[-1]["config"]["sandbox_workspace_write"]["writable_roots"]
                from onmyoji_daemon.web_conversations.outbound import _outbox

                outbox = _outbox(gateway, active)
                assert outbox.is_relative_to(Path(workspace_roots[1]))
                complete_turn(thread, "after", "Nova pasta aplicada")
                report_goal(thread, "complete")
                resumed.set()
            return response
        return ordinary(method, params)

    app.request = request
    assert gateway.web_goal_admit(owner, conversation, "start", "Concluir o roteiro", None, False)["pending"]
    assert started.wait(3)
    gateway.store.projects.update(owner, project["id"], revision=1, changes={"workspace": str(updated)})
    gateway.web_project_changed(project["id"])
    assert paused.wait(3)
    assert not resumed.is_set()
    if manual_stop:
        control = gateway.store.web_history(owner, conversation)["turn_control"]
        gateway.store.web_submit(owner, conversation, "f" * 16, "Somente esta mensagem")
        revision = stop(gateway, owner, conversation, control["token"])["queue_revision"]
        wait_idle(gateway)
        assert goal["status"] == "paused" and not resumed.is_set() and app.turns == 0
        resume_queue(gateway, owner, conversation, revision)
        wait_idle(gateway)
        assert [Path(params["cwd"]) for params in contexts] == [original, updated]
        assert goal["status"] == "paused" and goal["objective"] == "Concluir o roteiro"
        assert not resumed.is_set() and app.turns == 1
        assert gateway.store.web_history(owner, conversation)["messages"][-1]["text"] == "Resposta 1"
        return
    complete_turn(goal["threadId"], "before", "Primeira pasta concluída")
    assert resumed.wait(3)
    wait_idle(gateway)
    assert [Path(params["cwd"]) for params in contexts] == [original, updated]
    assert gateway.web_goal_error(conversation) is None
    assert gateway.store.web_history(owner, conversation)["messages"][-1]["text"] == "Nova pasta aplicada"


def test_web_skill_change_only_invalidates_the_current_epoch(web_gateway, monkeypatch):
    from onmyoji_daemon.web_conversations import skills

    gateway, app = web_gateway
    gateway.app_server = app
    invalidations = []
    monkeypatch.setattr(skills, "web_skill_catalog", lambda current: SimpleNamespace(invalidate=lambda: invalidations.append(current)))
    gateway._app_event("skills/changed", {}, {"process_epoch": "previous"})
    gateway._app_event("skills/changed", {}, None)
    gateway._app_event("skills/changed", {}, {"process_epoch": app.process_epoch})
    assert invalidations == [gateway]


def test_web_explicit_skill_changed_before_dispatch_preserves_retryable_draft(web_gateway, monkeypatch):
    from onmyoji_daemon.web_conversations import skills

    gateway, app = web_gateway
    owner = "5" * 64
    conversation = gateway.store.web_create(owner)["id"]
    message = gateway.store.web_submit(owner, conversation, "1" * 16, "$skill Selecione a entrada")
    with gateway.database_lock, gateway.database:
        gateway.database.execute("UPDATE inbox_items SET turn_context=? WHERE chat_id=?",
                                 (json.dumps({"web_skills": [{"name": "skill"}]}), "web:" + conversation))

    def changed(*args):
        raise CodexProtocolError("A skill mudou depois da seleção.", kind="not_sent")

    monkeypatch.setattr(skills, "selected_skill_inputs", changed)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    assert not app.turns
    failure = gateway.store.web_message(owner, conversation, message["id"])
    assert (failure["state"], failure["failure_code"], failure["text"]) == ("failed", "input_not_sent", message["text"])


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
    assert all(gateway.identity in params["developerInstructions"] for _, params in threads)
    assert all([tool["name"] for tool in params["dynamicTools"]] == ["web_gateway"]
               for method, params in threads if method == "thread/start")
    assert "dynamicTools" not in threads[1][1]
    assert all("[TELEGRAM — CONTRATO DE CANAL]" not in params["developerInstructions"] for _, params in threads)
    assert all(all(fragment in params["developerInstructions"] for fragment in (
        "comentários públicos", "justificativa breve", "descoberta útil", "português do Brasil",
    )) for _, params in threads)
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


@pytest.fixture
def web_steering(web_gateway, monkeypatch):
    gateway, app = web_gateway
    gateway.app_server = app
    monkeypatch.setattr(gateway, "capabilities", SimpleNamespace(
        supports=lambda feature: feature == "steering", input_supported=lambda kind: kind == "text",
    ))
    owner = "e" * 64
    conversation = gateway.store.web_create(owner, "Com correção")["id"]
    app.hold_turn = True
    first = gateway.store.web_submit(owner, conversation, "1" * 16, "Pedido inicial")
    gateway._wake_worker("web:" + conversation)
    with gateway.workers_changed:
        assert gateway.workers_changed.wait_for(lambda: gateway.web_steering_available(conversation), timeout=2)
    return gateway, app, owner, conversation, first


def steer_operation(gateway):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with gateway.database_lock:
            row = gateway.database.execute("""SELECT state,inbox_id FROM input_operations
                WHERE method='turn/steer' AND state!='dispatching'""").fetchone()
        if row:
            return row
        time.sleep(0.01)
    pytest.fail("O Gateway não registrou o resultado do direcionamento Web.")


def finish_held_web_turn(gateway, app):
    app.hold_turn = False
    gateway._app_event("turn/completed", {"threadId": "thread-1", "turn": {
        "id": "turn-1", "status": "completed", "items": [{"type": "agentMessage", "text": "Resultado do primeiro turno"}],
    }}, {"process_epoch": app.process_epoch})
    wait_idle(gateway)


@pytest.mark.parametrize("claimed", [False, True])
def test_stop_keeps_an_unsent_correction_in_the_queue(web_steering, claimed):
    gateway, app, owner, conversation, _ = web_steering
    destination = "web:" + conversation
    store = gateway.store
    with store.lock:
        correction = store.web_submit(owner, conversation, "2" * 16, "Verificar também a data")
        store.web.queue_action(owner, conversation, correction["id"], "steer", revision=correction["queue_revision"])
        item = store.next_web_steer_input(destination, 0)
        token = store.web_history(owner, conversation)["turn_control"]["token"]
        if claimed:
            operation = store.claim_web_steer(item, destination, 0, token, "thread-1", "turn-1", app.process_epoch)
            assert operation
        revision = stop(gateway, owner, conversation, token)["queue_revision"]
    wait_idle(gateway)
    if claimed:
        store.operation_result(operation, "not_sent")
    message = store.web_history(owner, conversation)["queued_message"]
    assert message["text"] == correction["text"] and "queue_revision" in message
    with pytest.raises(WebConversationError) as error:
        store.web.queue_action(owner, conversation, message["id"], "steer", revision=message["queue_revision"])
    assert error.value.code == "steer_unavailable"
    app.hold_turn = False
    resume_queue(gateway, owner, conversation, revision)
    wait_idle(gateway)
    assert [params["input"][0]["text"] for method, params in app.calls if method == "turn/start"] == [
        "Pedido inicial", "Verificar também a data"]
    assert all(method != "turn/steer" for method, _ in app.calls)


def test_web_steers_explicit_input_past_the_ordinary_queue(web_steering, monkeypatch):
    gateway, app, owner, conversation, first = web_steering
    # Instalações anteriores podem ter vários envios pendentes separados.
    monkeypatch.setattr(gateway.store.web, "_append_to_queue", lambda *_arguments: None)
    ordinary = gateway.store.web_submit(owner, conversation, "2" * 16, "Aguardar outro turno")
    correction = gateway.store.web_submit(owner, conversation, "3" * 16, "Aplicar esta correção")
    assert gateway.store.next_input("web:" + conversation, 0)["text"] == ordinary["text"]
    assert not any(method == "turn/steer" for method, _ in app.calls)
    with gateway.store.lock, gateway.store.db:
        gateway.store.db.execute("UPDATE web_conversations SET show_activity=1 WHERE id=?", (conversation,))
    execution = gateway.store.db.execute("SELECT execution_id FROM inbox_items WHERE id=(SELECT inbox_id FROM web_messages WHERE id=?)", (first["id"],)).fetchone()[0]
    assert gateway.store.web_record_activity(execution, "before-steer", kind="commentary", text="Antes da correção")
    gateway.store.web.queue_action(owner, conversation, correction["id"], "steer", revision=correction["queue_revision"],
                                   steering_available=gateway.web_steering_available)
    gateway._wake_worker("web:" + conversation)
    state, inbox = steer_operation(gateway)
    assert state == "accepted"
    assert gateway.store.web_record_activity(execution, "after-steer", kind="commentary", text="Depois da correção")
    original = gateway.store.web.message(owner, conversation, first["id"], export_activity=True)
    directed = gateway.store.web.message(owner, conversation, correction["id"], export_activity=True)
    assert [item["text"] for item in original["activity"]] == ["Antes da correção"]
    assert [item["text"] for item in directed["activity"]] == ["Depois da correção"]
    assert directed["activity_start"] == original["activity"][-1]["id"]
    assert [params for method, params in app.calls if method == "turn/steer"] == [{
        "threadId": "thread-1", "expectedTurnId": "turn-1", "clientUserMessageId": inbox,
        "input": [{"type": "text", "text": correction["text"]}],
    }]
    assert gateway.store.web_message(owner, conversation, ordinary["id"])["state"] == "pending"
    finish_held_web_turn(gateway, app)

    messages = gateway.store.web_history(owner, conversation)["messages"]
    assert next(message for message in messages if message["id"] == correction["id"])["state"] == "completed"
    replies = [message for message in messages if message["role"] == "assistant"]
    assert [(message["in_reply_to"], message["text"]) for message in replies] == [
        (first["id"], "Resultado do primeiro turno"), (ordinary["id"], "Resposta 2"),
    ]
    gateway.store.purge(time.time() + 8 * 86400)
    original = gateway.store.web.message(owner, conversation, first["id"], export_activity=True)
    directed = gateway.store.web.message(owner, conversation, correction["id"], export_activity=True)
    assert [item["text"] for item in original["activity"]] == ["Antes da correção"]
    assert [item["text"] for item in directed["activity"]] == ["Depois da correção"]


@pytest.mark.parametrize("transport", ["rejected", "not_sent", "uncertain"])
def test_web_steering_falls_back_only_after_a_definite_refusal(web_steering, transport):
    gateway, app, owner, conversation, _ = web_steering
    app.steer_error = CodexProtocolError("Falha de teste no direcionamento", kind=transport)
    correction = gateway.store.web_submit(owner, conversation, "2" * 16, "Correção com falha simulada")
    promoted = gateway.store.web.queue_action(owner, conversation, correction["id"], "steer", revision=correction["queue_revision"])
    gateway._wake_worker("web:" + conversation)
    state, inbox = steer_operation(gateway)
    assert state == transport
    updated = gateway.store.web_message(owner, conversation, correction["id"])
    if transport == "uncertain":
        assert updated["state"] == "uncertain" and "queue_revision" not in updated
    else:
        assert updated["state"] == "pending" and updated["queue_revision"] > promoted["updated_at"]
        pending = gateway.store.next_input("web:" + conversation, 0)
        assert (pending["id"], pending["route"]) == (inbox, "queue")
    finish_held_web_turn(gateway, app)
    strategies = [method for method, params in app.calls if params.get("clientUserMessageId") == inbox]
    assert strategies == (["turn/steer"] if transport == "uncertain" else ["turn/steer", "turn/start"])


def test_web_steering_claim_rejects_a_stale_selected_revision(web_steering):
    gateway, app, owner, conversation, _ = web_steering
    scope = "web:" + conversation
    with gateway.database_lock:
        correction = gateway.store.web_submit(owner, conversation, "2" * 16, "Aguardar autorização")
        gateway.store.web.queue_action(owner, conversation, correction["id"], "steer", revision=correction["queue_revision"])
        snapshot = gateway.store.next_web_steer_input(scope, 0)
        with gateway.database:
            gateway.database.execute("UPDATE web_messages SET updated_at=updated_at+1 WHERE id=?", (correction["id"],))
        gateway._steer_input(gateway._slots[scope], snapshot)
        assert not any(method == "turn/steer" for method, _ in app.calls)
        assert gateway.store.next_web_steer_input(scope, 0)["queue_revision"] > snapshot["queue_revision"]
        with gateway.database:
            gateway.database.execute("UPDATE inbox_items SET route='queue' WHERE id=?", (snapshot["id"],))
    finish_held_web_turn(gateway, app)


def test_web_steering_leaves_changed_execution_preferences_for_the_next_turn(web_steering):
    gateway, app, owner, conversation, _ = web_steering
    scope = "web:" + conversation
    options = _ExecutionOptions(gateway)
    record = gateway.store.web_history(owner, conversation)["conversation"]
    options.resolve_for(lambda resolve: gateway.store.web_update_preferences(
        owner, conversation, revision=record["revision"], model="alternate", reasoning_effort="high", resolve_options=resolve,
    ))
    with gateway.database_lock:
        correction = options.resolve_for(lambda resolve: gateway.store.web_submit(
            owner, conversation, "2" * 16, "Usar o novo modelo", resolve_options=resolve,
        ))
        gateway.store.web.queue_action(owner, conversation, correction["id"], "steer", revision=correction["queue_revision"])
        gateway._steer_input(gateway._slots[scope], gateway.store.next_web_steer_input(scope, 0))
        assert gateway.store.next_input(scope, 0)["route"] == "queue"
    finish_held_web_turn(gateway, app)
    assert [(method, params["model"]) for method, params in app.calls if method.startswith("turn/")] == [
        ("turn/start", "probe"), ("turn/start", "alternate"),
    ]


def test_web_steering_late_ack_keeps_the_original_reply(web_steering):
    gateway, app, owner, conversation, first = web_steering
    app.steer_error = CodexProtocolError("Confirmação perdida", kind="uncertain")
    correction = gateway.store.web_submit(owner, conversation, "2" * 16, "Correção sem ACK imediato")
    gateway.store.web.queue_action(owner, conversation, correction["id"], "steer", revision=correction["queue_revision"])
    gateway._wake_worker("web:" + conversation)
    assert steer_operation(gateway)[0] == "uncertain"
    rpc_id = str(app.request_sequence)
    finish_held_web_turn(gateway, app)
    assert gateway.store.web_message(owner, conversation, correction["id"])["state"] == "uncertain"
    gateway._app_event("transport/late_response", {"id": rpc_id, "result": {"turnId": "turn-1"}},
                       {"process_epoch": app.process_epoch, "transport_generated": True})
    wait_idle(gateway)
    assert gateway.store.web_message(owner, conversation, correction["id"])["state"] == "completed"
    history = gateway.store.web_history(owner, conversation)["messages"]
    response, = [message for message in history if message["role"] == "assistant"]
    assert response["in_reply_to"] == first["id"] and response["text"] == "Resultado do primeiro turno"
    assert [method for method, _ in app.calls if method.startswith("turn/")] == ["turn/start", "turn/steer"]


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


@pytest.mark.parametrize("silent", [False, True])
def test_web_planning_switches_native_mode_and_persists_the_proposed_plan(web_gateway, silent):
    gateway, app = web_gateway
    gateway.app_server = app
    owner = "a" * 64
    conversation = gateway.store.web_create(owner, defaults=("probe", "medium", None))["id"]
    plan = "## Roteiro\n\n1. Conferir a interface."
    mode = None
    request = app.request

    def native_request(method, params, *, timeout=45, process_epoch=None):
        nonlocal mode
        if method == "collaborationMode/list":
            assert process_epoch == app.process_epoch
            app.calls.append((method, params))
            return {"data": [{"mode": "default"}, {"mode": "plan"}]}
        if method == "thread/resume":
            return {**request(method, params), "collaborationMode": {"mode": mode}}
        if method == "turn/start":
            mode = params.get("collaborationMode", {}).get("mode")
            app.final_response = json.dumps({"version": 1, "blocks": [
                {"type": "text", "text": "Plano pronto." if mode == "plan" else "Implementação"},
            ]})
        return request(method, params, timeout)

    def plan_before_completion(context, event):
        if mode == "plan":
            gateway._app_event("item/completed", {**context, "item": {
                "type": "plan", "id": "plan-1", "text": plan,
            }}, event)
            if silent:
                active = gateway.app_turns[context["threadId"]]
                active.silent_completion = True
                with gateway.database_lock, gateway.database:
                    gateway.database.execute("UPDATE execution_turns SET silent_completion=1 WHERE execution_id=?",
                                             (active.execution_id,))

    app.request = native_request
    app.before_completion = plan_before_completion
    gateway.store.web_submit(owner, conversation, "1" * 16, "Planejar", planning=True)
    gateway.store.web_submit(owner, conversation, "2" * 16, "Implementar")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    first, second = [params for method, params in app.calls if method == "turn/start"]
    settings = {"model": "probe", "reasoning_effort": "medium", "developer_instructions": None}
    assert first["collaborationMode"] == {"mode": "plan", "settings": settings}
    assert second["collaborationMode"] == {"mode": "default", "settings": settings}
    assert first["threadId"] == second["threadId"]
    assert first["outputSchema"] == second["outputSchema"]
    assert gateway.web_planning_available() is True
    assert sum(method == "collaborationMode/list" for method, _ in app.calls) == 1
    _, proposed, _, implementation = gateway.store.web_history(owner, conversation)["messages"]
    expected = [("markdown", plan)]
    if not silent:
        expected.append(("text", "Plano pronto."))
    assert [(block["type"], block["text"]) for block in proposed["blocks"]] == expected
    assert implementation["text"] == "Implementação"


def test_web_planning_does_not_start_a_normal_turn_when_runtime_lacks_the_mode(web_gateway):
    gateway, app = web_gateway
    gateway.app_server = app
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]

    def unsupported(method, params, **kwargs):
        app.calls.append((method, params))
        raise CodexProtocolError("Método ausente", kind="rejected", rpc_code=-32601)

    app.request = unsupported
    public = gateway.store.web_submit(owner, conversation, "1" * 16, "Planejar", planning=True)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    failed = gateway.store.web_message(owner, conversation, public["id"])
    assert failed["state"] == "failed"
    assert failed["failure_code"] == "planning_unavailable"
    assert gateway.web_planning_available() is False
    assert [method for method, _ in app.calls] == ["collaborationMode/list"]


def test_web_planning_discovery_does_not_block_http_and_revalidates_new_epochs(web_gateway, monkeypatch):
    gateway, app = web_gateway
    gateway.app_server = app
    initial_epoch = app.process_epoch
    request_started, release_request = threading.Event(), threading.Event()
    probe_done = threading.Event()
    probe = gateway._probe_web_planning_async

    def observed_probe():
        try:
            probe()
        finally:
            probe_done.set()

    def collaboration_presets(method, params, *, timeout, process_epoch):
        assert method == "collaborationMode/list"
        app.calls.append((method, process_epoch))
        request_started.set()
        assert release_request.wait(3)
        presets = [{"mode": "plan"}]
        if process_epoch == initial_epoch:
            presets.append({"mode": "default"})
        return {"data": presets}

    app.request = collaboration_presets
    monkeypatch.setattr(gateway, "_probe_web_planning_async", observed_probe)
    try:
        assert gateway.web_planning_available() is False
        assert request_started.wait(3)
        assert gateway.web_planning_available() is False
        assert app.calls == [("collaborationMode/list", initial_epoch)]
    finally:
        release_request.set()
    assert probe_done.wait(3)
    assert gateway.web_planning_available() is True

    probe_done.clear()
    app.process_epoch = "runtime-updated"
    assert gateway.web_planning_available() is False
    assert probe_done.wait(3)
    assert gateway.web_planning_available() is False
    assert app.calls == [("collaborationMode/list", initial_epoch), ("collaborationMode/list", app.process_epoch)]


@pytest.mark.parametrize("silent", [False, True])
def test_web_recovers_native_plan_without_a_final_agent_message(web_gateway, silent):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    internal = "web:" + conversation
    gateway.store.web_submit(owner, conversation, "1" * 16, "Planejar", planning=True)
    item = gateway.store.next_input(internal, 0)
    execution = gateway.store.reserve(internal, 0, item["id"], 3)
    gateway.store.bind(execution, app.process_epoch, "thread-plan", "plan-turn")
    operation = gateway.store.operation(item["id"], execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    with gateway.database:
        gateway.database.execute("UPDATE execution_turns SET response_schema=1,silent_completion=? WHERE execution_id=?",
                                 (silent, execution))
    gateway.store.recover()

    plan = "## Plano recuperado\n\n1. Validar o fluxo."
    app.history = [{"id": "plan-turn", "status": "completed", "items": [
        {"type": "plan", "id": "plan-item", "text": plan},
    ]}]
    gateway._reconcile_conversation(internal)
    gateway._reconcile_conversation(internal)
    wait_idle(gateway)

    assert [method for method, _ in app.calls] == ["thread/read"]
    user, assistant = gateway.store.web_history(owner, conversation)["messages"]
    assert user["state"] == "completed"
    block, = assistant["blocks"]
    assert (block["type"], block["text"]) == ("markdown", plan)


def test_web_uses_the_output_schema_and_stores_a_single_final_composition(web_gateway):
    from jsonschema import validate

    gateway, app = web_gateway
    owner = "d" * 64
    conversation = gateway.store.web_create(owner)["id"]
    response = {"version": 1, "blocks": [
        {"type": "markdown", "text": "**Resultado**"},
        {"type": "file", "source": "outbox", "reference": "resultado.txt", "caption": ""},
        {"type": "image", "source": "outbox", "reference": "ausente.png", "caption": "Imagem opcional"},
    ]}
    app.final_response = json.dumps(response)

    def prepare(_params, _event):
        active = next(iter(gateway.app_turns.values()))
        directory = web_execution_staging(gateway.settings.project, active.execution_id) / "outbox"
        directory.mkdir(parents=True)
        (directory / "resultado.txt").write_text("dados", encoding="utf-8")

    app.before_completion = prepare
    request = gateway.store.web_submit(owner, conversation, "u" * 16, "Gere o relatório")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    params = next(values for method, values in app.calls if method == "turn/start")
    validate(instance=response, schema=params["outputSchema"])
    history = gateway.store.web_history(owner, conversation)["messages"]
    initial, message = history
    assert initial["id"] == request["id"] and initial["state"] == "completed"
    assert message["in_reply_to"] == initial["id"]
    assert [block["type"] for block in message["blocks"]] == ["markdown", "file", "notice"]
    assert message["attachments"][0]["id"] == message["blocks"][1]["attachment_id"]
    assert "Imagem opcional" in message["blocks"][2]["text"]
    assert gateway.store.web.attachments.get(owner, conversation, message["attachments"][0]["id"])["name"] == "resultado.txt"


@pytest.mark.parametrize("mode", ["audio", "radio"])
def test_radio_preserves_the_full_prompt_and_narrates_text_even_with_original_audio(web_gateway, mode):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    message = "Explique a gravação em detalhes."
    explanation = "Amostra de áudio. " * 230 + "Conclusão da análise."
    app.final_response = json.dumps({"version": 1, "blocks": [
        {"type": "markdown", "text": explanation},
        {"type": "audio", "source": "outbox", "reference": "amostra.wav", "caption": "Amostra"},
    ]})

    def prepare(_params, _event):
        active = next(iter(gateway.app_turns.values()))
        directory = web_execution_staging(gateway.settings.project, active.execution_id) / "outbox"
        directory.mkdir(parents=True)
        with wave.open(str(directory / "amostra.wav"), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", ""))
            stream.writeframes(bytes(256))

    app.before_completion = prepare
    receipt = gateway.store.web_submit(owner, conversation, "r" * 16, message, reply_mode=mode)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    inputs = next(values["input"] for method, values in app.calls if method == "turn/start")
    original, reply = gateway.store.web_history(owner, conversation)["messages"]
    assert original["reply_mode"] == mode
    assert reply["in_reply_to"] == receipt["id"] and reply["blocks"][0]["text"] == explanation
    assert reply["blocks"][1]["type"] == "audio" and reply["attachments"][0]["name"] == "amostra.wav"
    if mode == "radio":
        assert inputs == [{"type": "text", "text": message}]
        assert reply["reply_mode"] == "radio" and reply["voice_state"] == "pending"
        with gateway.database:
            gateway.database.execute("UPDATE inbox_items SET turn_context='{}' WHERE state='done'")
        assert gateway.store.web_message(owner, conversation, receipt["id"])["reply_mode"] == "radio"
        assert gateway.store.web_message(owner, conversation, reply["id"])["reply_mode"] == "radio"
    else:
        assert "resposta em áudio" in inputs[-1]["text"]
        assert "voice_state" not in reply


@pytest.mark.parametrize("mode", ["text", "radio"])
def test_web_recovers_composed_response_once_and_validates_block_replies(web_gateway, monkeypatch, mode):
    gateway, app = web_gateway
    owner = "e" * 64
    conversation = gateway.store.web_create(owner)["id"]
    destination = "web:" + conversation
    app.withhold_start = True
    gateway.store.web_submit(owner, conversation, "b" * 16, "Pergunte algo", reply_mode=mode)
    gateway._wake_worker(destination)
    wait_idle(gateway)
    operation, execution = gateway.database.execute("SELECT operation_id,execution_id FROM input_operations").fetchone()
    params = next(values for method, values in app.calls if method == "turn/start")
    gateway.store.bind(execution, app.process_epoch, params["threadId"], "recovered")
    gateway.store.operation_result(operation, "accepted", "test_ack")
    question = {"type": "question", "question": "Qual opção?", "multiple": False, "free_text": True,
                "options": [{"id": "one", "label": "Uma"}, {"id": "two", "label": "Duas"}]}
    raw = json.dumps({"version": 1, "blocks": [question]})
    app.history = [{"id": "recovered", "status": "completed", "items": [
        {"type": "agentMessage", "phase": "final_answer", "id": "final", "text": raw}]}]
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    gateway._reconcile_conversation(destination)
    gateway._reconcile_conversation(destination)
    assistant, = [item for item in gateway.store.web_history(owner, conversation)["messages"] if item["role"] == "assistant"]
    if mode == "radio":
        assert assistant["reply_mode"] == "radio" and assistant["voice_state"] == "pending"
    block, = assistant["blocks"]
    interaction = {"message_id": assistant["id"], "block_id": block["id"],
                   "value": {"selected": ["one", "two"], "text": ""}}
    with pytest.raises(WebConversationError, match="Escolha uma opção"):
        gateway.store.web_submit(owner, conversation, "r" * 16, "", block_reply=interaction)
    interaction["value"] = {"selected": ["two"], "text": ""}
    answer = gateway.store.web_submit(owner, conversation, "r" * 16, "", block_reply=interaction, reply_mode=mode)
    assert answer["text"].endswith("- Duas")
    assert answer.get("reply_mode", "text") == mode
    assert gateway.store.web_submit(owner, conversation, "r" * 16, "", block_reply=interaction, reply_mode=mode)["id"] == answer["id"]
    with pytest.raises(WebConversationError, match="já foi respondido"):
        gateway.store.web_submit(owner, conversation, "s" * 16, "", block_reply=interaction)
    assert sum(method == "turn/start" for method, _ in app.calls) == 1


@pytest.mark.parametrize("protocol_error,expected", [
    ({"codexErrorInfo": "usageLimitExceeded", "message": "Your workspace is out of credits. Add credits to continue."},
     "credits_exhausted"),
    ({"codexErrorInfo": "usageLimitExceeded", "message": "Your workspace is out of credits. private detail"},
     "usage_limit_exceeded"),
    ({"codexErrorInfo": "rateLimitExceeded", "message": "private detail"}, "rate_limit_exceeded"),
    ({"codexErrorInfo": "apiKeySpendLimitExceeded", "message": "private detail"}, "spend_limit_exceeded"),
    ({"codexErrorInfo": "organizationSpendLimitExceeded", "message": "private detail"}, "spend_limit_exceeded"),
    ({"codexErrorInfo": "projectSpendLimitExceeded", "message": "private detail"}, "spend_limit_exceeded"),
    ({"codexErrorInfo": "serverOverloaded", "message": "private detail"}, "server_overloaded"),
    ({"codexErrorInfo": "contextWindowExceeded", "message": "private detail"}, "context_window_exceeded"),
    ({"codexErrorInfo": "sessionBudgetExceeded", "message": "private detail"}, "session_budget_exceeded"),
    ({"message": "Your workspace is out of credits. private detail"}, "turn_failed"),
    ({"codexErrorInfo": {"httpConnectionFailed": {"httpStatusCode": 503}}, "message": "private detail"}, "turn_failed"),
])
def test_web_publishes_only_recognized_terminal_failure_codes(web_gateway, protocol_error, expected):
    gateway, app = web_gateway
    app.terminal_error = protocol_error
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    message = gateway.store.web_submit(owner, conversation, "1" * 16, "Preserve minha mensagem")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    history = gateway.store.web_history(owner, conversation)["messages"]
    assert len(history) == 1
    assert history[0]["id"] == message["id"]
    assert (history[0]["state"], history[0]["failure_code"], history[0]["text"]) == ("failed", expected, message["text"])
    assert "private detail" not in str(history[0])


@pytest.mark.parametrize("trigger,code", [("timeout", "turn_timed_out"), ("shutdown", "gateway_stopped")])
@pytest.mark.parametrize("diagnostic_available", [True, False])
def test_web_reports_confirmed_interruption_requested_by_gateway(web_gateway, monkeypatch, trigger, code, diagnostic_available):
    gateway, app = web_gateway
    app.hold_turn = True
    if not diagnostic_available:
        def unavailable(*_args):
            raise sqlite3.OperationalError("private diagnostic")

        monkeypatch.setattr(gateway.store, "record_web_interrupt", unavailable)
    if trigger == "timeout":
        monkeypatch.setattr(gateway, "settings", replace(gateway.settings, turn_timeout=0.01))
    else:
        gateway.app_server = app
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Interrompa depois de iniciar")
    gateway._wake_worker("web:" + conversation)
    if trigger == "shutdown":
        def started():
            with gateway.database_lock:
                return gateway.database.execute("SELECT 1 FROM execution_turns WHERE turn_id='turn-1'").fetchone()

        with gateway.workers_changed:
            assert gateway.workers_changed.wait_for(started, timeout=3)
        gateway._shutdown_execution()
    wait_idle(gateway)

    assert [method for method, _ in app.calls] == ["thread/start", "turn/start", "turn/interrupt"]
    message = gateway.store.web_message(owner, conversation, public["id"])
    assert (message["state"], message["failure_code"]) == ("failed", code if diagnostic_available else "turn_interrupted")
    if not diagnostic_available:
        status = (gateway.settings.state_dir / "gateway-status.json").read_text(encoding="utf-8")
        diagnostic, = [entry for entry in json.loads(status)["diagnostics"]
                       if entry["event"] == "web.interrupt_diagnosis_unavailable"]
        assert diagnostic["code"] == "OperationalError"
        assert "private diagnostic" not in status


@pytest.mark.parametrize("interruption,history_code", [(None, "gateway_stopped"), ("turn_timed_out", "turn_timed_out")])
def test_web_interruption_diagnosis_requires_terminal_confirmation(web_gateway, interruption, history_code):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Aguarde a confirmação")
    internal = "web:" + conversation
    inbox = gateway.store.next_input(internal, 0)
    execution = gateway.store.reserve(internal, 0, inbox["id"], 3)
    gateway.store.bind(execution, app.process_epoch, "known-thread", "known-turn")
    operation = gateway.store.operation(inbox["id"], execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    if interruption:
        gateway.store.record_web_interrupt(execution, interruption)
        gateway.store.record_web_interrupt(execution, "gateway_stopped")
    gateway.store.recover()
    message = gateway.store.web_message(owner, conversation, public["id"])
    assert (message["state"], message["failure_code"]) == ("uncertain", "outcome_unknown")

    app.history = [{"id": "known-turn", "status": "interrupted"}]
    gateway._reconcile_conversation(internal)
    wait_idle(gateway)
    message = gateway.store.web_message(owner, conversation, public["id"])
    assert (message["state"], message["failure_code"]) == ("failed", history_code)


@pytest.mark.parametrize("shutdown_confirmed", [True, False])
@pytest.mark.parametrize("history_status", ["completed", "failed", "interrupted", "abandoned", "inProgress", None])
def test_web_resume_reuses_original_message_and_checks_the_old_turn(web_gateway, shutdown_confirmed, history_status):
    """Uma retomada só gera trabalho após consultar o turno original e consome o aviso uma vez."""
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    message = gateway.store.web_submit(owner, conversation, "a" * 16, "Verifique o lançamento")
    address = "web:" + conversation
    inbox = gateway.store.next_input(address, 0)["id"]
    execution = gateway.store.reserve(address, 0, inbox, 30)
    gateway._bind_web_thread(address, 0, "original-thread", "fixture:web-input-v6")
    gateway.store.bind(execution, "previous-process", "original-thread", "old-turn")
    operation = gateway.store.operation(inbox, execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    if shutdown_confirmed:
        gateway.store.record_web_interrupt(execution, "gateway_stopped")
        gateway.store.save_terminal_output(execution, "interrupted", None, "interruption", "text", False)
    else:
        gateway.store.recover()
    notice = gateway.store.web_message(owner, conversation, message["id"])
    assert notice["resume_token"] == execution
    if history_status is not None:
        app.history = [{"id": "old-turn", "status": "inProgress" if history_status == "abandoned" else history_status, "items": [
            {"type": "agentMessage", "phase": "commentary", "text": "Resposta parcial"},
            {"id": "final", "type": "agentMessage", "phase": "final_answer", "text": "Resposta recuperada"},
        ]}]
    if history_status == "abandoned":
        app.thread_status = {"type": "notLoaded"}

    if history_status in {"inProgress", None}:
        with pytest.raises(WebConversationError) as failure:
            gateway.resume_web_turn(owner, conversation, message["id"], notice["resume_token"])
        assert failure.value.code == ("resume_in_progress" if history_status else "resume_history_unavailable")
        assert [method for method, _ in app.calls] == ["thread/read"]
        assert gateway.store.web_message(owner, conversation, message["id"])["resume_token"] == execution
        return

    gateway.resume_web_turn(owner, conversation, message["id"], notice["resume_token"])
    gateway.resume_web_turn(owner, conversation, message["id"], notice["resume_token"])
    wait_idle(gateway)
    history = gateway.store.web_history(owner, conversation)["messages"]
    prompt, reply = history
    assert (prompt["id"], prompt["text"], prompt["sequence"], prompt["state"]) == (
        message["id"], "Verifique o lançamento", notice["sequence"], "completed",
    )
    assert reply["in_reply_to"] == message["id"]
    assert "resume_token" not in prompt
    assert app.calls[0][0] == "thread/read"
    if history_status == "completed":
        assert reply["text"] == "Resposta recuperada"
        assert len(app.calls) == 1
    else:
        assert reply["text"] == "Resposta 1"
        assert [method for method, _ in app.calls] == ["thread/read", "thread/resume", "turn/start"]
        request = app.calls[-1][1]
        assert request["threadId"] == "original-thread"
        assert "clientUserMessageId" not in request
        assert request["input"] == []


def test_web_recovers_usage_limit_failure_with_accepted_start(web_gateway):
    gateway, app = web_gateway
    owner = "b" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Verifique a entrada")
    internal = "web:" + conversation
    gateway._bind_web_thread(internal, 0, "known-thread", "fixture:web-input-v6")
    inbox = gateway.store.next_input(internal, 0)
    execution = gateway.store.reserve(internal, 0, inbox["id"], 3)
    gateway.store.bind(execution, app.process_epoch, "known-thread", "known-turn")
    operation = gateway.store.operation(inbox["id"], execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    gateway.store.recover()
    app.history = [{"id": "known-turn", "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}}]

    gateway._reconcile_conversation(internal)
    wait_idle(gateway)

    assert [method for method, _ in app.calls] == ["thread/read"]
    message = gateway.store.web_message(owner, conversation, public["id"])
    assert (message["state"], message["failure_code"]) == ("failed", "usage_limit_exceeded")
    assert message["resume_token"] == execution

    gateway.resume_web_turn(owner, conversation, public["id"], execution)
    wait_idle(gateway)
    assert [method for method, _ in app.calls] == ["thread/read", "thread/read", "thread/resume", "turn/start"]
    assert app.calls[-1][1]["input"] == []
    prompt, reply = gateway.store.web_history(owner, conversation)["messages"]
    assert (prompt["id"], prompt["state"], reply["in_reply_to"]) == (public["id"], "completed", public["id"])


@pytest.mark.parametrize("newer_turn", [False, True])
def test_web_retry_resumes_empty_result_only_while_it_is_the_last_turn(web_gateway, newer_turn):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Pedido com resposta vazia")
    internal = "web:" + conversation
    inbox = gateway.store.next_input(internal, 0)["id"]
    execution = gateway.store.reserve(internal, 0, inbox, 30)
    gateway._bind_web_thread(internal, 0, "original-thread", "fixture:web-input-v6")
    gateway.store.bind(execution, app.process_epoch, "original-thread", "old-turn")
    gateway.store.operation_result(gateway.store.operation(inbox, execution, "turn/start", None), "accepted")
    gateway.store.save_terminal_output(execution, "completed", None, "empty", "text", False)
    message = gateway.store.web_message(owner, conversation, public["id"])
    assert (message["failure_code"], message["resume_token"]) == ("empty_result", execution)
    app.history = [{"id": "old-turn", "status": "completed", "items": []}]
    if newer_turn:
        app.history.append({"id": "new-turn", "status": "completed", "items": []})
        with pytest.raises(WebConversationError) as error:
            gateway.resume_web_turn(owner, conversation, public["id"], execution)
        assert error.value.code == "resume_superseded"
        assert [method for method, _ in app.calls] == ["thread/read"]
        return

    gateway.resume_web_turn(owner, conversation, public["id"], execution)
    wait_idle(gateway)
    assert [method for method, _ in app.calls] == ["thread/read", "thread/resume", "turn/start"]
    assert app.calls[-1][1]["input"] == []
    assert gateway.store.web_message(owner, conversation, public["id"])["state"] == "completed"


@pytest.mark.parametrize("kind", ["not_sent", "rejected", None])
def test_web_retries_unprocessed_input_with_same_message(web_gateway, kind):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Pedido original", reply_mode="audio")
    internal = "web:" + conversation
    inbox = gateway.store.next_input(internal, 0)["id"]
    execution = gateway.store.reserve(internal, 0, inbox, 30)
    if kind:
        gateway.store.operation_result(gateway.store.operation(inbox, execution, "turn/start", None), kind)
    gateway.store.fail_input(inbox, "preparation_failed")
    gateway.store.terminal(execution, "not_started")
    notice = gateway.store.web_message(owner, conversation, public["id"])
    assert (notice["failure_code"], notice["resume_token"]) == ("input_not_sent", execution)

    gateway.resume_web_turn(owner, conversation, public["id"], execution)
    gateway.resume_web_turn(owner, conversation, public["id"], execution)
    wait_idle(gateway)
    assert [method for method, _ in app.calls] == ["thread/start", "turn/start"]
    start = app.calls[-1][1]
    assert start["clientUserMessageId"] == inbox
    assert start["input"][0] == {"type": "text", "text": "Pedido original"}
    assert "resposta em áudio" in start["input"][-1]["text"]
    prompt, reply = gateway.store.web_history(owner, conversation)["messages"]
    assert (prompt["id"], prompt["client_message_id"], reply["in_reply_to"]) == (public["id"], "a" * 16, public["id"])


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
    with pytest.raises(WebConversationError, match="não confirmou o desfecho"):
        gateway.resume_web_turn(owner, conversation, public["id"], repeated["resume_token"])
    assert [method for method, _ in app.calls] == ["thread/start", "turn/start", "thread/read"]


def test_web_catalog_uses_all_visible_models_and_compatible_efforts(web_gateway):
    gateway, app = web_gateway
    service = _ExecutionOptions(gateway)
    options = service.public()
    assert options == {
        "editable": True, "available": True,
        "defaults": {"model": "probe", "reasoning_effort": "medium", "service_tier": ""},
        "models": [
            {"id": "probe", "reasoning_efforts": ("medium",), "default_reasoning_effort": "medium",
             "service_tiers": [{"id": "fast", "label": "Fast"}]},
            {"id": "alternate", "reasoning_efforts": ("low", "high"), "default_reasoning_effort": "high",
             "service_tiers": [{"id": "fast", "label": "Fast"}]},
            {"id": "no-effort", "reasoning_efforts": (), "default_reasoning_effort": "", "service_tiers": []},
        ],
    }
    assert app.calls == [("model/list", {"limit": 100, "includeHidden": False}),
                         ("model/list", {"limit": 100, "includeHidden": False, "cursor": "next-page"})]
    assert service.resolve_for(lambda resolve: resolve("alternate", None)) == ("alternate", "high")
    assert service.resolve_for(lambda resolve: resolve("no-effort", None)) == ("no-effort", "")
    for model, effort in (("alternate", "medium"), ("hidden-model", None), ("no-effort", "high")):
        with pytest.raises(WebConversationError) as unavailable:
            service.resolve_for(lambda resolve: resolve(model, effort))
        assert unavailable.value.code == "invalid_execution_preferences"
    assert len(app.calls) == 2


@pytest.mark.parametrize("cache", ["cold", "expired", "invalidated"])
def test_web_submission_waits_for_a_shared_catalogue_refresh(web_gateway, monkeypatch, cache):
    gateway, _ = web_gateway
    service = _ExecutionOptions(gateway)
    owner = "b" * 64
    conversation = gateway.store.web_create(owner)["id"]
    service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
        owner, conversation, revision=1, model="alternate", resolve_options=resolve,
    ))
    if cache == "cold":
        service = _ExecutionOptions(gateway)
    elif cache == "expired":
        service.catalogue = {"probe": (("medium",), "medium", [])}
        service.expires = 0
    else:
        service.invalidate()
    release, started, sent = threading.Event(), threading.Event(), threading.Event()
    reads = []
    receipts = []

    def catalogue(*, timeout):
        reads.append(timeout)
        started.set()
        assert release.wait(5)
        return {"alternate": (("high",), "high", [])}

    def submit():
        try:
            receipts.append(service.resolve_for(lambda resolve: gateway.store.web_submit(
                owner, conversation, "a" * 16, "Primeiro envio", resolve_options=resolve,
            )))
        except WebConversationError as error:
            receipts.append(error.code)
        finally:
            sent.set()

    monkeypatch.setattr(gateway, "_execution_model_catalog", catalogue)
    monkeypatch.setattr("onmyoji_daemon.web_conversations.service._OPTIONS_WAIT", 0)
    first = service.public()
    assert started.wait(2)
    flag = "refreshing" if cache == "expired" else "loading"
    assert first[flag] is True
    pending = service.refresh
    worker = threading.Thread(target=submit, daemon=True)
    worker.start()
    try:
        assert service.public() == first and service.refresh is pending
        assert not sent.wait(0.1), receipts
        history = gateway.store.web_history(owner, conversation)["messages"]
        assert not any(item["role"] == "user" for item in history)
    finally:
        release.set()
        worker.join(3)

    assert not worker.is_alive()
    assert len(reads) == 1 and len(receipts) == 1
    assert receipts[0]["client_message_id"] == "a" * 16
    assert [model["id"] for model in service.public()["models"]] == ["alternate"]


def test_web_catalogue_refresh_reloads_and_validates_efforts_from_the_current_process(web_gateway, monkeypatch):
    gateway, _ = web_gateway
    client = SimpleNamespace(process_epoch="first", running=lambda: True)
    monkeypatch.setattr(gateway, "app_server", client)
    reads = []
    catalogue = {
        "previous": (("low",), "low", []),
    }

    def models(**_kwargs):
        reads.append(client.process_epoch)
        return dict(catalogue)

    monkeypatch.setattr(gateway, "_execution_model_catalog", models)
    service = _ExecutionOptions(gateway)

    assert [item["id"] for item in service.public()["models"]] == ["previous"]
    catalogue.clear()
    catalogue["current"] = (("none", "medium", "xhigh", "max"), "medium", [{"id": "fast", "label": "Fast"}])
    assert [item["id"] for item in service.public()["models"]] == ["previous"]
    assert service.public(refresh=True)["models"] == [
        {"id": "current", "reasoning_efforts": ("none", "medium", "xhigh", "max"), "default_reasoning_effort": "medium",
         "service_tiers": [{"id": "fast", "label": "Fast"}]},
    ]
    assert service.resolve_for(lambda resolve: resolve("current", "max")) == ("current", "max")
    assert service.resolve_for(lambda resolve: resolve.with_speed("current", "max", "fast", strict_speed=True)) == ("current", "max", "fast")

    client.process_epoch = "second"
    catalogue.clear()
    catalogue["another"] = (("high",), "high", [])
    with pytest.raises(WebConversationError) as old_selection:
        service.resolve_for(lambda resolve: resolve("current", "max"))
    assert old_selection.value.code == "invalid_execution_preferences"
    assert service.resolve_for(lambda resolve: resolve("another", "high")) == ("another", "high")
    assert reads == ["first", "first", "second"]


def test_web_catalogue_discards_an_inflight_snapshot_on_account_change(web_gateway, monkeypatch):
    gateway, _ = web_gateway
    service = _ExecutionOptions(gateway)
    release, started = threading.Event(), threading.Event()
    reads = []

    def models(**_kwargs):
        reads.append(True)
        if len(reads) == 1:
            started.set()
            assert release.wait(5)
            return {"old-account-model": (("medium",), "medium", [])}
        return {"new-account-model": (("high",), "high", [])}

    monkeypatch.setattr(gateway, "_execution_model_catalog", models)
    monkeypatch.setattr(gateway, "_web_conversations", SimpleNamespace(invalidate_options=service.invalidate), raising=False)
    monkeypatch.setattr("onmyoji_daemon.web_conversations.service._OPTIONS_WAIT", 0)
    try:
        assert service.public(refresh=True)["loading"] is True
        assert started.wait(2)
        first_refresh = service.refresh
        gateway._app_event("account/updated", {"authMode": "chatgpt"}, None)
    finally:
        release.set()
    assert first_refresh.wait(2)
    assert service.catalogue is None
    monkeypatch.setattr("onmyoji_daemon.web_conversations.service._OPTIONS_WAIT", 2)
    assert [item["id"] for item in service.public()["models"]] == ["new-account-model"]


@pytest.mark.parametrize("failure", ["invalid_page", "changed_process"])
def test_web_catalogue_does_not_publish_partial_pages_after_refresh_failure(web_gateway, failure, monkeypatch):
    gateway, app = web_gateway
    monkeypatch.setattr(gateway, "app_server", app)
    service = _ExecutionOptions(gateway)
    original = service.public()["models"]
    assert original
    request = app.request

    def failing_second_page(method, params, **kwargs):
        if params.get("cursor") == "next-page":
            if failure == "invalid_page":
                return {"data": None}
            app.process_epoch = "restarted"
        elif failure == "invalid_page":
            return {"data": [{"model": "partial"}], "nextCursor": "next-page"}
        return request(method, params, **kwargs)

    app.request = failing_second_page
    result = service.public(refresh=True)
    if failure == "invalid_page":
        assert result["available"] is True and result["stale"] is True
        assert result["models"] == original == service.public()["models"]
        with pytest.raises(WebConversationError) as unavailable:
            service.resolve_for(lambda resolve: resolve("probe", "medium"))
        assert unavailable.value.code == "execution_options_unavailable"
    else:
        assert result["available"] is False and result["models"] == []
        assert service.public()["available"] is True  # Uma nova consulta já usa o novo processo.


def test_web_catalogue_refresh_rejects_a_model_removed_since_the_old_snapshot(web_gateway, monkeypatch):
    gateway, _ = web_gateway
    service = _ExecutionOptions(gateway)
    assert service.public()["available"] is True
    service.expires = 0
    monkeypatch.setattr(gateway, "_execution_model_catalog", lambda **_: {"replacement": ((), "", [])})
    with pytest.raises(WebConversationError) as removed:
        service.resolve_for(lambda resolve: resolve("alternate", "high"))
    assert removed.value.code == "invalid_execution_preferences"


def test_web_uses_admitted_preferences_on_start_and_resume(web_gateway):
    gateway, app = web_gateway
    owner = "d" * 64
    conversation = gateway.store.web_create(owner, "Turnos com preferências")
    identifier = conversation["id"]
    service = _ExecutionOptions(gateway)

    def update(revision, **preferences):
        return service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
            owner, identifier, revision=revision, resolve_options=resolve, **preferences,
        ))

    def submit(token, text):
        return service.resolve_for(lambda resolve: gateway.store.web_submit(owner, identifier, token, text, resolve_options=resolve))

    first = update(conversation["revision"], model="alternate", reasoning_effort="low", service_tier="fast", show_activity=True)
    submit("1" * 16, "Preferência original")
    second = update(first["revision"], model="no-effort", reasoning_effort=None, show_activity=False)
    assert second["service_tier"] == "default"
    with pytest.raises(WebConversationError) as unsupported_speed:
        update(second["revision"], service_tier="fast")
    assert unsupported_speed.value.code == "invalid_execution_preferences"
    submit("2" * 16, "Modelo sem esforço")
    update(second["revision"], model=None, reasoning_effort=None, service_tier=None)
    submit("3" * 16, "Padrão da instância")
    gateway._wake_worker("web:" + identifier)
    wait_idle(gateway)

    threads = [(method, params.get("model")) for method, params in app.calls if method.startswith("thread/")]
    assert threads == [("thread/start", "alternate"), ("thread/resume", "no-effort"), ("thread/resume", "probe")]
    turns = [params for method, params in app.calls if method == "turn/start"]
    assert [(turn["model"], turn.get("effort"), turn["summary"]) for turn in turns] == [
        ("alternate", "low", "none"), ("no-effort", None, "none"), ("probe", "medium", "none"),
    ]
    assert "effort" not in turns[1]
    assert [turn["serviceTierForTurn"] for turn in turns] == ["fast", "default", "default"]
    assert all("serviceTier" not in turn for turn in turns)
    assert all("serviceTier" not in params and "serviceTierForTurn" not in params
               for method, params in app.calls if method in ("thread/start", "thread/resume"))


def test_web_does_not_downgrade_saved_choices_when_catalogue_is_unavailable(web_gateway):
    gateway, app = web_gateway
    owner = "e" * 64
    conversation = gateway.store.web_create(owner, "Catálogo fora do ar")
    identifier = conversation["id"]
    service = _ExecutionOptions(gateway)
    message = service.resolve_for(lambda resolve: gateway.store.web_submit(owner, identifier, "1" * 16, "Sem override", resolve_options=resolve))
    assert not app.calls
    selected = service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
        owner, identifier, revision=conversation["revision"], model="alternate", resolve_options=resolve,
    ))
    app.catalogue_unavailable = True
    unavailable_service = _ExecutionOptions(gateway)
    assert unavailable_service.resolve_for(lambda resolve: gateway.store.web_submit(
        owner, identifier, "1" * 16, "Sem override", resolve_options=resolve,
    )) == message  # Repetição previamente admitida não precisa de nova validação.
    assert len(app.calls) == 2
    with pytest.raises(WebConversationError) as unavailable:
        unavailable_service.resolve_for(lambda resolve: gateway.store.web_submit(
            owner, identifier, "2" * 16, "Com override", resolve_options=resolve,
        ))
    assert unavailable.value.code == "execution_options_unavailable"
    options = unavailable_service.public()
    assert options["available"] is False and "loading" not in options
    history = gateway.store.web_history(owner, identifier)["messages"]
    assert [item["id"] for item in history if item["role"] == "user"] == [message["id"]]
    restored = unavailable_service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
        owner, identifier, revision=selected["revision"], model=None, reasoning_effort=None, resolve_options=resolve,
    ))
    assert restored["model"] is None and restored["reasoning_effort"] is None
    unavailable_service.resolve_for(lambda resolve: gateway.store.web_submit(
        owner, identifier, "3" * 16, "Padrão restaurado", resolve_options=resolve,
    ))
    assert len(app.calls) == 3


def test_new_web_conversation_uses_saved_defaults_without_changing_existing_conversation(web_gateway):
    gateway, app = web_gateway
    owner = "e" * 64
    gateway.apply_codex_defaults("probe", "medium", "fast")
    previous = gateway.store.web_create(owner, "Antes da configuração")
    with gateway.store.lock:
        gateway.store.capture_conversation_defaults(gateway.settings.model, gateway.settings.effort, gateway.settings.service_tier)
        gateway.apply_codex_defaults("no-effort", "", "")
    settings = gateway.settings
    assert (settings.model, settings.effort, settings.service_tier) == ("no-effort", "", "")
    current = gateway.store.web_create(owner, "Depois da configuração", defaults=(settings.model, settings.effort, settings.service_tier))
    assert current["model"] is None and current["reasoning_effort"] is None

    options = _ExecutionOptions(gateway)
    for index, conversation in enumerate((previous, current)):
        identifier = conversation["id"]
        options.resolve_for(lambda resolve: gateway.store.web_submit(
            owner, identifier, str(index) * 16, "Executar", resolve_options=resolve,
        ))
        gateway._wake_worker("web:" + identifier)
        wait_idle(gateway)

    turns = [params for method, params in app.calls if method == "turn/start"]
    assert [(turn["model"], turn.get("effort"), turn["serviceTierForTurn"]) for turn in turns] == [
        ("probe", "medium", "fast"), ("no-effort", None, "default"),
    ]


def test_web_activity_admits_only_correlated_public_items_while_running(web_gateway):
    gateway, app = web_gateway
    owner = "f" * 64
    conversation = gateway.store.web_create(owner, "Atividade autorizada")
    identifier = conversation["id"]
    gateway.store.web_update_preferences(owner, identifier, revision=conversation["revision"], show_activity=True)
    pending = gateway.store.web_submit(owner, identifier, "1" * 16, "Acompanhamento", resolve_options=lambda *_: ("probe", "medium"))
    observations = []

    def observe(context, event):
        def emit(item, *, epoch=event):
            gateway._app_event("item/completed", {**context, "item": item}, epoch)
            observations.append(gateway.store.web_message(owner, identifier, pending["id"]).get("activity"))

        emit({"id": "raw", "type": "reasoning", "content": ["Raciocínio interno"]})
        emit({"id": "tool", "type": "commandExecution", "text": "Saída da ferramenta"})
        emit({"id": "partial", "type": "agentMessage", "phase": "partial_answer", "text": "Parcial"})
        emit({"id": "stale", "type": "agentMessage", "phase": "commentary", "text": "Outro processo"},
             epoch={"process_epoch": "stale"})
        emit({"type": "agentMessage", "phase": "commentary", "text": "Sem identificador"})
        emit({"id": "comment", "type": "agentMessage", "phase": "commentary", "text": "Vou verificar o índice."})
        emit({"id": "summary", "type": "reasoning", "summary": ["Resumo público.", "x" * 4000], "content": ["Raciocínio interno"]})
        emit({"id": "second", "type": "agentMessage", "phase": "commentary", "text": "**Índice** verificado."})
        emit({"id": "comment", "type": "agentMessage", "phase": "commentary", "text": "Duplicado atrasado."})

    app.before_completion = observe
    gateway._wake_worker("web:" + identifier)
    wait_idle(gateway)
    assert observations[:5] == [None] * 5
    assert [(entry["kind"], entry["text"]) for entry in observations[5]] == [("commentary", "Vou verificar o índice.")]
    assert observations[6] == observations[5]
    assert [entry["text"] for entry in observations[7]] == ["Vou verificar o índice.", "**Índice** verificado."]
    assert observations[8] == observations[7]
    finished = gateway.store.web_message(owner, identifier, pending["id"])
    assert finished["state"] == "completed"
    assert [entry["text"] for entry in finished["activity"]] == ["Vou verificar o índice.", "**Índice** verificado.", "Comentário público"]


@pytest.mark.parametrize("summary", ["none", "auto", "concise", "detailed"])
def test_web_log_reports_public_summaries_and_updates_execution_in_place(web_gateway, summary):
    gateway, app = web_gateway
    owner = "f" * 64
    identifier = gateway.store.web_create(owner, reasoning_summary=summary, show_execution=True)["id"]
    pending = gateway.store.web_submit(owner, identifier, "4" * 16, "Verificar",
                                       resolve_options=lambda *_: ("probe", "medium"))
    during = []

    def observe(context, event):
        gateway._app_event("turn/started", {**context, "turn": {"id": context["turnId"]}}, event)
        command = {"id": "command", "type": "commandExecution", "command": "PRIVATE_COMMAND"}
        gateway._app_event("item/started", {**context, "item": command}, event)
        during.extend(gateway.store.web_message(owner, identifier, pending["id"])["activity"])
        for item in (
            {"id": "reasoning", "type": "reasoning", "summary": ["Resumo público"], "content": ["PRIVATE_REASONING"]},
            {**command, "status": "failed", "aggregatedOutput": "PRIVATE_OUTPUT"},
        ):
            gateway._app_event("item/completed", {**context, "item": item}, event)

    app.before_completion = observe
    gateway._wake_worker("web:" + identifier)
    wait_idle(gateway)
    assert [(item["kind"], item["text"]) for item in during] == [("execution", "Comando · Em execução")]
    turn = next(params for method, params in app.calls if method == "turn/start")
    assert turn["summary"] == summary
    activity = gateway.store.web_message(owner, identifier, pending["id"])["activity"]
    expected = [(during[0]["id"], "execution", "Comando · Falhou")]
    if summary != "none":
        expected.append((2, "reasoning_summary", "Resumo público"))
    assert [(item["id"], item["kind"], item["text"]) for item in activity] == expected


def test_web_mcp_call_persists_named_activity_and_safe_previews(web_gateway):
    gateway, app = web_gateway
    owner = "f" * 64
    conversation = gateway.store.web_create(owner, show_execution=True)["id"]
    message = gateway.store.web_submit(owner, conversation, "4" * 16, "Consultar")
    during = []

    def observe(context, event):
        gateway._app_event("turn/started", {**context, "turn": {"id": context["turnId"]}}, event)
        call = {
            "id": "mcp-call", "type": "mcpToolCall", "server": "mcp-example", "tool": "find_invoice",
            "arguments": {"page": 1, "apiKey": "PRIVATE_KEY_VALUE"}, "status": "inProgress",
        }
        gateway._app_event("item/started", {**context, "item": call}, event)
        during.extend(gateway.store.web_message(owner, conversation, message["id"])["activity"])
        call.update(status="failed", durationMs=24, error={"message": "Authorization: Bearer PRIVATE_BEARER"},
                    result={"content": [{"type": "image", "data": "PRIVATE_IMAGE"}],
                            "structuredContent": {"id": 42}, "_meta": {"secret": "PRIVATE_METADATA"}})
        gateway._app_event("item/completed", {**context, "item": call}, event)

    app.before_completion = observe
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    assert len(during) == 1 and during[0]["text"] == "find_invoice · Em execução"
    assert "result" not in during[0]["details"]
    finished, = gateway.store.web_message(owner, conversation, message["id"])["activity"]
    assert finished["id"] == during[0]["id"]
    assert finished["text"] == "find_invoice · Falhou"
    details = finished["details"]
    assert details["server"] == "mcp-example" and details["duration_ms"] == 24
    assert '"page": 1' in details["arguments"] and '"id": 42' in details["result"]
    assert "Authorization:" in details["error"] and "PRIVATE_" not in str(details)
    exported, = gateway.store.web.message(owner, conversation, message["id"], export_activity=True)["activity"]
    assert "details" not in exported


@pytest.mark.parametrize("started", [True, False])
def test_browser_fill_activity_hides_the_value_even_without_a_sensitive_flag(started):
    from onmyoji_daemon.execution_gateway.mcp_activity import mcp_activity_details

    details = mcp_activity_details({
        "server": "onmyoji_browser", "tool": "fill", "arguments": {"target": "e4", "text": "SYNTHETIC_VALUE"},
        "error": {"message": "Falhou ao preencher SYNTHETIC_VALUE"},
    }, started=started)
    assert json.loads(details["arguments"]) == {"target": "e4", "text": "[oculto]"}
    assert "SYNTHETIC_VALUE" not in str(details)


def test_web_turn_telemetry_follows_bound_turn_and_uses_authoritative_diff(web_gateway):
    gateway, app = web_gateway
    owner = "f" * 64
    conversation = gateway.store.web_create(owner, "Acompanhamento do turno")["id"]
    message = gateway.store.web_submit(owner, conversation, "1" * 16, "Arquivos do turno")
    observed = {}

    def capture(context, event):
        active = gateway.app_turns[context["threadId"]]

        def emit(method, sequence, **fields):
            gateway._app_event(method, {**context, **fields}, {**event, "sequence": sequence})

        def overview():
            return gateway.store.web_message(owner, conversation, message["id"]).get("turn_details")

        emit("turn/plan/updated", 1, turnId="unbound", plan=[{"status": "completed", "step": "Não vincular"}])
        emit("item/completed", 2, turnId="unbound", item={"type": "fileChange", "id": "early-file"})
        observed["bound_before_start"] = active.turn_id
        emit("turn/started", 3, turn={"id": context["turnId"]})
        gateway._app_event("turn/plan/updated", {**context, "plan": [{"step": "Processo anterior", "status": "pending"}]},
                           {"process_epoch": "stale-epoch", "sequence": 3})
        emit("turn/plan/updated", 4, turnId="previous-turn", plan=[{"step": "Turno anterior", "status": "pending"}])
        observed["before_valid"] = overview()
        emit("turn/plan/updated", 5, explanation="Revisão", plan=[{"step": "Conferir arquivo", "status": "inProgress"}])
        emit("turn/plan/updated", 4, plan=[{"step": "Evento atrasado", "status": "pending"}])
        changed = {"id": "first-patch", "type": "fileChange", "status": "completed", "changes": [
            {"path": "pasta com espaço.txt", "kind": {"type": "add"}, "diff": "prévia\n"},
            {"path": "antes.txt", "kind": {"type": "update", "move_path": "depois.txt"}, "diff": "\n\nMoved to: depois.txt"},
            {"path": ".onmyoji/web/staging/private.txt", "kind": {"type": "add"}, "diff": "interno\n"},
            {"path": "../fora.txt", "kind": {"type": "add"}, "diff": "fora\n"},
        ]}
        emit("item/completed", 6, item=changed)
        observed["preview"] = overview()
        emit("turn/diff/updated", 7, diff=(
            "diff --git a/pasta com espaço.txt b/pasta com espaço.txt\n"
            "new file mode 100644\n--- /dev/null\n+++ b/pasta com espaço.txt\n@@ -0,0 +1,2 @@\n+um\n+dois\n"
            "diff --git a/.env b/.env\n--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-SEGREDO=um\n+SEGREDO=dois\n"
        ))
        emit("item/completed", 8, item=changed)
        emit("thread/tokenUsage/updated", 9, tokenUsage={"last": {"totalTokens": 56_000},
                                                          "total": {"totalTokens": 400_000}, "modelContextWindow": 100_000})
        active.generation += 1
        try:
            emit("turn/plan/updated", 10, plan=[{"step": "Geração anterior", "status": "completed"}])
        finally:
            active.generation -= 1
        active.cancel_requested = True
        try:
            emit("turn/plan/updated", 11, plan=[{"step": "Turno cancelado", "status": "completed"}])
        finally:
            active.cancel_requested = False

    app.before_completion = capture
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    assert observed["bound_before_start"] is None and observed["before_valid"] is None
    preview = {entry["path"]: entry for entry in observed["preview"]["files"]}
    assert preview["pasta com espaço.txt"]["added"] == 1
    assert preview["depois.txt"]["previous_path"] == "antes.txt"
    history = gateway.store.web_history(owner, conversation)
    assert history["context_usage"] == {"used_tokens": 56_000, "context_window": 100_000, "percent_used": 50}
    details = gateway.store.web_message(owner, conversation, message["id"])["turn_details"]
    assert details["plan"] == {"steps": [{"step": "Conferir arquivo", "status": "inProgress"}], "explanation": "Revisão"}
    files = {entry["path"]: entry for entry in details["files"]}
    assert set(files) == {"depois.txt", "pasta com espaço.txt"}
    assert files["pasta com espaço.txt"]["added"] == 2
    assert files["pasta com espaço.txt"]["id"] == preview["pasta com espaço.txt"]["id"]
    assert files["depois.txt"]["has_diff"] is False
    detail = gateway.store.web.turn_file(owner, conversation, message["id"], files["pasta com espaço.txt"]["id"])
    assert detail["diff"] == "@@ -0,0 +1,2 @@\n+um\n+dois\n"


@pytest.mark.parametrize("window,percent", [(None, None), (12_000, 100), (100_000, 50), (25_000, 100)])
def test_web_context_usage_uses_latest_reported_count_and_codex_reserve(window, percent):
    payload = {"tokenUsage": {"last": {"totalTokens": 56_000}, "total": {"totalTokens": 999_999}, "modelContextWindow": window}}
    assert normalize_context_usage(payload) == {"used_tokens": 56_000, "context_window": window, "percent_used": percent}
    assert normalize_context_usage({"tokenUsage": {"last": {"totalTokens": True}, "modelContextWindow": window}}) is None


def test_web_diff_recognizes_native_windows_paths_and_files_without_text_hunks():
    workspace = PureWindowsPath("C:/Work/Project")
    instance = PureWindowsPath("C:/Onmyoji")
    result = normalize_turn_diff(
        "diff --git a/C:/Work/Project/src/old name.py b/C:/Work/Project/src/new name.py\n"
        "--- a/C:/Work/Project/src/old name.py\n+++ b/C:/Work/Project/src/new name.py\n@@ -1 +1 @@\n-old\n+new\n"
        "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
        "diff --git a/empty.txt b/empty.txt\nnew file mode 100644\nindex 0000000..e69de29\n"
        "diff --git a/.git/config b/.git/config\n--- a/.git/config\n+++ b/.git/config\n@@ -1 +1 @@\n-private\n+private\n",
        workspace, instance,
    )
    files, complete = result
    assert complete is True
    assert files == [
        {"path": "src/new name.py", "previous_path": "src/old name.py", "kind": "renamed", "added": 1, "removed": 1,
         "truncated": False, "diff": "@@ -1 +1 @@\n-old\n+new\n"},
        {"path": "img.png", "kind": "modified", "added": 0, "removed": 0, "truncated": False},
        {"path": "empty.txt", "kind": "added", "added": 0, "removed": 0, "truncated": False},
    ]


def test_web_diff_clips_long_lines_and_rejects_inconsistent_git_paths():
    workspace, instance = PureWindowsPath("C:/Work"), PureWindowsPath("C:/Onmyoji")
    content = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1,2 @@\n-old\n+" + "x" * (MAX_DIFF_TEXT * 2) + "\n+last\n"
    assert normalize_turn_diff("diff --git a/b.txt b/b.txt\n" + content, workspace, instance) is None
    files, complete = normalize_turn_diff("diff --git a/a.txt b/a.txt\n" + content, workspace, instance)
    assert complete is True
    assert [(file["path"], file["added"], file["removed"], file["truncated"]) for file in files] == [("a.txt", 2, 1, True)]
    assert len(files[0]["diff"]) == MAX_DIFF_TEXT
    assert "+last" not in files[0]["diff"]


def stage_upload(gateway, owner, conversation, name, contents):
    provider = WebAttachmentFiles(gateway.settings.root, gateway.settings.project)
    prepared = provider.prepare(io.BytesIO(contents), len(contents), name)
    metadata = gateway.store.web.attachments.stage(owner, conversation, 0, None, prepared,
                                                    retained_bytes=gateway.settings.max_retained_attachment_bytes)
    return metadata["id"], prepared.path


def test_web_resumes_long_conversation_before_sending_image_and_voice(web_gateway, monkeypatch):
    gateway, app = web_gateway
    owner = "9" * 64
    conversation = gateway.store.web_create(owner, "Conversa longa")["id"]
    destination = "web:" + conversation
    gateway.store.web_submit(owner, conversation, "a" * 16, "Mensagem anterior")
    gateway._wake_worker(destination)
    wait_idle(gateway)

    request = app.request

    def resume_large_history(method, params, **kwargs):
        if method == "thread/resume" and not params.get("excludeTurns"):
            raise CodexProtocolError("O histórico excedeu o limite do transporte.", kind="transport_lost", method=method)
        return request(method, params, **kwargs)

    monkeypatch.setattr(app, "request", resume_large_history)
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    image, _ = stage_upload(gateway, owner, conversation, "imagem.png", png)
    audio = io.BytesIO()
    with wave.open(audio, "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", ""))
        writer.writeframes(bytes(320))
    voice, _ = stage_upload(gateway, owner, conversation, "mensagem.wav", audio.getvalue())
    receipt = gateway.store.web_submit(owner, conversation, "b" * 16, "Confira os anexos",
                                       attachment_ids=[image, voice], voice_note_ids=[voice])
    gateway._wake_worker(destination)
    wait_idle(gateway)

    assert gateway.store.web_message(owner, conversation, receipt["id"])["state"] == "completed"
    assert [method for method, _ in app.calls] == ["thread/start", "turn/start", "thread/resume", "turn/start"]
    first, resumed, sent = (params for _, params in app.calls[1:])
    assert first["threadId"] == resumed["threadId"] == sent["threadId"]
    text_input, image_input, image_metadata, voice_metadata = sent["input"]
    assert text_input["text"] == "Confira os anexos"
    assert image_input["type"] == "localImage"
    assert json.loads(image_metadata["text"])["web_attachment"]["id"] == image
    assert json.loads(voice_metadata["text"])["web_voice_note"]["id"] == voice


def test_web_submits_and_returns_fifty_attachments_in_one_turn(web_gateway):
    gateway, app = web_gateway
    gateway.settings = replace(gateway.settings, web_files=replace(
        gateway.settings.web_files, max_inbound_count=50, max_outbound_media_per_turn=50,
    ))
    owner = "9" * 64
    conversation = gateway.store.web_create(owner, "Documentos")["id"]
    identifiers = [stage_upload(gateway, owner, conversation, f"Documento {index}.txt", b"Conteudo")[0]
                   for index in range(50)]

    with pytest.raises(WebConversationError) as error:
        stage_upload(gateway, owner, conversation, "Documento extra.txt", b"Conteudo")
    assert error.value.code == "attachment_quota_exceeded"

    app.final_response = json.dumps({"version": 1, "blocks": [
        {"type": "text", "text": "Documentos conferidos."},
        *({"type": "file", "source": "attachment", "reference": identifier, "caption": ""}
          for identifier in identifiers),
    ]})
    sent = gateway.store.web_submit(owner, conversation, "f" * 16, "Confira os documentos",
                                    attachment_ids=identifiers, attachment_count_limit=50)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    messages = gateway.store.web_history(owner, conversation)["messages"]
    assert messages[0]["id"] == sent["id"] and messages[0]["state"] == "completed"
    assert len(messages[0]["attachments"]) == 50
    assert messages[-1]["blocks"][0]["text"] == "Documentos conferidos."
    assert [block["type"] for block in messages[-1]["blocks"]] == ["text", *(["file"] * 50)]


def test_web_attachments_only_turn_passes_raster_and_document_separately(web_gateway):
    gateway, app = web_gateway
    owner = "9" * 64
    conversation = gateway.store.web_create(owner, "Documentos")["id"]
    pdf = b"%PDF-1.7\n% fixture document\n%%EOF"
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    document, pdf_blob = stage_upload(gateway, owner, conversation, "Relatório (1).pdf", pdf)
    image, png_blob = stage_upload(gateway, owner, conversation, "fotografia.txt", png)
    empty, empty_blob = stage_upload(gateway, owner, conversation, "vazio.txt", b"")
    observed, staged_files = [], []

    def capture(_context, _event):
        inputs = app.calls[-1][1]["input"]
        observed.extend(inputs)
        for index, expected in ((1, pdf), (3, png), (4, b"")):
            attachment = json.loads(inputs[index]["text"])["web_attachment"]
            path = Path(attachment["local_path"])
            staged_files.append((path, path.read_bytes() == expected))

    app.before_completion = capture
    receipt = gateway.store.web_submit(owner, conversation, "1" * 16, "", attachment_ids=[document, image, empty])
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    assert gateway.store.web_message(owner, conversation, receipt["id"])["state"] == "completed"
    assert [entry["type"] for entry in observed] == ["text", "text", "localImage", "text", "text"]
    assert "sem mensagem textual" in observed[0]["text"]
    for index, identifier, filename, mime in ((1, document, "Relatório (1).pdf", "application/octet-stream"),
                                               (3, image, "fotografia.txt", "image/png"),
                                               (4, empty, "vazio.txt", "application/octet-stream")):
        data = json.loads(observed[index]["text"])["web_attachment"]
        assert (data["id"], data["name"], data["mime_type"]) == (identifier, filename, mime)
    assert observed[2]["path"] == str(staged_files[1][0])
    assert staged_files[0][0].suffix == ".pdf" and staged_files[1][0].suffix == ".png"
    assert all(read and not path.exists() and path.is_relative_to(gateway.settings.project / ".onmyoji" / "web" / "staging")
               for path, read in staged_files)
    assert [path.read_bytes() for path in (pdf_blob, png_blob, empty_blob)] == [pdf, png, b""]


@pytest.mark.parametrize(("recorded", "transcribe"), [(True, True), (True, False), (False, True)])
def test_audio_only_web_turn_uses_voice_transcription_and_keeps_original(web_gateway, monkeypatch, request, recorded, transcribe):
    gateway, app = web_gateway
    gateway.learning.queue.configuration.save_memory({"schema_version": 1, "enabled": True, "max_results": 7})
    owner = "7" * 64
    chat = gateway.store.web_create(owner)["id"]
    encoded = io.BytesIO()
    with wave.open(encoded, "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", ""))
        writer.writeframes(bytes(320))
    data = encoded.getvalue()
    identifier, original = stage_upload(gateway, owner, chat, "mensagem.bin", data)
    transcribed_paths = []
    if transcribe:
        def mock_transcribe(path, *, channel):
            assert channel == "web"
            assert path.suffix == ".wav" and path.read_bytes() == data
            transcribed_paths.append(path)
            return "Texto transcrito automaticamente."
        monkeypatch.setattr(gateway, "_transcribe_voice", mock_transcribe)
    notes = [identifier] if recorded else []
    receipt = gateway.store.web_submit(owner, chat, "v" * 16, "", attachment_ids=[identifier], voice_note_ids=notes,
                                       suggest_title=True)
    assert gateway.store.web_history(owner, chat)["conversation"]["title"] == "Mensagem de áudio"
    assert gateway.store.web.next_automatic_title() is None
    title_worker = WebConversationTitles(gateway)
    title_sources = []
    finished_title = threading.Event()
    finish_title = gateway.store.web.finish_automatic_title

    def suggest_title(text):
        title_sources.append(text)
        return "Resumo do áudio"

    def signal_title(*args):
        try:
            return finish_title(*args)
        finally:
            finished_title.set()

    monkeypatch.setattr(title_worker, "_suggest", suggest_title)
    monkeypatch.setattr(gateway.store.web, "finish_automatic_title", signal_title)
    monkeypatch.setattr(gateway, "_web_conversations", SimpleNamespace(titles=title_worker), raising=False)
    title_worker.thread.start()
    request.addfinalizer(title_worker.close)
    assert receipt.get("voice_note_ids", []) == notes
    assert gateway.store.web_submit(owner, chat, "v" * 16, "", attachment_ids=[identifier], voice_note_ids=notes) == receipt
    with pytest.raises(WebConversationError) as conflict:
        gateway.store.web_submit(owner, chat, "v" * 16, "", attachment_ids=[identifier], voice_note_ids=[] if recorded else [identifier])
    assert conflict.value.code == "idempotency_conflict"
    gateway._wake_worker("web:" + chat)
    wait_idle(gateway)
    assert gateway.store.web_message(owner, chat, receipt["id"])["state"] == "completed"
    turn = next(params for method, params in app.calls if method == "turn/start")
    context = json.loads(turn["input"][1]["text"])["web_voice_note" if recorded else "web_attachment"]
    assert (context["mime_type"], context["kind"], context["name"]) == ("audio/wav", "voice" if recorded else "audio", "mensagem.bin")
    instruction = next(params["developerInstructions"] for method, params in app.calls if method == "thread/start")
    assert "web_voice_note representa uma mensagem falada do operador" in instruction
    assert gateway.store.web_history(owner, chat)["messages"][0].get("voice_note_ids", []) == notes
    voice, state = gateway.database.execute("SELECT voice,state FROM learning_inputs WHERE chat=?", ("web:" + chat,)).fetchone()
    assert state == "pending"
    assert voice == ("Texto transcrito automaticamente." if recorded and transcribe else None)
    if transcribe:
        assert context["transcription"] == {"status": "available", "text": "Texto transcrito automaticamente.", "automatic": True}
    else:
        assert context["transcription"]["status"] == "unavailable" and context["transcription"]["reason"] == "not_configured"
    assert original.read_bytes() == data
    assert not Path(context["local_path"]).exists()
    assert finished_title.wait(3)
    assert title_sources == (["Texto transcrito automaticamente."] if transcribe else [])
    assert len(transcribed_paths) == int(transcribe)
    expected_title = "Resumo do áudio" if transcribe else "Mensagem de áudio"
    assert gateway.store.web_history(owner, chat)["conversation"]["title"] == expected_title


def test_voice_note_ids_require_audio_within_message(web_gateway):
    gateway, _ = web_gateway
    owner = "5" * 64
    chat = gateway.store.web_create(owner, "Notas")["id"]
    doc, _ = stage_upload(gateway, owner, chat, "nota.wav", b"texto")
    for notes in ([doc], ["X" * 16], [doc, doc], "invalid"):
        with pytest.raises(WebConversationError) as error:
            gateway.store.web_submit(owner, chat, "y" * 16, "", attachment_ids=[doc], voice_note_ids=notes)
        assert error.value.code == "invalid_attachments"
    assert gateway.store.web_history(owner, chat)["messages"] == []


def test_web_changed_attachment_fails_whole_turn_before_dispatch(web_gateway):
    gateway, app = web_gateway
    owner = "8" * 64
    conversation = gateway.store.web_create(owner, "Anexo alterado")["id"]
    first, preserved = stage_upload(gateway, owner, conversation, "first.csv", b"name,value")
    second, changed = stage_upload(gateway, owner, conversation, "second.pdf", b"original")
    receipt = gateway.store.web_submit(owner, conversation, "1" * 16, "Leia ambos", attachment_ids=[first, second])
    changed.write_bytes(b"tampered")  # Mesma extensão e contagem de bytes, SHA diferente.
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    message = gateway.store.web_message(owner, conversation, receipt["id"])
    assert (message["state"], message["failure_code"]) == ("failed", "input_not_sent")
    assert all(method != "turn/start" for method, _ in app.calls)
    staging = gateway.settings.project / ".onmyoji" / "web" / "staging"
    assert list(staging.iterdir()) == []
    assert preserved.read_bytes() == b"name,value"


def test_web_staging_survives_uncertain_execution_until_terminal_recovery(web_gateway):
    gateway, app = web_gateway
    owner = "7" * 64
    conversation = gateway.store.web_create(owner, "Recuperação de anexo")["id"]
    identifier, blob = stage_upload(gateway, owner, conversation, "fixture.csv", b"a,b\n1,2\n")
    app.withhold_start = True
    content = "Leia a tabela anexada"
    receipt = gateway.store.web_submit(owner, conversation, "1" * 16, content, attachment_ids=[identifier])
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    turn_start = next(parameters for method, parameters in app.calls if method == "turn/start")
    staged = Path(json.loads(turn_start["input"][1]["text"])["web_attachment"]["local_path"])
    gateway.store.recover()
    gateway._cleanup_web_attachment_staging()
    assert staged.read_bytes() == blob.read_bytes()
    retry = gateway.store.web_submit(owner, conversation, "1" * 16, content, attachment_ids=[identifier])
    assert retry["id"] == receipt["id"] and retry["state"] == "uncertain"
    operation, execution = gateway.database.execute("SELECT operation_id,execution_id FROM input_operations").fetchone()
    gateway.store.bind(execution, app.process_epoch, turn_start["threadId"], "recovered-turn")
    gateway.store.operation_result(operation, "accepted", "test_ack")
    app.history = [{"id": "recovered-turn", "status": "completed", "items": [
        {"type": "agentMessage", "phase": "final_answer", "id": "final", "text": "Tabela lida"},
    ]}]
    gateway._reconcile_conversation("web:" + conversation)
    gateway._cleanup_web_attachment_staging()
    assert not staged.exists() and blob.is_file()
    assert gateway.store.web_message(owner, conversation, receipt["id"])["state"] == "completed"
    assert sum(method == "turn/start" for method, _ in app.calls) == 1


def test_web_reopens_retained_attachments_after_the_original_turn(web_gateway):
    gateway, app = web_gateway
    owner = "7" * 64
    conversation = gateway.store.web_create(owner, "Anexos retidos")["id"]
    other_conversation = gateway.store.web_create(owner, "Outra conversa")["id"]
    first, first_blob = stage_upload(gateway, owner, conversation, "nota.pdf", b"%PDF-1.7\nnota")
    second, second_blob = stage_upload(gateway, owner, conversation, "boleto.pdf", b"%PDF-1.7\nboleto")
    other, _ = stage_upload(gateway, owner, other_conversation, "outro.pdf", b"%PDF-1.7\noutro")
    pending, _ = stage_upload(gateway, owner, conversation, "rascunho.pdf", b"%PDF-1.7\nrascunho")
    gateway.store.web_submit(owner, other_conversation, "3" * 16, "Outro", attachment_ids=[other])
    gateway._wake_worker("web:" + other_conversation)
    wait_idle(gateway)
    gateway.store.web_submit(owner, conversation, "1" * 16, "Veja os arquivos", attachment_ids=[first, second])
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    turn = next(params for method, params in reversed(app.calls) if method == "turn/start")
    original_staging = Path(json.loads(turn["input"][1]["text"])["web_attachment"]["local_path"])
    assert not original_staging.exists()
    with gateway.database:
        gateway.database.execute("UPDATE conversations SET instruction_baseline_hash='prior:web-input-v5' WHERE chat_id=?",
                                 ("web:" + conversation,))

    reopened = []

    def during_turn(context, event):
        def call(tool, **arguments):
            response = gateway._app_request_event("item/tool/call", {
                **context, "namespace": "web_gateway", "tool": tool, "arguments": arguments,
            }, event)
            return json.loads(response["contentItems"][0]["text"])

        page = call("list_attachments", limit=1)
        assert [item["id"] for item in page["attachments"]] == [first]
        next_page = call("list_attachments", cursor=page["next_cursor"], limit=1)
        assert [item["id"] for item in next_page["attachments"]] == [second]
        assert next_page["next_cursor"] is None
        for identifier in (other, pending):
            assert call("materialize_attachment", attachment_id=identifier)["code"] == "not_found"
        for identifier, blob in ((first, first_blob), (second, second_blob)):
            result = call("materialize_attachment", attachment_id=identifier)
            path = Path(result["local_path"])
            assert path != original_staging and path.read_bytes() == blob.read_bytes()
            assert call("materialize_attachment", attachment_id=identifier) == result
            reopened.append(path)

    app.before_completion = during_turn
    receipt = gateway.store.web_submit(owner, conversation, "2" * 16, "Continue com os mesmos arquivos")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    starts = [params for method, params in app.calls if method == "thread/start"]
    assert len(starts) == 3
    assert {"list_attachments", "materialize_attachment"} <= {tool["name"] for tool in starts[-1]["dynamicTools"][0]["tools"]}
    assert gateway.store.web_message(owner, conversation, receipt["id"])["state"] == "completed"
    assert len(reopened) == 2 and not any(path.exists() for path in reopened)
    assert first_blob.is_file() and second_blob.is_file()


def test_web_attachment_blob_replaced_by_hardlink_is_refused(web_gateway):
    gateway, app = web_gateway
    owner = "6" * 64
    conversation = gateway.store.web_create(owner, "Identidade do anexo")["id"]
    identifier, blob = stage_upload(gateway, owner, conversation, "amostra.txt", "conteúdo".encode("utf-8"))
    receipt = gateway.store.web_submit(owner, conversation, "1" * 16, "Leia o arquivo", attachment_ids=[identifier])
    sibling = gateway.settings.project / "arquivo-existente.txt"
    sibling.write_bytes(blob.read_bytes())
    blob.unlink()
    try:
        os.link(sibling, blob)
    except OSError:
        pytest.skip("O sistema de arquivos não oferece hardlink no workspace de teste.")
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    failed = gateway.store.web_message(owner, conversation, receipt["id"])
    assert failed["failure_code"] == "input_not_sent"
    assert not any(method == "turn/start" for method, _ in app.calls)
    assert sibling.read_bytes() == blob.read_bytes()


def test_web_pre_dispatch_restart_cleans_old_staging_and_uses_the_admitted_blob(web_gateway):
    gateway, app = web_gateway
    owner = "5" * 64
    conversation = gateway.store.web_create(owner, "Preparação interrompida")["id"]
    scope = "web:" + conversation
    identifier, blob = stage_upload(gateway, owner, conversation, "amostra.txt", b"texto de teste")
    receipt = gateway.store.web_submit(owner, conversation, "1" * 16, "Leia o arquivo", attachment_ids=[identifier])
    item = gateway.store.next_input(scope, 0)
    execution = gateway.store.reserve(scope, 0, item["id"], 3)
    records = gateway.store.web_turn_attachments(scope, 0, item["id"], [identifier])
    stage = web_execution_staging(gateway.settings.project, execution)
    gateway.store.retain(str(stage), execution)
    stale, _, _ = stage_web_attachment(gateway.settings.root, gateway.settings.project, execution, records[0])

    gateway.store.recover()
    gateway._cleanup_web_attachment_staging()
    assert not stale.exists() and blob.read_bytes() == b"texto de teste"
    assert gateway.store.web_message(owner, conversation, receipt["id"])["state"] == "pending"

    gateway._wake_worker(scope)
    wait_idle(gateway)
    turns = [params for method, params in app.calls if method == "turn/start"]
    assert len(turns) == 1
    current = Path(json.loads(turns[0]["input"][1]["text"])["web_attachment"]["local_path"])
    assert not current.is_relative_to(stage)
    assert gateway.store.web_message(owner, conversation, receipt["id"])["state"] == "completed"


@pytest.mark.parametrize("complete,mode", [(False, "text"), (True, "text"), (False, "radio"), (True, "radio")])
def test_text_progress_stays_in_work_log_until_explicit_final_confirmation(web_gateway, complete, mode):
    gateway, app = web_gateway
    owner = "9" * 64
    conversation = gateway.store.web_create(owner, show_activity=True, reasoning_summary="concise", show_execution=True)["id"]
    gateway.store.web_submit(owner, conversation, "7" * 16, "Verifique", reply_mode=mode,
        resolve_options=lambda *_: ("probe", "medium"))
    receipt = {}

    def during_turn(context, event):
        def call(tool, **arguments):
            response = gateway._app_request_event("item/tool/call", {
                **context, "namespace": "web_gateway", "tool": tool, "arguments": arguments,
            }, event)
            return json.loads(response["contentItems"][0]["text"])
        blocks = [{"type": "text", "text": "Vou verificar os arquivos."}]
        receipt.update(call("send", request_id="progress", blocks=blocks))
        assert receipt["status"] == "published"
        assert call("get_delivery", request_id="progress") == receipt
        assert call("send", request_id="progress", blocks=blocks) == receipt
        for item in [
            {"id": "summary", "type": "reasoning", "summary": ["Resumo público"], "content": ["PRIVATE"]},
            {"id": "tool", "type": "commandExecution", "status": "completed"},
        ]:
            gateway._app_event("item/completed", {**context, "item": item}, event)
        history = gateway.store.web_history(owner, conversation)
        assert [message["role"] for message in history["messages"]] == ["user"]
        assert {entry["kind"] for entry in history["messages"][0]["activity"]} == {"commentary", "reasoning_summary", "execution"}
        assert history["conversation"]["preview"] is None
        assert history["conversation"]["last_reply_sequence"] == 0
        if complete:
            assert call("complete_with_delivery", request_id="progress")["completion_requested"]
    app.before_completion = during_turn
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)
    records = gateway.store.web_history(owner, conversation)["messages"]
    assert [message["role"] for message in records] == ["user", "assistant"]
    assert records[-1]["text"] == ("Vou verificar os arquivos." if complete else "Resposta 1")
    assert records[-1]["in_reply_to"] == records[0]["id"]
    if mode == "radio":
        assert records[-1]["reply_mode"] == "radio" and records[-1]["voice_state"] == "pending"
        assert gateway.database.execute("SELECT id FROM web_messages WHERE voice_state='pending'").fetchall() == [(records[-1]["id"],)]
    else:
        assert "voice_state" not in records[-1]
    comments = [entry["text"] for entry in records[0].get("activity", [])]
    assert "Vou verificar os arquivos." in comments
    assert "PRIVATE" not in json.dumps(records)
    if complete:
        fork = gateway.store.web.create_fork(owner, conversation, records[-1]["id"], "text-final-fork")["id"]
        assert [message["role"] for message in gateway.store.web_history(owner, fork)["messages"]] == ["user", "assistant"]

    else:
        from onmyoji_daemon.web_conversations.outbound import migrate_web_work_log

        with gateway.store.db:
            gateway.store.db.execute("UPDATE web_messages SET log_only=0 WHERE id=?", (receipt["message_id"],))
            gateway.store.db.execute("DELETE FROM web_activity WHERE item_id=?", ("outbound:" + receipt["message_id"],))
            migrate_web_work_log(gateway.store.db)
            migrate_web_work_log(gateway.store.db)
        history = gateway.store.web_history(owner, conversation)
        assert [message["role"] for message in history["messages"]] == ["user", "assistant"]
        assert history["messages"][-1]["text"] == "Resposta 1"
        assert [item["text"] for item in history["messages"][0]["activity"]].count("Vou verificar os arquivos.") == 1
