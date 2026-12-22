"""Contratos da publicação a quente e dos limites comuns a todas as origens."""
from dataclasses import replace
from http.client import HTTPConnection
import json
import threading
import time

import pytest

from onmyoji_daemon.execution_gateway.execution_policy import read_policy
from onmyoji_daemon.execution_gateway.runtime_limits import ConversationCapacity, TurnDeadline
from onmyoji_daemon.telegram_persistence import GatewayPersistenceError
from onmyoji_daemon.web_conversations.execution_settings import execution_settings
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import EXECUTION_SETTINGS_PATH, WebConversationsServer
from .test_web_gateway_execution import web_gateway, wait_idle


def publish(gateway, **changes):
    current = execution_settings(gateway)
    return execution_settings(gateway, {"revision": current["revision"], "settings": current["settings"] | changes})


def test_published_policy_is_available_from_admin_http_without_chat(web_gateway):
    gateway, _ = web_gateway
    service = WebConversationsServer(gateway, conversations_enabled=False)
    service.start()

    def request(method, data=None, *, token=service.server.token, path=EXECUTION_SETTINGS_PATH):
        client = HTTPConnection(*service.server.server_address, timeout=5)
        try:
            client.request(method, path, None if data is None else json.dumps(data), headers={
                "Authorization": "Bearer " + token,
                "X-Onmyoji-Principal": "a" * 64,
                "Content-Type": "application/json",
            })
            reply = client.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            client.close()

    try:
        assert request("GET", token="wrong")[0] == 401
        assert request("GET", path=EXECUTION_SETTINGS_PATH + "?x=1")[0] == 400
        assert request("DELETE")[0] == 405
        status, previous = request("GET")
        assert status == 200
        assert previous["post_turn_available"] is False
        values = previous["settings"] | {"max_parallel_conversations": 3, "turn_timeout_enabled": False,
                                        "post_turn_results": True, "interrupt_grace_seconds": 5}
        payload = {"settings": values, "revision": previous["revision"]}
        for invalid in ({}, payload | {"unknown": True}, payload | {"settings": None},
                        payload | {"settings": values | {"max_pending_items": 0}}):
            assert request("POST", invalid)[0] == 400
        assert request("GET")[1] == previous
        status, updated = request("POST", payload)
        assert status == 200 and updated["revision"] != previous["revision"]
        assert request("POST", payload)[0] == 409
        assert updated["settings"] == read_policy(gateway.settings.root) == values
        assert gateway.settings.turn_timeout is None and gateway.settings.parallel == 3
        assert gateway.settings.interrupt_grace_seconds == 5 and gateway.related_work.enabled
        assert request("GET")[1] == updated
    finally:
        service.close()


def test_save_failure_keeps_previous_limits(web_gateway, monkeypatch):
    gateway, _ = web_gateway
    before = gateway.settings

    def unavailable(*args):
        raise OSError("private path")

    monkeypatch.setattr("onmyoji_daemon.web_conversations.execution_settings.save_policy", unavailable)
    with pytest.raises(WebConversationError) as error:
        publish(gateway, turn_timeout_enabled=False)
    assert error.value.code == "service_unavailable" and "private path" not in str(error.value)
    assert gateway.settings == before


def test_capacity_drains_without_replacing_busy_permits_and_wakes_new_waiters():
    capacity = ConversationCapacity(2)
    assert capacity.acquire() and capacity.acquire()
    capacity.resize(1)
    capacity.release()
    assert not capacity.acquire(blocking=False)
    available = threading.Event()

    def enter():
        if capacity.acquire(timeout=2):
            available.set()

    waiter = threading.Thread(target=enter)
    waiter.start()
    capacity.resize(2)
    waiter.join(3)
    assert available.is_set() and not capacity.acquire(timeout=0.01)
    capacity.release()
    capacity.release()
    with pytest.raises(ValueError):
        capacity.release()


def test_automatic_events_share_both_admission_limits_even_after_reduction(web_gateway):
    gateway, _ = web_gateway
    publish(gateway, max_pending_items=2, max_global_pending_items=3)
    store = gateway.store
    store.enqueue("9", 0, "first", [], {}, origin="telegram")
    store.enqueue("9", 0, "second", [], {}, origin="event")
    with pytest.raises(GatewayPersistenceError, match="conversa"):
        store.enqueue("9", 0, "third", [], {}, origin="event")
    owner = "b" * 64
    conversation = store.web_create(owner)["id"]
    store.web_submit(owner, conversation, "a" * 16, "Terceira entrada")
    with pytest.raises(GatewayPersistenceError, match="global"):
        store.enqueue("10", 0, "fourth", [], {}, origin="event")
    publish(gateway, max_pending_items=1, max_global_pending_items=1)
    assert gateway.database.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (3,)
    with pytest.raises(GatewayPersistenceError, match="global"):
        store.enqueue("10", 0, "fourth", [], {}, origin="telegram")
    publish(gateway, max_global_pending_items=4)
    assert store.enqueue("10", 0, "fourth", [], {}, origin="event")


def test_deadline_never_restarts_or_shrinks():
    start = time.monotonic()
    clock = TurnDeadline(30, start=start, wall_start=1000)
    assert not clock.extend(10) and not clock.extend(20)
    assert clock.timestamp == 1030
    assert clock.extend(40) and clock.timestamp == 1040 and clock.start == start
    assert clock.extend(None) and clock.timestamp is None
    assert not clock.extend(50) and clock.remaining() == float("inf")


def test_running_turn_extends_deadline_in_ledger_and_accepts_unlimited(web_gateway):
    gateway, app = web_gateway
    owner = "a" * 64
    conversation = gateway.store.web_create(owner)["id"]
    gateway.app_server = app
    app.hold_turn = True
    gateway.settings = replace(gateway.settings, turn_timeout=0.4)
    gateway.store.web_submit(owner, conversation, "a" * 16, "Manter em andamento")
    gateway._wake_worker("web:" + conversation)
    until = time.monotonic() + 3
    while time.monotonic() < until:
        with gateway.app_server_lock:
            active = gateway.app_turns.get("thread-1")
            if active and active.deadline is not None:
                break
        time.sleep(0.005)
    assert active and active.deadline

    def stored():
        with gateway.database_lock:
            return gateway.database.execute("SELECT deadline FROM execution_turns WHERE execution_id=?",
                                            (active.execution_id,)).fetchone()[0]

    try:
        publish(gateway, turn_timeout_seconds=30)
        assert stored() == active.deadline.wall_start + 30
        publish(gateway, turn_timeout_seconds=10)
        publish(gateway, turn_timeout_seconds=20)
        assert stored() == active.deadline.wall_start + 30
        publish(gateway, turn_timeout_enabled=False)
        publish(gateway, turn_timeout_enabled=True, turn_timeout_seconds=1)
        assert stored() is None and gateway.settings.turn_timeout == 1
        assert not active.completed.wait(0.45)
        assert all(method != "turn/interrupt" for method, _ in app.calls)
    finally:
        gateway._app_event("turn/completed", {"threadId": active.thread_id,
                           "turn": {"id": active.turn_id, "status": "completed"}},
                           {"process_epoch": app.process_epoch})
        wait_idle(gateway)
