"""Reciclagem de recursos observa reservas e turnos sem perder a thread durável."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from onmyoji_daemon import telegram_execution
from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.codex_execution import CodexMaintenanceError
from onmyoji_daemon.telegram import Gateway, Settings


class ResourceApi:
    def __init__(self):
        self.changed = threading.Condition()
        self.sent = []

    def send(self, chat, text, **values):
        with self.changed:
            self.sent.append((chat, text, values))
            self.changed.notify_all()
            return {"message_id": len(self.sent)}

    def typing(self, *_args, **_kwargs): return True
    def delete(self, *_args, **_kwargs): return True

    def wait_answer(self):
        with self.changed:
            assert self.changed.wait_for(lambda: any("Resposta controlada" in text for _, text, _ in self.sent), timeout=3)


class ResourceClient:
    """Porta de protocolo com contagem de processos, sem simular a política de reciclagem."""
    def __init__(self):
        self.changed = threading.Condition()
        self.calls = []
        self.turns = {}
        self.alive, self.busy = True, False
        self.starts, self.stops = 0, 0
        self.process_epoch = "resource-epoch-0"
        self.process = None
        self.retired = False
        self.event_handler = None
        self.turn_ready = threading.Event()

    def running(self): return self.alive

    def start(self):
        assert not self.retired
        if not self.alive:
            self.starts += 1
            self.process_epoch = f"resource-epoch-{self.starts}"
            self.alive = True

    def stop(self):
        self.stops += 1
        self.alive = False

    def retire_if_idle(self):
        if self.busy:
            return False
        self.retired = True
        return True

    def emit(self, method, params):
        assert self.event_handler is not None
        self.event_handler(method, params, {"process_epoch": self.process_epoch})

    def request(self, method, params=None, **_kwargs):
        params = json.loads(json.dumps(params or {}))
        with self.changed:
            self.calls.append((method, params))
            if method == "thread/resume":
                result = {"thread": {"id": params["threadId"]}}
            elif method == "thread/start":
                result = {"thread": {"id": "new-thread"}}
            elif method == "turn/start":
                turn = f"turn-{len(self.turns) + 1}"
                self.turns[params["threadId"]] = turn
                result = {"turn": {"id": turn, "status": "inProgress"}}
            elif method == "turn/steer":
                assert self.turns[params["threadId"]] == params["expectedTurnId"]
                result = {"turnId": params["expectedTurnId"]}
            elif method == "turn/interrupt":
                result = {}
            else:
                raise AssertionError(f"RPC inesperado no teste de recursos: {method}")
            self.changed.notify_all()
        if method == "turn/start":
            self.emit("turn/started", {"threadId": params["threadId"], "turn": result["turn"]})
            self.turn_ready.set()
        elif method == "turn/interrupt":
            self.complete(params["threadId"], status="interrupted")
        return result

    def wait_calls(self, method, count=1):
        with self.changed:
            assert self.changed.wait_for(lambda: sum(name == method for name, _ in self.calls) >= count, timeout=3)
            return [params for name, params in self.calls if name == method]

    def complete(self, thread, *, status="completed"):
        turn = self.turns[thread]
        if status == "completed":
            self.emit("item/completed", {"threadId": thread, "turnId": turn, "item": {"id": "final", "type": "agentMessage", "phase": "final_answer", "text": "Resposta controlada"}})
        self.emit("turn/completed", {"threadId": thread, "turn": {"id": turn, "status": status}})


@pytest.fixture
def resource_gateway(tmp_path: Path, monkeypatch):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    data = root / "configs" / "daemon" / "services" / "telegram"
    data.mkdir(parents=True); workspace.mkdir()
    (root / "configs" / "onmyoji-system.toml").write_text('[codex]\nexecutable="fixture-codex"\nmodel="fixture-model"\nproject_directory=' + json.dumps(workspace.as_posix()) + '\n', encoding="utf-8")
    (root / "configs" / "daemon" / "daemon.toml").write_text('[app_server]\nenabled=true\n', encoding="utf-8")
    (data / "config.toml").write_text('schema_version=2\n[telegram]\nvault_profile="fixture"\ntoken_entry="fixture"\n', encoding="utf-8")
    gateway = Gateway(replace(Settings.load(root, data), busy_input_policy="steer", turn_timeout=10))
    client, api = ResourceClient(), ResourceApi()
    gateway.app_server, gateway.api = client, api
    gateway.contacts.add_owner({"id": 9})
    capabilities = SimpleNamespace(supports=lambda feature: feature in {"base", "steering"}, input_supported=lambda _kind: True)
    gateway.capabilities = capabilities
    monkeypatch.setattr(telegram_execution.CapabilitySet, "from_instance", lambda *_args, **_kwargs: capabilities)
    monkeypatch.setattr(telegram_execution, "record_process", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(telegram_execution, "recover_process", lambda *_args, **_kwargs: SimpleNamespace(process_epoch=None, action="not_recorded"))
    monkeypatch.setattr(gateway, "_schedule_delete", lambda *_args: None)
    gateway._conversation_settings("9")
    with gateway.database_lock, gateway.database:
        gateway.database.execute("UPDATE conversations SET codex_thread_id='persisted-thread' WHERE chat_id='9'")
    yield SimpleNamespace(gateway=gateway, client=client, api=api)
    gateway.stop_event.set()
    with gateway.app_server_lock:
        active = list(gateway.app_turns.values())
        slots = list(gateway._slots.values())
    for turn in active:
        if not turn.completed.is_set(): client.complete(turn.thread_id, status="interrupted")
    with gateway.workers_changed: gateway.workers_changed.notify_all()
    for slot in slots: assert slot.done.wait(3)
    gateway.store.release_lease()


def incoming(identifier, text):
    return {"update_id": identifier, "message": {"message_id": identifier, "chat": {"id": 9, "type": "private"}, "from": {"id": 9}, "text": text}}


def test_idle_resource_recycle_serializes_model_opening_but_not_ingress_reservation(resource_gateway, monkeypatch):
    lab = resource_gateway
    entered, release, model_waiting = threading.Event(), threading.Event(), threading.Event()
    pending = {"changed": True}
    sync = []
    def skills(_launch):
        sync.append("skills")
        if pending["changed"]:
            entered.set(); assert release.wait(3)
            pending["changed"] = False
            return True
        return False
    monkeypatch.setattr(telegram_execution.CodexLaunch, "synchronize_shikigami_skills", skills)
    monkeypatch.setattr(telegram_execution.CodexLaunch, "synchronize_shikigami_agents", lambda _launch: sync.append("profiles") or False)
    monkeypatch.setattr(telegram_execution, "mcp_reconciliation_pending", lambda _root: False)
    actual_app_client = lab.gateway._app_client
    def observing_app_client():
        model_waiting.set()
        return actual_app_client()
    monkeypatch.setattr(lab.gateway, "_app_client", observing_app_client)
    with ThreadPoolExecutor(max_workers=1) as executor:
        recycling = executor.submit(actual_app_client)
        assert entered.wait(1)
        try:
            lab.gateway._receive_update(incoming(1, "Execute depois da revisão completa"))
            assert model_waiting.wait(2)
            with lab.gateway.app_server_lock:
                slot = lab.gateway._slots["9"]
            with lab.gateway.database_lock:
                assert lab.gateway.database.execute("SELECT state FROM inbox_items WHERE id=?", (slot.inbox["id"],)).fetchone() == ("running",)
                assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == ("persisted-thread",)
            assert not slot.done.is_set() and lab.client.calls == []
            assert lab.client.stops == lab.client.starts == 0
        finally:
            release.set()
        assert recycling.result(timeout=3) is lab.client
    started = lab.client.wait_calls("turn/start")[0]
    assert lab.client.turn_ready.wait(2)
    assert started["threadId"] == "persisted-thread"
    assert lab.client.wait_calls("thread/resume")[0]["threadId"] == "persisted-thread"
    assert not any(method == "thread/start" for method, _ in lab.client.calls)
    assert lab.client.stops == lab.client.starts == 1
    assert sync[0:2] == ["skills", "profiles"]
    lab.client.complete("persisted-thread")
    assert slot.done.wait(3)
    lab.api.wait_answer()


def test_active_turn_and_steering_defer_all_resources_until_terminal(resource_gateway, monkeypatch):
    lab = resource_gateway
    pending = {"changed": False}
    sync = []
    def skills(_launch):
        sync.append("skills")
        changed, pending["changed"] = pending["changed"], False
        return changed
    monkeypatch.setattr(telegram_execution.CodexLaunch, "synchronize_shikigami_skills", skills)
    monkeypatch.setattr(telegram_execution.CodexLaunch, "synchronize_shikigami_agents", lambda _launch: sync.append("profiles") or False)
    monkeypatch.setattr(telegram_execution, "mcp_reconciliation_pending", lambda _root: pending["changed"])
    lab.gateway._receive_update(incoming(1, "Comece o trabalho"))
    thread = lab.client.wait_calls("turn/start")[0]["threadId"]
    assert lab.client.turn_ready.wait(2)
    with lab.gateway.app_server_lock:
        slot = lab.gateway._slots["9"]
    initial_sync = list(sync)
    pending["changed"] = True
    assert lab.gateway._app_client() is lab.client
    lab.gateway._receive_update(incoming(2, "Acrescente esta orientação"))
    steering = lab.client.wait_calls("turn/steer")[0]
    assert steering["threadId"] == thread and steering["expectedTurnId"] == lab.client.turns[thread]
    assert lab.gateway._app_client() is lab.client
    assert sync == initial_sync and pending["changed"]
    assert lab.client.stops == lab.client.starts == 0
    lab.client.complete(thread)
    assert slot.done.wait(3)
    lab.api.wait_answer()
    assert lab.gateway._app_client() is lab.client
    assert sync == initial_sync + ["skills", "profiles"]
    assert lab.client.stops == lab.client.starts == 1
    assert sum(method == "turn/start" for method, _ in lab.client.calls) == 1
    with lab.gateway.database_lock:
        assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == (thread,)


def test_saved_executable_waits_for_active_turn_before_opening_new_web_conversation(resource_gateway, monkeypatch):
    lab = resource_gateway
    gateway, client = lab.gateway, lab.client
    gateway.work = threading.BoundedSemaphore(2)
    client.launch_executable = "fixture-codex"
    records = []
    monkeypatch.setattr(telegram_execution, "record_process", lambda _store, _root, executable, _client: records.append(executable))
    monkeypatch.setattr(telegram_execution, "mcp_reconciliation_pending", lambda _root: False)

    start = client.start

    def start_with_saved_executable():
        if not client.running():
            client.launch_executable = telegram_execution.CodexLaunch.from_system(gateway.settings.root).executable
        start()

    monkeypatch.setattr(client, "start", start_with_saved_executable)
    gateway._receive_update(incoming(1, "Inicie o turno atual"))
    first = client.wait_calls("turn/start")[0]
    assert client.turn_ready.wait(2)
    with gateway.app_server_lock:
        previous = gateway._slots["9"]

    pending = threading.Event()
    switch_pending = gateway._codex_switch_pending

    def observe_switch(runtime):
        result = switch_pending(runtime)
        if result:
            pending.set()
        return result

    monkeypatch.setattr(gateway, "_codex_switch_pending", observe_switch)
    config = gateway.settings.root / "configs" / "onmyoji-system.toml"
    owner = "c" * 64
    with gateway.store.lock:
        config.write_text(config.read_text(encoding="utf-8").replace("fixture-codex", "new-codex"), encoding="utf-8")
        conversation = gateway.store.web_create(owner)["id"]
        gateway.store.web_submit(owner, conversation, "1" * 16, "Comece com o Codex selecionado")
    gateway._wake_worker("web:" + conversation)
    assert pending.wait(2)
    assert gateway._app_client() is client
    assert client.stops == 0 and records == ["fixture-codex"]
    with gateway.app_server_lock:
        assert "web:" + conversation not in gateway._slots

    client.complete(first["threadId"])
    assert previous.done.wait(3)
    gateway._app_client()
    second = client.wait_calls("turn/start", count=2)[1]
    assert second["threadId"] == "new-thread"
    assert client.stops == client.starts == 1
    assert records == ["fixture-codex", "new-codex"]
    client.complete(second["threadId"])


def test_in_place_update_waits_for_active_turn_and_starts_new_process_at_same_path(resource_gateway, monkeypatch):
    gateway, client = resource_gateway.gateway, resource_gateway.client
    gateway.work = threading.BoundedSemaphore(2)
    executable = gateway.settings.root / "codex.exe"
    executable.write_bytes(b"before")
    client.launch_executable = str(executable)
    config = gateway.settings.root / "configs" / "onmyoji-system.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace('"fixture-codex"', json.dumps(str(executable))),
        encoding="utf-8",
    )
    replacement = ResourceClient()
    replacement.launch_executable = client.launch_executable
    replacement.process_epoch = "updated-epoch"
    monkeypatch.setattr(telegram_execution, "CodexAppServer", lambda *_args, **_kwargs: replacement)
    monkeypatch.setattr(telegram_execution, "mcp_reconciliation_pending", lambda _root: False)
    checkpoints = []
    monkeypatch.setattr(telegram_execution, "record_process", lambda *_args: checkpoints.append(executable.read_bytes()))
    monkeypatch.setattr(telegram_execution, "mark_stopped", lambda _store, epoch: checkpoints.append(epoch))

    gateway._receive_update(incoming(1, "Inicie o turno atual"))
    first = client.wait_calls("turn/start")[0]
    assert client.turn_ready.wait(2)
    owner = "d" * 64
    ready_to_update = threading.Event()
    finish_update = threading.Event()

    def update():
        with gateway.codex_binary_maintenance(lambda: False, timeout=3):
            ready_to_update.set()
            assert finish_update.wait(3)
            executable.write_bytes(b"after")

    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(update)
        try:
            assert gateway._codex_update_pending.wait(2)
            identifier = gateway.store.web_create(owner)["id"]
            gateway.store.web_submit(owner, identifier, "1" * 16, "Aguarde a atualização")
            gateway._wake_worker("web:" + identifier)
            assert not ready_to_update.is_set() and client.stops == 0

            client.complete(first["threadId"])
            assert ready_to_update.wait(2)
            assert client.retired and client.stops == 1
            assert checkpoints == [b"before", "resource-epoch-0"]
            with gateway.app_server_lock:
                assert "web:" + identifier not in gateway._slots
            with pytest.raises(CodexProtocolError, match="está sendo atualizado"):
                gateway._app_client()
            with pytest.raises(CodexMaintenanceError) as failure:
                with gateway.codex_binary_maintenance(lambda: False, timeout=3):
                    pytest.fail("uma segunda atualização não pode adquirir a mesma reserva")
            assert failure.value.code == "codex_update_busy"
        finally:
            finish_update.set()
        result.result(timeout=3)

    second = replacement.wait_calls("turn/start")[0]
    assert gateway.app_server is replacement
    assert checkpoints == [b"before", "resource-epoch-0", b"after"]
    replacement.complete(second["threadId"])


def test_in_place_update_does_not_mutate_if_previous_process_did_not_exit(resource_gateway, monkeypatch):
    gateway, client = resource_gateway.gateway, resource_gateway.client
    client.process = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(telegram_execution, "mcp_reconciliation_pending", lambda _root: False)
    with pytest.raises(CodexMaintenanceError) as failure:
        with gateway.codex_binary_maintenance(lambda: False, timeout=3):
            pytest.fail("o executável deve permanecer intacto enquanto o processo anterior estiver vivo")
    assert failure.value.code == "codex_stop_unconfirmed"
    assert not gateway._codex_update_pending.is_set()


def test_cancelled_update_preserves_busy_app_server_and_releases_admission(resource_gateway):
    gateway, client = resource_gateway.gateway, resource_gateway.client
    client.busy = True
    cancelled = threading.Event()

    def update():
        with gateway.codex_binary_maintenance(cancelled.is_set, timeout=3):
            pytest.fail("uma atualização cancelada não pode modificar o executável")

    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(update)
        try:
            assert gateway._codex_update_pending.wait(2)
        finally:
            cancelled.set()
        with pytest.raises(CodexMaintenanceError) as failure:
            result.result(timeout=3)

    assert failure.value.code == "codex_update_cancelled"
    assert gateway.app_server is client and client.running() and not client.retired
    assert not gateway._codex_update_pending.is_set()
