"""Contratos do transporte App Server sem rede ou contas reais."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from onmyoji_daemon import codex_app_server as transport
from onmyoji_daemon.codex_app_server import CodexAppServer, CodexProtocolError


class Stream:
    def __init__(self):
        self.lines = queue.Queue()

    def readline(self, _size=-1):
        return self.lines.get()

    def emit(self, value):
        self.lines.put(json.dumps(value) + "\n")

    def close(self):
        self.lines.put("")

    def __iter__(self):
        return self

    def __next__(self):
        value = self.readline()
        if not value:
            raise StopIteration
        return value


class Process:
    def __init__(self):
        self.stdout, self.stderr = Stream(), Stream()
        self.stdin = SimpleNamespace(write=self.write, flush=lambda: None)
        self.messages = []
        self.on_write = None
        self.exit_code = None
        self.response_events = {}

    def write(self, raw):
        message = json.loads(raw)
        self.messages.append(message)
        if self.on_write and self.on_write(message):
            return len(raw)
        if "method" in message and "id" in message:
            self.stdout.emit({"id": message["id"], "result": {"ok": True}})
        if "method" not in message:
            self.response_events.setdefault(message["id"], threading.Event()).set()
        return len(raw)

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.exit_code = -15
        self.stdout.close()
        self.stderr.close()

    def wait(self, timeout=None):
        return self.exit_code

    def kill(self):
        self.terminate()


def wait(event):
    assert event.wait(2), "A fronteira de protocolo esperada não foi observada"


def configure(monkeypatch, tmp_path, processes, **options):
    pending = iter(processes)
    monkeypatch.setattr(transport.subprocess, "Popen", lambda *_args, **_kwargs: next(pending))
    launch = SimpleNamespace(app_server_launch=lambda: (["codex", "app-server"], tmp_path, {}))
    monkeypatch.setattr(transport.CodexLaunch, "from_system", lambda _root: launch)
    return CodexAppServer(SimpleNamespace(root=tmp_path), **options)


@pytest.fixture
def connected(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process])
    client.start()
    try:
        yield client, process
    finally:
        client.stop()


def test_handshake_and_rpc_correlate_without_restarting_process(connected):
    client, process = connected
    epoch = client.process_epoch
    assert process.messages[0]["method"] == "initialize"
    assert process.messages[1]["method"] == "initialized"
    assert client.request("thread/resume", {"threadId": "saved"}) == {"ok": True}
    client.start()
    assert client.process_epoch == epoch == client.epoch
    assert client.pending_count == 0
    assert [m["method"] for m in process.messages].count("initialize") == 1


@pytest.mark.parametrize("unsupported_code", [None, -32600, -32601])
def test_registers_only_managed_skills_before_serving_projects(monkeypatch, tmp_path, unsupported_code):
    from onmyoji_daemon.shikigami_skills import ShikigamiSkillMaterializer

    canonical = tmp_path / "shikigami-skills" / "shared"
    canonical.mkdir(parents=True)
    (canonical / "SKILL.md").write_text("Fixture da skill.", encoding="utf-8")
    configuration = tmp_path / "configs" / "shikigami" / "skills.toml"
    configuration.parent.mkdir(parents=True)
    configuration.write_text('schema_version=1\n[skills.shared]\nenabled=true\nmode="managed_copy"\n', encoding="utf-8")
    materializer = ShikigamiSkillMaterializer(tmp_path)
    materializer.synchronize(tmp_path)
    (materializer.target(tmp_path, "private")).mkdir()
    process = Process()
    if unsupported_code is not None:
        def reject_registration(message):
            if message["method"] == "skills/extraRoots/set":
                process.stdout.emit({"id": message["id"], "error": {"code": unsupported_code, "message": "Unknown method"}})
                return True
            return False

        process.on_write = reject_registration
    client = configure(monkeypatch, tmp_path, [process])
    try:
        client.request("thread/start", {"cwd": str(tmp_path / "project")})
        assert [message["method"] for message in process.messages] == [
            "initialize", "initialized", "skills/extraRoots/set", "thread/start",
        ]
        assert process.messages[2]["params"] == {"extraRoots": [str(materializer.target(tmp_path, "shared"))]}
    finally:
        client.stop()


def test_retired_client_does_not_restart_through_an_existing_reference(tmp_path):
    client = CodexAppServer(SimpleNamespace(root=tmp_path))
    assert client.retire_if_idle()
    with pytest.raises(CodexProtocolError, match="encerrado para atualização") as failure:
        client.request("model/list")
    assert failure.value.kind == "not_sent"


def test_menu_request_cannot_block_notifications_or_rpc_acknowledgements(connected):
    client, process = connected
    entered, release, same_thread, other_thread = [threading.Event() for _ in range(4)]
    contexts = []

    def menu(_method, _params, context):
        contexts.append(context)
        entered.set()
        wait(release)
        return {"choice": "approved"}

    def event(method, params, context):
        if method == "item/completed":
            contexts.append(context)
            (same_thread if params["threadId"] == "a" else other_thread).set()

    client.request_event_handler, client.event_handler = menu, event
    process.stdout.emit({"id": 500, "method": "tool/ask", "params": {"threadId": "a"}})
    wait(entered)
    process.stdout.emit({"method": "item/completed", "params": {"threadId": "a"}})
    process.stdout.emit({"method": "item/completed", "params": {"threadId": "b"}})
    wait(same_thread)
    wait(other_thread)
    assert client.busy
    assert client.request("thread/read") == {"ok": True}
    release.set()
    wait(process.response_events.setdefault(500, threading.Event()))
    assert contexts[0]["rpc_id"] == contexts[0]["request_id"] == 500
    assert all(context["process_epoch"] == client.process_epoch for context in contexts)


def test_slow_notification_preserves_thread_order_and_other_conversation(connected):
    client, process = connected
    entered, release, same_done, other_done = [threading.Event() for _ in range(4)]
    observed = []

    def event(_method, params, _context):
        if "n" not in params:
            return
        if params["n"] == 1:
            entered.set()
            wait(release)
        observed.append(params["n"])
        if params["n"] == 2:
            same_done.set()
        if params["n"] == 3:
            other_done.set()

    client.event_handler = event
    process.stdout.emit({"method": "item/completed", "params": {"threadId": "a", "n": 1}})
    wait(entered)
    process.stdout.emit({"method": "turn/completed", "params": {"threadId": "a", "n": 2}})
    process.stdout.emit({"method": "item/completed", "params": {"threadId": "b", "n": 3}})
    wait(other_done)
    assert 2 not in observed
    release.set()
    wait(same_done)
    assert observed.index(1) < observed.index(2)


def test_eof_resolves_written_request_as_unknown_without_waiting_timeout(connected):
    client, process = connected
    lost = threading.Event()
    client.event_handler = lambda method, _params, _context: lost.set() if method == "transport/lost" else None

    def write(message):
        if message.get("method") == "turn/start":
            process.stdout.close()
            return True
        return False

    process.on_write = write
    with pytest.raises(CodexProtocolError) as failure:
        client.request("turn/start", timeout=20)
    assert failure.value.kind == "transport_lost"
    assert failure.value.written and failure.value.acceptance_unknown
    assert failure.value.method == "turn/start"
    assert failure.value.process_epoch == client.process_epoch
    assert client.pending_count == 0
    wait(lost)


def test_rpc_timeout_never_retries_and_late_ack_is_observable(connected):
    client, process = connected
    late = threading.Event()
    replies = []
    client.event_handler = lambda method, params, _context: (replies.append(params), late.set()) if method == "transport/late_response" else None
    process.on_write = lambda message: message.get("method") == "turn/steer"
    with pytest.raises(CodexProtocolError) as failure:
        client.request("turn/steer", {"expectedTurnId": "t"}, timeout=0.02)
    assert failure.value.kind == "uncertain" and failure.value.written
    assert len([m for m in process.messages if m.get("method") == "turn/steer"]) == 1
    process.stdout.emit({"id": failure.value.request_id, "result": {"turnId": "t"}})
    wait(late)
    assert replies[0]["result"]["turnId"] == "t"
    assert client.running()


def test_tracked_request_commits_identity_before_any_write(connected):
    client, process = connected
    observed, order = [], []

    def observer(identity):
        assert not any(message.get("method") == "turn/start" for message in process.messages)
        observed.append(identity)
        order.append("persisted")

    def write(message):
        if message.get("method") == "turn/start":
            assert order == ["persisted"]
            order.append("written")
        return False

    process.on_write = write
    assert client.request_tracked("turn/start", {"input": "private content"}, observer=observer) == {"ok": True}
    request = next(message for message in process.messages if message.get("method") == "turn/start")
    assert observed == [{"process_epoch": client.process_epoch, "rpc_id": request["id"], "method": "turn/start"}]
    assert order == ["persisted", "written"]
    assert client.pending_count == 0


def test_tracked_request_observer_failure_never_queues_or_writes(connected):
    client, process = connected
    observed = []

    def observer(identity):
        observed.append(identity)
        raise OSError("private database contents must not escape")

    with pytest.raises(CodexProtocolError) as failure:
        client.request_tracked("turn/start", observer=observer)
    assert failure.value.kind == "not_sent" and not failure.value.written
    assert failure.value.method == "turn/start"
    assert failure.value.request_id == observed[0]["rpc_id"]
    assert failure.value.process_epoch == observed[0]["process_epoch"] == client.process_epoch
    assert "private database" not in str(failure.value)
    assert client.pending_count == 0 and client.running()
    assert client.request("barrier") == {"ok": True}
    assert not any(message.get("method") == "turn/start" for message in process.messages)


@pytest.mark.parametrize("reply", [
    {"result": {"turn": {"id": "turn-1"}}},
    {"error": {"code": -32602, "message": "definitive rejection"}},
])
def test_tracked_timeout_preserves_authenticated_late_reply_identity(connected, reply):
    client, process = connected
    late = threading.Event()
    observed, received = [], []

    def event(method, params, context):
        if method == "transport/late_response":
            received.append((params, context))
            late.set()

    client.event_handler = event
    process.on_write = lambda message: message.get("method") == "turn/start"
    with pytest.raises(CodexProtocolError) as failure:
        client.request_tracked("turn/start", observer=observed.append, timeout=0.02)
    assert failure.value.kind == "uncertain" and failure.value.written
    assert client.pending_count == 0
    identity = observed[0]
    response = {"id": identity["rpc_id"], **reply}
    process.stdout.emit(response)
    wait(late)
    assert received[0][0] == response
    assert received[0][1]["process_epoch"] == identity["process_epoch"]
    assert received[0][1]["rpc_id"] == identity["rpc_id"]
    assert received[0][1]["transport_generated"] is True
    assert len([message for message in process.messages if message.get("method") == "turn/start"]) == 1
    assert client.running()


def test_server_notification_cannot_claim_transport_generated_late_reply(connected):
    client, process = connected
    seen, received = threading.Event(), []
    client.event_handler = lambda method, params, context: (received.append((method, params, context)), seen.set())
    process.stdout.emit({"method": "transport/late_response", "params": {"id": 5, "result": {}, "transport_generated": True}})
    wait(seen)
    assert received[0][0] == "transport/late_response"
    assert "transport_generated" not in received[0][2]


@pytest.mark.parametrize("reply,expected_kind", [
    ({"result": {"turn": {"id": "confirmed"}}}, None),
    ({"error": {"code": -32602, "message": "rejected at deadline"}}, "rejected"),
])
def test_response_at_timeout_boundary_is_not_lost(connected, monkeypatch, reply, expected_kind):
    client, process = connected
    written = threading.Event()

    def write(message):
        if message.get("method") == "turn/start":
            written.set()
            return True
        return False

    def observer(identity):
        pending = client.pending[identity["rpc_id"]]
        original_get = pending.response.get

        def boundary_get(block=True, timeout=None):
            if timeout is not None:
                wait(written)
                # A response was admitted immediately after Queue.get's
                # deadline, before the caller retires its pending entry.
                response = {"id": identity["rpc_id"], **reply}
                assert client._consume_frame(client._runtime, json.dumps(response) + "\n")
                raise queue.Empty
            return original_get(block=block, timeout=timeout)

        monkeypatch.setattr(pending.response, "get", boundary_get)

    process.on_write = write
    if expected_kind:
        with pytest.raises(CodexProtocolError) as failure:
            client.request_tracked("turn/start", observer=observer, timeout=1)
        assert failure.value.kind == expected_kind
    else:
        assert client.request_tracked("turn/start", observer=observer, timeout=1) == reply["result"]
    assert client.pending_count == 0 and client.running()
    assert len([message for message in process.messages if message.get("method") == "turn/start"]) == 1


def test_tracked_request_uses_epoch_of_each_process(monkeypatch, tmp_path):
    first, second = Process(), Process()
    client = configure(monkeypatch, tmp_path, [first, second])
    identities = []
    try:
        assert client.request_tracked("turn/start", observer=identities.append) == {"ok": True}
        first_epoch = client.process_epoch
        client.stop()
        assert client.request_tracked("turn/start", observer=identities.append) == {"ok": True}
        assert identities[0]["process_epoch"] == first_epoch
        assert identities[1]["process_epoch"] == client.process_epoch != first_epoch
        assert identities[0]["rpc_id"] != identities[1]["rpc_id"]
        assert all(identity["method"] == "turn/start" for identity in identities)
    finally:
        client.stop()


def test_timeout_before_writer_starts_cancels_queued_operation(connected):
    client, process = connected
    blocked, release, finished = [threading.Event() for _ in range(3)]

    def write(message):
        if message.get("method") == "block":
            blocked.set()
            wait(release)
        return False

    process.on_write = write
    worker = threading.Thread(target=lambda: (client.notify("block"), finished.set()))
    worker.start()
    wait(blocked)
    with pytest.raises(CodexProtocolError) as failure:
        client.request("turn/start", timeout=0.02)
    assert failure.value.kind == "not_sent" and not failure.value.written
    release.set()
    wait(finished)
    assert client.request("barrier") == {"ok": True}
    assert not any(m.get("method") == "turn/start" for m in process.messages)
    worker.join(2)


def test_structured_rejection_and_safe_error_detail(connected):
    client, process = connected

    def write(message):
        if message.get("method") == "turn/steer":
            process.stdout.emit({"id": message["id"], "error": {"code": -32600, "message": "thread not found token=private https://secret.example/a", "data": {"reason": "turnNotActive"}}})
            return True
        return False

    process.on_write = write
    with pytest.raises(CodexProtocolError) as failure:
        client.request("turn/steer")
    assert failure.value.definitive_rejection and not failure.value.acceptance_unknown
    assert failure.value.rpc_code == -32600
    assert failure.value.rpc_data == {"reason": "turnNotActive"}
    assert "thread not found" in str(failure.value)
    assert "private" not in str(failure.value) and "secret.example" not in str(failure.value)


def test_duplicate_server_request_is_executed_and_answered_once(connected):
    client, process = connected
    calls, observed = [], threading.Event()
    client.request_handler = lambda method, params: calls.append((method, params)) or {"ok": True}
    client.notification_handler = lambda _method, _params: observed.set()
    message = {"id": 700, "method": "tool/send", "params": {"threadId": "a"}}
    process.stdout.emit(message)
    process.stdout.emit(message)
    wait(process.response_events.setdefault(700, threading.Event()))
    process.stdout.emit(message)
    process.stdout.emit({"method": "barrier", "params": {"threadId": "a"}})
    wait(observed)
    assert len(calls) == 1
    assert len([m for m in process.messages if m.get("id") == 700]) == 1


def test_server_request_limit_rejects_without_blocking_reader(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], request_limit=1)
    entered, release = threading.Event(), threading.Event()
    client.request_handler = lambda _method, _params: (entered.set(), wait(release), {"ok": True})[-1]
    client.start()
    try:
        process.stdout.emit({"id": 800, "method": "menu", "params": {}})
        wait(entered)
        process.stdout.emit({"id": 801, "method": "send", "params": {}})
        wait(process.response_events.setdefault(801, threading.Event()))
        rejected = next(m for m in process.messages if m.get("id") == 801)
        assert rejected["error"]["code"] == -32001
        assert client.request("ping") == {"ok": True}
        release.set()
        wait(process.response_events.setdefault(800, threading.Event()))
    finally:
        release.set()
        client.stop()


def test_notification_overflow_is_explicit_process_loss(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], event_limit=1, event_workers=1, event_drain_timeout=0.02)
    entered, release, lost = [threading.Event() for _ in range(3)]
    reasons = []

    def event(method, params, _context):
        if method == "transport/lost":
            reasons.append(params)
            lost.set()
        else:
            entered.set()
            wait(release)

    client.event_handler = event
    client.start()
    try:
        for n in range(3):
            process.stdout.emit({"method": "item/completed", "params": {"threadId": "a", "n": n}})
            if n == 0:
                wait(entered)
        wait(lost)
        assert reasons == [{"reason": "drain_incomplete", "cause": "event_overflow", "events_drained": False}]
        assert client.draining and not client.running()
    finally:
        release.set()
        client.stop()


def test_default_accepts_a_large_item_completion_without_restarting(connected):
    client, process = connected
    epoch = client.process_epoch
    received = threading.Event()
    results = []
    image_result = "x" * 4_387_764

    def event(method, params, _context):
        if method == "item/completed":
            results.append(params["item"]["result"])
            received.set()

    client.event_handler = event
    process.stdout.emit({"method": "item/completed", "params": {
        "threadId": "thread", "item": {"type": "extension", "result": image_result},
    }})
    wait(received)
    assert results == [image_result]
    with pytest.raises(CodexProtocolError) as failure:
        client.request("turn/start", {"input": image_result})
    assert failure.value.kind == "not_sent"
    assert client.request("ping") == {"ok": True}
    assert client.process_epoch == epoch


@pytest.mark.parametrize("raw,reason", [("not json\n", "invalid_json"), ("[]\n", "invalid_envelope"), ("x" * 600, "frame_too_large")])
def test_invalid_inbound_frames_fail_closed(monkeypatch, tmp_path, raw, reason):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], max_frame_bytes=512)
    observed, reasons = threading.Event(), []
    client.event_handler = lambda method, params, _context: (reasons.append(params["reason"]), observed.set()) if method == "transport/lost" else None
    client.start()
    try:
        process.stdout.lines.put(raw)
        wait(observed)
        assert reasons == [reason]
    finally:
        client.stop()


def test_oversized_outbound_is_not_sent_and_keeps_process_available(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], max_frame_bytes=512)
    client.start()
    try:
        with pytest.raises(CodexProtocolError) as failure:
            client.request("turn/start", {"input": "x" * 600})
        assert failure.value.kind == "not_sent"
        assert client.running()
        assert client.request("ping") == {"ok": True}
    finally:
        client.stop()


def test_server_requests_without_handler_fail_and_handler_exception_is_sanitized(connected):
    client, process = connected
    process.stdout.emit({"id": 901, "method": "tool", "params": {}})
    wait(process.response_events.setdefault(901, threading.Event()))
    assert next(m for m in process.messages if m.get("id") == 901)["error"]["code"] == -32000

    def bad_handler(_method, _params):
        raise ValueError("secret=never-expose-me")

    client.request_handler = bad_handler
    process.stdout.emit({"id": 902, "method": "tool", "params": {}})
    wait(process.response_events.setdefault(902, threading.Event()))
    assert "never-expose-me" not in json.dumps(process.messages)


def test_restart_changes_epoch_and_old_runtime_cannot_complete_new_request(monkeypatch, tmp_path):
    first, second = Process(), Process()
    client = configure(monkeypatch, tmp_path, [first, second])
    client.start()
    first_epoch, old_runtime = client.epoch, client._runtime
    client.stop()
    client.start()
    try:
        assert client.epoch != first_epoch
        assert old_runtime.closed.is_set()
        assert client.wait_events(first_epoch, timeout=0.1)
        assert client.request("thread/resume") == {"ok": True}
        assert second.messages[0]["method"] == "initialize"
    finally:
        client.stop()


def test_stderr_does_not_store_raw_diagnostic_payload(connected):
    client, process = connected
    process.stderr.lines.put("private user content token=abc\n")
    process.stderr.close()
    client.stderr_reader.join(2)
    assert client.last_error == "Codex App Server emitiu diagnóstico em stderr"


@pytest.mark.parametrize("options", [{"event_limit": 0}, {"request_limit": 0}, {"event_workers": 0}, {"request_workers": 0}, {"max_frame_bytes": 0}, {"event_limit": None}, {"request_limit": True}, {"request_workers": 2.5}, {"max_frame_bytes": float("inf")}])
def test_invalid_transport_limits_are_rejected(tmp_path, options):
    with pytest.raises(ValueError, match="limits"):
        CodexAppServer(SimpleNamespace(root=tmp_path), **options)


def test_launch_configuration_failure_is_not_sent(monkeypatch, tmp_path):
    def broken(_root):
        raise transport.CodexExecutionError("invalid launch")

    monkeypatch.setattr(transport.CodexLaunch, "from_system", broken)
    client = CodexAppServer(SimpleNamespace(root=tmp_path))
    with pytest.raises(CodexProtocolError) as failure:
        client.request("thread/start")
    assert failure.value.kind == "not_sent"
    assert client.pending_count == 0
    client.stop()


@pytest.mark.parametrize("message,reason", [
    ({"id": True, "result": {}}, "invalid_response"),
    ({"result": {}}, "invalid_response"),
    ({"id": 1, "result": {}, "error": {}}, "invalid_response"),
    ({"id": False, "method": "tool"}, "invalid_request_id"),
    ({"id": None, "method": "tool"}, "invalid_request_id"),
    ({"unrecognized": "content"}, "invalid_envelope"),
])
def test_malformed_rpc_identity_never_aliases_another_request(connected, message, reason):
    client, process = connected
    seen, reasons = threading.Event(), []
    client.event_handler = lambda method, params, _context: (reasons.append(params["reason"]), seen.set()) if method == "transport/lost" else None
    process.stdout.emit(message)
    wait(seen)
    assert reasons == [reason]


def test_concurrent_start_uses_one_process_and_one_handshake(monkeypatch, tmp_path):
    process = Process()
    handshake, first_done, second_done = [threading.Event() for _ in range(3)]

    def write(message):
        if message.get("method") == "initialize":
            handshake.set()
            return True
        return False

    process.on_write = write
    client = configure(monkeypatch, tmp_path, [process])
    errors = []

    def run(done):
        try:
            assert client.request("thread/read") == {"ok": True}
        except Exception as error:
            errors.append(error)
        finally:
            done.set()

    first = threading.Thread(target=run, args=(first_done,))
    second = threading.Thread(target=run, args=(second_done,))
    first.start()
    wait(handshake)
    second.start()
    process.stdout.emit({"id": process.messages[0]["id"], "result": {}})
    try:
        wait(first_done)
        wait(second_done)
        assert errors == []
        assert len([m for m in process.messages if m.get("method") == "initialize"]) == 1
    finally:
        client.stop()
        first.join(2)
        second.join(2)


def test_client_pending_limit_rejects_before_writing(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], request_limit=1)
    client.start()
    written, completed = threading.Event(), threading.Event()
    values = []

    def write(message):
        if message.get("method") == "slow":
            written.set()
            return True
        return False

    process.on_write = write
    worker = threading.Thread(target=lambda: (values.append(client.request("slow")), completed.set()))
    worker.start()
    wait(written)
    try:
        with pytest.raises(CodexProtocolError) as failure:
            client.request("turn/start")
        assert failure.value.kind == "not_sent"
        assert not any(m.get("method") == "turn/start" for m in process.messages)
        slow = next(m for m in process.messages if m.get("method") == "slow")
        process.stdout.emit({"id": slow["id"], "result": {"finished": True}})
        wait(completed)
        assert values == [{"finished": True}]
    finally:
        client.stop()
        worker.join(2)


def test_write_failure_is_unknown_and_does_not_retry(connected):
    client, process = connected

    def write(message):
        if message.get("method") == "turn/start":
            raise BrokenPipeError("password=private")
        return False

    process.on_write = write
    with pytest.raises(CodexProtocolError) as failure:
        client.request("turn/start")
    assert failure.value.acceptance_unknown and failure.value.written
    assert "private" not in str(failure.value)
    assert len([m for m in process.messages if m.get("method") == "turn/start"]) == 1


def test_initialization_rejection_is_not_hidden(monkeypatch, tmp_path):
    process = Process()

    def write(message):
        if message.get("method") == "initialize":
            process.stdout.emit({"id": message["id"], "error": {"code": -32600, "message": "unsupported capability"}})
            return True
        return False

    process.on_write = write
    client = configure(monkeypatch, tmp_path, [process])
    with pytest.raises(CodexProtocolError) as failure:
        client.start()
    assert failure.value.kind == "rejected"
    assert client.state == "lost"
    assert not any(m.get("method") == "initialized" for m in process.messages)
    client.stop()


def test_event_handler_failure_triggers_explicit_recovery(connected):
    client, process = connected
    lost = threading.Event()
    reasons = []

    def event(method, params, _context):
        if method == "transport/lost":
            reasons.append(params["reason"])
            lost.set()
        else:
            raise ValueError("user input should not be logged")

    client.event_handler = event
    process.stdout.emit({"method": "item/completed", "params": {"threadId": "a"}})
    wait(lost)
    assert reasons == ["event_handler_failed"]
    assert "user input" not in client.last_error


def test_conflicting_reuse_of_server_request_id_fails_closed(connected):
    client, process = connected
    seen, reasons, calls = threading.Event(), [], []
    client.request_handler = lambda method, params: calls.append((method, params)) or {}
    client.event_handler = lambda method, params, _context: (reasons.append(params["reason"]), seen.set()) if method == "transport/lost" else None
    process.stdout.emit({"id": 903, "method": "tool/send", "params": {"threadId": "a", "text": "first"}})
    wait(process.response_events.setdefault(903, threading.Event()))
    process.stdout.emit({"id": 903, "method": "tool/send", "params": {"threadId": "a", "text": "changed"}})
    wait(seen)
    assert reasons == ["request_identity_conflict"]
    assert len(calls) == 1


def test_stop_escalates_a_process_that_does_not_terminate(monkeypatch, tmp_path):
    class Unresponsive(Process):
        killed = False

        def terminate(self):
            pass

        def wait(self, timeout=None):
            if not self.killed:
                raise subprocess.TimeoutExpired("fake", timeout)
            return self.exit_code

        def kill(self):
            self.killed = True
            super().terminate()

    process = Unresponsive()
    client = configure(monkeypatch, tmp_path, [process])
    client.start()
    client.stop()
    assert process.killed
    assert client.state == "stopped" and client.process is None


def test_native_stdio_process_handshake_unicode_and_eof(monkeypatch, tmp_path):
    """Exercita pipes reais do SO com servidor fictício, sem rede nem Codex autenticado."""
    program = tmp_path / "fake_app_server.py"
    program.write_text('''import json
import sys
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "exit":
        break
    if "id" in message:
        print(json.dumps({"id": message["id"], "result": message.get("params") or {}}, ensure_ascii=False), flush=True)
''', encoding="utf-8")
    environment = {**os.environ, "PYTHONUTF8": "1"}
    launch = SimpleNamespace(app_server_launch=lambda: ([sys.executable, "-B", str(program)], tmp_path, environment))
    monkeypatch.setattr(transport.CodexLaunch, "from_system", lambda _root: launch)
    client = CodexAppServer(SimpleNamespace(root=tmp_path))
    client.start()
    try:
        assert client.request("echo", {"text": "ação e informações"}) == {"text": "ação e informações"}
        with pytest.raises(CodexProtocolError) as failure:
            client.request("exit", timeout=20)
        assert failure.value.kind == "transport_lost" and failure.value.written
    finally:
        client.stop()


def test_lost_waits_for_admitted_events_but_pending_rpc_fails_immediately(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], event_drain_timeout=2)
    entered, release, written, rpc_failed, lost = [threading.Event() for _ in range(5)]
    order, failures = [], []

    def event(method, _params, _context):
        if method == "item/completed":
            entered.set()
            wait(release)
        order.append(method)
        if method == "transport/lost":
            lost.set()

    def write(message):
        if message.get("method") == "slow":
            written.set()
            return True
        return False

    def request():
        try:
            client.request("slow", timeout=20)
        except CodexProtocolError as error:
            failures.append(error)
            rpc_failed.set()

    client.event_handler, process.on_write = event, write
    client.start()
    epoch = client.epoch
    worker = threading.Thread(target=request)
    worker.start()
    wait(written)
    process.stdout.emit({"method": "item/completed", "params": {"threadId": "a"}})
    wait(entered)
    process.stdout.emit({"method": "turn/completed", "params": {"threadId": "a"}})
    process.stdout.close()
    try:
        wait(rpc_failed)
        assert failures[0].kind == "transport_lost"
        assert not client.wait_events(epoch, timeout=0.01)
        assert not lost.is_set() and order == []
        release.set()
        assert client.wait_events(epoch, timeout=2)
        wait(lost)
        assert order == ["item/completed", "turn/completed", "transport/lost"]
    finally:
        release.set()
        client.stop()
        worker.join(2)


def test_blocked_event_handler_has_finite_drain_and_explicit_incomplete_reason(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], event_drain_timeout=0.02)
    entered, release, lost = threading.Event(), threading.Event(), threading.Event()
    reported = []

    def event(method, params, _context):
        if method == "transport/lost":
            reported.append(params)
            lost.set()
        else:
            entered.set()
            wait(release)

    client.event_handler = event
    client.start()
    epoch = client.epoch
    process.stdout.emit({"method": "turn/completed", "params": {"threadId": "a"}})
    wait(entered)
    process.stdout.close()
    try:
        wait(lost)
        assert reported == [{"reason": "drain_incomplete", "cause": "eof", "events_drained": False}]
        assert not client.wait_events(epoch, timeout=0)
        assert not client.running()
        release.set()
        assert client.wait_events(epoch, timeout=2)
    finally:
        release.set()
        client.stop()


def test_frame_in_dispatch_before_process_loss_is_not_orphaned(monkeypatch, tmp_path):
    process = Process()
    client = configure(monkeypatch, tmp_path, [process], event_drain_timeout=2)
    entered, release, lost = threading.Event(), threading.Event(), threading.Event()
    order = []
    original = client._dispatch_event

    def hold_dispatch(runtime, method, params, context):
        if method == "turn/completed":
            entered.set()
            wait(release)
        original(runtime, method, params, context)

    client._dispatch_event = hold_dispatch
    client.event_handler = lambda method, _params, _context: (order.append(method), lost.set() if method == "transport/lost" else None)
    client.start()
    epoch = client.epoch
    process.stdout.emit({"method": "turn/completed", "params": {"threadId": "a"}})
    wait(entered)
    client.stop()
    try:
        assert not client.wait_events(epoch, timeout=0)
        assert not lost.is_set()
        release.set()
        assert client.wait_events(epoch, timeout=2)
        wait(lost)
        assert order == ["turn/completed", "transport/lost"]
    finally:
        release.set()
        client.stop()


def test_wait_events_unknown_epoch_does_not_claim_proof_of_drain(connected):
    client, _process = connected
    assert not client.wait_events("unknown", timeout=0)
    assert client.wait_events(client.epoch, timeout=0.1)


@pytest.mark.parametrize("timeout", [-1, None, True, float("inf"), float("nan")])
def test_event_drain_rejects_unbounded_or_invalid_timeout(connected, timeout):
    client, _process = connected
    with pytest.raises(ValueError, match="timeout"):
        client.wait_events(client.epoch, timeout=timeout)


def test_logout_sends_unit_rpc_without_params(connected):
    """O contrato do App Server distingue params ausente de params={}."""
    client, process = connected
    assert client.request("account/logout", {}) == {"ok": True}
    messages = [item for item in process.messages if item.get("method") == "account/logout"]
    assert len(messages) == 1
    assert "params" not in messages[0]
    assert isinstance(messages[0]["id"], int)

