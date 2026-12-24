"""Persistência e proteção das falas de delegação do Gateway Web."""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from onmyoji_daemon.specialists import SpecialistCatalog
from onmyoji_daemon.telegram_persistence import GatewayStore
from onmyoji_daemon.web_conversations import interactions, participant_history
from onmyoji_daemon.web_conversations.repository import WebConversationError

from .test_web_conversation_repository import OWNER, OTHER, begin_telemetry_turn, create_store, store


ARCHITECT = {"specialist_id": "bh-architect", "name": "Architect", "work_id": "create", "version": 1, "revision": "a"}
DESIGNER = {"specialist_id": "bh-designer", "name": "Designer", "work_id": "draw", "version": 2, "revision": "b"}
REPLY = {"summary": "Perfil gerado.", "result": {"status": "completed", "outputs": {"path": "profile.png"}}}


def record(store, execution, call, phase, payload, *, caller=ARCHITECT, specialist=DESIGNER, schema=None, status=""):
    return store.web.record_specialist_interaction(
        execution, call, phase=phase, caller=caller, specialist=specialist, work_id=specialist["work_id"],
        work_name="Criar perfil", payload=payload, schema=schema, status=status)


def export(store, chat, before=None, limit=50):
    return store.web.history(OWNER, chat, after=None, before=before, limit=limit, export_activity=True)


def test_interleaving_without_execution_log_survives_restart_and_does_not_feed_the_model(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    inputs = {"sub/key": [{"~key": [False, 0, None, "", [], {}]}], "report": "á\n" * 12_000}
    schema = {"properties": {"sub/key": {"items": {"$ref": "#/$defs/shape"}}},
              "$defs": {"shape": {"properties": {"~key": {"title": "Dados"}}}}}
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        ledger = create_store(db)
        chat = ledger.web_create(OWNER)["id"]
        _, _, execution = begin_telemetry_turn(ledger, chat)
        assert not ledger.web_record_activity(execution, "mcp", kind="execution", text="Ferramenta")
        assert record(ledger, execution, "private-outer", "request", {}, caller=None, specialist=ARCHITECT)
        assert record(ledger, execution, "private-inner", "request", inputs, schema=schema)
        initial = ledger.web_history(OWNER, chat)
        assert [m["sequence"] for m in initial["messages"]] == [1, 2, 3]
        assert record(ledger, execution, "private-inner", "response", REPLY)
        assert record(ledger, execution, "private-outer", "response", REPLY, caller=None, specialist=ARCHITECT)
        ledger.save_terminal_output(execution, "completed", "Concluído", "item", "text", False)
        after = ledger.web_history(OWNER, chat, after=initial["next_cursor"])
        assert [m["sequence"] for m in after["messages"]] == [4, 5, 6]

    with closing(sqlite3.connect(path)) as db:
        ledger = GatewayStore(db, threading.RLock())
        history = ledger.web_history(OWNER, chat)
        assert history["messages"] == export(ledger, chat)["messages"]
        assert history["interaction_protection"] == "off"
        user, outer, inner, reply, result, final = history["messages"]
        assert "activity" not in user
        assert all(m["role"] == "specialist_interaction" for m in (outer, inner, reply, result))
        assert outer["interaction"]["call_id"] == result["interaction"]["call_id"]
        assert inner["interaction"]["call_id"] == reply["interaction"]["call_id"]
        assert inner["interaction"]["call_id"] != outer["interaction"]["call_id"]
        assert inner["interaction"]["titles"] == {"/sub~1key/0/~0key": "Dados"}
        assert inner["interaction"]["payload"] == inputs
        assert outer["interaction"]["caller"] is None
        assert reply["interaction"]["caller"] == ARCHITECT and reply["interaction"]["specialist"] == DESIGNER
        assert reply["interaction"]["payload"] == REPLY and reply["text"] == REPLY["summary"]
        assert final["role"] == "assistant"
        assert "private-" not in json.dumps(history) and execution not in json.dumps(history)
        assert [m["role"] for m in participant_history.transfer(ledger.web, "web:" + chat)] == ["user", "assistant"]
        assert ledger.web_message(OWNER, chat, reply["id"]) == reply
        for owner, conversation in [(OTHER, chat), (OWNER, ledger.web_create(OWNER)["id"])]:
            with pytest.raises(WebConversationError, match="não encontrada"):
                ledger.web_message(owner, conversation, reply["id"])


def test_replay_rejects_unlinked_outputs_and_preserves_first_delivery(store):
    chat = store.web_create(OWNER)["id"]
    _, _, execution = begin_telemetry_turn(store, chat)
    assert not record(store, execution, "", "request", {})
    assert not record(store, execution, "first", "request", None)
    assert not record(store, execution, "first", "other", {})
    assert not record(store, "another-turn", "first", "request", {})
    assert not record(store, execution, "first", "response", REPLY)
    assert record(store, execution, "first", "request", {"destination": "A"})
    assert not record(store, execution, "first", "request", {"destination": "B"})
    assert not record(store, "another-turn", "first", "response", REPLY)
    failure = {"summary": "Saída inválida", "result": {"reason": "Contrato violado", "raw": "incompleto"}}
    assert record(store, execution, "first", "response", failure, status="invalid_output")
    assert not record(store, execution, "first", "response", REPLY)
    store.save_terminal_output(execution, "completed", "Falha informada", "item", "text", False)
    assert not record(store, execution, "another", "request", {})
    _, original, reported, _ = export(store, chat)["messages"]
    assert original["interaction"]["payload"] == {"destination": "A"}
    assert reported["interaction"]["status"] == "invalid_output"
    assert reported["interaction"]["payload"] == failure


def test_large_array_never_loses_values_to_repeated_optional_titles(store):
    chat = store.web_create(OWNER)["id"]
    _, _, execution = begin_telemetry_turn(store, chat)
    payload = {"items": list(range(2_000))}
    schema = {"properties": {"items": {"items": {"title": "Resultado da conferência do documento"}}}}
    assert record(store, execution, "items", "request", payload, schema=schema)
    event = export(store, chat)["messages"][-1]["interaction"]
    assert 0 < len(event["titles"]) < len(payload["items"])
    assert event["payload"] == payload


def test_live_protection_covers_search_details_export_and_technical_preview(store, tmp_path):
    catalog = SpecialistCatalog(tmp_path)
    store.project_settings = lambda: SimpleNamespace(root=tmp_path)

    def protect(level):
        catalog.save({"revision": catalog.settings()["revision"], "enabled": True, "roots": [], "protection": level})

    chat = store.web_create(OWNER)["id"]
    store.web_update_preferences(OWNER, chat, revision=1, show_execution=True)
    _, _, execution = begin_telemetry_turn(store, chat)
    technical = {"server": "onmyoji_specialists", "tool": "call_specialist", "duration_ms": 42,
                 "arguments": "senha=secret-in-log", "result": "secret-in-log", "error": "secret-in-log"}
    assert store.web_record_activity(execution, "mcp", kind="execution", text="call_specialist", details=technical)
    assert store.web_record_activity(execution, "other", kind="execution", text="other", details={"tool": "other"})
    request = {"list": [{"private": "declared-secret", "value": False, "email": "private-identity"}],
               "password": "private-pass", "bug_report": "senha=private-text e teste@example.org CPF 012.345.678-90",
               "contacts": {"private@example.org": "private-name"}, "message": "+55 (11) 91234-5678",
               "visible": "café-livre"}
    annotations = {"properties": {"list": {"items": {"properties": {"private": {"x-private": True},
                                                                      "value": {"title": "Valor"}}}}}}
    response = {"summary": "Authorization: Bearer private-bearer", "result": {"status": "failed",
                "reason": "https://example.org/b?signature=private-signature", "token": "private-token"}}
    assert record(store, execution, "job", "request", request, schema=annotations)
    assert record(store, execution, "job", "response", response)
    store.save_terminal_output(execution, "completed", "Resposta", "item", "text", False)
    original = store.web_history(OWNER, chat)
    assert original["messages"][0]["activity"][0]["details"] == technical
    assert store.web_catalog(OWNER, q="private-pass")["conversations"]
    assert not store.web_catalog(OTHER, q="private-pass")["conversations"]

    protect("sensitive")
    protected = store.web_history(OWNER, chat)
    assert protected["interaction_protection"] == "sensitive"
    user, sent, received, _ = protected["messages"]
    assert user["activity"][0]["details"] == {"server": "onmyoji_specialists", "tool": "call_specialist", "duration_ms": 42}
    assert user["activity"][1]["details"] == {"tool": "other"}
    assert sent["interaction"]["payload"]["list"] == [{"private": "[oculto]", "value": False, "email": "[oculto]"}]
    assert received["interaction"]["payload"]["result"]["status"] == "failed"
    for projection in (protected, export(store, chat), store.web_message(OWNER, chat, sent["id"]),
                       store.web_message(OWNER, chat, user["id"])):
        text = json.dumps(projection)
        for value in ("private-", "secret-in-log", "declared-secret", "@example.org", "012.345.678-90", "91234-5678"):
            assert value not in text
    assert not store.web_catalog(OWNER, q="private-pass")["conversations"]
    assert store.web_catalog(OWNER, q="cafe-livre")["conversations"]

    protect("hidden")
    hidden = export(store, chat)
    assert hidden["interaction_protection"] == "hidden"
    assert hidden["messages"][1]["interaction"]["payload"] == {"inputs": "[oculto]"}
    assert hidden["messages"][2]["text"] == "[oculto]"
    assert not store.web_catalog(OWNER, q="cafe-livre")["conversations"]
    protect("off")
    assert store.web_history(OWNER, chat) == original
    catalog.path.write_bytes(b"invalido")
    assert export(store, chat) == hidden


def test_paginated_export_and_copy_keep_only_the_selected_history(store):
    project = store.projects.create(OWNER, "Projeto", specialists_folder="equipe")
    local = {**DESIGNER, "specialist_project_id": project["id"]}
    chat = store.web_create(OWNER, project_id=project["id"])["id"]
    _, _, execution = begin_telemetry_turn(store, chat)
    assert record(store, execution, "1", "request", {"color": "azul"}, specialist=local)
    assert record(store, execution, "1", "response", REPLY, specialist=local)
    store.save_terminal_output(execution, "completed", "Primeiro", "item", "text", False)
    first = export(store, chat)["messages"]
    _, _, execution = begin_telemetry_turn(store, chat, client_id="f" * 24)
    assert record(store, execution, "2", "request", {"color": "vermelho"})
    assert record(store, execution, "2", "response", REPLY)
    store.save_terminal_output(execution, "completed", "Segundo", "item", "text", False)
    page = export(store, chat, limit=3)
    assert [m["sequence"] for m in page["messages"]] == [6, 7, 8]
    previous = export(store, chat, before=page["previous_cursor"], limit=3)
    assert [m["sequence"] for m in previous["messages"]] == [3, 4, 5]
    assert previous["messages"][0] == first[2]
    assert store.web_catalog(OWNER, has_specialist=True)["participants"] == [ARCHITECT, DESIGNER, local]
    assert not store.web_catalog(OTHER)["participants"]

    branch = store.web.create_fork(OWNER, chat, first[-1]["id"], "branch-thread")["id"]
    store.web_delete(OWNER, chat, revision=page["conversation"]["revision"])
    inherited = export(store, branch)["messages"]
    assert len(inherited) == 4
    assert inherited[1]["interaction"]["payload"] == {"color": "azul"}
    assert inherited[2]["interaction"]["payload"] == REPLY
    assert inherited[1]["interaction"]["call_id"] == inherited[2]["interaction"]["call_id"]
    assert inherited[1]["interaction"]["call_id"] != first[1]["interaction"]["call_id"]
    assert store.db.execute("SELECT execution_id,call_id FROM web_specialist_interactions").fetchall() == [(None, None)] * 2
    assert not store.web_catalog(OWNER, specialist_id="bh-designer")["conversations"]
    assert not store.web_catalog(OWNER, has_specialist=False)["conversations"]
    assert store.web_catalog(OWNER, specialist_id="bh-designer", specialist_project_id=project["id"])["conversations"][0]["id"] == branch
    assert store.web_catalog(OWNER, specialist_id="bh-architect")["conversations"][0]["id"] == branch


def test_migration_preserves_existing_messages_and_fork_ignores_non_inherited_turns(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        ledger = create_store(db)
        chat = ledger.web_create(OWNER)["id"]
        _, _, execution = begin_telemetry_turn(ledger, chat)
        ledger.save_terminal_output(execution, "completed", "Histórico", "item", "text", False)
        before = export(ledger, chat)["messages"]
        with db:
            db.execute("DROP TABLE web_specialist_interactions")
            db.execute("DROP TABLE web_delegation_calls")
            db.execute("DROP TABLE web_delegation_roots")
            db.execute("DELETE FROM gateway_schema_migrations WHERE version>=44")

    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        ledger = GatewayStore(db, threading.RLock())
        assert export(ledger, chat)["messages"] == before
        assert not (tmp_path / "configs").exists()
        _, _, execution = begin_telemetry_turn(ledger, chat, client_id="z" * 24)
        assert record(ledger, execution, "new", "request", {})
        target = ledger.web_create(OWNER)["id"]
        with db:
            interactions.copy_to_fork(db, chat, target, 10, {})
        assert not export(ledger, target)["messages"]


@pytest.mark.parametrize("stopped", [True, False])
def test_unanswered_calls_are_closed_in_reverse_order_once(store, stopped):
    chat = store.web_create(OWNER)["id"]
    _, _, execution = begin_telemetry_turn(store, chat)
    assert record(store, execution, "1", "request", {}, caller=None, specialist=ARCHITECT)
    assert record(store, execution, "2", "request", {})
    if stopped:
        with store.db:
            store.db.execute("UPDATE execution_turns SET web_stop_requested=1 WHERE execution_id=?", (execution,))
    store.save_terminal_output(execution, "interrupted", None, "item", "text", False)
    assert not record(store, execution, "2", "response", REPLY)
    _, first, second, inner, outer = export(store, chat)["messages"]
    assert first["interaction"]["call_id"] == outer["interaction"]["call_id"]
    assert second["interaction"]["call_id"] == inner["interaction"]["call_id"]
    assert outer["interaction"]["status"] == inner["interaction"]["status"] == ("cancelled" if stopped else "interrupted")
