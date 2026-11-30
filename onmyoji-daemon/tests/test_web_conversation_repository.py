"""Regressões da fila e da projeção persistente das conversas Web."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import time

import pytest

from onmyoji_daemon.telegram_persistence import GatewayStore, SCHEMA_VERSION
from onmyoji_daemon.web_conversations import repository
from onmyoji_daemon.web_conversations.repository import DEFAULT_TITLE, MAX_AUTO_TITLE, MAX_PREVIEW, MAX_SEARCH, MAX_TEXT, MAX_TITLE, WebConversationError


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
    assert set(conversation) == {"id", "title", "created_at", "updated_at", "pinned", "revision", "preview"}
    assert (conversation["pinned"], conversation["revision"], conversation["preview"]) == (False, 1, None)
    assert identifier != "web:" + identifier
    assert store.web_list(OWNER) == [conversation]
    assert store.web_list(OTHER) == []
    assert store.db.execute("SELECT generation FROM conversations WHERE chat_id=?", ("web:" + identifier,)).fetchone() == (0,)

    received = store.web_submit(OWNER, identifier, CLIENT_ID, "Mensagem privada")
    for read in (lambda: store.web_history(OTHER, identifier),
                 lambda: store.web_message(OTHER, identifier, received["id"]),
                 lambda: store.web_update_preferences(OTHER, identifier, revision=99, pinned=True),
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
    created = store.web_create(OWNER)
    identifier = created["id"]
    with store.db:
        store.db.execute("CREATE TRIGGER reject_projection BEFORE INSERT ON web_messages BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.web_submit(OWNER, identifier, CLIENT_ID, "Envio")
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (0,)
    assert store.web_history(OWNER, identifier)["messages"] == []
    assert store.web_history(OWNER, identifier)["conversation"] == created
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
    first = store.web_history(OWNER, identifier, after=0, limit=1)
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
        db.execute("DELETE FROM gateway_schema_migrations WHERE version>=7")
    try:
        reopened = GatewayStore(db, threading.RLock())
        assert reopened.next_input("9", 0)["id"] == telegram
        assert reopened.web_list(OWNER) == []
        assert db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (SCHEMA_VERSION,)
        with sqlite3.connect(path.with_name("gateway-before-delegation-v6.sqlite3")) as backup:
            assert backup.execute("SELECT id,text FROM inbox_items").fetchall() == [(telegram, "Telegram legado")]
            assert backup.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (6,)
    finally:
        db.close()


def test_v8_migration_backfills_search_and_preserves_existing_conversations(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    db = sqlite3.connect(path)
    try:
        store = create_store(db)
        existing = store.web_create(OWNER, "Histórico em produção")
        identifier = existing["id"]
        message = store.web_submit(OWNER, identifier, CLIENT_ID, "Envio pré-existente")
        with db:
            db.execute("DROP INDEX web_conversations_catalog")
            db.execute("CREATE INDEX web_conversations_owner ON web_conversations(owner,updated_at DESC,id DESC)")
            db.execute("ALTER TABLE web_messages DROP COLUMN text_search")
            for column in ("pinned", "revision", "auto_title", "title_search"):
                db.execute(f"ALTER TABLE web_conversations DROP COLUMN {column}")
            db.execute("DELETE FROM gateway_schema_migrations WHERE version=8")
    finally:
        db.close()

    db = sqlite3.connect(path)
    try:
        store = GatewayStore(db, threading.RLock())
        expected = {**existing, "preview": message["text"], "updated_at": message["created_at"]}
        assert store.web_catalog(OWNER, q="PRODUÇÃO")["conversations"] == [expected]
        assert store.web_catalog(OWNER, q="pré-existente")["conversations"] == [expected]
        assert store.web_history(OWNER, identifier)["messages"] == [message]
        store.web_submit(OWNER, identifier, "f" * 24, "Continuar")
        assert store.web_history(OWNER, identifier)["conversation"]["title"] == existing["title"]
        assert db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (SCHEMA_VERSION,)
    finally:
        db.close()
    backup = sqlite3.connect(path.with_name("gateway-before-delegation-v7.sqlite3"))
    try:
        assert backup.execute("SELECT id,text FROM web_messages").fetchall() == [(message["id"], message["text"])]
        assert backup.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (7,)
    finally:
        backup.close()


def test_catalog_pages_pinned_then_activity_with_stable_tiebreak_and_previews(store):
    pinned = store.web_create(OWNER, "Fixada")["id"]
    another_pin = store.web_create(OWNER, "Fixada recentemente")["id"]
    older = store.web_create(OWNER, "Txn comum antiga")["id"]
    tied = [store.web_create(OWNER, "Txn comum")["id"] for _ in range(2)]
    secret = store.web_create(OTHER, "Conversa de outro operador")["id"]
    for identifier in (pinned, another_pin, secret):
        store.web_update_preferences(OWNER if identifier != secret else OTHER, identifier, revision=1, pinned=True)
    store.web_submit(OWNER, pinned, CLIENT_ID, "Linha 1\n\nLinha 2\t" + "é" * 200)
    with store.db:
        store.db.executemany("UPDATE web_conversations SET updated_at=? WHERE id=?", [
            (1, pinned), (2, another_pin), (3, older), (4, tied[0]), (4, tied[1]), (5, secret),
        ])

    first = store.web_catalog(OWNER, limit=2)
    second = store.web_catalog(OWNER, limit=2, cursor=first["next_cursor"])
    last = store.web_catalog(OWNER, limit=2, cursor=second["next_cursor"])
    assert [row["id"] for row in first["conversations"]] == [another_pin, pinned]
    assert [row["id"] for row in second["conversations"]] == sorted(tied, reverse=True)
    assert [row["id"] for row in last["conversations"]] == [older]
    assert last["next_cursor"] is None
    preview = first["conversations"][1]["preview"]
    assert preview.startswith("Linha 1 Linha 2 ") and preview.endswith("…")
    assert len(preview) == MAX_PREVIEW


def test_catalog_searches_normalized_public_content_from_any_page(store, monkeypatch):
    title_match = store.web_create(OWNER, "Revisa\u0303o do turno")["id"]
    history_match = store.web_create(OWNER, "Execução")["id"]
    store.web_update_preferences(OWNER, history_match, revision=1, pinned=True)
    store.web_create(OTHER, "REVISÃO privada")
    store.enqueue("9", 0, "Segredo Telegram", [], {})
    store.web_submit(OWNER, history_match, CLIENT_ID, "Z" * 300 + " revisão: 20%")
    _, execution = reserve_message(store, history_match)
    store.save_terminal_output(execution, "completed", "Última saída pública", "private-item", "text", False)
    normalized = repository._search_key
    normalizations = []

    def count_normalizations(text):
        normalizations.append(text)
        return normalized(text)

    monkeypatch.setattr(repository, "_search_key", count_normalizations)
    first = store.web_catalog(OWNER, q=" REVISÃO ", limit=1)
    second = store.web_catalog(OWNER, q="revisao", limit=1, cursor=first["next_cursor"])
    assert first["conversations"][0]["id"] == history_match
    assert first["conversations"][0]["preview"] == "Última saída pública"
    assert second["conversations"][0]["id"] == title_match
    assert second["next_cursor"] is None
    assert [row["id"] for row in store.web_catalog(OWNER, q="%")["conversations"]] == [history_match]
    assert [row["id"] for row in store.web_catalog(OWNER, q="SAIDA PUBLICA")["conversations"]] == [history_match]
    assert store.web_catalog(OWNER, q="Segredo Telegram")["conversations"] == []
    assert store.web_catalog(OWNER, q="private-item")["conversations"] == []
    assert normalizations == ["REVISÃO", "revisao", "%", "SAIDA PUBLICA", "Segredo Telegram", "private-item"]
    with pytest.raises(WebConversationError) as error:
        store.web_catalog(OWNER, q="outra consulta", cursor=first["next_cursor"])
    assert error.value.code == "invalid_request"


def test_preferences_use_revision_only_for_changes_and_report_current_record(store):
    created = store.web_create(OWNER, "Título antigo")
    identifier = created["id"]
    store.web_submit(OWNER, identifier, CLIENT_ID, "Atividade recente")
    updated = store.web_update_preferences(OWNER, identifier, revision=1, title="  Título novo  ", pinned=True)
    assert (updated["revision"], updated["pinned"], updated["title"]) == (2, True, "Título novo")
    assert updated["preview"] == "Atividade recente"
    assert updated["updated_at"] == store.web_history(OWNER, identifier)["messages"][0]["created_at"]
    assert store.web_update_preferences(OWNER, identifier, revision=2, pinned=True) == updated
    assert store.web_catalog(OWNER, q="Título antigo")["conversations"] == []
    assert store.web_catalog(OWNER, q="Título novo")["conversations"] == [updated]
    with pytest.raises(WebConversationError) as stale:
        store.web_update_preferences(OWNER, identifier, revision=1, title="Título desatualizado")
    assert stale.value.code == "revision_conflict"
    assert stale.value.current == updated


def test_only_one_concurrent_preference_edit_succeeds_for_same_revision(store):
    identifier = store.web_create(OWNER)["id"]

    def rename(title):
        try:
            return "ok", store.web_update_preferences(OWNER, identifier, revision=1, title=title)
        except WebConversationError as error:
            return error.code, error.current

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = dict(pool.map(rename, ("Resultado A", "Resultado B")))
    assert results.keys() == {"ok", "revision_conflict"}
    assert results["ok"]["revision"] == 2
    assert results["revision_conflict"] == results["ok"]


def test_first_acceptance_derives_title_once_and_preserves_pinning(store):
    created = store.web_create(OWNER)
    identifier = created["id"]
    pinned = store.web_update_preferences(OWNER, identifier, revision=1, pinned=True)
    text = "\n  \n  Revisão   " + "🙂" * 90 + "\nEste trecho não faz parte do título"
    receipt = store.web_submit(OWNER, identifier, CLIENT_ID, text)
    titled = store.web_history(OWNER, identifier)["conversation"]
    assert titled["revision"] == pinned["revision"] + 1
    assert titled["pinned"] is True
    assert len(titled["title"]) == MAX_AUTO_TITLE
    assert titled["title"] == "Revisão " + "🙂" * (MAX_AUTO_TITLE - len("Revisão ") - 1) + "…"
    assert store.web_submit(OWNER, identifier, CLIENT_ID, text) == receipt
    store.web_submit(OWNER, identifier, "f" * 24, "Outra mensagem")
    updated = store.web_history(OWNER, identifier)["conversation"]
    assert (updated["title"], updated["revision"], updated["pinned"]) == (titled["title"], titled["revision"], True)


def test_explicit_default_title_is_preserved_when_first_message_is_sent(store):
    at_creation = store.web_create(OWNER, DEFAULT_TITLE)
    before_send = store.web_create(OWNER)
    manually_set = store.web_update_preferences(OWNER, before_send["id"], revision=1, title=DEFAULT_TITLE)
    assert manually_set["revision"] == 2
    for original in (at_creation, manually_set):
        store.web_submit(OWNER, original["id"], CLIENT_ID, "Mensagem não deve virar título")
        updated = store.web_history(OWNER, original["id"])["conversation"]
        assert (updated["title"], updated["revision"]) == (DEFAULT_TITLE, original["revision"])


def test_first_send_and_concurrent_title_edit_never_overwrite_each_other(store):
    identifier = store.web_create(OWNER)["id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(store.web_submit, OWNER, identifier, CLIENT_ID, "Título automático")
        editing = pool.submit(store.web_update_preferences, OWNER, identifier, revision=1, title="Título explícito")
        assert sending.result()["sequence"] == 1
        try:
            expected_title = editing.result()["title"]
            assert expected_title == "Título explícito"
        except WebConversationError as error:
            assert error.code == "revision_conflict"
            expected_title = error.current["title"]
            assert expected_title == "Título automático"
    updated = store.web_history(OWNER, identifier)["conversation"]
    assert (updated["title"], updated["revision"]) == (expected_title, 2)


def test_history_opens_latest_and_keeps_independent_forward_and_older_cursors(store):
    identifier = store.web_create(OWNER)["id"]
    for sequence in range(1, 6):
        store.web_submit(OWNER, identifier, f"{sequence:024}", f"Texto {sequence}")
    latest = store.web_history(OWNER, identifier, limit=2)
    assert [message["sequence"] for message in latest["messages"]] == [4, 5]
    assert (latest["previous_cursor"], latest["next_cursor"]) == (4, 5)

    store.web_submit(OWNER, identifier, "000000000000000000000006", "Texto 6")
    older = store.web_history(OWNER, identifier, before=latest["previous_cursor"], limit=2)
    assert [message["sequence"] for message in older["messages"]] == [2, 3]
    oldest = store.web_history(OWNER, identifier, before=older["previous_cursor"], limit=2)
    assert [message["sequence"] for message in oldest["messages"]] == [1]
    assert oldest["previous_cursor"] is None
    newest = store.web_history(OWNER, identifier, after=latest["next_cursor"], limit=2)
    assert [message["sequence"] for message in newest["messages"]] == [6]
    polled = store.web_history(OWNER, identifier, after=newest["next_cursor"], limit=2)
    assert (polled["messages"], polled["previous_cursor"], polled["next_cursor"]) == ([], None, 6)


def test_history_byte_limit_keeps_messages_adjacent_to_requested_boundary(store, monkeypatch):
    monkeypatch.setattr(repository, "MAX_HISTORY_BYTES", 950)
    identifier = store.web_create(OWNER)["id"]
    for sequence in range(1, 4):
        store.web_submit(OWNER, identifier, f"{sequence:024}", "🙂" * 100)
    latest = store.web_history(OWNER, identifier)
    earlier = store.web_history(OWNER, identifier, before=latest["previous_cursor"])
    first = store.web_history(OWNER, identifier, before=earlier["previous_cursor"])
    assert [[message["sequence"] for message in page["messages"]] for page in (latest, earlier, first)] == [[3], [2], [1]]
    assert first["previous_cursor"] is None


def test_catalog_preferences_and_history_reject_out_of_range_inputs(store):
    identifier = store.web_create(OWNER)["id"]
    for action in (lambda: store.web_catalog(OWNER, q="é" * (MAX_SEARCH + 1)),
                   lambda: store.web_catalog(OWNER, q="\ud800"),
                   lambda: store.web_catalog(OWNER, cursor="abcd"),
                   lambda: store.web_catalog(OWNER, limit=0),
                   lambda: store.web_update_preferences(OWNER, identifier, revision=True, pinned=True),
                   lambda: store.web_update_preferences(OWNER, identifier, revision=1, pinned=1),
                   lambda: store.web_update_preferences(OWNER, identifier, revision=1, title=" "),
                   lambda: store.web_update_preferences(OWNER, identifier, revision=1),
                   lambda: store.web_history(OWNER, identifier, before=0),
                   lambda: store.web_history(OWNER, identifier, after=0, before=2)):
        with pytest.raises(WebConversationError) as error:
            action()
        assert error.value.code == "invalid_request"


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
