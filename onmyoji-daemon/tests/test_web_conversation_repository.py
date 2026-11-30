"""Regressões da fila e da projeção persistente das conversas Web."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import time

import pytest

from onmyoji_daemon.telegram_persistence import GatewayStore
from onmyoji_daemon.web_conversations.repository import MAX_TEXT, MAX_TITLE, WebConversationError


OWNER = "a" * 64
OTHER = "b" * 64
CLIENT_ID = "d" * 24


def create_store(db):
    with db:
        db.execute("CREATE TABLE conversations(chat_id TEXT PRIMARY KEY,generation INTEGER NOT NULL DEFAULT 0,updated_at REAL NOT NULL)")
        db.execute("INSERT INTO conversations VALUES ('9',0,0)")
        db.execute("CREATE TABLE inbox_items(id TEXT PRIMARY KEY,chat_id TEXT NOT NULL,generation INTEGER NOT NULL,text TEXT NOT NULL,attachment_ids TEXT NOT NULL,turn_context TEXT NOT NULL DEFAULT '{}',state TEXT NOT NULL,created_at REAL NOT NULL)")
    return GatewayStore(db, threading.RLock())


@pytest.fixture
def store():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield create_store(db)
    finally:
        db.close()


def reserve_message(store, conversation):
    gateway_id = "web:" + conversation
    inbox = store.next_input(gateway_id, 0)["id"]
    return inbox, store.reserve(gateway_id, 0, inbox, 30)


def test_only_owner_can_read_or_submit_and_public_ids_are_opaque(store):
    conversation = store.web_create(OWNER, "Revisão")
    identifier = conversation["id"]
    assert set(conversation) == {"id", "title", "created_at", "updated_at"}
    assert identifier != "web:" + identifier
    assert store.web_list(OWNER) == [conversation]
    assert store.web_list(OTHER) == []
    assert store.db.execute("SELECT generation FROM conversations WHERE chat_id=?", ("web:" + identifier,)).fetchone() == (0,)

    received = store.web_submit(OWNER, identifier, CLIENT_ID, "Mensagem privada")
    for read in (lambda: store.web_history(OTHER, identifier),
                 lambda: store.web_message(OTHER, identifier, received["id"]),
                 lambda: store.web_submit(OTHER, identifier, CLIENT_ID, "Envio sem permissão")):
        with pytest.raises(WebConversationError) as error:
            read()
        assert error.value.code == "not_found"
    another = store.web_create(OWNER)["id"]
    with pytest.raises(WebConversationError) as error:
        store.web_message(OWNER, another, received["id"])
    assert error.value.code == "not_found"
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (1,)


def test_idempotency_is_per_conversation_and_web_shares_interactive_priority(store):
    event = store.enqueue("event-only", 0, "evento", [], {}, origin="event")
    identifier = store.web_create(OWNER)["id"]
    original = store.web_submit(OWNER, identifier, CLIENT_ID, "Olá, 世界", limit=1)
    assert store.web_submit(OWNER, identifier, CLIENT_ID, "Olá, 世界", limit=1) == original
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, identifier, CLIENT_ID, "Texto divergente", limit=1)
    assert error.value.code == "idempotency_conflict"
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, identifier, "e" * 24, "Outro envio", limit=1)
    assert error.value.code == "capacity_exceeded"

    other_conversation = store.web_create(OTHER)["id"]
    other = store.web_submit(OTHER, other_conversation, CLIENT_ID, "Outro envio")
    assert other["id"] != original["id"]
    assert store.candidates() == ["web:" + identifier, "web:" + other_conversation, "event-only"]
    assert store.db.execute("SELECT origin,priority,route FROM inbox_items WHERE id!=? ORDER BY global_sequence", (event,)).fetchall() == [("web", 0, "queue"), ("web", 0, "queue")]


def test_inbox_and_idempotency_roll_back_as_one_admission(store):
    identifier = store.web_create(OWNER)["id"]
    with store.db:
        store.db.execute("CREATE TRIGGER reject_projection BEFORE INSERT ON web_messages BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.web_submit(OWNER, identifier, CLIENT_ID, "Envio")
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (0,)
    assert store.web_history(OWNER, identifier)["messages"] == []
    with store.db:
        store.db.execute("DROP TRIGGER reject_projection")
    assert store.web_submit(OWNER, identifier, CLIENT_ID, "Envio")["sequence"] == 1


def test_concurrent_retransmissions_enqueue_once(store):
    identifier = store.web_create(OWNER)["id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda _: store.web_submit(OWNER, identifier, CLIENT_ID, "Repetição"), range(12)))
    assert all(receipt == receipts[0] for receipt in receipts)
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (1,)


def test_history_tracks_ledger_and_keeps_confirmed_answer_after_operational_expiry(store):
    identifier = store.web_create(OWNER)["id"]
    received = store.web_submit(OWNER, identifier, CLIENT_ID, "Envio")
    assert received["state"] == "pending"
    inbox, execution = reserve_message(store, identifier)
    assert store.web_message(OWNER, identifier, received["id"])["state"] == "running"
    store.bind(execution, "epoch", "private-thread", "private-turn")
    operation = store.operation(inbox, execution, "turn/start", None)
    store.operation_result(operation, "uncertain")
    assert store.web_message(OWNER, identifier, received["id"])["state"] == "uncertain"

    store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    store.save_terminal_output(execution, "completed", "Callback repetido", "item", "text", False)
    assert store.db.execute("SELECT delivery_state FROM execution_turns WHERE execution_id=?", (execution,)).fetchone() == ("done",)
    first = store.web_history(OWNER, identifier, limit=1)
    assert first["messages"][0]["state"] == "completed"
    last = store.web_history(OWNER, identifier, after=first["next_cursor"])
    assert len(last["messages"]) == 1
    reply = last["messages"][0]
    assert (reply["role"], reply["text"], reply["in_reply_to"]) == ("assistant", "Resposta", received["id"])
    assert not {"inbox_id", "execution_id", "thread_id", "process_epoch", "turn_id", "owner"} & reply.keys()
    store.purge(time.time() + 8 * 86400)
    assert store.db.execute("SELECT text FROM inbox_items WHERE id=?", (inbox,)).fetchone() == ("",)
    assert store.web_history(OWNER, identifier)["messages"] == first["messages"] + last["messages"]


def test_rejected_and_cancelled_runs_do_not_project_assistant_output(store):
    identifier = store.web_create(OWNER)["id"]
    received = store.web_submit(OWNER, identifier, CLIENT_ID, "Envio")
    inbox, execution = reserve_message(store, identifier)
    store.fail_input(inbox, "private-reason")
    store.terminal(execution, "not_started")
    failed = store.web_message(OWNER, identifier, received["id"])
    assert (failed["state"], failed["failure_code"]) == ("failed", "input_not_sent")

    next_item = store.web_submit(OWNER, identifier, "e" * 24, "Novo envio")
    inbox, execution = reserve_message(store, identifier)
    store.bind(execution, "epoch", "thread", "new-turn")
    operation = store.operation(inbox, execution, "turn/start", None)
    store.operation_result(operation, "accepted")
    with store.db:
        store.db.execute("UPDATE execution_turns SET user_cancelled=1 WHERE execution_id=?", (execution,))
    store.save_terminal_output(execution, "completed", "Resposta de turno cancelado", "item", "text", False)
    assert store.web_message(OWNER, identifier, next_item["id"])["failure_code"] == "cancelled"
    assert [item["role"] for item in store.web_history(OWNER, identifier)["messages"]] == ["user", "user"]


def test_limits_validate_unicode_and_page_boundaries(store):
    assert len(store.web_create(OWNER, "é" * MAX_TITLE)["title"]) == MAX_TITLE
    identifier = store.web_create(OWNER)["id"]
    assert len(store.web_submit(OWNER, identifier, CLIENT_ID, "🙂" * MAX_TEXT)["text"]) == MAX_TEXT
    invalid = (lambda: store.web_create(OWNER, "é" * (MAX_TITLE + 1)),
               lambda: store.web_submit(OWNER, identifier, CLIENT_ID, "🙂" * (MAX_TEXT + 1)),
               lambda: store.web_submit(OWNER, identifier, "invalid", "Envio"),
               lambda: store.web_submit(OWNER, identifier, CLIENT_ID, "  "),
               lambda: store.web_submit(OWNER, identifier, CLIENT_ID, "\ud800"),
               lambda: store.web_list("invalid"),
               lambda: store.web_history(OWNER, identifier, after=2**70),
               lambda: store.web_history(OWNER, identifier, limit=True))
    for action in invalid:
        with pytest.raises(WebConversationError) as error:
            action()
        assert error.value.code == "invalid_request"


def test_additive_version_seven_migration_preserves_telegram_inbox(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    with sqlite3.connect(path) as db:
        store = create_store(db)
        telegram = store.enqueue("9", 0, "Telegram legado", [], {})
        db.execute("DROP TABLE web_messages")
        db.execute("DROP TABLE web_conversations")
        db.execute("DROP INDEX web_inbox_execution")
        db.execute("DELETE FROM gateway_schema_migrations WHERE version=7")
    try:
        reopened = GatewayStore(db, threading.RLock())
        assert reopened.next_input("9", 0)["id"] == telegram
        assert reopened.web_list(OWNER) == []
        assert db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (7,)
        with sqlite3.connect(path.with_name("gateway-before-delegation-v6.sqlite3")) as backup:
            assert backup.execute("SELECT id,text FROM inbox_items").fetchall() == [(telegram, "Telegram legado")]
            assert backup.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (6,)
    finally:
        db.close()


def test_recovery_preserves_receipt_and_never_requeues_an_unconfirmed_send(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    db = sqlite3.connect(path)
    try:
        store = create_store(db)
        identifier = store.web_create(OWNER)["id"]
        received = store.web_submit(OWNER, identifier, CLIENT_ID, "Operação que já pode ter começado")
        inbox, execution = reserve_message(store, identifier)
        store.bind(execution, "epoch", "thread")
        store.operation(inbox, execution, "turn/start", None)
    finally:
        db.close()

    db = sqlite3.connect(path)
    try:
        store = GatewayStore(db, threading.RLock())
        store.recover()
        retried = store.web_submit(OWNER, identifier, CLIENT_ID, "Operação que já pode ter começado")
        assert (retried["id"], retried["state"]) == (received["id"], "uncertain")
        assert store.next_input("web:" + identifier, 0) is None
        assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (1,)
    finally:
        db.close()
