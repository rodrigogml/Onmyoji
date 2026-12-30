"""Regressões da fila e da projeção persistente das conversas Web."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from http.client import HTTPConnection
from io import BytesIO
import json
import sqlite3
import threading
import time
import wave
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from onmyoji_daemon.agent_notification.contract import uuid7
from onmyoji_daemon.telegram_persistence import GatewayStore, SCHEMA_VERSION
from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.web_conversations import participant_history, repository
from onmyoji_daemon.web_conversations import attachments as attachment_storage
from onmyoji_daemon.web_conversations import titles
from onmyoji_daemon.web_conversations.project_browser import browse_project_workspaces
from onmyoji_daemon.web_conversations.projects import migrate_project_icon_collection, migrate_project_icons
from onmyoji_daemon.web_conversations.repository import (
    DEFAULT_TITLE, MAX_ACTIVITY, MAX_AUTO_TITLE, MAX_PREVIEW, MAX_SEARCH, MAX_TEXT, MAX_TITLE, WebConversationError,
)
from onmyoji_daemon.web_conversations.service import _LocalServer, _ThreadLifecycleWorker
from onmyoji_daemon.web_conversations.turn_control import resume_queue


OWNER = "a" * 64
OTHER = "b" * 64
CLIENT_ID = "d" * 24


def create_store(db):
    with db:
        db.execute("""CREATE TABLE conversations(chat_id TEXT PRIMARY KEY,generation INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,codex_thread_id TEXT,instruction_baseline_hash TEXT)""")
        db.execute("INSERT INTO conversations(chat_id,generation,updated_at) VALUES ('9',0,0)")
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


def finish_history_fixture(store, message):
    with store.db:
        store.db.execute("UPDATE inbox_items SET state='done' WHERE id=(SELECT inbox_id FROM web_messages WHERE id=?)",
                         (message["id"],))
        store.db.execute("UPDATE web_messages SET state='completed' WHERE id=?", (message["id"],))


def remove_v9_schema(db):
    remove_v10_schema(db)
    db.execute("DROP TRIGGER clear_web_activity_after_execution")
    db.execute("DROP TABLE web_activity")
    for name in ("model", "reasoning_effort", "show_activity"):
        db.execute(f"ALTER TABLE web_conversations DROP COLUMN {name}")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version=9")


def remove_v10_schema(db):
    remove_v11_schema(db)
    db.execute("DROP TABLE web_thread_operations")
    db.execute("DROP TABLE telegram_thread_lifecycle")
    db.execute("DROP INDEX execution_turns_conversation_history")
    db.execute("DROP INDEX web_conversations_catalog")
    db.execute("DROP INDEX IF EXISTS web_conversations_event_catalog")
    db.execute("ALTER TABLE web_conversations DROP COLUMN archived")
    db.execute("CREATE INDEX web_conversations_catalog ON web_conversations(owner,pinned DESC,updated_at DESC,id DESC)")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version=10")


def remove_v11_schema(db):
    remove_v12_schema(db)
    db.execute("DROP TABLE web_attachments")
    db.execute("DROP TABLE web_attachment_cleanup")
    db.execute("DROP INDEX resource_references_retained_consumer")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version=11")


def remove_v12_schema(db):
    remove_v17_schema(db)
    for name in ("initial_model", "initial_effort"):
        db.execute(f"ALTER TABLE conversations DROP COLUMN {name}")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version>=14")
    db.execute("DROP INDEX web_voice_pending")
    db.execute("ALTER TABLE web_messages DROP COLUMN voice_state")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version=13")
    db.execute("DROP TABLE web_activity")
    repository.migrate_web_execution_preferences(db)
    db.execute("DELETE FROM gateway_schema_migrations WHERE version=12")


def remove_v17_schema(db):
    remove_v18_schema(db)
    db.execute("ALTER TABLE web_conversations DROP COLUMN service_tier")
    db.execute("ALTER TABLE conversations DROP COLUMN initial_service_tier")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version=17")


def remove_v18_schema(db):
    remove_v25_schema(db)
    db.execute("DROP TABLE web_context_usage")
    db.execute("DROP TABLE web_turn_files")
    db.execute("DROP TABLE web_turn_details")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version>=18")


def remove_v25_schema(db):
    db.execute("DROP TRIGGER web_conversation_project_owner")
    db.execute("DROP TRIGGER web_conversation_project_fixed")
    db.execute("DROP INDEX web_conversations_project")
    db.execute("ALTER TABLE web_conversations DROP COLUMN project_id")
    db.execute("ALTER TABLE web_conversations DROP COLUMN instructions")
    db.execute("DROP TABLE web_projects")
    db.execute("DELETE FROM gateway_schema_migrations WHERE version>=25")


def test_v19_migration_preserves_existing_attachment_relationships(monkeypatch):
    from onmyoji_daemon.web_conversations import outbound

    migrate = outbound.migrate_web_outbound
    conversation, inbox, message, media = (value * 24 for value in "cima")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        with monkeypatch.context() as legacy:
            legacy.setattr(outbound, "migrate_web_outbound", lambda _: None)
            legacy.setattr(outbound, "migrate_web_work_log", lambda _: None)
            store = create_store(db)
        with db:
            db.execute("DELETE FROM gateway_schema_migrations WHERE version>=19")
            db.execute("""INSERT INTO web_conversations(id,owner,gateway_id,title,created_at,updated_at)
                VALUES (?,?,'9','Anterior',1,1)""", (conversation, OWNER))
            db.execute("""INSERT INTO inbox_items(id,chat_id,generation,text,attachment_ids,state,created_at,origin)
                VALUES (?,'9',0,'Prompt','[]','done',1,'web')""", (inbox,))
            db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,text,state,
                created_at,updated_at,voice_state) VALUES (?,1,?,?,'assistant','Resposta','completed',1,1,'ready')""",
                (conversation, message, inbox))
            db.execute("""INSERT INTO web_attachments(id,conversation_id,generation,name,size,media_type,
                storage_path,sha256,created_at,expires_at,message_id,position)
                VALUES (?,?,0,'voz.wav',3,'audio/wav','legacy-blob','digest',1,0,?,0)""", (media, conversation, message))
        assert outbound.migrate_web_outbound is migrate
        restored = GatewayStore(db, store.lock)
        [reply] = restored.web_history(OWNER, conversation)["messages"]
        assert reply["id"] == message and reply["voice_state"] == "ready"
        assert [item["id"] for item in reply["attachments"]] == [media]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v21_migration_preserves_prior_interruption_without_guessing_a_cause(store):
    conversation = store.web_create(OWNER)["id"]
    message = store.web_submit(OWNER, conversation, CLIENT_ID, "Pedido anterior")
    _, execution = reserve_message(store, conversation)
    store.save_terminal_output(execution, "interrupted", None, "", "text", False)
    with store.db:
        store.db.execute("ALTER TABLE execution_turns DROP COLUMN web_interrupt_code")
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>=21")

    restored = GatewayStore(store.db, store.lock)
    result = restored.web_message(OWNER, conversation, message["id"])
    assert (result["state"], result["failure_code"]) == ("failed", "turn_interrupted")
    assert store.db.execute("SELECT web_interrupt_code FROM execution_turns").fetchone() == (None,)


def test_v20_migration_keeps_existing_comments_and_disables_new_output(store):
    conversation = store.web_create(OWNER, show_activity=True)
    identifier = conversation["id"]
    message = store.web_submit(OWNER, identifier, CLIENT_ID, "Pedido anterior")
    inbox, _ = reserve_message(store, identifier)
    with store.db:
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>=20")
        store.db.execute("ALTER TABLE web_activity DROP COLUMN kind")
        store.db.execute("ALTER TABLE web_activity DROP COLUMN details")
        for column in ("reasoning_summary", "show_execution"):
            store.db.execute(f"ALTER TABLE web_conversations DROP COLUMN {column}")
        store.db.execute("INSERT INTO web_activity VALUES (?,1,'old','Comentário anterior',2)", (inbox,))

    restored = GatewayStore(store.db, store.lock)
    result = restored.web_history(OWNER, identifier)["conversation"]
    assert (result["show_activity"], result["show_execution"], result["reasoning_summary"]) == (True, False, "none")
    [activity] = restored.web_message(OWNER, identifier, message["id"])["activity"]
    assert (activity["kind"], activity["text"]) == ("commentary", "Comentário anterior")


def test_concurrent_web_creation_replays_only_for_the_same_owner_and_cannot_restore_deletions(store):
    creation_id = "29c6d634-599d-4134-a40f-1776d7b27e7b"
    with ThreadPoolExecutor(max_workers=2) as executor:
        first, replay = executor.map(
            lambda key: store.web_create(OWNER, client_creation_id=key), [creation_id, creation_id.upper()]
        )
    assert replay == first
    other = store.web_create(OTHER, client_creation_id=creation_id)
    assert other["id"] != first["id"]

    renamed = store.web_update_preferences(OWNER, first["id"], revision=first["revision"], title="Título editado")
    assert store.web_create(OWNER, client_creation_id=creation_id) == renamed
    store.web_delete(OWNER, renamed["id"], revision=renamed["revision"])
    with pytest.raises(WebConversationError) as deleted:
        store.web_create(OWNER, client_creation_id=creation_id)
    assert deleted.value.code == "not_found"
    assert store.web_list(OWNER) == []
    assert store.web_list(OTHER) == [other]


def test_only_owner_can_read_or_submit_and_public_ids_are_opaque(store):
    conversation = store.web_create(OWNER, "Revisão")
    identifier = conversation["id"]
    assert set(conversation) == {"id", "title", "created_at", "updated_at", "pinned", "revision", "preview",
                                 "model", "reasoning_effort", "service_tier", "show_activity", "archived", "sync_pending",
                                 "last_message_state", "last_reply_sequence", "reasoning_summary", "show_execution", "project_id",
                                 "instructions", "read_state"}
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


def test_web_skill_selection_is_private_and_replay_does_not_resolve_again(store):
    conversation = store.web_create(OWNER)["id"]
    skill = {"id": "a" * 64, "name": "revisao", "path": "path-confidencial/SKILL.md", "digest": "b" * 64}
    text = "Confira a alteração"
    selected = store.web_submit(OWNER, conversation, CLIENT_ID, text, skill_ids=[skill["id"]], resolve_skills=lambda: [skill])
    assert selected["text"] == text and selected["skill_ids"] == [skill["id"]]
    pending = store.next_input("web:" + conversation, 0)
    assert json.loads(pending["turn_context"])["web_skills"] == [skill]
    assert skill["path"] not in json.dumps(store.web_history(OWNER, conversation))
    assert store.web_submit(OWNER, conversation, CLIENT_ID, text, skill_ids=[skill["id"]],
                            resolve_skills=lambda: pytest.fail("O replay não resolve novamente")) == selected
    with pytest.raises(WebConversationError) as conflict:
        store.web_submit(OWNER, conversation, CLIENT_ID, text, skill_ids=["c" * 64])
    assert conflict.value.code == "idempotency_conflict"
    with pytest.raises(WebConversationError) as missing:
        store.web_submit(OWNER, conversation, "e" * 24, text, skill_ids=[skill["id"]])
    assert missing.value.code == "skills_unavailable"
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (1,)


def test_web_skill_concurrent_replay_uses_the_first_receipt_if_other_catalogue_read_fails(store):
    conversation = store.web_create(OWNER)["id"]
    identifier = "a" * 64
    started, release = threading.Event(), threading.Event()

    def delayed_failure():
        started.set()
        assert release.wait(timeout=3)
        raise WebConversationError("skills_unavailable", "Consulta interrompida.")

    def submit(resolve):
        return store.web_submit(OWNER, conversation, CLIENT_ID, "Revisar", skill_ids=[identifier], resolve_skills=resolve)

    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(submit, delayed_failure)
        try:
            assert started.wait(timeout=3)
            accepted = submit(lambda: [{"id": identifier, "name": "revisar", "path": "/private/SKILL.md", "digest": "b" * 64}])
        finally:
            release.set()
        assert delayed.result(timeout=3) == accepted
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (1,)


def begin_telemetry_turn(store, conversation, client_id=CLIENT_ID, *, thread="private-thread"):
    message = store.web_submit(OWNER, conversation, client_id, "Preparar alteração")
    inbox, execution = reserve_message(store, conversation)
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", (thread, "web:" + conversation))
    store.bind(execution, "private-epoch", thread, "private-turn-" + client_id)
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    return message, inbox, execution


def turn_file(path, *, kind="modified", diff=None, **fields):
    return {"path": path, "kind": kind, "added": 1, "removed": 0, "diff": diff, "truncated": False, **fields}


def test_turn_details_persist_without_putting_diff_on_history_and_fork_uses_new_file_ids(store):
    conversation = store.web_create(OWNER)["id"]
    message, inbox, execution = begin_telemetry_turn(store, conversation)
    plan = {"steps": [{"step": "Validar a mudança", "status": "inProgress"}], "explanation": "Revisão"}
    diff = "@@ -0,0 +1 @@\n+conteúdo do diff"
    assert store.web.record_turn_plan(inbox, execution, plan)
    assert store.web.record_turn_files(inbox, execution, [turn_file("src/antigo.py"), turn_file("src/teste.py", diff=diff)])
    initial = store.web_message(OWNER, conversation, message["id"])["turn_details"]
    original_file = initial["files"][-1]
    assert initial["plan"] == plan and original_file["has_diff"]
    assert store.web.record_turn_files(inbox, execution, [turn_file("src/teste.py", diff=diff)], replace_all=True)
    usage = {"used_tokens": 500, "context_window": 1000, "percent_used": 50}
    assert store.web.record_context_usage(inbox, execution, usage)
    store.save_terminal_output(execution, "completed", "Tarefa concluída", "item", "text", False)

    history = store.web_history(OWNER, conversation)
    prompt, reply = history["messages"]
    assert history["context_usage"] == usage
    assert prompt["turn_details"] == {"plan": plan, "files": [original_file]}
    assert "turn_details" not in reply and "conteúdo do diff" not in json.dumps(history, ensure_ascii=False)
    assert store.web.turn_file(OWNER, conversation, prompt["id"], original_file["id"]) == {**original_file, "diff": diff}
    other = store.web_create(OWNER)["id"]
    for owner, chat, message_id, file_id in (
        (OTHER, conversation, prompt["id"], original_file["id"]),
        (OWNER, other, prompt["id"], original_file["id"]),
        (OWNER, conversation, reply["id"], original_file["id"]),
        (OWNER, conversation, prompt["id"], "malformed"),
        (OWNER, conversation, prompt["id"], initial["files"][0]["id"]),
    ):
        with pytest.raises(WebConversationError) as missing:
            store.web.turn_file(owner, chat, message_id, file_id)
        assert missing.value.code == "not_found"

    child = store.web.create_fork(OWNER, conversation, reply["id"], "private-child-thread")["id"]
    inherited = store.web_history(OWNER, child)
    inherited_prompt = inherited["messages"][0]
    inherited_file = inherited_prompt["turn_details"]["files"][0]
    assert inherited["context_usage"] is None
    assert inherited_prompt["turn_details"]["plan"] == plan and inherited_file["id"] != original_file["id"]
    store.web_delete(OWNER, conversation, revision=history["conversation"]["revision"])
    assert store.web.turn_file(OWNER, child, inherited_prompt["id"], inherited_file["id"])["diff"] == diff
    assert store.db.execute("SELECT COUNT(*) FROM web_context_usage").fetchone() == (0,)
    assert store.db.execute("SELECT COUNT(*) FROM web_turn_files").fetchone() == (1,)


def test_turn_details_reject_stale_writes_and_hide_context_after_thread_replacement(store):
    conversation = store.web_create(OWNER)["id"]
    message, inbox, execution = begin_telemetry_turn(store, conversation)
    plan = {"steps": [{"step": "Anterior", "status": "completed"}]}
    usage = {"used_tokens": 100, "context_window": 1000, "percent_used": 10}
    assert not store.web.record_turn_plan("unrelated-inbox", execution, plan)
    assert store.web.record_turn_plan(inbox, execution, plan)
    assert store.web.record_context_usage(inbox, execution, {**usage, "percent_used": 101})
    assert store.web_history(OWNER, conversation)["context_usage"]["percent_used"] == 100
    assert store.web.record_context_usage(inbox, execution, {**usage, "used_tokens": 120, "percent_used": 12})
    assert store.web_history(OWNER, conversation)["context_usage"] == {
        **usage, "used_tokens": 120, "percent_used": 12,
    }
    with store.db:
        store.db.execute("UPDATE execution_turns SET user_cancelled=1 WHERE execution_id=?", (execution,))
    assert not store.web.record_turn_plan(inbox, execution, {"steps": []})
    assert not store.web.record_turn_files(inbox, execution, [turn_file("not-recorded.py")])
    assert not store.web.record_context_usage(inbox, execution, usage)
    with store.db:
        store.db.execute("UPDATE conversations SET generation=1,codex_thread_id='new' WHERE chat_id=?", ("web:" + conversation,))
    assert store.web_history(OWNER, conversation)["context_usage"] is None
    assert store.web_message(OWNER, conversation, message["id"])["turn_details"] == {"plan": plan, "files": []}


def test_turn_files_validate_paths_bound_diff_and_keep_ids_across_full_replacement(store):
    conversation = store.web_create(OWNER)["id"]
    message, inbox, execution = begin_telemetry_turn(store, conversation)
    diff = "é" * repository.MAX_TURN_DIFF_BYTES
    values = [turn_file("../outside"), turn_file("C:/abs.py"), turn_file("dir\\escape.py"),
              turn_file("novo.py", kind="renamed", previous_path="antigo.py", diff=diff)]
    assert store.web.record_turn_files(inbox, execution, values, replace_all=True)
    only_file, = store.web_message(OWNER, conversation, message["id"])["turn_details"]["files"]
    assert only_file["previous_path"] == "antigo.py" and only_file["truncated"]
    detail = store.web.turn_file(OWNER, conversation, message["id"], only_file["id"])
    assert len(detail["diff"].encode("utf-8")) == repository.MAX_TURN_DIFF_BYTES
    assert not store.web.record_turn_files(inbox, execution, values[:3], replace_all=True)
    assert store.web.record_turn_files(inbox, execution, [], replace_all=True)
    assert "turn_details" not in store.web_message(OWNER, conversation, message["id"])
    assert store.web.record_turn_files(inbox, execution, [values[-1]], replace_all=True)
    restored, = store.web_message(OWNER, conversation, message["id"])["turn_details"]["files"]
    assert restored == only_file


def test_v18_migration_keeps_existing_messages_without_inventing_telemetry(tmp_path):
    path = tmp_path / "gateway-v17.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        conversation = store.web_create(OWNER)["id"]
        message = store.web_submit(OWNER, conversation, CLIENT_ID, "Mensagem anterior à migração")
        with db:
            remove_v18_schema(db)
    with closing(sqlite3.connect(path)) as db:
        restored = GatewayStore(db, threading.RLock())
        history = restored.web_history(OWNER, conversation)
        assert history["context_usage"] is None and history["messages"] == [message]
        assert db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (SCHEMA_VERSION,)
        assert path.with_name("gateway-before-delegation-v17.sqlite3").is_file()


def test_idempotency_is_per_conversation_and_web_shares_interactive_priority(store):
    event = store.enqueue("event-only", 0, "evento", [], {}, origin="event")
    identifier = store.web_create(OWNER)["id"]
    original = store.web_submit(OWNER, identifier, CLIENT_ID, "Olá, 世界", limit=1)
    assert store.web_submit(OWNER, identifier, CLIENT_ID, "Olá, 世界", limit=1) == original
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, identifier, CLIENT_ID, "Texto divergente", limit=1)
    assert error.value.code == "idempotency_conflict"
    appended = store.web_submit(OWNER, identifier, "e" * 24, "Outro envio", limit=1)
    assert appended["id"] == original["id"] and appended["text"] == "Olá, 世界\n\nOutro envio"

    other_conversation = store.web_create(OTHER)["id"]
    other = store.web_submit(OTHER, other_conversation, CLIENT_ID, "Outro envio")
    assert other["id"] != original["id"]
    assert store.candidates() == ["web:" + identifier, "web:" + other_conversation, "event-only"]
    assert store.db.execute("SELECT origin,priority,route FROM inbox_items WHERE id!=? ORDER BY global_sequence", (event,)).fetchall() == [("web", 0, "queue"), ("web", 0, "queue")]
    reserve_message(store, identifier)
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, identifier, "g" * 24, "Além do limite", limit=1)
    assert error.value.code == "capacity_exceeded"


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


def test_queue_appends_once_and_preserves_receipts_across_reopen(tmp_path):
    database = tmp_path / "queue.sqlite3"
    alias = "e" * 24
    with closing(sqlite3.connect(database)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        store = create_store(db)
        conversation = store.web_create(OWNER)["id"]
        first = store.web_submit(OWNER, conversation, CLIENT_ID, "Primeiro envio")
        merged = store.web_submit(OWNER, conversation, alias, "Complemento")
        assert merged["id"] == first["id"] and merged["client_message_id"] == alias
        assert merged["queue_revision"] > first["queue_revision"]
        assert merged["queue_revision"] == merged["updated_at"]

    with closing(sqlite3.connect(database)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        store = GatewayStore(db, threading.RLock())
        assert store.web_submit(OWNER, conversation, alias, "Complemento") == merged
        original_retry = store.web_submit(OWNER, conversation, CLIENT_ID, "Primeiro envio")
        assert original_retry["id"] == first["id"] and original_retry["text"] == "Primeiro envio\n\nComplemento"
        with pytest.raises(WebConversationError) as error:
            store.web_submit(OWNER, conversation, alias, "Outro conteúdo")
        assert error.value.code == "idempotency_conflict"
        with pytest.raises(WebConversationError) as error:
            store.web_submit(OWNER, conversation, "g" * 24, "a" * MAX_TEXT)
        assert error.value.code == "queue_limit"
        assert db.execute("SELECT text FROM inbox_items").fetchall() == [(original_retry["text"],)]
        history = store.web_history(OWNER, conversation, before=1)
        assert history["messages"] == [] and history["queued_message"] == original_retry
        assert history["composer_status"] == {"id": first["id"], "sequence": 1, "state": "pending"}


def test_radio_migration_preserves_legacy_pending_voice_and_reopens_with_same_receipt(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        conversation = store.web_create(OWNER)["id"]
        store.web_submit(OWNER, conversation, CLIENT_ID, "Pergunta", reply_mode="audio")
        inbox, execution = reserve_message(store, conversation)
        store.bind(execution, "epoch", "thread", "turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.save_terminal_output(execution, "completed", "Resposta", "final", "text", False)
        before = store.web_history(OWNER, conversation)["messages"]
        assert before[0]["reply_mode"] == "audio" and before[1]["voice_state"] == "pending"
        with db:
            db.execute("ALTER TABLE web_messages DROP COLUMN radio_reply")
            db.execute("DELETE FROM gateway_schema_migrations WHERE version>=47")
    with closing(sqlite3.connect(path)) as db:
        migrated = GatewayStore(db, threading.RLock())
        assert migrated.web_history(OWNER, conversation)["messages"] == before
        assert path.with_name("gateway-before-delegation-v46.sqlite3").is_file()
        receipt = migrated.web_submit(OWNER, conversation, "b" * 24, "Continue", reply_mode="radio")
    with closing(sqlite3.connect(path)) as db:
        reopened = GatewayStore(db, threading.RLock())
        assert reopened.web_submit(OWNER, conversation, "b" * 24, "Continue", reply_mode="radio") == receipt
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_radio_queue_groups_only_compatible_requests_and_preserves_mode_on_edit(store):
    conversation = store.web_create(OWNER)["id"]
    ordinary = store.web_submit(OWNER, conversation, CLIENT_ID, "Texto")
    first = store.web_submit(OWNER, conversation, "e" * 24, "A", reply_mode="radio")
    radio = store.web_submit(OWNER, conversation, "f" * 24, "B", reply_mode="radio")
    manual = store.web_submit(OWNER, conversation, "g" * 24, "Áudio manual", reply_mode="audio")
    assert radio["id"] == first["id"] and radio["text"] == "A\n\nB"
    assert radio["reply_mode"] == "radio"
    assert store.web_submit(OWNER, conversation, "f" * 24, "B", reply_mode="radio") == radio
    for mode in ("audio", "text"):
        with pytest.raises(WebConversationError) as mismatch:
            store.web_submit(OWNER, conversation, "f" * 24, "B", reply_mode=mode)
        assert mismatch.value.code == "idempotency_conflict"
    history = store.web_history(OWNER, conversation)
    assert [item["id"] for item in history["queued_messages"]] == [ordinary["id"], radio["id"], manual["id"]]
    inbox, execution = reserve_message(store, conversation)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    with pytest.raises(WebConversationError) as steer:
        store.web.queue_action(OWNER, conversation, radio["id"], "steer", revision=radio["queue_revision"])
    assert steer.value.code == "steer_mode_conflict"
    edited = store.web.queue_action(OWNER, conversation, radio["id"], "edit", revision=radio["queue_revision"])
    assert (edited["reply_mode"], edited["text"]) == ("radio", "A\n\nB")


def test_queue_preserves_order_across_incompatible_execution_options(store):
    conversation = store.web_create(OWNER)["id"]
    selected_model = "primeiro-modelo"

    def resolve_options(model, effort):
        return selected_model, "medium"

    first = store.web_submit(OWNER, conversation, CLIENT_ID, "A", resolve_options=resolve_options)
    selected_model = "outro-modelo"
    second = store.web_submit(OWNER, conversation, "e" * 24, "B", resolve_options=resolve_options)
    selected_model = "primeiro-modelo"
    third = store.web_submit(OWNER, conversation, "f" * 24, "C", resolve_options=resolve_options)
    companion = store.web_submit(OWNER, conversation, "g" * 24, "D", resolve_options=resolve_options)
    assert companion["id"] == third["id"]
    assert store.web_history(OWNER, conversation)["queued_message"] == first
    history = store.web_history(OWNER, conversation)["messages"]
    assert [(entry["id"], entry["text"]) for entry in history] == [
        (first["id"], "A"), (second["id"], "B"), (third["id"], "C\n\nD"),
    ]


def test_planning_is_preserved_in_queue_and_receipts_but_cannot_steer_default_turn(store):
    conversation = store.web_create(OWNER)["id"]
    ordinary = store.web_submit(OWNER, conversation, CLIENT_ID, "Executar")
    planned = store.web_submit(OWNER, conversation, "e" * 24, "Planejar", planning=True)
    assert ordinary["id"] != planned["id"] and planned["planning"] is True
    assert store.web_submit(OWNER, conversation, "e" * 24, "Planejar", planning=True, planning_available=False) == planned
    with pytest.raises(WebConversationError) as mismatch:
        store.web_submit(OWNER, conversation, "e" * 24, "Planejar")
    assert mismatch.value.code == "idempotency_conflict"

    inbox, execution = reserve_message(store, conversation)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    history = store.web_history(OWNER, conversation)
    assert history["queued_message"]["planning"] is True
    assert "planning" not in history["composer_status"]
    with pytest.raises(WebConversationError) as steer:
        store.web.queue_action(OWNER, conversation, planned["id"], "steer", revision=planned["queue_revision"])
    assert steer.value.code == "steer_mode_conflict"
    edited = store.web.queue_action(OWNER, conversation, planned["id"], "edit", revision=planned["queue_revision"])
    assert edited["planning"] is True
    with pytest.raises(WebConversationError) as unavailable:
        store.web_submit(OWNER, conversation, "f" * 24, "Sem suporte", planning=True, planning_available=False)
    assert unavailable.value.code == "planning_unavailable"


def test_queue_actions_fence_revision_and_restore_edit_attachments(store, web_attachment_files):
    conversation = store.web_create(OWNER, "Fila de envios")["id"]
    original, _ = stage_attachment(store, web_attachment_files, OWNER, conversation, "Original.txt", b"a")
    stream = BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(bytes(160))
    extra, _ = stage_attachment(store, web_attachment_files, OWNER, conversation, "Extra.wav", stream.getvalue())
    initial_skill, next_skill = {"id": "s" * 24}, {"id": "t" * 24}
    first = store.web_submit(OWNER, conversation, CLIENT_ID, "Removível", attachment_ids=[original["id"]],
                             skill_ids=[initial_skill["id"]], resolve_skills=lambda: [initial_skill])
    alias = "e" * 24
    companion = {"attachment_ids": [original["id"], extra["id"]], "voice_note_ids": [extra["id"]],
                 "skill_ids": [initial_skill["id"], next_skill["id"]], "reply_mode": "audio"}
    queued = store.web_submit(OWNER, conversation, alias, "Continuação", **companion,
                              resolve_skills=lambda: [initial_skill, next_skill])
    assert queued["attachments"] == [original, extra]
    assert queued["skill_ids"] == companion["skill_ids"] and queued["voice_note_ids"] == companion["voice_note_ids"]
    assert queued["reply_mode"] == "audio"
    for owner, revision, code in ((OTHER, queued["queue_revision"], "not_found"),
                                  (OWNER, first["queue_revision"], "revision_conflict")):
        with pytest.raises(WebConversationError) as error:
            store.web.queue_action(owner, conversation, first["id"], "edit", revision=revision)
        assert error.value.code == code

    removed = store.web.queue_action(OWNER, conversation, first["id"], "edit", revision=queued["queue_revision"])
    assert removed["queue_removed"] and removed["queue_removal"] == "edit" and removed["state"] == "removed"
    assert store.web_message(OWNER, conversation, first["id"]) == removed
    assert store.web_history(OWNER, conversation)["messages"] == []
    assert store.web_catalog(OWNER, q="Removível")["conversations"] == []
    assert store.web_submit(OWNER, conversation, alias, "Continuação", **companion)["queue_removed"]
    edited = store.web_submit(OWNER, conversation, "h" * 24, "Editada", attachment_ids=[original["id"], extra["id"]])
    assert edited["id"] != first["id"] and edited["attachments"] == [original, extra]
    discarded = store.web.queue_action(OWNER, conversation, edited["id"], "discard", revision=edited["queue_revision"])
    assert discarded["queue_removal"] == "discard"
    assert store.db.execute("SELECT COUNT(*) FROM web_attachment_cleanup").fetchone() == (2,)
    assert store.next_input("web:" + conversation, 0) is None


def test_v24_migration_preserves_queued_messages(store):
    conversation = store.web_create(OWNER)["id"]
    queued = store.web_submit(OWNER, conversation, CLIENT_ID, "Na fila")
    with store.db:
        remove_v25_schema(store.db)
        store.db.execute("ALTER TABLE web_messages DROP COLUMN activity_start")
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version=24")
    restored = GatewayStore(store.db, store.lock)
    assert restored.web_history(OWNER, conversation)["queued_message"] == queued
    assert store.db.execute("SELECT activity_start FROM web_messages WHERE id=?", (queued["id"],)).fetchone() == (None,)


def test_v25_migration_preserves_an_existing_conversation_and_its_queue(store):
    conversation = store.web_create(OWNER, "Histórico legado")
    queued = store.web_submit(OWNER, conversation["id"], CLIENT_ID, "Pedido aceito")
    with store.db:
        remove_v25_schema(store.db)

    restored = GatewayStore(store.db, store.lock)
    history = restored.web_history(OWNER, conversation["id"])
    assert history["conversation"]["title"] == "Histórico legado"
    assert history["conversation"]["project_id"] is None
    assert history["queued_message"] == queued
    assert restored.projects.list(OWNER) == []
    assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("previous_version,max_icon", [(27, None), (28, 18), (30, 28), (31, 29), (37, 30), (40, 31), (42, 206)])
def test_project_icon_collection_migration_preserves_project_binding(store, previous_version, max_icon):
    project = store.projects.create(OWNER, "Projeto anterior", icon=max_icon or 15)
    conversation = store.web_create(OWNER, "Histórico anterior", project_id=project["id"])
    with store.db:
        store.db.execute("ALTER TABLE web_projects DROP COLUMN icon")
        if max_icon is not None:
            migrate_project_icons(store.db)
            if max_icon > 18:
                migrate_project_icon_collection(store.db, max_icon=max_icon)
            store.db.execute("UPDATE web_projects SET icon=? WHERE id=?", (project["icon"], project["id"]))
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>?", (previous_version,))

    restored = GatewayStore(store.db, store.lock)
    assert restored.projects.get(OWNER, project["id"]) == {**project, "icon": max_icon or 1}
    assert restored.web_history(OWNER, conversation["id"])["conversation"]["project_id"] == project["id"]
    assert restored.projects.update(OWNER, project["id"], revision=project["revision"], changes={"icon": 207})["icon"] == 207
    assert restored.db.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(sqlite3.IntegrityError), restored.db:
        restored.db.execute("UPDATE web_projects SET icon=208 WHERE id=?", (project["id"],))


def test_project_icon_collection_accepts_all_ids_and_preserves_them_on_reopening(store):
    expected = {store.projects.create(OWNER, f"Projeto {icon}", icon=icon)["id"]: icon for icon in range(1, 208)}
    reopened = GatewayStore(store.db, store.lock)
    assert {project["id"]: project["icon"] for project in reopened.projects.list(OWNER)} == expected


@pytest.mark.parametrize("icon", [None, True, "32", 32.0, 0, 208])
def test_invalid_project_icon_does_not_create_or_change_a_project(store, icon):
    with pytest.raises(WebConversationError) as invalid_create:
        store.projects.create(OWNER, "Inválido", icon=icon)
    assert invalid_create.value.code == "invalid_project_icon"
    assert store.projects.list(OWNER) == []

    original = store.projects.create(OWNER, "Válido", icon=32)
    with pytest.raises(WebConversationError) as invalid_update:
        store.projects.update(OWNER, original["id"], revision=original["revision"], changes={"icon": icon})
    assert invalid_update.value.code == "invalid_project_icon"
    assert store.projects.get(OWNER, original["id"]) == original


def test_project_workspace_browser_paginates_readable_subdirectories(tmp_path):
    location = tmp_path / "projetos"
    location.mkdir()
    settings = SimpleNamespace(root=tmp_path / "onmyoji", sandbox="workspace-write")
    expected = [f"projeto-{index:02d}" for index in range(83)]
    for name in reversed(expected):
        (location / name).mkdir()
    (location / "arquivo.txt").touch()

    first = browse_project_workspaces(settings, str(location))
    assert first["selectable"] and first["parent"] == str(tmp_path.resolve())
    second = browse_project_workspaces(settings, first["workspace"], after=first["after"])
    actual = [entry["name"] for page in (first, second) for entry in page["directories"]]
    assert actual == expected
    assert 0 < len(first["directories"]) < len(expected) and second["after"] is None


def test_web_projects_are_owned_revisioned_and_keep_the_workspace_on_the_project(store, tmp_path):
    original = store.projects.create(OWNER, " Projeto ", description="Código local", workspace=str(tmp_path / "antigo"))
    first = store.web_create(OWNER, "Primeira conversa", project_id=original["id"])
    second = store.web_create(OWNER, "Segunda conversa", project_id=original["id"])
    assert original["name"] == "Projeto"
    assert original["revision"] == 1
    assert store.projects.list(OTHER) == []
    with pytest.raises(WebConversationError) as denied:
        store.projects.get(OTHER, original["id"])
    assert denied.value.code == "not_found"

    replacement = str(tmp_path / "novo")
    latest = store.projects.update(OWNER, original["id"], revision=1, changes={"workspace": replacement})
    assert latest["revision"] == 2
    assert latest["workspace"] == replacement
    for conversation in (first, second):
        stored = store.web_history(OWNER, conversation["id"])["conversation"]
        assert stored["project_id"] == original["id"]
        assert "workspace" not in stored
        assert store.projects.get(OWNER, stored["project_id"])["workspace"] == replacement
    with pytest.raises(WebConversationError) as stale:
        store.projects.update(OWNER, original["id"], revision=1, changes={"name": "Nome concorrente"})
    assert stale.value.code == "revision_conflict"
    assert stale.value.current == latest


def test_conversation_creation_has_permanent_project_and_idempotent_project_selection(store):
    project = store.projects.create(OWNER, "Pesquisa")
    another = store.projects.create(OWNER, "Código")
    creation = "12345678-abcd-4abc-8abc-01234567890a"
    with pytest.raises(WebConversationError) as foreign:
        store.web_create(OTHER, project_id=project["id"], client_creation_id=creation)
    assert foreign.value.code == "not_found"
    assert store.web_list(OTHER) == []

    first = store.web_create(OWNER, project_id=project["id"], client_creation_id=creation)
    with pytest.raises(WebConversationError) as conflict:
        store.web_create(OWNER, project_id=another["id"], client_creation_id=creation)
    assert conflict.value.code == "idempotency_conflict"
    assert conflict.value.current == first
    with pytest.raises(WebConversationError, match="outro projeto"):
        store.web_create(OWNER, client_creation_id=creation)
    with pytest.raises(sqlite3.IntegrityError, match="project is fixed"), store.db:
        store.db.execute("UPDATE web_conversations SET project_id=NULL WHERE id=?", (first["id"],))
    with pytest.raises(sqlite3.IntegrityError, match="project is fixed"), store.db:
        store.db.execute("UPDATE web_conversations SET project_id=? WHERE id=?", (another["id"], first["id"]))

    store.projects.update(OWNER, project["id"], revision=1, changes={"archived": True})
    assert store.web_create(OWNER, project_id=project["id"], client_creation_id=creation) == first
    with pytest.raises(WebConversationError) as archived:
        store.web_create(OWNER, project_id=project["id"])
    assert archived.value.code == "project_archived"
    with pytest.raises(WebConversationError) as occupied:
        store.projects.delete(OWNER, project["id"], revision=2)
    assert occupied.value.code == "project_has_conversations"
    store.projects.delete(OWNER, another["id"], revision=1)
    assert [record["id"] for record in store.projects.list(OWNER)] == [project["id"]]


def test_queue_enters_history_after_previous_answer_when_reserved(store):
    conversation = store.web_create(OWNER)["id"]
    first = store.web_submit(OWNER, conversation, CLIENT_ID, "Primeira pergunta")
    _, execution = reserve_message(store, conversation)
    queued = store.web_submit(OWNER, conversation, "e" * 24, "Próxima pergunta")
    store.save_terminal_output(execution, "completed", "Primeira resposta", "item", "text", False)
    before = store.web_history(OWNER, conversation)
    cursor = before["next_cursor"]
    assert before["queued_message"]["id"] == queued["id"]
    reserve_message(store, conversation)
    messages = store.web_history(OWNER, conversation)["messages"]
    assert [(m["role"], m["text"]) for m in messages] == [
        ("user", first["text"]), ("assistant", "Primeira resposta"), ("user", queued["text"]),
    ]
    after = store.web_history(OWNER, conversation, after=cursor)["messages"]
    assert [m["id"] for m in after] == [queued["id"]]
    assert "queue_revision" not in after[0]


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


def test_read_state_survives_migration_and_reopening_and_keeps_new_replies_unread(tmp_path):
    path = tmp_path / "gateway.sqlite"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        created = store.web_create(OWNER, "Em leitura")
        identifier = created["id"]
        store.web_submit(OWNER, identifier, CLIENT_ID, "Primeira pergunta")
        _, execution = reserve_message(store, identifier)
        store.save_terminal_output(execution, "completed", "Primeira resposta", "item", "text", False)
        with db:
            db.execute("DELETE FROM gateway_schema_migrations WHERE version>=35")
            db.execute("ALTER TABLE web_conversations DROP COLUMN read_revision")
            db.execute("ALTER TABLE web_conversations DROP COLUMN last_read_sequence")

    with closing(sqlite3.connect(path)) as db:
        store = GatewayStore(db, threading.RLock())
        initial = store.web_history(OWNER, identifier)["conversation"]
        assert initial["read_state"] == {"revision": 0, "last_read_sequence": 0}
        assert initial["last_reply_sequence"] == 2
        for invalid in (True, -1, 1, 3):
            with pytest.raises(WebConversationError) as error:
                store.web.set_read_state(OWNER, identifier, sequence=invalid, revision=0)
            assert error.value.code == "invalid_request"
        with pytest.raises(WebConversationError) as error:
            store.web.set_read_state(OTHER, identifier)
        assert error.value.code == "not_found"

        read = store.web.set_read_state(OWNER, identifier, sequence=2, revision=0)
        assert read == {"revision": 1, "last_read_sequence": 2}
        state = store.web_list(OWNER)[0]
        assert (state["revision"], state["updated_at"]) == (initial["revision"], initial["updated_at"])
        assert store.web.set_read_state(OWNER, identifier, sequence=2, revision=1) == read

    with closing(sqlite3.connect(path)) as db:
        store = GatewayStore(db, threading.RLock())
        assert store.web_list(OWNER)[0]["read_state"] == read
        unread = store.web.set_read_state(OWNER, identifier)
        assert unread == {"revision": 2, "last_read_sequence": None}
        assert store.web.set_read_state(OWNER, identifier, sequence=2, revision=1) == unread

    with closing(sqlite3.connect(path)) as db:
        store = GatewayStore(db, threading.RLock())
        assert store.web_history(OWNER, identifier)["conversation"]["read_state"] == unread
        store.web_submit(OWNER, identifier, "e" * 24, "Outra pergunta")
        _, execution = reserve_message(store, identifier)
        store.save_terminal_output(execution, "completed", "Outra resposta", "other", "text", False)
        # Uma confirmação do primeiro histórico não consome a resposta posterior.
        assert store.web.set_read_state(OWNER, identifier, sequence=2, revision=2) == {"revision": 3, "last_read_sequence": 2}
        state = store.web_list(OWNER)[0]
        assert state["last_reply_sequence"] == 4 > state["read_state"]["last_read_sequence"]
        assert store.web.oldest_manually_unread(OWNER) is None


def test_oldest_manually_unread_preserves_legacy_marks_and_waiting_order(tmp_path, monkeypatch):
    path = tmp_path / "gateway.sqlite"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        legacy = store.web_create(OWNER, "Marcação antiga")["id"]
        archived = store.web_create(OWNER, "Arquivada")["id"]
        other = store.web_create(OTHER, "Outro titular")["id"]
        for owner, identifier in ((OWNER, legacy), (OWNER, archived), (OTHER, other)):
            store.web.set_read_state(owner, identifier)
        with db:
            db.execute("UPDATE web_conversations SET updated_at=1,archived=1 WHERE id=?", (archived,))
            db.execute("UPDATE web_conversations SET updated_at=2 WHERE id=?", (other,))
            db.execute("UPDATE web_conversations SET updated_at=3 WHERE id=?", (legacy,))
            db.execute("DELETE FROM gateway_schema_migrations WHERE version>=45")
            db.execute("ALTER TABLE web_conversations DROP COLUMN unread_since")

    with closing(sqlite3.connect(path)) as db:
        store = GatewayStore(db, threading.RLock())
        newest = store.web_create(OWNER, "Marcação nova")["id"]
        # As duas marcações podem cair no mesmo instante no Windows. O teste cobre a ordem temporal.
        now = time.time()
        monkeypatch.setattr(repository, "time", SimpleNamespace(time=lambda: now))
        store.web.set_read_state(OWNER, newest)
        legacy_state = store.web.set_read_state(OWNER, legacy)
        with db:
            db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (time.time(), legacy))
        assert store.web.oldest_manually_unread(OWNER)["id"] == legacy
        assert store.web.oldest_manually_unread(OTHER)["id"] == other
        store.web.set_read_state(OWNER, legacy, sequence=0, revision=legacy_state["revision"])
        now += 1
        store.web.set_read_state(OWNER, legacy)
        assert store.web.oldest_manually_unread(OWNER)["id"] == newest


def test_catalog_tracks_execution_without_opening_history_and_retains_last_reply(store):
    identifier = store.web_create(OWNER)["id"]
    def summary():
        return store.web_catalog(OWNER)["conversations"][0]

    store.web_submit(OWNER, identifier, CLIENT_ID, "Primeira pergunta")
    assert summary()["last_message_state"] == "pending"
    assert summary()["last_reply_sequence"] == 0
    _, execution = reserve_message(store, identifier)
    assert summary()["last_message_state"] == "running"
    store.save_terminal_output(execution, "completed", "Resposta final", "item", "text", False)
    answered = summary()
    assert answered["last_message_state"] == "completed"
    assert answered["preview"] == "Resposta final"
    assert answered["last_reply_sequence"] == 2
    store.web_submit(OWNER, identifier, "e" * 24, "Outra pergunta")
    _, execution = reserve_message(store, identifier)
    store.save_terminal_output(execution, "failed", "", None, None, False)
    failed = summary()
    assert failed["last_message_state"] == "failed"
    assert failed["preview"] == "Resposta final"
    assert failed["last_reply_sequence"] == answered["last_reply_sequence"]


def test_execution_clock_follows_reservations_across_queue_and_steering(store, monkeypatch):
    now = 1_800_000_000.25
    monkeypatch.setattr(time, "time", lambda: now)
    conversation = store.web_create(OWNER)["id"]
    destination = "web:" + conversation

    def snapshots():
        return (store.web_catalog(OWNER)["conversations"][0],
                store.web_history(OWNER, conversation, after=100)["conversation"])

    store.web_submit(OWNER, conversation, CLIENT_ID, "Primeira pergunta")
    for record in snapshots():
        assert "execution_started_at" not in record and "execution_observed_at" not in record

    now += 90
    inbox, execution = reserve_message(store, conversation)
    started = now
    now += 3
    for record in snapshots():
        assert record["execution_started_at"] == started
        assert record["execution_observed_at"] == now
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    now += 4
    correction = store.web_submit(OWNER, conversation, "e" * 24, "Complemento")
    for record in snapshots():
        assert record["last_message_state"] == "pending"
        assert record["execution_started_at"] == started
        assert record["execution_observed_at"] == now

    store.web.queue_action(OWNER, conversation, correction["id"], "steer", revision=correction["queue_revision"])
    item = store.next_web_steer_input(destination, 0)
    operation = store.claim_web_steer(item, destination, 0, execution, "thread", "turn", "epoch")
    store.operation_result(operation, "accepted")
    now += 2
    for record in snapshots():
        assert record["execution_started_at"] == started
        assert record["execution_observed_at"] == now

    store.web_submit(OWNER, conversation, "f" * 24, "Próximo turno")
    store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    for record in snapshots():
        assert "execution_started_at" not in record and "execution_observed_at" not in record
    now += 6
    reserve_message(store, conversation)
    for record in snapshots():
        assert record["execution_started_at"] == record["execution_observed_at"] == now


@pytest.mark.parametrize("change", [
    "state='interrupting'", "state='uncertain'", "state='reconciling'", "web_stop_requested=1",
    "web_interrupt_code='gateway_stopped'", "user_cancelled=1", "generation=generation+1",
])
def test_execution_clock_omits_stopping_uncertain_and_other_generation_turns(store, change):
    conversation = store.web_create(OWNER)["id"]
    store.web_submit(OWNER, conversation, CLIENT_ID, "Mensagem")
    _, execution = reserve_message(store, conversation)
    with store.db:
        store.db.execute(f"UPDATE execution_turns SET {change} WHERE execution_id=?", (execution,))
    for record in (store.web_list(OWNER)[0], store.web_history(OWNER, conversation)["conversation"]):
        assert "execution_started_at" not in record and "execution_observed_at" not in record


@pytest.mark.parametrize("interrupt", [False, True])
def test_uncertain_turn_distinguishes_interruption_from_missing_acknowledgement(store, interrupt):
    conversation = store.web_create(OWNER)["id"]
    store.web_submit(OWNER, conversation, CLIENT_ID, "Mensagem")
    _, execution = reserve_message(store, conversation)
    with store.db:
        store.db.execute("UPDATE execution_turns SET state='uncertain',web_stop_requested=? WHERE execution_id=?",
                         (interrupt, execution))
    history = store.web_history(OWNER, conversation)
    assert history["turn_control"]["interrupt_requested"] is interrupt
    assert "execution_started_at" not in history["conversation"]


@pytest.mark.parametrize("with_project", [False, True])
def test_fork_copies_web_projection_through_completed_assistant_turn(store, with_project):
    project_id = store.projects.create(OWNER, "Projeto")["id"] if with_project else None
    parent = store.web_create(OWNER, "Projeto", defaults=("fixture", "medium", "fast"), project_id=project_id)
    identifier = parent["id"]
    submitted = store.web_submit(OWNER, identifier, CLIENT_ID, "Pergunta")
    inbox, execution = reserve_message(store, identifier)
    store.bind(execution, "epoch", "parent-thread", "parent-turn")
    operation = store.operation(inbox, execution, "turn/start", None)
    store.operation_result(operation, "accepted")
    store.web_submit(OWNER, identifier, "e" * 24, "Pergunta enfileirada antes da primeira resposta")
    store.save_terminal_output(execution, "completed", "Resposta final", "item", "text", False)
    next_inbox, next_execution = reserve_message(store, identifier)
    store.bind(next_execution, "epoch", "parent-thread", "next-turn")
    store.operation_result(store.operation(next_inbox, next_execution, "turn/start", None), "accepted")
    store.save_terminal_output(next_execution, "completed", "Resposta posterior", "next-item", "text", False)
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", ("parent-thread", "web:" + identifier))

    assistant = next(item for item in store.web_history(OWNER, identifier)["messages"] if item["role"] == "assistant")
    assert store.web.fork_source(OWNER, identifier, assistant["id"]) == ("web:" + identifier, "parent-thread", "parent-turn")
    child = store.web.create_fork(OWNER, identifier, assistant["id"], "forked-thread")
    assert child["title"] == "Fork: Projeto"
    assert child["project_id"] == project_id
    assert child["service_tier"] is None
    assert child["execution_defaults"] == {"model": "fixture", "reasoning_effort": "medium", "service_tier": "fast"}
    assert store.db.execute("SELECT codex_thread_id FROM conversations WHERE chat_id=?", ("web:" + child["id"],)).fetchone() == ("forked-thread",)
    history = store.web_history(OWNER, child["id"])["messages"]
    assert [(item["role"], item["text"], item["state"]) for item in history] == [
        ("user", "Pergunta", "completed"), ("assistant", "Resposta final", "completed"),
    ]
    assert history[0]["id"] != submitted["id"]
    assert store.web.fork_source(OWNER, child["id"], history[-1]["id"]) == (
        "web:" + child["id"], "forked-thread", "parent-turn",
    )
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='new-thread' WHERE chat_id=?", ("web:" + child["id"],))
    with pytest.raises(WebConversationError) as error:
        store.web.fork_source(OWNER, child["id"], history[-1]["id"])
    assert error.value.code == "fork_unavailable"
    if with_project:
        store.projects.update(OWNER, project_id, revision=1, changes={"archived": True})
        with pytest.raises(WebConversationError) as archived:
            store.web.fork_source(OWNER, identifier, assistant["id"])
        assert archived.value.code == "project_archived"


def specialist_metadata(identifier="writer", work="review", project=None):
    metadata = {"specialist_id": identifier, "work_id": work, "name": "Revisor", "version": 1, "revision": "rev-1"}
    if project:
        metadata["specialist_project_id"] = project["id"]
    return metadata


def finish_specialist_turn(store, conversation, turn, thread="thread"):
    inbox, execution = reserve_message(store, conversation)
    store.bind(execution, "epoch", thread, turn)
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    return store.web_history(OWNER, conversation)["messages"][-1]


def test_specialist_receipt_is_stable_and_selectors_are_part_of_the_identity(store):
    chat = store.web_create(OWNER)["id"]
    request = (OWNER, chat, CLIENT_ID, "Revisar este texto")
    choice = {"specialist_id": "writer", "work_id": "review"}
    for invalid in ({"specialist_id": ""}, {"work_id": "review"}, {**choice, "work_id": "../review"},
                    {**choice, "work_id": ""}, {**choice, "work_id": False}, {"specialist_prompt": 1}):
        with pytest.raises(WebConversationError) as error:
            store.web_submit(*request, **invalid)
        assert error.value.code == "invalid_specialist"
    with pytest.raises(WebConversationError) as error:
        store.web_submit(*request, **choice)
    assert error.value.code == "specialist_unavailable"
    message = store.web_submit(*request, **choice, resolve_specialist=lambda *_: {
        **specialist_metadata(), "instructions": "privado", "path": "local"})
    assert message["specialist"] == specialist_metadata()
    assert store.web_submit(*request, **choice) == message
    for other in ({}, {"specialist_id": "writer"}, {**choice, "work_id": "write"}, {**choice, "specialist_id": "artist"},
                  {**choice, "specialist_prompt": True}):
        with pytest.raises(WebConversationError) as error:
            store.web_submit(*request, **other)
        assert error.value.code == "idempotency_conflict"
    assert store.web_history(OWNER, chat)["queued_count"] == 1


def test_local_specialist_requires_the_conversation_project_and_matching_metadata(store):
    project = store.projects.create(OWNER, "Projeto", specialists_folder="equipe")
    chat = store.web_create(OWNER, project_id=project["id"])["id"]
    foreign = store.projects.create(OTHER, "Outra conta", specialists_folder="equipe")
    request = OWNER, chat, CLIENT_ID, "Revisão local"
    choice = {"specialist_id": "writer", "specialist_project_id": project["id"]}
    for invalid in ({"specialist_project_id": project["id"]}, {**choice, "specialist_project_id": False},
                    {**choice, "specialist_project_id": ".."}, {**choice, "specialist_project_id": foreign["id"]}):
        with pytest.raises(WebConversationError) as error:
            store.web_submit(*request, **invalid, resolve_specialist=lambda *_: pytest.fail("Origem inválida chegou ao catálogo"))
        assert error.value.code == "invalid_specialist"
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, store.web_create(OWNER)["id"], CLIENT_ID, "Sem projeto", **choice)
    assert error.value.code == "invalid_specialist"
    with pytest.raises(WebConversationError) as error:
        store.web_submit(*request, **choice, resolve_specialist=lambda *_: specialist_metadata(work=None))
    assert error.value.code == "specialist_unavailable"
    message = store.web_submit(*request, **choice, resolve_specialist=specialist_metadata)
    assert message["specialist"] == specialist_metadata(work=None, project=project)
    assert store.web_submit(*request, **choice) == message
    with pytest.raises(WebConversationError) as error:
        store.web_submit(*request, specialist_id="writer", resolve_specialist=specialist_metadata)
    assert error.value.code == "idempotency_conflict"
    store.projects.update(OWNER, project["id"], revision=1, changes={"specialists_folder": None})
    assert store.web_submit(*request, **choice)["id"] == message["id"]
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, chat, "e" * 24, "Pedido novo", **choice, resolve_specialist=specialist_metadata)
    assert error.value.code == "specialist_unavailable"


def test_local_specialist_detects_a_project_change_during_catalog_lookup(store):
    project = store.projects.create(OWNER, "Projeto", specialists_folder="equipe")
    chat = store.web_create(OWNER, project_id=project["id"])["id"]

    def resolve(identifier, work, captured):
        assert captured["specialists_folder"] == "equipe"
        store.projects.update(OWNER, project["id"], revision=1, changes={"specialists_folder": "outra"})
        return specialist_metadata(identifier, work, captured)

    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, chat, CLIENT_ID, "Revisão", specialist_id="writer",
                         specialist_project_id=project["id"], resolve_specialist=resolve)
    assert error.value.code == "project_context_changed"
    assert store.web_history(OWNER, chat)["queued_count"] == 0


@pytest.mark.parametrize("change", ["inherited", "workspace", "folder"])
def test_queue_keeps_the_local_specialist_origin_and_warns_before_edit(store, tmp_path, change):
    original = tmp_path / "original"
    original.mkdir()
    replacement = tmp_path / "novo"
    replacement.mkdir()
    settings = SimpleNamespace(root=tmp_path / "instance", project=original, sandbox="read-only")
    store.project_settings = lambda: settings
    project = store.projects.create(OWNER, "Projeto", workspace=None if change == "inherited" else str(original),
                                    specialists_folder="equipe")
    chat = store.web_create(OWNER, project_id=project["id"])["id"]
    message = store.web_submit(OWNER, chat, CLIENT_ID, "Revisar", specialist_id="writer", work_id="review",
                               specialist_project_id=project["id"], resolve_specialist=specialist_metadata)
    assert "specialist_context_changed" not in message
    if change == "inherited":
        settings.project = replacement
    else:
        changes = {"workspace": str(replacement)} if change == "workspace" else {"specialists_folder": "outros"}
        store.projects.update(OWNER, project["id"], revision=1, changes=changes)
    pending = store.web_history(OWNER, chat)["queued_message"]
    assert pending["specialist_context_changed"] is True
    assert store.web_message(OWNER, chat, message["id"])["specialist_context_changed"] is True
    assert "workspace" not in pending and "specialists_folder" not in pending["specialist"]
    context = json.loads(store.next_input("web:" + chat, 0)["turn_context"])
    assert context["web_project"]["workspace"] == str(original.resolve())
    assert context["web_project"]["specialists_folder"] == "equipe"
    assert context["specialist"] == specialist_metadata(project=project)
    _, execution = reserve_message(store, chat)
    with pytest.raises(WebConversationError):
        store.web.update_specialist(execution, specialist_metadata())
    store.web.update_specialist(execution, {**specialist_metadata(project=project), "revision": "rev-2"})
    assert store.web_message(OWNER, chat, message["id"])["specialist"]["revision"] == "rev-2"


def test_specialist_filter_and_cursor_separate_global_and_project_origins(store):
    first = store.projects.create(OWNER, "Primeiro", specialists_folder="equipe")
    second = store.projects.create(OWNER, "Segundo", specialists_folder="equipe")
    chats = []
    for index, project in enumerate((None, first, first, second)):
        chat = store.web_create(OWNER, project_id=project["id"] if project else None)["id"]
        store.web_submit(OWNER, chat, CLIENT_ID, "Revisar", specialist_id="writer",
                         specialist_project_id=project["id"] if project else None, resolve_specialist=specialist_metadata)
        finish_specialist_turn(store, chat, f"turn-{index}")
        chats.append(chat)
    global_catalog = store.web_catalog(OWNER, specialist_id="writer")
    assert [row["id"] for row in global_catalog["conversations"]] == chats[:1]
    assert {row.get("specialist_project_id") for row in global_catalog["participants"]} == {None, first["id"], second["id"]}
    filters = {"specialist_id": "writer", "specialist_project_id": first["id"]}
    page = store.web_catalog(OWNER, limit=1, **filters)
    following = store.web_catalog(OWNER, cursor=page["next_cursor"], **filters)
    assert {row["id"] for row in page["conversations"] + following["conversations"]} == set(chats[1:3])
    for invalid in ({"specialist_project_id": first["id"]}, {"specialist_id": "writer", "cursor": page["next_cursor"]},
                    {**filters, "specialist_project_id": second["id"], "cursor": page["next_cursor"]}):
        with pytest.raises(WebConversationError):
            store.web_catalog(OWNER, **invalid)
    with pytest.raises(WebConversationError) as error:
        store.web_catalog(OTHER, **filters)
    assert error.value.code == "not_found"


def test_local_specialist_steer_never_changes_origin_or_workspace(store, tmp_path):
    project = store.projects.create(OWNER, "Projeto", workspace=str(tmp_path), specialists_folder="equipe")
    chat = store.web_create(OWNER, project_id=project["id"])["id"]
    global_choice = {"specialist_id": "writer", "resolve_specialist": specialist_metadata}
    local = {**global_choice, "specialist_project_id": project["id"]}
    store.web_submit(OWNER, chat, CLIENT_ID, "Primeira", **local)
    inbox, execution = reserve_message(store, chat)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    same = store.web_submit(OWNER, chat, "e" * 24, "Mesmo destino", **local)
    store.projects.update(OWNER, project["id"], revision=1, changes={"workspace": str(tmp_path / "novo")})
    for index, different in enumerate((global_choice, local)):
        queued = store.web_submit(OWNER, chat, str(index) * 24, "Não direcionar", **different)
        with pytest.raises(WebConversationError) as error:
            store.web.queue_action(OWNER, chat, queued["id"], "steer", revision=queued["queue_revision"])
        assert error.value.code == "steer_specialist_conflict"
    store.web.queue_action(OWNER, chat, same["id"], "steer", revision=same["queue_revision"])
    assert store.next_web_steer_input("web:" + chat, 0)


def test_specialist_without_work_preserves_identity_on_replay_and_history_transfer(store):
    chat = store.web_create(OWNER, "Revisão")["id"]
    request = (OWNER, chat, CLIENT_ID, "Meu pedido")
    with pytest.raises(WebConversationError) as error:
        store.web_submit(*request, specialist_id="writer", resolve_specialist=lambda *_: specialist_metadata())
    assert error.value.code == "specialist_unavailable"
    receipt = store.web_submit(*request, specialist_id="writer", resolve_specialist=specialist_metadata)
    assert receipt["specialist"] == specialist_metadata(work=None)
    assert store.web_submit(*request, specialist_id="writer", work_id=None) == receipt
    for other in ({}, {"specialist_id": "writer", "work_id": "review"}):
        with pytest.raises(WebConversationError) as error:
            store.web_submit(*request, **other)
        assert error.value.code == "idempotency_conflict"
    reply = finish_specialist_turn(store, chat, "turn")
    assert reply["specialist"] == specialist_metadata(work=None)
    assert store.web_catalog(OWNER, specialist_id="writer")["participants"] == [reply["specialist"]]
    sent, received = [json.loads(entry["content"][0]["text"])
                      for entry in participant_history.transfer(store.web, "web:" + chat)]
    assert sent["to"] == received["author"] == {"specialist_id": "writer", "name": "Revisor", "work_id": None}


@pytest.mark.parametrize("work,other_work", [("review", "write"), ("review", None), (None, "review")])
def test_specialist_queue_keeps_sends_separate_and_steer_checks_work_and_identity(store, work, other_work):
    chat = store.web_create(OWNER)["id"]
    choice = {"specialist_id": "writer", "work_id": work, "resolve_specialist": specialist_metadata}
    store.web_submit(OWNER, chat, CLIENT_ID, "Solicitação", **choice)
    inbox, execution = reserve_message(store, chat)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    assert not store.web.mark_specialist_failure(execution)
    for index, target in enumerate(({**choice, "specialist_id": "artist"}, {**choice, "work_id": other_work},
                                    {"specialist_prompt": True}, {}, choice, choice)):
        queued = store.web_submit(OWNER, chat, str(index) * 24, "Orientação", **target)
        if index < 4:
            with pytest.raises(WebConversationError) as error:
                store.web.queue_action(OWNER, chat, queued["id"], "steer", revision=queued["queue_revision"])
            assert error.value.code == "steer_specialist_conflict"
    snapshot = store.web_history(OWNER, chat)
    assert snapshot["queued_count"] == 6
    assert snapshot["queued_messages"][2]["specialist_prompt"] is True
    assert snapshot["turn_control"]["specialist"] == specialist_metadata(work=work)
    assert snapshot["composer_status"]["specialist"] == specialist_metadata(work=work)
    store.web.queue_action(OWNER, chat, queued["id"], "steer", revision=queued["queue_revision"])
    assert store.next_web_steer_input("web:" + chat, 0)


@pytest.mark.parametrize("action,work", [("retry", "review"), ("retry", None), ("discard", "review"), ("edit", "review")])
def test_specialist_failure_keeps_head_for_retry_or_removal(store, action, work):
    chat = store.web_create(OWNER)["id"]
    first = store.web_submit(OWNER, chat, CLIENT_ID, "Primeiro", specialist_id="writer", work_id=work,
                             resolve_specialist=specialist_metadata)
    store.web_submit(OWNER, chat, "e" * 24, "Segundo")
    inbox, execution = reserve_message(store, chat)
    assert store.web.mark_specialist_failure(execution)
    assert not store.web.mark_specialist_failure(execution)
    assert store.next_input("web:" + chat, 0) is None
    history = store.web_history(OWNER, chat)
    assert history["queue_paused"]
    paused = history["queued_message"]
    assert paused["id"] == first["id"]
    assert paused["specialist"] == specialist_metadata(work=work)
    assert paused["specialist_error"] == "specialist_unavailable"
    if action != "retry":
        store.web.queue_action(OWNER, chat, first["id"], action, revision=paused["queue_revision"])
    resume_queue(SimpleNamespace(store=store, _wake_worker=lambda *_: None), OWNER, chat, history["queue_revision"])
    next_inbox, next_execution = reserve_message(store, chat)
    if action == "retry":
        assert next_inbox == inbox and execution != next_execution
        store.web.update_specialist(next_execution, specialist_metadata(work=work))
    else:
        assert next_inbox != inbox


@pytest.mark.parametrize("action", ["edit", "discard"])
def test_specialist_interrupted_resume_can_only_be_removed_after_a_pre_dispatch_failure(store, action):
    chat = store.web_create(OWNER)["id"]
    message = store.web_submit(OWNER, chat, CLIENT_ID, "Revisão", specialist_id="writer", work_id="review",
                               resolve_specialist=specialist_metadata)
    inbox, execution = reserve_message(store, chat)
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='thread' WHERE chat_id=?", ("web:" + chat,))
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.record_web_interrupt(execution, "gateway_stopped")
    store.save_terminal_output(execution, "interrupted", None, "interruption", "text", False)
    target = store.web.resume_target(OWNER, chat, message["id"], execution)
    store.web.requeue_web_turn(chat, message["id"], execution, target, "turn")
    assert "queue_revision" not in store.web_history(OWNER, chat)["queued_message"]
    _, retry = reserve_message(store, chat)
    assert store.web.mark_specialist_failure(retry)
    paused = store.web_history(OWNER, chat)["queued_message"]
    assert paused["specialist_error"] == "specialist_unavailable"
    store.web.queue_action(OWNER, chat, message["id"], action, revision=paused["queue_revision"])
    assert not store.web_history(OWNER, chat)["queued_messages"]


def test_specialist_response_records_actual_revision_and_filters_even_after_an_ordinary_turn(store):
    chat = store.web_create(OWNER)["id"]
    other = store.web_create(OWNER)["id"]
    store.web_update_preferences(OWNER, chat, revision=1, show_activity=True)
    message = store.web_submit(OWNER, chat, CLIENT_ID, "Primeiro", specialist_id="writer", work_id="review",
                               resolve_specialist=specialist_metadata)
    assert not store.web_catalog(OWNER, has_specialist=True)["conversations"]
    inbox, execution = reserve_message(store, chat)
    actual = {**specialist_metadata(), "revision": "rev-2", "version": 2}
    with pytest.raises(WebConversationError):
        store.web.update_specialist(execution, specialist_metadata(work="write"))
    store.web.update_specialist(execution, actual)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    assert store.web_record_activity(execution, "comment", kind="commentary", text="Revisando")
    assert store.web_message(OWNER, chat, message["id"])["activity"][0]["specialist"] == actual
    store.save_terminal_output(execution, "completed", "Revisado", "item", "text", False)
    filtered = store.web_catalog(OWNER, specialist_id="writer")["conversations"]
    assert [item["id"] for item in filtered] == [chat]
    history = store.web_history(OWNER, chat)
    assert "last_specialist" not in filtered[0] and "last_specialist" not in history["conversation"]
    assert filtered[0]["last_reply_sequence"] == history["messages"][-1]["sequence"]
    assert history["messages"][-1]["specialist"] == actual
    store.web_submit(OWNER, chat, "e" * 24, "Normal")
    assert "specialist" not in finish_specialist_turn(store, chat, "turn-2")
    assert store.web_history(OWNER, chat)["messages"][1]["specialist"] == actual
    catalog = store.web_catalog(OWNER, has_specialist=True)
    assert [item["id"] for item in catalog["conversations"]] == [chat]
    assert "last_specialist" not in catalog["conversations"][0]
    assert catalog["participants"] == [actual]
    assert not store.web_catalog(OTHER)["participants"]
    assert not store.web_catalog(OWNER, specialist_id="artist")["conversations"]
    assert [item["id"] for item in store.web_catalog(OWNER, has_specialist=False)["conversations"]] == [other]
    with pytest.raises(WebConversationError):
        store.web_catalog(OWNER, specialist_id="writer", has_specialist=True)
    cursor = store.web_catalog(OWNER, limit=1)["next_cursor"]
    with pytest.raises(WebConversationError):
        store.web_catalog(OWNER, cursor=cursor, specialist_id="writer")


@pytest.mark.parametrize("work", ["review", None])
@pytest.mark.parametrize("local", [True, False])
def test_specialist_continuation_and_block_reply_inherit_author_only_within_visible_context(store, work, local):
    project = store.projects.create(OWNER, "Projeto", specialists_folder="equipe") if local else None
    project_id = project["id"] if project else None
    chat = store.web_create(OWNER, project_id=project_id)["id"]
    store.web_submit(OWNER, chat, CLIENT_ID, "Primeira", specialist_id="writer", work_id=work,
                     specialist_project_id=project_id, resolve_specialist=specialist_metadata)
    reply = finish_specialist_turn(store, chat, "turn")
    sent, received = [json.loads(entry["content"][0]["text"]) for entry in participant_history.transfer(store.web, "web:" + chat)]
    author = {"specialist_id": "writer", "name": "Revisor", "work_id": work}
    if local:
        author["specialist_project_id"] = project_id
    assert sent["to"] == received["author"] == author
    continuation = {"continue_from_message_id": reply["id"], "resolve_specialist": specialist_metadata}
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, store.web_create(OWNER)["id"], CLIENT_ID, "Outra conversa", **continuation)
    assert error.value.code == "continuation_unavailable"
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, chat, "e" * 24, "Outra tarefa", specialist_id="writer", work_id="write", **continuation)
    assert error.value.code == "invalid_specialist"
    if local:
        with pytest.raises(WebConversationError) as error:
            store.web_submit(OWNER, chat, "e" * 24, "Outra origem", specialist_id="writer", work_id=work, **continuation)
        assert error.value.code == "invalid_specialist"
    resumed = store.web_submit(OWNER, chat, "e" * 24, "Continuar", **continuation)
    assert resumed["specialist"] == {**specialist_metadata(work=work, project=project), "continue_from_message_id": reply["id"]}
    final = finish_specialist_turn(store, chat, "next-turn")
    with store.db:
        store.db.execute("UPDATE web_messages SET blocks=? WHERE id=?", (json.dumps([{
            "id": "x" * 20, "type": "question", "question": "Ok?", "options": [{"id": "yes", "label": "Sim"}],
            "multiple": False, "free_text": False}]), reply["id"]))
    block = {"message_id": reply["id"], "block_id": "x" * 20, "value": {"selected": ["yes"], "text": ""}}
    answer = store.web_submit(OWNER, chat, "f" * 24, "", block_reply=block, resolve_specialist=specialist_metadata)
    assert answer["specialist"] == resumed["specialist"]
    assert store.web_submit(OWNER, chat, "f" * 24, "", block_reply=block) == answer
    finish_specialist_turn(store, chat, "block-turn")
    with store.db:
        store.db.execute("INSERT INTO web_specialist_sessions(gateway_id,context_floor) VALUES (?,?)",
                         ("web:" + chat, reply["sequence"]))
        store.db.execute("UPDATE conversations SET codex_thread_id='thread' WHERE chat_id=?", ("web:" + chat,))
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, chat, "g" * 24, "Contexto anterior", **continuation)
    assert error.value.code == "continuation_unavailable"
    child = store.web.create_fork(OWNER, chat, final["id"], "fork-thread")["id"]
    inherited = store.web_history(OWNER, child)["messages"]
    assert inherited[1]["specialist"] == reply["specialist"]
    assert inherited[-1]["specialist"]["continue_from_message_id"] == inherited[1]["id"]
    with pytest.raises(WebConversationError) as error:
        store.web_submit(OWNER, child, "g" * 24, "Anterior", continue_from_message_id=inherited[1]["id"],
                         resolve_specialist=specialist_metadata)
    assert error.value.code == "continuation_unavailable"


def test_specialist_migration_preserves_legacy_context_boundary(store):
    chat = store.web_create(OWNER)["id"]
    store.web_submit(OWNER, chat, CLIENT_ID, "Pergunta anterior")
    old = finish_specialist_turn(store, chat, "old", "old-thread")
    store.web_submit(OWNER, chat, "e" * 24, "Pergunta atual")
    finish_specialist_turn(store, chat, "current", "current-thread")
    unknown = store.web_create(OWNER)["id"]
    pending = store.web_submit(OWNER, unknown, CLIENT_ID, "Sem evidências")
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='current-thread' WHERE chat_id=?", ("web:" + chat,))
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>=40")
        store.db.execute("DROP TABLE web_specialist_sessions")
    store.migrate()
    assert dict(store.db.execute("SELECT gateway_id,context_floor FROM web_specialist_sessions")) == {
        "web:" + chat: old["sequence"], "web:" + unknown: pending["sequence"]}


def test_fork_boundary_migration_repairs_legacy_web_history_origin(store):
    source = store.web_create(OWNER)["id"]
    store.web_submit(OWNER, source, CLIENT_ID, "Pergunta")
    inbox, execution = reserve_message(store, source)
    store.bind(execution, "epoch", "original-thread", "original-turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    reply = store.web_history(OWNER, source)["messages"][-1]["id"]
    child = store.web.create_fork(OWNER, source, reply, "legacy-thread")["id"]
    child_gateway = "web:" + child
    telegram = store.enqueue("9", 0, "Entrada Telegram", [], {})
    with store.db:
        store.db.execute("UPDATE inbox_items SET origin='telegram' WHERE chat_id=?", (child_gateway,))
        store.db.execute("UPDATE inbox_items SET state='done' WHERE id=?", (telegram,))
        store.db.execute("ALTER TABLE web_messages DROP COLUMN inherited_thread_id")
        store.db.execute("ALTER TABLE web_messages DROP COLUMN inherited_turn_id")
        remove_v17_schema(store.db)
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>=14")

    migrated = GatewayStore(store.db, store.lock)

    assert migrated.db.execute("SELECT origin,state FROM inbox_items WHERE chat_id=?", (child_gateway,)).fetchall() == [("web", "done")]
    assert migrated.db.execute("SELECT origin FROM inbox_items WHERE id=?", (telegram,)).fetchone() == ("telegram",)
    assert migrated.web_update_preferences(OWNER, child, revision=1, archived=True)["archived"]


def test_fork_requires_completed_assistant_message(store):
    conversation = store.web_create(OWNER)["id"]
    submitted = store.web_submit(OWNER, conversation, CLIENT_ID, "Ainda executando")
    with pytest.raises(WebConversationError) as error:
        store.web.fork_source(OWNER, conversation, submitted["id"])
    assert error.value.code == "conversation_busy"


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


def test_history_reports_neighbors_across_a_gap_and_byte_limited_window(store, monkeypatch):
    identifier = store.web_create(OWNER)["id"]
    for index in range(1, 7):
        message = store.web_submit(OWNER, identifier, str(index) * 24, "é" * 1000)
        finish_history_fixture(store, message)
    with store.db:
        store.db.execute("DELETE FROM web_messages WHERE conversation_id=? AND sequence IN (2, 4)",
                         (identifier,))
    monkeypatch.setattr(repository, "MAX_HISTORY_BYTES", 3000)

    tail = store.web_history(OWNER, identifier, limit=20)
    assert [message["sequence"] for message in tail["messages"]] == [6]
    assert (tail["previous_cursor"], tail["next_cursor"], tail["has_older"], tail["has_newer"]) == (6, 6, True, False)

    middle = store.web_history(OWNER, identifier, before=4, limit=20)
    assert [message["sequence"] for message in middle["messages"]] == [3]
    assert (middle["previous_cursor"], middle["next_cursor"], middle["has_older"], middle["has_newer"]) == (3, 3, True, True)

    first = store.web_history(OWNER, identifier, before=middle["previous_cursor"], limit=20)
    assert [message["sequence"] for message in first["messages"]] == [1]
    assert first["previous_cursor"] is None and first["has_older"] is False and first["has_newer"] is True

    next_page = store.web_history(OWNER, identifier, after=middle["next_cursor"], limit=20)
    assert [message["sequence"] for message in next_page["messages"]] == [5]
    assert next_page["next_cursor"] == 5 and next_page["has_older"] is True and next_page["has_newer"] is True


def test_additive_version_seven_migration_preserves_telegram_inbox(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    with sqlite3.connect(path) as db:
        store = create_store(db)
        telegram = store.enqueue("9", 0, "Telegram legado", [], {})
        remove_v9_schema(db)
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
            remove_v9_schema(db)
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
        expected = {**existing, "last_message_state": "pending", "updated_at": message["created_at"]}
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


def test_v9_migration_defaults_to_inherited_execution_and_activity_opt_in(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    db = sqlite3.connect(path)
    try:
        store = create_store(db)
        created = store.web_create(OWNER, "Título existente")
        identifier = created["id"]
        pinned = store.web_update_preferences(OWNER, identifier, revision=1, pinned=True)
        received = store.web_submit(OWNER, identifier, CLIENT_ID, "Turno admitido antes da migração")
        with db:
            remove_v9_schema(db)
        expected_context = db.execute("SELECT turn_context FROM inbox_items").fetchone()[0]
    finally:
        db.close()

    db = sqlite3.connect(path)
    try:
        store = GatewayStore(db, threading.RLock())
        history = store.web_history(OWNER, identifier)
        assert history["messages"] == [received]
        assert history["conversation"]["title"] == created["title"]
        assert history["conversation"]["revision"] == pinned["revision"]
        assert history["conversation"]["pinned"] is True
        assert history["conversation"]["model"] is None
        assert history["conversation"]["reasoning_effort"] is None
        assert history["conversation"]["show_activity"] is False
        queued = store.next_input("web:" + identifier, 0)
        assert queued["turn_context"] == expected_context
        assert "web_execution" not in json.loads(queued["turn_context"])
        assert db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (SCHEMA_VERSION,)
    finally:
        db.close()
    assert path.with_name("gateway-before-delegation-v8.sqlite3").is_file()


def test_v17_migration_preserves_old_defaults_and_queued_turns(store):
    conversation = store.web_create(OWNER, "Configuração anterior", defaults=("fixture", "medium"))
    identifier = conversation["id"]
    store.web_submit(OWNER, identifier, CLIENT_ID, "Turno admitido antes da velocidade", resolve_options=lambda _model, _effort: ("fixture", "medium"))
    inbox = store.next_input("web:" + identifier, 0)
    with store.db:
        remove_v17_schema(store.db)

    migrated = GatewayStore(store.db, store.lock)
    history = migrated.web_history(OWNER, identifier)
    assert history["conversation"]["service_tier"] is None
    assert history["conversation"]["execution_defaults"] == {"model": "fixture", "reasoning_effort": "medium", "service_tier": ""}
    assert migrated.next_input("web:" + identifier, 0) == inbox
    assert store.db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (SCHEMA_VERSION,)


def test_catalog_pages_pinned_then_activity_with_stable_tiebreak_and_previews(store):
    pinned = store.web_create(OWNER, "Fixada")["id"]
    another_pin = store.web_create(OWNER, "Fixada recentemente")["id"]
    older = store.web_create(OWNER, "Txn comum antiga")["id"]
    tied = [store.web_create(OWNER, "Txn comum")["id"] for _ in range(2)]
    secret = store.web_create(OTHER, "Conversa de outro operador")["id"]
    for identifier in (pinned, another_pin, secret):
        store.web_update_preferences(OWNER if identifier != secret else OTHER, identifier, revision=1, pinned=True)
    store.web_submit(OWNER, pinned, CLIENT_ID, "Linha 1\n\nLinha 2\t" + "é" * 200)
    _, execution = reserve_message(store, pinned)
    store.save_terminal_output(execution, "completed", "Linha 1\n\nLinha 2\t" + "é" * 200, "item", "text", False)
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


def test_event_catalog_migrates_proven_email_chats_and_scopes_search_and_pagination(store):
    def publish(owner, answer, *, from_email):
        event = {"event_id": uuid7(), "response_channel": {"type": "web_new", "value": owner},
                 "thread_policy": "reuse", "execution": {"model": "", "reasoning_effort": "", "service_tier": ""}}
        source = f"email-monitor:default:{event['event_id']}" if from_email else None
        inbox = store.enqueue("9", 0, "Mensagem interna", [], {}, origin="event", source=source,
                              receipt={"event_id": event["event_id"], "received_at": "2026-12-08T00:00:00Z", "envelope": event})
        with store.db:
            store.web.publish_event(inbox, event, answer, None)
            store.db.execute("UPDATE notification_receipts SET delivery_state='confirmed' WHERE inbox_id=?", (inbox,))
        return store.db.execute("SELECT conversation_id FROM web_messages WHERE inbox_id=?", (inbox,)).fetchone()[0]

    regular = store.web_create(OWNER, "Fornecedor em um chat comum")["id"]
    old_email = publish(OWNER, "Fornecedor antigo", from_email=True)
    generic = publish(OWNER, "Fornecedor em evento antigo", from_email=False)
    archived = publish(OWNER, "Fornecedor arquivado", from_email=True)
    pinned = publish(OWNER, "Fornecedor fixado", from_email=True)
    publish(OTHER, "Fornecedor privado", from_email=True)
    store.web_update_preferences(OWNER, pinned, revision=1, pinned=True)
    store.web_update_preferences(OWNER, archived, revision=1, archived=True)
    with store.db:
        store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>=34")
        store.db.execute("DROP INDEX web_conversations_event_catalog")
        store.db.execute("ALTER TABLE web_conversations DROP COLUMN event_type")
        store.db.execute("ALTER TABLE web_conversations DROP COLUMN event_source")
    store = GatewayStore(store.db, store.lock)

    first = store.web_catalog(OWNER, q="FORNECEDOR", event_type="email.received", limit=1)
    second = store.web_catalog(OWNER, q="fornecedor", event_type="email.received", limit=1, cursor=first["next_cursor"])
    assert [row["id"] for row in first["conversations"] + second["conversations"]] == [pinned, old_email]
    assert first["conversations"][0]["event_source"] == "mcp.email"
    assert second["next_cursor"] is None
    with pytest.raises(WebConversationError, match="Cursor"):
        store.web_catalog(OWNER, q="fornecedor", event_type="all", cursor=first["next_cursor"])
    active = {row["id"]: row for row in store.web_catalog(OWNER, event_type="all")["conversations"]}
    assert set(active) == {pinned, old_email, generic}
    assert active[generic]["event_type"] == "unknown" and "event_source" not in active[generic]
    assert "event_type" not in store.web_history(OWNER, regular)["conversation"]
    assert [row["id"] for row in store.web_catalog(OWNER, event_type="email.received", archived=True)["conversations"]] == [archived]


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
    assert updated["preview"] is None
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


def test_execution_choices_share_one_revision_and_null_restores_inheritance(store):
    current = store.web_create(OWNER, "Revisão")
    identifier = current["id"]
    assert (current["model"], current["reasoning_effort"], current["show_activity"]) == (None, None, False)

    def allowed(model, effort):
        if (model, effort) != ("fixture-model", "high"):
            raise WebConversationError("invalid_request", "Combinação não permitida.")
        return model, effort

    with pytest.raises(WebConversationError) as invalid:
        store.web_update_preferences(OWNER, identifier, revision=1, title="Alteração atômica", model="fixture-model",
                                     reasoning_effort="low", resolve_options=allowed, show_activity=True)
    assert invalid.value.code == "invalid_request"
    assert store.web_catalog(OWNER)["conversations"] == [current]

    enabled = store.web_update_preferences(OWNER, identifier, revision=1, title="Alteração atômica", pinned=True,
                                           model="fixture-model", reasoning_effort="high", resolve_options=allowed,
                                           show_activity=True)
    assert (enabled["model"], enabled["reasoning_effort"], enabled["show_activity"]) == ("fixture-model", "high", True)
    assert (enabled["revision"], enabled["pinned"], enabled["title"]) == (2, True, "Alteração atômica")

    def unexpected_resolver(*_args):
        pytest.fail("O store não deve consultar a política para uma revisão obsoleta ou para limpar as opções.")

    with pytest.raises(WebConversationError) as stale:
        store.web_update_preferences(OWNER, identifier, revision=1, model="outro", resolve_options=unexpected_resolver)
    assert stale.value.code == "revision_conflict"
    assert stale.value.current == enabled
    with pytest.raises(WebConversationError) as not_owner:
        store.web_update_preferences(OTHER, identifier, revision=2, show_activity=False, resolve_options=unexpected_resolver)
    assert not_owner.value.code == "not_found"
    assert not_owner.value.current is None
    renamed = store.web_update_preferences(OWNER, identifier, revision=2, title="Outro nome", resolve_options=unexpected_resolver)
    assert (renamed["revision"], renamed["model"], renamed["reasoning_effort"], renamed["show_activity"]) == (
        3, "fixture-model", "high", True,
    )
    reset = store.web_update_preferences(OWNER, identifier, revision=3, model=None, reasoning_effort=None,
                                         resolve_options=unexpected_resolver)
    assert (reset["revision"], reset["model"], reset["reasoning_effort"], reset["show_activity"]) == (4, None, None, True)


def test_model_change_history_is_atomic_paginated_owned_and_persistent(store):
    chat = store.web_create(OWNER, "Histórico de modelos")["id"]
    first = store.web_submit(OWNER, chat, CLIENT_ID, "Antes")
    first_inbox, first_execution = reserve_message(store, chat)

    def resolve(model, effort):
        if model == "invalid":
            raise WebConversationError("invalid_execution_preferences", "Modelo inválido")
        return model or "original", effort or "medium"

    resolve.defaults = ("original", "medium")
    changed = store.web_update_preferences(OWNER, chat, revision=1, model="novo", reasoning_effort="high", resolve_options=resolve)
    store.web_update_preferences(OWNER, chat, revision=changed["revision"], model="novo", reasoning_effort="high", resolve_options=resolve)
    with pytest.raises(WebConversationError):
        store.web_update_preferences(OWNER, chat, revision=changed["revision"], model="invalid", resolve_options=resolve)
    later = store.web_submit(OWNER, chat, "e" * 24, "Depois", resolve_options=resolve)
    history = store.web_history(OWNER, chat)["messages"]
    event = history[1]
    assert [item["sequence"] for item in history] == [1, 2, 3]
    assert [item["id"] for item in (history[0], history[2])] == [first["id"], later["id"]]
    assert event["role"] == "model_change"
    assert event["text"] == "original / medium → novo / high"
    assert store.web_message(OWNER, chat, event["id"]) == event
    assert store.web_history(OWNER, chat, after=1, limit=1)["messages"] == [event]
    assert store.web_history(OWNER, chat, before=3, limit=1)["messages"] == [event]
    assert GatewayStore(store.db, store.lock).web_history(OWNER, chat)["messages"] == history
    with pytest.raises(WebConversationError):
        store.web_history(OTHER, chat)
    store.web_update_preferences(OWNER, chat, revision=changed["revision"], model=None, reasoning_effort=None, resolve_options=resolve)
    assert store.web_history(OWNER, chat)["messages"][-1]["text"] == "novo / high → original / medium"
    for index in range(2):
        inbox, execution = (first_inbox, first_execution) if index == 0 else reserve_message(store, chat)
        store.bind(execution, "epoch", "thread", f"turn-{index}")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    current_revision = store.web_history(OWNER, chat)["conversation"]["revision"]
    store.web_delete(OWNER, chat, revision=current_revision)
    assert not store.db.execute("SELECT 1 FROM web_model_changes").fetchall()


def test_fork_keeps_model_change_capsules_in_their_original_position(store):
    chat = store.web_create(OWNER, "Origem")["id"]
    store.web_update_preferences(OWNER, chat, revision=1, model="novo", reasoning_effort="high",
                                 resolve_options=lambda model, effort: (model, effort))
    store.web_submit(OWNER, chat, CLIENT_ID, "Pergunta", resolve_options=lambda model, effort: (model, effort))
    inbox, execution = reserve_message(store, chat)
    store.bind(execution, "epoch", "original-thread", "original-turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='original-thread' WHERE chat_id=?", ("web:" + chat,))
    history = store.web_history(OWNER, chat)["messages"]
    child = store.web.create_fork(OWNER, chat, history[-1]["id"], "fork-thread")["id"]
    copied = store.web_history(OWNER, child)["messages"]
    assert [(item["sequence"], item["role"], item["text"]) for item in copied] == [
        (item["sequence"], item["role"], item["text"]) for item in history]


def test_web_admission_freezes_effective_options_and_retries_do_not_reconsult(store):
    identifier = store.web_create(OWNER, "Opções imutáveis")["id"]
    calls = []

    def resolve(model, effort):
        calls.append((model, effort))
        return model or "setup-model", effort or "medium"

    initial = store.web_submit(OWNER, identifier, CLIENT_ID, "Roda com padrão", resolve_options=resolve)
    _, first_execution = reserve_message(store, identifier)
    store.web_update_preferences(OWNER, identifier, revision=1, model="other-model", reasoning_effort="high",
                                 show_activity=True, resolve_options=resolve)
    later = store.web_submit(OWNER, identifier, "f" * 24, "Roda com override", resolve_options=resolve)
    assert not {"web_execution", "model", "reasoning_effort"} & (initial.keys() | later.keys())
    store.save_terminal_output(first_execution, "failed", None, None, "text", False)
    reserve_message(store, identifier)

    def no_longer_available(*_args):
        raise WebConversationError("service_unavailable", "Catálogo temporariamente indisponível.")

    replay = store.web_submit(OWNER, identifier, CLIENT_ID, "Roda com padrão", resolve_options=no_longer_available)
    assert (replay["id"], replay["text"], replay["state"]) == (initial["id"], initial["text"], "failed")
    with pytest.raises(WebConversationError) as blocked:
        store.web_submit(OWNER, identifier, "g" * 24, "Falha antes do aceite", resolve_options=no_longer_available)
    assert blocked.value.code == "service_unavailable"
    rows = store.db.execute("SELECT turn_context FROM inbox_items ORDER BY global_sequence").fetchall()
    assert [json.loads(row[0])["web_execution"] for row in rows] == [
        {"model": "setup-model", "reasoning_effort": "medium", "show_activity": False},
        {"model": "other-model", "reasoning_effort": "high", "show_activity": True},
    ]
    assert calls == [(None, None), ("other-model", "high"), ("other-model", "high")]
    assert [m["id"] for m in store.web_history(OWNER, identifier)["messages"] if m["role"] == "user"] == [initial["id"], later["id"]]


def test_web_activity_accumulates_opted_in_public_comments_through_completion(store):
    identifier = store.web_create(OWNER, "Atividade durante o turno")["id"]
    message = store.web_submit(OWNER, identifier, CLIENT_ID, "Turno em curso")
    inbox, execution = reserve_message(store, identifier)
    assert not store.web_record_activity(execution, "before-bind", kind="commentary", text="Sem identidade de turno")
    store.bind(execution, "epoch", "private-thread", "private-turn")
    operation = store.operation(inbox, execution, "turn/start", None)
    store.operation_result(operation, "accepted")
    assert not store.web_record_activity(execution, "not-opted", kind="commentary", text="Sem consentimento")
    enabled = store.web_update_preferences(OWNER, identifier, revision=1, show_activity=True)
    assert not store.web_record_activity(execution, "private-item", kind="reasoning", text="Conteúdo interno")
    assert not store.web_record_activity(execution, "empty-item", kind="commentary", text="\n ")
    assert store.web_record_activity(execution, "commentary-item", kind="commentary", text=" Primeira atualização ")
    first = store.web_message(OWNER, identifier, message["id"])
    assert first["state"] == "running"
    assert [(entry["kind"], entry["text"]) for entry in first["activity"]] == [("commentary", "Primeira atualização")]
    assert set(first["activity"][0]) == {"id", "kind", "text", "updated_at"}
    assert not store.web_record_activity(execution, "commentary-item", kind="commentary", text="Notificação repetida")
    assert store.web_message(OWNER, identifier, message["id"]) == first

    assert not store.web_record_activity(execution, "summary-item", kind="reasoning_summary", text="Notícia interna")
    assert store.web_record_activity(execution, "second", kind="commentary", text="**Segunda** atualização")
    latest = store.web_history(OWNER, identifier)["messages"][0]
    assert latest["id"] == first["id"] and latest["sequence"] == first["sequence"] and latest["state"] == first["state"]
    assert [(entry["id"], entry["text"]) for entry in latest["activity"]] == [(1, "Primeira atualização"), (2, "**Segunda** atualização")]
    assert not store.web_record_activity(execution, "commentary-item", kind="commentary", text="Replay atrasado")
    with pytest.raises(WebConversationError) as not_owner:
        store.web_message(OTHER, identifier, message["id"])
    assert not_owner.value.code == "not_found"

    disabled = store.web_update_preferences(OWNER, identifier, revision=enabled["revision"], show_activity=False)
    assert "activity" not in store.web_message(OWNER, identifier, message["id"])
    assert store.db.execute("SELECT COUNT(*) FROM web_activity").fetchone() == (2,)
    assert not store.web_record_activity(execution, "skipped", kind="commentary", text="Durante opt-out")
    store.web_update_preferences(OWNER, identifier, revision=disabled["revision"], show_activity=True)
    assert store.web_history(OWNER, identifier)["messages"][0]["activity"] == latest["activity"]
    assert store.web_record_activity(execution, "fresh", kind="commentary", text="Nova atualização pública")
    store.save_terminal_output(execution, "completed", "Resposta final", "item", "text", False)
    assert not store.web_record_activity(execution, "late", kind="commentary", text="Depois do turno")
    finished = store.web_history(OWNER, identifier)["messages"]
    assert [entry["role"] for entry in finished] == ["user", "assistant"]
    assert [comment["text"] for comment in finished[0]["activity"]] == ["Primeira atualização", "**Segunda** atualização", "Nova atualização pública"]
    assert "activity" not in finished[1]
    restored = GatewayStore(store.db, threading.RLock())
    assert restored.web_message(OWNER, identifier, message["id"]) == finished[0]
    restored.web_delete(OWNER, identifier, revision=disabled["revision"] + 1)
    assert store.db.execute("SELECT COUNT(*) FROM web_activity").fetchone() == (0,)


def test_web_activity_rejects_old_generations_and_preserves_comments_on_uncertainty(store):
    identifier = store.web_create(OWNER, "Atividade volátil")["id"]
    store.web_update_preferences(OWNER, identifier, revision=1, show_activity=True)
    message = store.web_submit(OWNER, identifier, CLIENT_ID, "Mensagem aceita")
    inbox, execution = reserve_message(store, identifier)
    store.bind(execution, "epoch", "thread", "turn")
    operation = store.operation(inbox, execution, "turn/start", "turn")
    assert store.web_record_activity(execution, "item", kind="commentary", text="Turno ativo")
    store.operation_result(operation, "uncertain")
    uncertain = store.web_message(OWNER, identifier, message["id"])
    assert uncertain["state"] == "uncertain"
    assert [entry["text"] for entry in uncertain["activity"]] == ["Turno ativo"]
    assert not store.web_record_activity(execution, "late", kind="commentary", text="Fora do turno confirmado")

    separate = store.web_create(OWNER, "Geração nova")["id"]
    store.web_update_preferences(OWNER, separate, revision=1, show_activity=True)
    old_message = store.web_submit(OWNER, separate, CLIENT_ID, "Mensagem aceita na geração anterior")
    _, old_execution = reserve_message(store, separate)
    store.bind(old_execution, "epoch", "another-thread", "another-turn")
    assert store.web_record_activity(old_execution, "old-visible", kind="commentary", text="Última da geração anterior")
    with store.db:
        store.db.execute("UPDATE conversations SET generation=1 WHERE chat_id=?", ("web:" + separate,))
    assert "activity" not in store.web_message(OWNER, separate, old_message["id"])
    assert not store.web_record_activity(old_execution, "old", kind="commentary", text="Geração anterior")


def test_activity_pages_have_no_gaps_with_large_text_and_repeated_polling(store):
    chat = store.web_create(OWNER)["id"]
    store.web_update_preferences(OWNER, chat, revision=1, show_activity=True)
    message = store.web_submit(OWNER, chat, CLIENT_ID, "Comentários")["id"]
    _, execution = reserve_message(store, chat)
    store.bind(execution, "epoch", "thread", "turn")
    total = repository.ACTIVITY_PAGE + 5
    for index in range(total):
        assert store.web_record_activity(execution, str(index), kind="commentary", text="Progresso.")
    assert store.web_record_activity(execution, "long", kind="commentary", text="🙂" * (MAX_ACTIVITY + 10))
    tail = store.web_message(OWNER, chat, message)
    assert len(tail["activity"]) == 1
    assert tail["activity"][0]["text"] == "🙂" * (MAX_ACTIVITY - 1) + "…"
    middle = store.web_message(OWNER, chat, message, activity_before=tail["activity_before"])
    head = store.web_message(OWNER, chat, message, activity_before=middle["activity_before"])
    assert "activity_before" not in head
    assert [entry["id"] for part in (head, middle, tail) for entry in part["activity"]] == list(range(1, total + 2))
    with pytest.raises(WebConversationError):
        store.web_message(OWNER, chat, message, activity_before=0)
    with pytest.raises(WebConversationError) as forbidden:
        store.web_message(OTHER, chat, message, activity_before=tail["activity_before"])
    assert forbidden.value.code == "not_found"


def test_history_budget_includes_json_escaped_comments_and_preserves_message_cursors(store):
    chat = store.web_create(OWNER, "Histórico de comentários")["id"]
    store.web_update_preferences(OWNER, chat, revision=1, show_activity=True)
    excerpt = "Nota\x01" * 12_000
    for turn in range(10):
        store.web_submit(OWNER, chat, f"{turn:024}", "Entrada" + "\x01" * (MAX_TEXT - 7))
        inbox, execution = reserve_message(store, chat)
        store.bind(execution, "epoch", "thread", str(turn))
        call = store.operation(inbox, execution, "turn/start", None)
        store.operation_result(call, "accepted")
        for index in range(3):
            assert store.web_record_activity(execution, str(index), kind="commentary", text=excerpt)
        store.save_terminal_output(execution, "completed", "Resposta pública", "item", "text", False)
    backward = store.web_history(OWNER, chat, limit=20)
    found = []
    while True:
        assert len(json.dumps(backward, ensure_ascii=False).encode("utf-8")) < 2 * 1024 * 1024
        found[:0] = [message["sequence"] for message in backward["messages"]]
        for message in backward["messages"]:
            if message["role"] == "user":
                assert message["activity"][0]["text"] == excerpt
                assert message["activity_before"] > 1
        if backward["previous_cursor"] is None:
            break
        backward = store.web_history(OWNER, chat, before=backward["previous_cursor"], limit=20)
    assert found == list(range(1, 21))
    forward = store.web_history(OWNER, chat, after=0, limit=20)
    assert forward["next_cursor"] < 20
    assert store.web_history(OWNER, chat, after=forward["next_cursor"], limit=20)["messages"][0]["sequence"] == forward["next_cursor"] + 1


def test_v11_migration_keeps_only_legacy_commentary(store):
    subjects = []
    for label in ("Primeira", "Segunda"):
        chat = store.web_create(OWNER, label)["id"]
        store.web_update_preferences(OWNER, chat, revision=1, show_activity=True)
        message = store.web_submit(OWNER, chat, CLIENT_ID, "Entrada")["id"]
        inbox, execution = reserve_message(store, chat)
        store.bind(execution, "epoch", "thread" + label, "turn" + label)
        subjects.append((chat, message, inbox))
    with store.db:
        remove_v12_schema(store.db)
        for (_, _, inbox), kind in zip(subjects, ("commentary", "reasoning_summary")):
            store.db.execute("INSERT INTO web_activity VALUES (?,?,?,?,?)", (inbox, "legado", kind, "Texto legado", 123))
    migrated = GatewayStore(store.db, threading.RLock())
    first, second = (migrated.web_message(OWNER, chat, message) for chat, message, _ in subjects)
    assert first["activity"] == [{"id": 1, "kind": "commentary", "text": "Texto legado", "updated_at": 123}]
    assert "activity" not in second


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


def test_suggested_title_is_async_once_and_keeps_catalogue_activity(store, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    generate_calls = []
    finish = store.web.finish_automatic_title
    gateway = SimpleNamespace(
        store=store, settings=SimpleNamespace(executable="codex-fixture", root=None), stop_event=threading.Event(),
        reserve_web_title=lambda: nullcontext(True),
        _execution_model_catalog=lambda *, timeout: {
            "fixture": (("medium",), "medium", []),
            "fixture-mini": (("minimal", "medium"), "medium", []),
            "fixture-nano": (("high", "low", "medium"), "medium", []),
        },
    )

    def generate(root, text, model, effort):
        assert not store.lock._is_owned()
        generate_calls.append((text, model, effort))
        entered.set()
        assert release.wait(5)
        return "Organização de cobranças"

    def complete(*args):
        try:
            return finish(*args)
        finally:
            finished.set()

    monkeypatch.setattr(titles, "generate_title", generate)
    monkeypatch.setattr(store.web, "finish_automatic_title", complete)
    conversation = store.web_create(OWNER)["id"]
    first = store.web_submit(OWNER, conversation, CLIENT_ID, "Organize as cobranças de dezembro.", suggest_title=True)
    worker = titles.WebConversationTitles(gateway)
    worker.thread.start()
    try:
        assert entered.wait(3)
        assert store.web_submit(OWNER, conversation, CLIENT_ID, "Organize as cobranças de dezembro.", suggest_title=True) == first
        appended = store.web_submit(OWNER, conversation, "e" * 24, "Aguarde os valores", suggest_title=True)
        fallback = store.web_history(OWNER, conversation)["conversation"]
        assert fallback["title"] == "Organize as cobranças de dezembro."
        assert store.web.next_automatic_title() == (conversation, first["id"], appended["text"])
        release.set()
        assert finished.wait(3)
        updated = store.web_history(OWNER, conversation)["conversation"]
        assert updated["title"] == "Organização de cobranças"
        assert updated["updated_at"] == fallback["updated_at"]
        assert updated["revision"] == fallback["revision"] + 1
        assert [entry["id"] for entry in store.web_catalog(OWNER, q="organizacao")["conversations"]] == [conversation]
        assert store.web.next_automatic_title() is None
        assert generate_calls == [("Organize as cobranças de dezembro.", "fixture-nano", "low")]
    finally:
        release.set()
        worker.close()


def test_manual_title_and_missing_suggestion_keep_existing_text(store):
    manual = store.web_create(OWNER)["id"]
    first = store.web_submit(OWNER, manual, CLIENT_ID, "Mesmo título", suggest_title=True)
    fallback = store.web_history(OWNER, manual)["conversation"]
    explicit = store.web_update_preferences(OWNER, manual, revision=fallback["revision"], title=fallback["title"])
    assert explicit["revision"] == fallback["revision"] + 1
    assert not store.web.finish_automatic_title(manual, first["id"], "Sugestão atrasada")
    assert store.web_history(OWNER, manual)["conversation"]["title"] == "Mesmo título"

    conversation = store.web_create(OWNER)["id"]
    request = store.web_submit(OWNER, conversation, CLIENT_ID, "Título provisório.", suggest_title=True)
    reserve_message(store, conversation)
    other = store.web_submit(OWNER, conversation, "e" * 24, "Outra mensagem", suggest_title=True)
    assert not store.web.finish_automatic_title(conversation, other["id"], "Outra mensagem")
    before = store.web_history(OWNER, conversation)["conversation"]
    assert store.web.finish_automatic_title(conversation, request["id"], None)
    after = store.web_history(OWNER, conversation)["conversation"]
    assert after.pop("execution_observed_at") >= before.pop("execution_observed_at")
    assert after == before
    assert store.web.next_automatic_title() is None


def test_document_only_title_uses_names_while_the_message_is_queued(store, web_attachment_files):
    conversation = store.web_create(OWNER)["id"]
    first, _ = stage_attachment(store, web_attachment_files, OWNER, conversation, "Contas.txt", b"saldo")
    second, _ = stage_attachment(store, web_attachment_files, OWNER, conversation, "Vencimentos.txt", b"outubro")
    receipt = store.web_submit(OWNER, conversation, CLIENT_ID, "", attachment_ids=[first["id"], second["id"]],
                               suggest_title=True)
    assert store.web_history(OWNER, conversation)["conversation"]["title"] == "Contas.txt"
    assert store.web.next_automatic_title() == (conversation, receipt["id"], "Arquivos anexados: Contas.txt, Vencimentos.txt")


def test_history_opens_latest_and_keeps_independent_forward_and_older_cursors(store):
    identifier = store.web_create(OWNER)["id"]
    for sequence in range(1, 6):
        message = store.web_submit(OWNER, identifier, f"{sequence:024}", f"Texto {sequence}")
        finish_history_fixture(store, message)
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
        message = store.web_submit(OWNER, identifier, f"{sequence:024}", "🙂" * 100)
        finish_history_fixture(store, message)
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


def test_v10_migration_preserves_pending_messages_and_thread_binding(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    db = sqlite3.connect(path)
    try:
        store = create_store(db)
        original = store.web_create(OWNER, "Conversa anterior")
        identifier = original["id"]
        received = store.web_submit(OWNER, identifier, CLIENT_ID, "Mensagem na fila")
        with db:
            db.execute("UPDATE conversations SET codex_thread_id='previous-thread' WHERE chat_id=?", ("web:" + identifier,))
            remove_v10_schema(db)
    finally:
        db.close()

    db = sqlite3.connect(path)
    try:
        store = GatewayStore(db, threading.RLock())
        current = store.web_history(OWNER, identifier)
        assert current["messages"] == [received]
        assert not current["conversation"]["archived"] and not current["conversation"]["sync_pending"]
        assert db.execute("SELECT codex_thread_id FROM conversations WHERE chat_id=?", ("web:" + identifier,)).fetchone() == (
            "previous-thread",
        )
        assert db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (SCHEMA_VERSION,)
    finally:
        db.close()
    assert path.with_name("gateway-before-delegation-v9.sqlite3").is_file()


def test_web_archive_drains_accepted_input_and_restore_waits_for_remote(store):
    identifier = store.web_create(OWNER, "Relatório")["id"]
    received = store.web_submit(OWNER, identifier, CLIENT_ID, "Enviada antes de arquivar")
    archived = store.web_update_preferences(OWNER, identifier, revision=1, archived=True, pinned=True)
    assert archived["archived"] and archived["sync_pending"] and archived["pinned"]
    assert store.web_catalog(OWNER)["conversations"] == []
    assert store.web_catalog(OWNER, archived=True, q="relatorio")["conversations"] == [archived]
    assert store.web_catalog(OTHER, archived=True)["conversations"] == []
    assert store.web_history(OWNER, identifier)["messages"] == [received]
    assert store.web_submit(OWNER, identifier, CLIENT_ID, received["text"]) == received
    assert store.web.next_thread_operation() is None
    with pytest.raises(WebConversationError) as blocked:
        store.web_submit(OWNER, identifier, "f" * 24, "Nova mensagem")
    assert blocked.value.code == "conversation_archived"

    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='native-thread' WHERE chat_id=?", ("web:" + identifier,))
    inbox, execution = reserve_message(store, identifier)
    store.bind(execution, "epoch", "native-thread", "turn")
    call = store.operation(inbox, execution, "turn/start", None)
    store.operation_result(call, "accepted")
    store.save_terminal_output(execution, "completed", "A fila foi concluída", "item", "text", False)
    archive_job = store.web.next_thread_operation()
    assert archive_job[2:] == ("archive", "native-thread", False)

    restored = store.web_update_preferences(OWNER, identifier, revision=archived["revision"], archived=False)
    assert not restored["archived"] and restored["sync_pending"] and restored["pinned"]
    store.web.finish_thread_operation(archive_job[0])
    restore_job = store.web.next_thread_operation()
    assert restore_job[2:] == ("unarchive", "native-thread", False)
    with pytest.raises(WebConversationError) as syncing:
        store.web_submit(OWNER, identifier, "f" * 24, "Nova mensagem")
    assert syncing.value.code == "conversation_sync_pending"
    store.web.finish_thread_operation(restore_job[0])
    assert store.web_history(OWNER, identifier)["conversation"]["sync_pending"] is False
    assert [message["text"] for message in store.web_history(OWNER, identifier)["messages"]] == [
        received["text"], "A fila foi concluída",
    ]
    assert store.web_submit(OWNER, identifier, "f" * 24, "Nova mensagem")["state"] == "pending"


def test_web_delete_checks_owner_revision_and_busy_before_removing_payload(store):
    identifier = store.web_create(OWNER, "Título privado")["id"]
    message = store.web_submit(OWNER, identifier, CLIENT_ID, "Corpo privado")
    other = store.web_create(OTHER, "Outra conversa")
    with pytest.raises(WebConversationError) as wrong_owner:
        store.web_delete(OTHER, identifier, revision=1)
    assert wrong_owner.value.code == "not_found"
    with pytest.raises(WebConversationError) as wrong_revision:
        store.web_delete(OWNER, identifier, revision=50)
    assert wrong_revision.value.code == "revision_conflict"
    assert wrong_revision.value.current["id"] == identifier
    with pytest.raises(WebConversationError) as queued:
        store.web_delete(OWNER, identifier, revision=1)
    assert queued.value.code == "conversation_busy"
    inbox, execution = reserve_message(store, identifier)
    store.bind(execution, "epoch", "exclusive-thread", "turn")
    operation = store.operation(inbox, execution, "turn/start", None)
    store.record_operation_rpc(operation, "epoch", 7)
    store.operation_result(operation, "uncertain")
    with pytest.raises(WebConversationError) as uncertain:
        store.web_delete(OWNER, identifier, revision=1)
    assert uncertain.value.code == "conversation_busy"

    store.resolve("web:" + identifier, discard=True)
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='exclusive-thread' WHERE chat_id=?", ("web:" + identifier,))
    store.web_delete(OWNER, identifier, revision=1)
    for table in ("web_messages", "inbox_items", "execution_turns", "input_operations", "input_operation_rpcs"):
        assert store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    assert store.db.execute("SELECT generation,codex_thread_id FROM conversations WHERE chat_id=?", ("web:" + identifier,)).fetchone() == (1, None)
    assert store.web.next_thread_operation()[2:] == ("delete", "exclusive-thread", False)
    assert store.web_catalog(OTHER)["conversations"] == [other]
    with pytest.raises(WebConversationError) as missing:
        store.web_message(OWNER, identifier, message["id"])
    assert missing.value.code == "not_found"
    assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_deleting_conversation_with_shared_thread_preserves_other_owner_link(store):
    identifier = store.web_create(OWNER)["id"]
    other = store.web_create(OTHER)["id"]
    with store.db:
        store.db.execute("UPDATE conversations SET codex_thread_id='shared-thread' WHERE chat_id LIKE 'web:%'")
    store.web_delete(OWNER, identifier, revision=1)
    assert store.web.next_thread_operation() is None
    assert store.db.execute("SELECT codex_thread_id FROM conversations WHERE chat_id=?", ("web:" + other,)).fetchone() == ("shared-thread",)
    assert store.web_catalog(OTHER)["conversations"][0]["id"] == other


def test_catalog_cursor_is_scoped_to_active_or_archived_list(store):
    for suffix in ("A", "B"):
        store.web_create(OWNER, f"Ativa {suffix}")
        inactive = store.web_create(OWNER, f"Arquivada {suffix}")
        store.web_update_preferences(OWNER, inactive["id"], revision=1, archived=True)
    active = store.web_catalog(OWNER, limit=1)
    archived = store.web_catalog(OWNER, archived=True, limit=1)
    assert active["next_cursor"] and archived["next_cursor"]
    with pytest.raises(WebConversationError) as stale_scope:
        store.web_catalog(OWNER, archived=True, limit=1, cursor=active["next_cursor"])
    assert stale_scope.value.code == "invalid_request"
    remaining = store.web_catalog(OWNER, archived=True, limit=1, cursor=archived["next_cursor"])
    assert remaining["conversations"][0]["id"] != archived["conversations"][0]["id"]
    assert remaining["next_cursor"] is None


def test_web_delete_and_concurrent_submission_cannot_leave_orphaned_input(store):
    identifier = store.web_create(OWNER, "Concorrente")["id"]

    def attempt(call):
        try:
            call()
            return "ok"
        except WebConversationError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        delete = pool.submit(attempt, lambda: store.web_delete(OWNER, identifier, revision=1))
        submit = pool.submit(attempt, lambda: store.web_submit(OWNER, identifier, CLIENT_ID, "Na corrida"))
        outcome = delete.result(), submit.result()
    assert outcome in (("ok", "not_found"), ("conversation_busy", "ok"))
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (int(outcome[1] == "ok"),)
    assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_web_thread_delete_reconciles_lost_ack_after_restart(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    db = sqlite3.connect(path)
    try:
        store = create_store(db)
        identifier = store.web_create(OWNER)["id"]
        with db:
            db.execute("UPDATE conversations SET codex_thread_id='thread-id' WHERE chat_id=?", ("web:" + identifier,))
        store.web_delete(OWNER, identifier, revision=1)
    finally:
        db.close()

    db = sqlite3.connect(path)
    try:
        store = GatewayStore(db, threading.RLock())
        calls = []
        sessions = codex_home(tmp_path) / "sessions"
        sessions.mkdir(parents=True)
        rollout = sessions / "synthetic.jsonl"
        rollout.write_text("", encoding="utf-8")

        def request(method, fields, *, timeout):
            calls.append((method, fields["threadId"]))
            if len(calls) == 1:
                return {"thread": {"id": "thread-id", "path": str(rollout), "status": {"type": "idle"}}}
            if method == "thread/delete":
                raise CodexProtocolError("A confirmação da exclusão não chegou.", kind="uncertain")
            raise CodexProtocolError("thread not loaded: thread-id", kind="rejected", rpc_code=-32600)

        gateway = SimpleNamespace(store=store, stop_event=threading.Event(), settings=SimpleNamespace(root=tmp_path),
                                  _app_client=lambda: SimpleNamespace(request=request))
        assert _ThreadLifecycleWorker(gateway)._sync_one()
        assert calls == [("thread/read", "thread-id"), ("thread/delete", "thread-id"), ("thread/read", "thread-id")]
        assert not store.web.thread_operations_pending()
    finally:
        db.close()


def test_private_web_api_checks_archived_filter_and_revision_scoped_delete(store, tmp_path):
    configs = tmp_path / "configs"
    configs.mkdir()
    (configs / "onmyoji-system.toml").write_text(
        '[codex]\nshow_comments = true\nmodel_reasoning_summary = "concise"\nshow_execution = true\n', encoding="utf-8")
    gateway = SimpleNamespace(store=store, stop_event=threading.Event(),
                              settings=SimpleNamespace(root=tmp_path, model="fixture", effort="medium", service_tier=""),
                              web_planning_available=lambda: False, web_planning_questions=lambda *_args: None)
    with _LocalServer(gateway, conversations_enabled=True) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()

        def request(method, path, fields=None, owner=OWNER):
            with closing(HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)) as connection:
                connection.request(method, path, body=None if fields is None else json.dumps(fields), headers={
                    "Authorization": "Bearer " + server.token, "X-Onmyoji-Principal": owner, "Content-Type": "application/json",
                })
                with connection.getresponse() as response:
                    return response.status, json.load(response)

        try:
            status, created = request("POST", "/api/conversations", {"title": "Relatório arquivado"})
            assert status == 201
            conversation = created["conversation"]
            assert (conversation["show_activity"], conversation["reasoning_summary"], conversation["show_execution"]) == (
                True, "concise", True)
            identifier = conversation["id"]
            path = "/api/conversations/" + identifier
            assert request("PATCH", path, {"revision": 1, "reasoning_summary": "raw"})[0] == 400
            status, state = request("PATCH", path, {"revision": 1, "archived": True, "show_execution": False})
            assert status == 200 and state["conversation"]["archived"] is True
            assert state["conversation"]["show_execution"] is False and state["conversation"]["reasoning_summary"] == "concise"
            assert request("GET", "/api/conversations?archived=true&q=relatorio&limit=10")[1]["conversations"] == [state["conversation"]]
            assert request("GET", "/api/conversations?archived=true", owner=OTHER)[1]["conversations"] == []
            assert request("GET", "/api/conversations?archived=1")[0] == 400
            assert request("DELETE", path, {"revision": 1}, owner=OTHER)[0] == 404
            assert request("DELETE", path, {"revision": 1}) == (409, {
                "error": {"code": "revision_conflict"}, "conversation": state["conversation"],
            })
            assert request("DELETE", path, {"revision": 2, "extra": True})[0] == 400
            assert request("DELETE", path, {"revision": 2}) == (200, {"deleted": True})
            assert request("GET", path + "/messages")[0] == 404
        finally:
            server.shutdown()
            serving.join(timeout=5)


def stage_attachment(store, files, owner, conversation, name, content, upload_id=None):
    generation = store.web.attachments.authorize_upload(owner, conversation)
    saved = files.prepare(BytesIO(content), len(content), name)
    record = store.web.attachments.stage(owner, conversation, generation, upload_id, saved, retained_bytes=2**20)
    return record, saved.path


@pytest.fixture
def web_attachment_files(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return attachment_storage.WebAttachmentFiles(tmp_path, workspace)


def test_attachment_admission_checks_whole_batch_and_freezes_order(store, web_attachment_files):
    identifier = store.web_create(OWNER)["id"]
    other = store.web_create(OTHER)["id"]
    first, first_file = stage_attachment(store, web_attachment_files, OWNER, identifier, "Relatório.txt", b"12")
    second, _ = stage_attachment(store, web_attachment_files, OWNER, identifier, "Notas.txt", b"3")
    foreign, _ = stage_attachment(store, web_attachment_files, OTHER, other, "Privado.txt", b"4")
    assert store.web.attachments.catalog(OWNER, identifier, cursor=None, limit=3)["attachments"] == []
    with pytest.raises(WebConversationError) as selection:
        store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=[first["id"], foreign["id"]])
    assert selection.value.code == "invalid_attachments"
    with pytest.raises(WebConversationError) as limit:
        store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=[first["id"], second["id"]], attachment_batch_limit=2)
    assert limit.value.code == "attachment_too_large"
    assert store.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone() == (0,)

    selected = [second["id"], first["id"]]
    received = store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=selected)
    assert received["attachments"] == [second, first]
    assert received["text"] == ""
    history = store.web_history(OWNER, identifier)
    assert history["conversation"]["title"] == "Notas.txt"
    assert history["messages"] == [received]
    pending = store.next_input("web:" + identifier, 0)
    assert json.loads(pending["attachment_ids"]) == selected
    prepared = store.web_turn_attachments("web:" + identifier, 0, pending["id"], selected)
    assert prepared[1]["storage_path"] == str(first_file) and prepared[1]["sha256"]
    assert not {"storage_path", "sha256"} & received["attachments"][1].keys()
    page = store.web.attachments.catalog(OWNER, identifier, cursor=None, limit=1)
    assert page["attachments"] == [second]
    assert store.web.attachments.catalog(OWNER, identifier, cursor=page["next_cursor"], limit=1)["attachments"] == [first]

    assert store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=selected) == received
    with pytest.raises(WebConversationError) as reordered:
        store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=list(reversed(selected)))
    assert reordered.value.code == "idempotency_conflict"
    appended = store.web_submit(OWNER, identifier, "f" * 24, "", attachment_ids=selected)
    assert appended["id"] == received["id"] and appended["attachments"] == received["attachments"]
    reserve_message(store, identifier)
    with pytest.raises(WebConversationError) as used:
        store.web_submit(OWNER, identifier, "g" * 24, "", attachment_ids=selected)
    assert used.value.code == "invalid_attachments"
    with pytest.raises(WebConversationError) as turn:
        store.web_turn_attachments("web:" + other, 0, pending["id"], selected)
    assert turn.value.code == "invalid_attachments"


def test_reclassify_legacy_audio_keeps_documents_and_missing_blobs(store, web_attachment_files):
    chat = store.web_create(OWNER)["id"]
    stream = BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(bytes(160))
    admitted = []
    for i in range(18):
        contents = stream.getvalue() if i < 2 else b"Documento."
        row, path = stage_attachment(store, web_attachment_files, OWNER, chat, f"{i}.bin", contents)
        admitted.append(row["id"])
        if i == 1:
            path.unlink()
    with store.db:
        store.db.execute("UPDATE web_attachments SET media_type='application/octet-stream'")
    end = time.time() + 1
    cursor = store.web.attachments.classify_older_audio(web_attachment_files, end, "")
    assert cursor and store.web.attachments.classify_older_audio(web_attachment_files, end, cursor) is None
    assert store.db.execute("SELECT id FROM web_attachments WHERE media_type='audio/wav'").fetchall() == [(admitted[0],)]
    assert store.db.execute("SELECT COUNT(*) FROM web_attachments WHERE media_type='application/octet-stream'").fetchone()[0] == 17


def test_staged_attachment_quota_and_expiry_apply_to_empty_files(store, web_attachment_files, monkeypatch):
    monkeypatch.setattr(attachment_storage, "MAX_STAGED_ATTACHMENTS", 1)
    identifier = store.web_create(OWNER, "Rascunho")["id"]
    initial, path = stage_attachment(store, web_attachment_files, OWNER, identifier, "Vazio.txt", b"")
    assert path.read_bytes() == b"" and initial["size"] == 0
    extra = web_attachment_files.prepare(BytesIO(b""), 0, "Outro.txt")
    with pytest.raises(WebConversationError) as quota:
        store.web.attachments.stage(OWNER, identifier, 0, None, extra, retained_bytes=0)
    assert quota.value.code == "attachment_quota_exceeded"
    assert web_attachment_files.remove(extra.id, str(extra.path))

    with store.db:
        store.db.execute("UPDATE web_attachments SET expires_at=0 WHERE id=?", (initial["id"],))
    with pytest.raises(WebConversationError) as expired:
        store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=[initial["id"]])
    assert expired.value.code == "invalid_attachments"
    store.web.attachments.cleanup(web_attachment_files)
    assert not path.exists()
    assert not store.web.attachments.maintenance_pending()


def test_upload_interruption_and_missing_blob_do_not_create_sendable_attachments(store, web_attachment_files):
    with pytest.raises(WebConversationError) as truncated:
        web_attachment_files.prepare(BytesIO(b"abc"), 10, "incompleto.txt")
    assert truncated.value.code == "invalid_request"
    assert not list(attachment_storage.web_attachment_root(web_attachment_files.workspace).glob("*.blob"))

    identifier = store.web_create(OWNER, "Rascunho")["id"]
    initial, path = stage_attachment(store, web_attachment_files, OWNER, identifier, "Arquivo.txt", b"Vai desaparecer")
    path.unlink()
    with pytest.raises(WebConversationError) as missing:
        store.web_submit(OWNER, identifier, CLIENT_ID, "", attachment_ids=[initial["id"]])
    assert missing.value.code == "invalid_attachments"
    assert store.web_history(OWNER, identifier)["messages"] == []


def test_deletion_keeps_file_cleanup_durable_after_restart(tmp_path, web_attachment_files):
    path = tmp_path / "gateway-file-cleanup.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        conversation = store.web_create(OWNER, "Com anexos")["id"]
        sent, sent_path = stage_attachment(store, web_attachment_files, OWNER, conversation, "Enviado.txt", b"abc")
        _, staged_path = stage_attachment(store, web_attachment_files, OWNER, conversation, "Rascunho.txt", b"xyz")
        untouched = web_attachment_files.workspace / "não remover.txt"
        untouched.write_text("externo", encoding="utf-8")
        store.web_submit(OWNER, conversation, CLIENT_ID, "", attachment_ids=[sent["id"]])
        inbox, execution = reserve_message(store, conversation)
        call = store.operation(inbox, execution, "turn/start", None)
        store.operation_result(call, "accepted")
        store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
        store.web_delete(OWNER, conversation, revision=1)
        assert sent_path.exists() and staged_path.exists()
        assert db.execute("SELECT COUNT(*) FROM web_attachment_cleanup").fetchone() == (2,)
    with closing(sqlite3.connect(path)) as db:
        restored = GatewayStore(db, threading.RLock())
        restored.web.attachments.cleanup(web_attachment_files)
        assert not sent_path.exists() and not staged_path.exists()
        assert untouched.read_text(encoding="utf-8") == "externo"
        assert db.execute("SELECT COUNT(*) FROM web_attachment_cleanup").fetchone() == (0,)


def test_attachment_migration_preserves_text_only_replay(tmp_path):
    path = tmp_path / "gateway-v10.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        conversation = store.web_create(OWNER, "Conversa instalada")["id"]
        original = store.web_submit(OWNER, conversation, CLIENT_ID, "Antes dos anexos")
        with db:
            remove_v11_schema(db)
    with closing(sqlite3.connect(path)) as db:
        migrated = GatewayStore(db, threading.RLock())
        assert migrated.web_submit(OWNER, conversation, CLIENT_ID, "Antes dos anexos") == original
        assert not migrated.web.attachments.catalog(OWNER, conversation, cursor=None, limit=50)["attachments"]
        assert path.with_name("gateway-before-delegation-v10.sqlite3").is_file()


def test_private_upload_download_and_discard_are_owner_scoped(store, tmp_path, web_attachment_files):
    settings = SimpleNamespace(root=tmp_path, project=web_attachment_files.workspace, model="fixture", effort="medium", service_tier="",
                               max_attachment_bytes=32, max_batch_attachment_bytes=40, max_retained_attachment_bytes=80,
                               max_pending_items=10)
    gateway = SimpleNamespace(store=store, stop_event=threading.Event(), settings=settings, _wake_worker=lambda _chat: None)
    identifier = store.web_create(OWNER, "Arquivos")["id"]
    path = f"/api/conversations/{identifier}/attachments"
    messages = f"/api/conversations/{identifier}/messages"
    filename = "Café + chá.png"
    image = b"\x89PNG\r\n\x1a\nsynthetic bytes"
    with _LocalServer(gateway, conversations_enabled=True) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()

        def request(method, target, body=None, *, owner=OWNER):
            content_type = "application/octet-stream" if isinstance(body, bytes) else "application/json"
            payload = body if body is None or isinstance(body, bytes) else json.dumps(body)
            with closing(HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)) as connection:
                connection.request(method, target, payload, {"Authorization": "Bearer " + server.token,
                                                              "X-Onmyoji-Principal": owner, "Content-Type": content_type})
                with connection.getresponse() as response:
                    data = response.read()
                    return response.status, response.headers, json.loads(data) if response.headers.get_content_type() == "application/json" else data

        try:
            upload = path + "?" + urlencode({"name": filename, "upload_id": CLIENT_ID})
            assert request("POST", upload, image, owner=OTHER)[0] == 404
            assert request("POST", upload, b"x" * 33)[0] == 413
            assert request("POST", path + "?name=..%2Fupload.txt", b"")[0] == 400
            status, _, staged = request("POST", upload, image)
            assert status == 201 and staged["attachment"]["media_type"] == "image/png"
            assert request("POST", upload, image)[2] == staged
            assert request("POST", upload, b"mudou")[0] == 409
            assert request("GET", path)[2]["attachments"] == []
            sent_id = staged["attachment"]["id"]
            item_path = path + "/" + sent_id
            assert request("GET", item_path)[0] == 404

            status, _, discarded = request("POST", path + "?name=vazio.txt", b"")
            assert status == 201 and discarded["attachment"]["size"] == 0
            discard_path = path + "/" + discarded["attachment"]["id"]
            assert request("DELETE", discard_path, owner=OTHER)[0] == 404
            assert request("DELETE", discard_path)[2] == {"deleted": True}
            assert request("DELETE", discard_path)[0] == 404
            status, _, body = request("POST", messages, {"client_message_id": CLIENT_ID, "attachment_ids": [sent_id]})
            assert status == 202 and body["message"]["attachments"] == [staged["attachment"]]
            listing = request("GET", path)[2]
            assert listing["attachments"] == [staged["attachment"]]
            assert listing["limits"] == {"max_files": 10, "max_file_bytes": 32, "max_batch_bytes": 40,
                                      "max_audio_bytes": 32, "max_audio_seconds": 0}
            assert request("DELETE", item_path)[0] == 409
            assert request("GET", item_path, owner=OTHER)[0] == 404
            status, headers, content = request("GET", item_path)
            assert status == 200 and content == image
            assert headers["Content-Type"] == "application/octet-stream"
            assert headers["Content-Length"] == str(len(image))
            assert headers["Content-Disposition"] == "attachment; filename*=UTF-8''Caf%C3%A9%20%2B%20ch%C3%A1.png"
            assert headers["X-Content-Type-Options"] == "nosniff"
            storage = store.web.attachments.get(OWNER, identifier, sent_id)["storage_path"]
            with open(storage, "wb") as changed:
                changed.write(b"!" * len(image))
            assert request("GET", item_path)[0] == 404
        finally:
            server.shutdown()
            serving.join(timeout=5)
