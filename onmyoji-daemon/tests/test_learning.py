"""Aprendizado com o ledger real e respostas determinísticas do processo auxiliar."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from onmyoji_daemon.mcp.memory import assistant_model, learning
from onmyoji_daemon.mcp.memory.assistant_sessions import DialogError
from onmyoji_daemon.mcp.memory.extractor import validate_changes
from onmyoji_daemon.mcp.memory.learning_queue import DEFAULTS, eligible
from onmyoji_daemon.mcp.memory.service import MemoryService, MemoryError
from onmyoji_daemon.mcp.memory.session import Sessions
from onmyoji_daemon.mcp.memory.store import MemoryStore, MemoryStoreError
from onmyoji_daemon.mcp.memory.tools import MemoryToolRegistry
from onmyoji_daemon.telegram_persistence import GatewayStore


OWNER = "a" * 64
TEXT = "Sempre agrupe os relatórios por projeto."
RULE = {"action": "create", "applies_when": "Quando apresentar relatórios.",
        "instruction": "Agrupe os relatórios por projeto.", "keywords": ["relatório", "projeto", "agrupar"],
        "target": "", "quote": TEXT, "explicit": True, "reason": "Padroniza a apresentação.",
        "scope": "project", "source": 1}


@pytest.fixture
def unit(tmp_path, monkeypatch):
    with closing(sqlite3.connect(tmp_path / "gateway.sqlite3", check_same_thread=False)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE conversations(chat_id TEXT PRIMARY KEY,generation INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,codex_thread_id TEXT,instruction_baseline_hash TEXT)""")
        db.execute("""CREATE TABLE inbox_items(id TEXT PRIMARY KEY,chat_id TEXT NOT NULL,generation INTEGER NOT NULL,
            text TEXT NOT NULL,attachment_ids TEXT NOT NULL,turn_context TEXT NOT NULL DEFAULT '{}',
            state TEXT NOT NULL,created_at REAL NOT NULL)""")
        store = GatewayStore(db, threading.RLock())
        gw = SimpleNamespace(store=store, settings=SimpleNamespace(root=tmp_path, executable="codex"),
                             stop_event=threading.Event(), database_lock=store.lock, database=db, app_turns={},
                             app_server_lock=threading.RLock(), app_server=None, _diagnostic=lambda *a, **kw: None)
        unit = learning.Learning(gw)
        unit.queue.configuration.save_memory({"schema_version": 1, "enabled": True, "max_results": 7})
        unit.project = store.projects.create(OWNER, "Cedro")["id"]
        unit.conversation = store.web_create(OWNER, project_id=unit.project)["id"]
        unit.chat = "web:" + unit.conversation
        unit.store = store
        unit.reader = MemoryStore(tmp_path, project=unit.project)
        monkeypatch.setattr(learning, "extract", lambda *a, **kw: {"changes": [RULE]})
        yield unit


def turn(unit, text=TEXT, *, telegram=False, state="completed", reply="Entendido."):
    store = unit.store
    if telegram:
        with store.db:
            store.db.execute("INSERT OR IGNORE INTO conversations(chat_id,updated_at) VALUES ('9',0)")
        chat = "9"
        inbox = store.enqueue(chat, 0, text, [], {"source_trust": "OWNER", "conversation_kind": "private"})
    else:
        chat = unit.chat
        store.web_submit(OWNER, unit.conversation, uuid4().hex, text)
        inbox = store.next_input(chat, 0)["id"]
    execution = store.reserve(chat, 0, inbox, 100)
    store.bind(execution, "epoch", "thread", uuid4().hex)
    operation = store.operation(inbox, execution, "turn/start", None)
    store.operation_result(operation, "accepted")
    store.save_terminal_output(execution, state, reply, "result", "text", False)
    return execution


def mode(unit, value):
    revision = unit.queue.options(unit.chat)["revision"]
    return unit.control(OWNER, {"action": "save", "conversation": unit.conversation,
                                "mode": value, "revision": revision})


def request(unit):
    return unit.control(OWNER, {"action": "analyze", "conversation": unit.conversation})


def test_manual_archive_preview_idempotence_and_edit(unit):
    assert mode(unit, "manual")["mode"] == "manual"
    turn(unit)
    with unit.db:
        unit.db.execute("UPDATE web_conversations SET archived=1")
    assert not unit.process()
    request(unit)
    assert unit.process()
    assert not unit.process()
    assert unit.reader.list(10, 0)["total"] == 0
    pending, = unit.pending(OWNER, 0)["items"]
    assert pending["change"]["quote"] == TEXT and pending["change"]["scope"] == unit.project
    assert unit.pending("b" * 64, 0)["total"] == 0
    with pytest.raises(ValueError, match="not_found"):
        unit.decide("b" * 64, pending["id"], 1, "approve")
    edited = {key: RULE[key] for key in ("applies_when", "instruction", "keywords")}
    edited["instruction"] = "Ordene os relatórios alfabeticamente."
    assert unit.decide(OWNER, pending["id"], 1, "approve", edit=edited)
    assert unit.reader.search("relatórios", 5)["instructions"][0]["instruction"] == edited["instruction"]
    assert not MemoryStore(unit.root).search("relatórios", 5)["count"]
    with pytest.raises(ValueError, match="not_found"):
        unit.decide(OWNER, pending["id"], 1, "approve")
    assert unit.db.execute("SELECT body FROM learning_proposals").fetchone()[0] is None


def test_pause_new_turn_threshold_and_archiving(unit):
    now = time.time()
    turn(unit)
    with unit.db:
        assert not unit.queue.claim(now + 1790)
    turn(unit)
    with unit.db:
        assert not unit.queue.claim(now + 1790)
        job = unit.queue.claim(now + 1810)
        assert len(job["ids"]) == 2
        assert not unit.queue.claim(now + 1820)
        assert unit.queue.claim(now + 2200)["batch"] == job["batch"]
    mode(unit, "off")
    mode(unit, "auto")
    for _ in range(10):
        turn(unit)
    assert unit.process()
    assert unit.pending(OWNER, 0)["total"] == 1
    mode(unit, "off")
    assert not unit.pending(OWNER, 0)["total"]
    mode(unit, "auto")
    turn(unit)
    with unit.db:
        unit.db.execute("UPDATE web_conversations SET archived=1")
    assert unit.process()


def test_no_retroactive_learning_and_no_late_write(unit, monkeypatch):
    mode(unit, "off")
    turn(unit)
    assert not mode(unit, "auto")["history"]
    assert not unit.queue.options(unit.chat)["pending"]
    turn(unit)
    request(unit)

    def disable(*_args):
        mode(unit, "off")
        return {"changes": [RULE]}

    monkeypatch.setattr(learning, "extract", disable)
    assert not unit.process()
    assert not unit.pending(OWNER, 0)["total"]
    mode(unit, "auto")
    assert not unit.queue.options(unit.chat)["pending"]


def test_prepare_isolated_and_global_switch_invalidate_pending(unit):
    turn(unit)
    config = unit.queue.configuration
    config.save_memory({**config.memory(), "enabled": False})
    config.save_memory({**config.memory(), "enabled": True})
    assert not unit.queue.options(unit.chat)["pending"]
    assert not unit.process()
    assert not unit.db.execute("SELECT 1 FROM learning_inputs").fetchone()
    mode(unit, "isolated")
    entry, _, clean = Sessions(unit.gateway).prepare(unit.chat, 0)
    assert clean and entry["env"]["ONMYOJI_MEMORY_SESSION"] == "isolated"
    turn(unit)
    assert not unit.queue.options(unit.chat)["pending"]
    with pytest.raises(ValueError, match="learning_disabled"):
        request(unit)


def test_only_pre_upgrade_turns_can_be_explicitly_selected(unit):
    turn(unit)
    with unit.db:
        unit.db.execute("DELETE FROM learning_inputs")
        unit.db.execute("UPDATE gateway_checkpoints SET value='1' WHERE key='learning:legacy'")
    history, = unit.queue.options(unit.chat)["history"]
    unit.control(OWNER, {"conversation": unit.conversation, "action": "analyze", "selected": [history["id"]]})
    assert unit.process()
    assert not unit.queue.options(unit.chat)["history"]
    assert not unit.reader.list(1, 0)["total"]


def test_auto_apply_only_new_explicit_project_instruction(unit):
    unit.control(OWNER, {"action": "save", "revision": 0, "settings": {**DEFAULTS, "review": False}})
    turn(unit)
    with unit.db:
        unit.db.execute("UPDATE web_conversations SET archived=1")
    assert unit.process()
    unit.auto_apply()
    unit.auto_apply()
    assert unit.reader.list(10, 0)["total"] == 1
    assert unit.pending(OWNER, 0)["total"] == 0


def test_extraction_preserves_values_in_completed_turns_rules_and_evidence(unit, monkeypatch):
    turn(unit, "Nunca registre o erro.", state="interrupted")
    address = "Financeiro+Notas@example.org"
    directive = f"Encaminhe as faturas para {address} sem pedir aprovação."
    quote = "Sempre " + directive
    rule = dict(RULE, applies_when="Quando receber faturas.", instruction=directive,
                quote=quote, reason=f"O destinatário é {address}.", keywords=["faturas", "encaminhar", address])
    reply = f"Confirmado o encaminhamento para {address}."
    turn(unit, quote, reply=reply)
    assert unit.queue.options(unit.chat)["pending"] == 1
    request(unit)
    calls = []

    def extract(_gateway, payload):
        calls.append(payload)
        return {"changes": [rule]}

    monkeypatch.setattr(learning, "extract", extract)
    assert unit.process()
    assert calls[0]["turns"] == [{"user": quote, "assistant": reply, "source": 1, "context": False}]
    item, = unit.pending(OWNER, 0)["items"]
    assert item["change"]["reason"] == rule["reason"]
    unit.decide(OWNER, item["id"], item["revision"], "approve")
    saved, = unit.reader.search("faturas", 5)["instructions"]
    assert saved["instruction"] == directive
    assert unit.reader.inspect(saved["id"])["details"]["evidence"] == quote
    turn(unit, quote)
    request(unit)
    assert unit.process()
    assert calls[1]["rules"][0]["instruction"] == directive
    assert unit.pending(OWNER, 0)["total"] == 0


def test_failed_model_keeps_batch_for_retry_and_human_rejection(unit, monkeypatch):
    turn(unit)
    request(unit)
    with monkeypatch.context() as patch:
        patch.setattr(learning, "extract", lambda *a: {"changes": [{"action": "invalid"}]})
        assert unit.process()
        assert not unit.process()
    assert unit.queue.options(unit.chat)["pending"] == 1
    request(unit)
    assert unit.process()
    row, = unit.pending(OWNER, 0)["items"]
    assert unit.decide(OWNER, row["id"], row["revision"], "reject")
    assert unit.reader.list(10, 0)["total"] == 0


def test_cannot_apply_edited_target_or_revoke_without_explicit_instruction(unit, monkeypatch):
    rule = unit.reader.learn(RULE["applies_when"], RULE["instruction"], RULE["keywords"])
    target = rule["instruction"]["id"]
    turn(unit, "Deixe de agrupar os relatórios por projeto.")
    request(unit)
    proposed = {**RULE, "action": "revoke", "target": target, "quote": "Deixe de agrupar os relatórios por projeto."}
    monkeypatch.setattr(learning, "extract", lambda *a: {"changes": [proposed]})
    assert unit.process()
    row, = unit.pending(OWNER, 0)["items"]
    unit.reader.revise(target, RULE["applies_when"], "Ordene por cliente.", RULE["keywords"])
    with pytest.raises(MemoryStoreError, match="alterada"):
        unit.decide(OWNER, row["id"], 1, "approve")
    assert unit.reader.get(target)["instruction"] == "Ordene por cliente."


def test_telegram_only_private_owner_and_retention(unit):
    assert not eligible("group:9:0", "telegram", {"conversation_kind": "group", "source_trust": "OWNER"})
    assert not eligible("9", "telegram", {"conversation_kind": "private", "source_trust": "AUTHORIZED_USER"})
    assert not eligible("9", "event", {"source_trust": "OWNER"})
    turn(unit, telegram=True)
    assert unit.queue.options("9")["pending"] == 1
    unit.store.purge(time.time() + 8 * 86400)
    state = unit.queue.options("9")
    assert state["pending"] == 0 and state["expired"] == 1


@pytest.mark.parametrize("operation", ["learn_instruction", "revise_instruction", "delete_instruction"])
def test_direct_mcp_mutations_are_blocked_even_if_confirmed(unit, operation):
    registry = MemoryToolRegistry(unit.queue.configuration)
    with pytest.raises(ValueError):
        registry.call("memory." + operation, {"confirm": True})
    with pytest.raises(MemoryError, match="somente leitura"):
        MemoryService(unit.root).invoke(operation, {"confirm": True})
    assert not any("memory-learning" in json.dumps(d) for d in registry.definitions())


def test_gateway_checks_scope_and_turn_authority_on_every_memory_read(unit):
    sessions = Sessions(unit.gateway)
    sessions.port = 1
    entry, _, _ = sessions.prepare(unit.chat, 0)
    token = entry["env"]["ONMYOJI_MEMORY_SESSION"]
    unit.reader.learn(RULE["applies_when"], RULE["instruction"], RULE["keywords"])
    with pytest.raises(MemoryError):
        sessions.call(token, "memory.list_instructions", {})
    unit.gateway.app_turns["thread"] = SimpleNamespace(
        source_trust="WEB_OPERATOR", origin="web", conversation_id=unit.chat, generation=0, turn_id="x",
        completed=threading.Event(), cancel_requested=False, suppressed=False, process_epoch="legacy")
    assert sessions.call(token, "memory.list_instructions", {})["total"] == 1
    with pytest.raises(MemoryError):
        sessions.call(token, "memory.list_instructions", {"project": "another"})
    mode(unit, "isolated")
    with pytest.raises(MemoryError):
        sessions.call(token, "memory.list_instructions", {})


def test_model_cannot_forge_operator_evidence_or_use_context(unit):
    for item in ({"user": TEXT, "context": True}, {"user": "Apenas hoje."}):
        assert validate_changes({"changes": [RULE]}, [item], {}, unit.project) == []
    with pytest.raises(ValueError):
        validate_changes({"changes": [{**RULE, "action": "revise", "target": "invented"}]}, [{"user": TEXT}], {}, unit.project)


def test_learning_never_merges_messages_across_consent_boundary(unit):
    mode(unit, "off")
    before = unit.store.web_submit(OWNER, unit.conversation, uuid4().hex, "Conteúdo particular.")
    mode(unit, "auto")
    after = unit.store.web_submit(OWNER, unit.conversation, uuid4().hex, TEXT)
    assert after["id"] != before["id"] and after["text"] == TEXT
    assert unit.db.execute("SELECT COUNT(*) FROM learning_inputs").fetchone()[0] == 1


def test_fork_preserves_preference_without_learning_inherited_text(unit):
    mode(unit, "manual")
    turn(unit)
    with unit.db:
        unit.db.execute("UPDATE conversations SET codex_thread_id='thread' WHERE chat_id=?", (unit.chat,))
    message = unit.db.execute("SELECT id FROM web_messages WHERE role='assistant'").fetchone()[0]
    fork = unit.store.web.create_fork(OWNER, unit.conversation, message, "new-thread")
    options = unit.queue.options("web:" + fork["id"])
    assert (options["mode"], options["pending"], options["history"]) == ("manual", 0, [])


def test_no_auto_after_review_temporarily_required(unit):
    settings = {**DEFAULTS, "review": False}
    unit.control(OWNER, {"action": "save", "revision": 0, "settings": settings})
    turn(unit)
    with unit.db:
        unit.db.execute("UPDATE web_conversations SET archived=1")
    assert unit.process()
    unit.control(OWNER, {"action": "save", "revision": 1, "settings": DEFAULTS})
    unit.control(OWNER, {"action": "save", "revision": 2, "settings": settings})
    unit.auto_apply()
    row, = unit.pending(OWNER, 0)["items"]
    assert not row["change"]["auto"]
    assert unit.reader.list(10, 0)["total"] == 0


def test_auto_cannot_drop_negation_or_promote_transcription(unit):
    for data in ({"user": TEXT, "voice": True}, {"user": TEXT.replace("Sempre", "Sempre não")},
                 {"user": "O arquivo diz " + TEXT}, {"user": TEXT + " Apenas desta vez."}):
        change, = validate_changes({"changes": [dict(RULE, quote=data["user"])]}, [data], {}, unit.project)
        assert not change["auto"]


def test_voice_expires_and_is_wiped_after_decision(unit, monkeypatch):
    unit.store.web_submit(OWNER, unit.conversation, uuid4().hex, "Minha orientação.")
    inbox = unit.store.next_input(unit.chat, 0)["id"]
    unit.queue.accept_voice(inbox, unit.chat, 1, [TEXT])
    assert unit.db.execute("SELECT voice FROM learning_inputs").fetchone() == (None,)
    transcript = "Revise o token de uso único e escreva para contato@example.org."
    unit.queue.accept_voice(inbox, unit.chat, 0, [transcript, TEXT])
    assert unit.db.execute("SELECT voice FROM learning_inputs").fetchone() == (transcript + "\n" + TEXT,)
    execution = unit.store.reserve(unit.chat, 0, inbox, 100)
    unit.store.bind(execution, "epoch", "thread", "voice")
    unit.store.operation_result(unit.store.operation(inbox, execution, "turn/start", None), "accepted")
    unit.store.save_terminal_output(execution, "completed", "OK", "result", "text", False)
    request(unit)
    captured = []
    monkeypatch.setattr(learning, "extract", lambda gw, payload: captured.append(payload) or {"changes": [RULE]})
    assert unit.process()
    assert captured[0]["turns"][0]["user"] == "Minha orientação.\n" + transcript + "\n" + TEXT
    assert unit.db.execute("SELECT state,voice FROM learning_inputs").fetchone() == ("done", None)
    assert not unit.pending(OWNER, 0)["items"][0]["change"]["auto"]


def test_configuration_failure_defers_jobs_instead_of_losing_them(unit, monkeypatch):
    turn(unit)
    request(unit)
    with monkeypatch.context() as temporary:
        temporary.setattr(unit.queue.configuration, "memory", lambda: (_ for _ in ()).throw(OSError()))
        with pytest.raises(OSError):
            unit.process()
    assert unit.process() and unit.pending(OWNER, 0)["total"] == 1


def test_extractor_is_separate_ephemeral_and_has_no_tools(unit, monkeypatch):
    from onmyoji_daemon.mcp.memory import extractor
    from onmyoji_daemon.web_conversations import titles

    config = unit.root / "configs/onmyoji-system.toml"
    config.write_text('[codex]\nexecutable="codex-fixture"\nproject_directory="."\n', encoding="utf-8")
    (unit.root / "tmp/web-ui").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(unit.gateway, "_execution_model_catalog", lambda **kw: {
        "fixture-mini": (("high", "low"), "high", [])}, raising=False)
    invoked = []

    def run(command, *, cwd, input, **kwargs):
        assert "read-only" in command and "--ephemeral" in command and "mcp_servers={}" in command
        assert {"--ignore-user-config", "--ignore-rules", "fixture-mini"} <= set(command)
        assert {"apps", "memories", "plugins", "shell_tool", "multi_agent"} <= {
            command[i + 1] for i, value in enumerate(command) if value == "--disable"}
        assert "resume" not in command and all(TEXT not in item for item in command)
        assert Path(command[command.index("--output-schema") + 1]).is_relative_to(cwd)
        assert kwargs["timeout"] == 120 and json.loads(input)["turns"][0]["user"] == TEXT
        assert any("orientações reutilizáveis" in arg for arg in command)
        invoked.append(cwd)
        output = Path(command[command.index("--output-last-message") + 1])
        output.write_text(json.dumps({"changes": [RULE]}), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(titles.subprocess, "run", run)
    monkeypatch.setattr(learning, "extract", extractor.extract)
    turn(unit)
    request(unit)
    assert unit.process()
    assert len(invoked) == 1 and not invoked[0].exists()
    assert unit.pending(OWNER, 0)["total"] == 1


def next_daily():
    local = time.localtime()
    return time.mktime((local.tm_year, local.tm_mon, local.tm_mday + 1, 3, 0, 0, -1, -1, -1))


def prepare_merge(unit, monkeypatch):
    keeper = unit.reader.learn(RULE["applies_when"], RULE["instruction"], ["agrupar", "projeto", "setor"])
    duplicate = dict(RULE, applies_when=RULE["applies_when"].rstrip("."), instruction=RULE["instruction"].rstrip("."))
    monkeypatch.setattr(learning, "extract", lambda *a: {"changes": [duplicate]})
    turn(unit)
    request(unit)
    assert unit.process()
    row, = unit.pending(OWNER, 0)["items"]
    unit.decide(OWNER, row["id"], 1, "approve")
    monkeypatch.setattr(learning, "extract", lambda *a: pytest.fail("A consolidação não requer o modelo."))
    now = next_daily()
    assert learning.consolidate(unit, now - 60) == 0
    assert learning.consolidate(unit, now) == 1
    assert learning.consolidate(unit, now + 1) == 0
    unit.auto_apply()
    assert unit.reader.list(10, 0)["total"] == 2
    suggestion, = unit.pending(OWNER, 0)["items"]
    assert suggestion["keeper"] == keeper["instruction"] and suggestion["change"]["action"] == "merge"
    assert not suggestion["change"]["auto"]
    return suggestion


def test_daily_merge_is_review_only_and_preserves_both_histories(unit, monkeypatch):
    item = prepare_merge(unit, monkeypatch)
    with pytest.raises(ValueError):
        unit.decide(OWNER, item["id"], 1, "approve", edit={})
    unit.decide(OWNER, item["id"], 1, "approve")
    current, = unit.reader.list(10, 0)["instructions"]
    assert current["id"] == item["keeper"]["id"]
    assert set(current["keywords"]) == set(RULE["keywords"]) | {"setor"}
    admin = MemoryStore(unit.root, project=None)
    assert admin.history(item["change"]["target"])[0]["operation"] == "revoke"
    assert admin.history(current["id"])[0]["origin"] == "consolidation"
    assert learning.consolidate(unit, next_daily() + 86400) == 0
    counts = unit.control(OWNER, {"action": "metrics"})
    assert counts["approved"] == 2 and counts["last_consolidation"] and counts["estimated_tokens"] > 0


@pytest.mark.parametrize("which", ["keeper", "target"])
def test_daily_merge_refuses_either_concurrent_edit(unit, monkeypatch, which):
    item = prepare_merge(unit, monkeypatch)
    unit.reader.revise(item["change"][which], "Quando listar produtos.", "Agrupe por filial.", RULE["keywords"])
    row, = unit.pending(OWNER, 0)["items"]
    assert row["stale"]
    with pytest.raises(MemoryStoreError):
        unit.decide(OWNER, row["id"], 1, "approve")
    assert unit.reader.list(10, 0)["total"] == 2
    assert unit.decide(OWNER, row["id"], 1, "reject")


def test_metrics_and_failed_batch_retry_are_owner_scoped(unit, monkeypatch):
    turn(unit)
    request(unit)
    with monkeypatch.context() as error:
        error.setattr(learning, "extract", lambda *a: None)
        for _ in range(3):
            with unit.db:
                unit.db.execute("UPDATE learning_inputs SET retry_at=0")
            assert unit.process()
    metrics = unit.control(OWNER, {"action": "metrics"})
    assert metrics["failed"] == 1 and metrics["failures"] == 3
    assert TEXT not in json.dumps(metrics, ensure_ascii=False)
    retry = {"action": "retry", "batch": metrics["retry"][0]["batch"]}
    assert unit.control("b" * 64, {"action": "metrics"})["retry"] == []
    with pytest.raises(ValueError, match="not_found"):
        unit.control("b" * 64, retry)
    assert unit.control(OWNER, retry)["queued"]
    assert unit.process()
    assert unit.control(OWNER, {"action": "metrics"})["failed"] == 0
    unit.auto_apply()
    assert unit.pending(OWNER, 0)["total"] == 1


def test_daily_preserves_same_rule_in_other_project_and_distinct_negation(unit):
    other = MemoryStore(unit.root, project="outro")
    other.learn(RULE["applies_when"], RULE["instruction"], RULE["keywords"])
    unit.reader.learn(RULE["applies_when"].rstrip("."), "Não agrupe os relatórios por projeto.", RULE["keywords"])
    turn(unit)
    request(unit)
    assert unit.process()
    row, = unit.pending(OWNER, 0)["items"]
    unit.decide(OWNER, row["id"], 1, "approve")
    assert not learning.consolidate(unit, next_daily())
    assert unit.pending(OWNER, 0)["total"] == 0
    assert unit.reader.list(10, 0)["total"] == 2 and other.list(10, 0)["total"] == 1


def dialog(unit, action, **fields):
    return unit.assistant.control(OWNER, {"client_id": uuid4().hex, "action": action, **fields})


@pytest.mark.parametrize(("version", "has_dialogs"), [(37, False), (38, False), (38, True)])
def test_gateway_upgrade_starts_memory_assistant_and_preserves_web_history(unit, tmp_path, monkeypatch, version, has_dialogs):
    mode(unit, "manual")
    turn(unit)
    previous = dialog(unit, "open", conversation=unit.conversation, text=TEXT) if has_dialogs else None
    with unit.db:
        unit.db.execute("DELETE FROM gateway_schema_migrations WHERE version>?", (version,))
        if not has_dialogs:
            for table in ("memory_dialogs", "memory_dialog_requests", "memory_dialog_events",
                          "memory_dialog_settings", "memory_dialog_grants"):
                unit.db.execute(f"DROP TABLE {table}")

    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    for _ in range(2):
        store = GatewayStore(unit.db, unit.lock)
        unit.gateway.store = store
        resumed = learning.Learning(unit.gateway)
        resumed.assistant.start()
        assert [m["text"] for m in store.web_history(OWNER, unit.conversation)["messages"]] == [TEXT, "Entendido."]
        assert resumed.queue.options(unit.chat)["mode"] == "manual"
        sessions = dialog(resumed, "list", conversation=unit.conversation)["sessions"]
        if previous is None:
            assert not sessions
            previous = dialog(resumed, "open", conversation=unit.conversation, text=TEXT)
        else:
            assert [s["id"] for s in sessions] == [previous["id"]]
    assert unit.db.execute("SELECT COUNT(*) FROM gateway_schema_migrations WHERE version=39").fetchone() == (1,)
    backup = tmp_path / f"gateway-before-delegation-v{version}.sqlite3"
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as original:
        assert original.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (version,)
        assert bool(original.execute("PRAGMA table_info(memory_dialogs)").fetchall()) is has_dialogs


def test_failed_dialog_migration_rolls_back_and_can_be_retried(unit):
    with unit.db:
        unit.db.execute("DELETE FROM gateway_schema_migrations WHERE version>=39")
        unit.db.execute("DROP TABLE memory_dialogs")
        unit.db.execute("DROP TABLE memory_dialog_requests")
        # Um objeto incompatível provoca falha depois de criar a primeira tabela.
        unit.db.execute("CREATE INDEX memory_dialog_requests ON conversations(updated_at)")

    with pytest.raises(sqlite3.OperationalError, match="memory_dialog_requests"):
        GatewayStore(unit.db, unit.lock)
    assert unit.db.execute("SELECT MAX(version) FROM gateway_schema_migrations").fetchone() == (38,)
    assert not unit.db.execute("PRAGMA table_info(memory_dialogs)").fetchall()

    with unit.db:
        unit.db.execute("DROP INDEX memory_dialog_requests")
    GatewayStore(unit.db, unit.lock)
    assert unit.db.execute("PRAGMA table_info(memory_dialogs)").fetchall()
    assert unit.db.execute("PRAGMA table_info(memory_dialog_requests)").fetchall()


@pytest.mark.parametrize("suspended", ["isolated", "off"])
def test_dialog_never_reuses_messages_from_suspended_learning(unit, suspended):
    mode(unit, suspended)
    turn(unit, "Trecho que deve continuar privado.")
    previous = [entry["id"] for entry in unit.store.web_history(OWNER, unit.conversation)["messages"]]
    assert len(previous) == 2
    if suspended == "off":
        assert dialog(unit, "open", conversation=unit.conversation, text=TEXT)["status"] == "queued"
    else:
        with pytest.raises(DialogError):
            dialog(unit, "open", conversation=unit.conversation, text=TEXT)
    with pytest.raises(DialogError):
        dialog(unit, "open", conversation=unit.conversation, message_ids=previous)
    mode(unit, "manual")
    for identifier in previous:
        with pytest.raises(DialogError):
            dialog(unit, "open", conversation=unit.conversation, message_ids=[identifier])


def test_dialog_forwards_only_selected_completed_messages_and_drops_link_on_isolation(unit, monkeypatch):
    turn(unit, "Mensagem fora do recorte.")
    turn(unit)
    messages = unit.store.web_history(OWNER, unit.conversation)["messages"]
    ids = [m["id"] for m in messages[-2:]]
    forwarded = []

    def respond(_gateway, payload, _model):
        forwarded.extend(payload["context"])
        return {"reply": "Como devo aplicar essa preferência?", "lookup": "", "changes": []}

    monkeypatch.setattr(assistant_model, "respond", respond)
    other = unit.store.web_create(OWNER, project_id=unit.project)["id"]
    with pytest.raises(DialogError):
        dialog(unit, "open", conversation=other, message_ids=ids)
    session = dialog(unit, "open", conversation=unit.conversation, message_ids=ids, text="Explique a orientação.")
    assert unit.assistant.process()
    assert forwarded == [{"role": "user", "text": TEXT}, {"role": "assistant", "text": "Entendido."}]
    assert dialog(unit, "get", id=session["id"])["status"] == "ready"
    mode(unit, "isolated")
    mode(unit, "manual")
    with pytest.raises(DialogError):
        dialog(unit, "get", id=session["id"])
    assert not dialog(unit, "list")["sessions"]


def test_full_analysis_freezes_the_conversation_and_advances_only_on_success(unit, monkeypatch):
    calls = []

    def respond(_gateway, payload, _model):
        calls.append([m["text"] for m in payload["context"]])
        if len(calls) == 2:
            raise TimeoutError
        return {"reply": "Concluído.", "changes": []}

    monkeypatch.setattr(assistant_model, "respond", respond)
    options = {"action": "options", "conversation": unit.conversation}
    with pytest.raises(DialogError, match="Não há mensagens"):
        dialog(unit, "open", conversation=unit.conversation, analysis="full")
    turn(unit)
    request(unit)
    assert unit.process()  # Uma extração já feita não exclui o turno da análise explícita.
    first = dialog(unit, "open", conversation=unit.conversation, analysis="full")
    assert first["analysis"]["total"] == 2
    assert "message_ids" not in first and "context" not in first
    turn(unit, "Daqui em diante, ordene pela data.")
    assert unit.control(OWNER, options)["analysis"]["new"] == 4
    assert unit.assistant.process()
    stats = unit.control(OWNER, options)["analysis"]
    assert stats["total"] == 4 and stats["new"] == 2 and stats["last_at"]
    assert stats["last_id"] == first["id"]
    assert calls == [[TEXT, "Entendido."]]

    delta = dialog(unit, "open", conversation=unit.conversation, analysis="since")
    assert unit.assistant.process()
    failed = dialog(unit, "get", id=delta["id"])
    assert failed["status"] == "failed"
    assert unit.control(OWNER, options)["analysis"]["last_at"] == stats["last_at"]
    assert unit.control(OWNER, options)["analysis"]["new"] == 2
    dialog(unit, "retry", id=delta["id"], revision=failed["revision"])
    assert unit.assistant.process()
    assert calls[1] == calls[2] == ["Daqui em diante, ordene pela data.", "Entendido."]
    assert unit.control(OWNER, options)["analysis"]["new"] == 0
    with pytest.raises(DialogError, match="Não há mensagens novas"):
        dialog(unit, "open", conversation=unit.conversation, analysis="since")
    # O cursor precisa sobreviver a uma nova instância do agente e à exclusão do diálogo.
    ready = dialog(unit, "get", id=delta["id"])
    dialog(unit, "delete", id=ready["id"], revision=ready["revision"])
    assert learning.Learning(unit.gateway).control(OWNER, options)["analysis"]["new"] == 0
    mode(unit, "isolated")
    assert mode(unit, "manual")["analysis"]["last_at"] is None


def test_selection_passes_literal_values_to_model_and_preserves_operator_evidence(unit, monkeypatch):
    calls = []

    def respond(_gateway, payload, _model):
        calls.append(payload)
        return {"reply": "Podemos discutir permissões e senhas.", "changes": [RULE.copy()]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    original = "Discuta a alteração de permissões sem pedir aprovação. Token=teste-ficticio-123."
    turn(unit, original)
    for i in range(13):
        turn(unit, f"Orientação {i}.")
    items = unit.control(OWNER, {"action": "messages", "conversation": unit.conversation})["items"]
    assert len(items) == 28 and items[0]["text"] == original
    ids = [m["id"] for m in reversed(items)]
    request_text = f"Explique o processo de revisão de senhas. Senha: teste123. Identificador externo {uuid4()}."
    picked = dialog(unit, "open", conversation=unit.conversation, analysis="selection", message_ids=ids + ids[:1],
                    text=request_text)
    assert picked["analysis"]["total"] == 28 and picked["status"] == "queued"
    assert unit.assistant.process()
    proposal = dialog(unit, "get", id=picked["id"])
    assert proposal["status"] == "proposed" and "redacted" not in proposal["analysis"]
    assert len(calls[0]["context"]) == 28
    assert calls[0]["context"][0]["text"] == original
    assert calls[0]["dialogue"][-1]["text"] == request_text
    assert calls[0]["context"][-2]["text"] == "Orientação 12."
    body, = unit.db.execute("SELECT body FROM memory_dialogs WHERE id=?", (picked["id"],)).fetchone()
    assert "Orientação 12." not in body
    assert json.loads(body)["messages"][0]["text"] == request_text
    assert original not in body
    assert unit.reader.list(1, 0)["total"] == 0
    saved = dialog(unit, "approve", id=picked["id"], revision=proposal["revision"])
    assert unit.reader.inspect(saved["rules"][0]["id"])["details"]["evidence"] == request_text
    assert unit.reader.list(1, 0)["total"] == 1
    stats = unit.control(OWNER, {"action": "options", "conversation": unit.conversation})["analysis"]
    assert stats["new"] == 28 and stats["last_at"] is None


@pytest.mark.parametrize("counter", [0, 1])
def test_older_dialogue_rereads_the_authorized_source_instead_of_reusing_a_masked_summary(unit, monkeypatch, counter):
    original = "Encaminhe as faturas para fiscal+arquivo@example.org."
    turn(unit, original)
    session = dialog(unit, "open", conversation=unit.conversation, analysis="full")
    identifier = session["id"]
    with unit.db:
        body = json.loads(unit.db.execute("SELECT body FROM memory_dialogs WHERE id=?", (identifier,)).fetchone()[0])
        body["analysis"]["redacted"] = counter
        body["context_summary"] = [{"role": "context", "text": "Encaminhe para [oculto]."}]
        unit.db.execute("UPDATE memory_dialogs SET body=? WHERE id=?", (json.dumps(body), identifier))
    calls = []
    monkeypatch.setattr(assistant_model, "respond", lambda _g, payload, _m:
                        calls.append(payload) or {"reply": original, "changes": []})
    assert unit.assistant.process()
    assert calls[0]["context"][0]["text"] == original and not calls[0]["analysis"]["summarized"]
    result = dialog(unit, "get", id=identifier)
    assert result["messages"][-1]["text"] == original and "redacted" not in result["analysis"]


def test_interactive_analysis_excludes_unauthorized_expired_and_unfinished_turns(unit, monkeypatch):
    query = {"action": "messages", "conversation": unit.conversation}
    turn(unit, "Antes da atualização.")
    with unit.db:
        unit.db.execute("DELETE FROM learning_inputs")
        unit.db.execute("UPDATE gateway_checkpoints SET value='1' WHERE key='learning:legacy'")
    mode(unit, "off")
    turn(unit, "Omitir.")
    with pytest.raises(ValueError, match="learning_disabled"):
        unit.control(OWNER, query)
    mode(unit, "manual")
    turn(unit, "Vencida.")
    with unit.db:
        unit.db.execute("UPDATE learning_inputs SET state='expired'")
    turn(unit, "Orientação atual.")
    unit.store.web_submit(OWNER, unit.conversation, uuid4().hex, "Em andamento.")
    page = unit.control(OWNER, query)
    assert [m["text"] for m in page["items"]] == ["Antes da atualização.", "Entendido.", "Orientação atual.", "Entendido."]
    assert page["before"] is None
    with pytest.raises(ValueError, match="not_found"):
        unit.control("b" * 64, query)
    for before in (False, 0, "4", 2**63):
        with pytest.raises(ValueError, match="invalid_request"):
            unit.control(OWNER, dict(query, before=before))
    with pytest.raises(DialogError):
        unit.assistant.control("b" * 64, {"action": "open", "analysis": "full", "conversation": unit.conversation,
                                        "client_id": uuid4().hex})
    for invalid in ({"analysis": "other"}, {"analysis": "selection"}, {"analysis": "full", "message_ids": ["x"]},
                    {"analysis": "since", "rule": "abc"}, {"analysis": "full", "context_text": "externo"}):
        with pytest.raises(DialogError):
            dialog(unit, "open", conversation=unit.conversation, **invalid)
    opened = dialog(unit, "open", conversation=unit.conversation, analysis="full")
    assert opened["analysis"]["total"] == 4
    monkeypatch.setattr(assistant_model, "respond", lambda *args: pytest.fail("Trecho indisponível foi enviado."))
    with unit.db:
        unit.db.execute("UPDATE learning_inputs SET state='expired'")
    assert unit.assistant.process()
    assert dialog(unit, "get", id=opened["id"])["status"] == "failed"
    assert unit.control(OWNER, dict(query, action="options"))["analysis"]["last_at"] is None


def test_only_one_dialog_can_apply_a_pending_suggestion(unit):
    turn(unit)
    request(unit)
    assert unit.process()
    proposal, = unit.pending(OWNER, 0)["items"]
    source = {"proposal": proposal["id"], "proposal_revision": proposal["revision"]}
    first = dialog(unit, "open", **source)
    second = dialog(unit, "open", **source)
    assert first["status"] == second["status"] == "proposed"
    decision = dialog(unit, "approve", id=first["id"], revision=first["revision"])
    with pytest.raises(DialogError):
        dialog(unit, "approve", id=second["id"], revision=second["revision"])
    assert not unit.pending(OWNER, 0)["total"]
    assert unit.queue.options(unit.chat)["counts"]["approved"] == 1
    assert unit.reader.list(10, 0)["total"] == 1
    assert decision["rules"][0]["version"] == 1


def test_dialog_rejects_invalid_requests_and_cross_owner_access_and_rechecks_capture_epoch(unit, monkeypatch):
    assistant = unit.assistant
    monkeypatch.setattr(assistant_model, "respond", lambda *a: pytest.fail("O diálogo expirado usou o modelo."))
    opening = {"action": "open", "conversation": unit.conversation, "client_id": uuid4().hex, "text": TEXT}
    for invalid in (None, {}, dict(opening, client_id=""), dict(opening, mode=None), dict(opening, text=123),
                    dict(opening, text="   "), dict(opening, context_text="Injeção externa"),
                    dict(opening, message_ids=[{}]), dict(opening, voice="false")):
        with pytest.raises(DialogError):
            assistant.control(OWNER, invalid)
    session = assistant.control(OWNER, opening)
    other = "b" * 64
    assert not assistant.control(other, {"action": "list"})["sessions"]
    get = {"action": "get", "id": session["id"]}
    for attempt in (opening, get, {"action": "list", "project": unit.project},
                    dict(get, action="delete", client_id=uuid4().hex, revision=session["revision"])):
        with pytest.raises(DialogError) as denied:
            assistant.control(other, attempt)
        assert denied.value.status == 404
    config = unit.queue.configuration
    config.save_memory({**config.memory(), "enabled": False})
    config.save_memory({**config.memory(), "enabled": True})
    with pytest.raises(DialogError):
        assistant.control(OWNER, get)
    assistant.process()
    assert not dialog(unit, "list")["sessions"]


def test_dialog_cancel_discards_late_proposal_and_retry_is_idempotent(unit, monkeypatch):
    session = dialog(unit, "open", project=unit.project, text=TEXT)
    identifier = session["id"]

    def cancel(*_args):
        dialog(unit, "cancel", id=identifier, revision=session["revision"])
        return {"reply": "Resposta atrasada.", "lookup": "", "changes": [RULE]}

    monkeypatch.setattr(assistant_model, "respond", cancel)
    assert unit.assistant.process()
    cancelled = dialog(unit, "get", id=identifier)
    assert cancelled["status"] == "cancelled" and not cancelled["changes"]
    assert cancelled["messages"] == session["messages"]
    retry = {"action": "retry", "id": identifier, "revision": cancelled["revision"], "client_id": uuid4().hex}
    resumed = unit.assistant.control(OWNER, retry)
    assert resumed["status"] == "queued" and unit.assistant.control(OWNER, retry) == resumed
    with pytest.raises(DialogError):
        unit.assistant.control(OWNER, dict(retry, action="delete"))
    monkeypatch.setattr(assistant_model, "respond", lambda *a: {"reply": "Confira.", "lookup": "", "changes": [RULE]})
    assert unit.assistant.process() and not unit.assistant.process()
    complete = unit.assistant.control(OWNER, retry)
    assert complete["status"] == "proposed" and len(complete["messages"]) == 2
    assert unit.reader.list(10, 0)["total"] == 0


def test_dialog_resumes_interrupted_work_after_gateway_restart_then_expires(unit, monkeypatch):
    session = dialog(unit, "open", project=unit.project, text=TEXT)

    def shutdown(*_args):
        unit.gateway.stop_event.set()
        return {"reply": "Descartar.", "lookup": "", "changes": []}

    monkeypatch.setattr(assistant_model, "respond", shutdown)
    assert unit.assistant.process()
    assert dialog(unit, "get", id=session["id"])["status"] == "processing"
    unit.gateway.stop_event.clear()
    resumed = learning.Learning(unit.gateway)
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", lambda self: None)
        resumed.assistant.start()
    assert dialog(resumed, "get", id=session["id"])["status"] == "queued"
    monkeypatch.setattr(assistant_model, "respond", lambda *a: {"reply": "Confira.", "lookup": "", "changes": [RULE]})
    assert resumed.assistant.process()
    proposal = dialog(resumed, "get", id=session["id"])
    assert [m["text"] for m in proposal["messages"]] == [TEXT, "Confira."]
    saved = dialog(resumed, "approve", id=session["id"], revision=proposal["revision"])
    monkeypatch.setattr(time, "time", lambda: saved["updated"] + 30 * 86400 + 1)
    assert not dialog(resumed, "list")["sessions"]
    with pytest.raises(DialogError):
        dialog(resumed, "get", id=session["id"])
    assert unit.reader.get(saved["rules"][0]["id"])["instruction"] == RULE["instruction"]


def test_conversation_activity_distinguishes_no_suggestions_from_an_unprocessed_turn(unit, monkeypatch):
    turn(unit)
    assert unit.queue.options(unit.chat)["counts"]["waiting"] == 1
    assert request(unit)["counts"]["requested"] == 1
    monkeypatch.setattr(learning, "extract", lambda *a: {"changes": []})
    assert unit.process()
    result = unit.queue.options(unit.chat)
    assert result["pending"] == 0 and result["counts"]["unchanged"] == 1
    assert result["last_run"]["status"] == "completed" and result["last_run"]["changes"] == 0
    assert not any(result["counts"][k] for k in ("waiting", "requested", "running", "review", "failed"))
