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

from onmyoji_daemon.mcp.memory import learning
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


def turn(unit, text=TEXT, *, telegram=False, state="completed"):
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
    store.save_terminal_output(execution, state, "Entendido.", "result", "text", False)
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


def test_only_successful_turns_and_no_secret_leaves_gateway(unit, monkeypatch):
    turn(unit, "Nunca registre o erro.", state="interrupted")
    turn(unit, "Minha senha é uma informação secreta.")
    assert unit.queue.options(unit.chat)["pending"] == 1
    request(unit)
    monkeypatch.setattr(learning, "extract", lambda *a: pytest.fail("O conteúdo sigiloso saiu do Gateway"))
    assert unit.process()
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
    unit.queue.accept_voice(inbox, unit.chat, 0, ["Minha senha de uso único."])
    assert unit.db.execute("SELECT voice FROM learning_inputs").fetchone() == (None,)
    unit.queue.accept_voice(inbox, unit.chat, 0, [TEXT])
    execution = unit.store.reserve(unit.chat, 0, inbox, 100)
    unit.store.bind(execution, "epoch", "thread", "voice")
    unit.store.operation_result(unit.store.operation(inbox, execution, "turn/start", None), "accepted")
    unit.store.save_terminal_output(execution, "completed", "OK", "result", "text", False)
    request(unit)
    captured = []
    monkeypatch.setattr(learning, "extract", lambda gw, payload: captured.append(payload) or {"changes": [RULE]})
    assert unit.process()
    assert captured[0]["turns"][0]["user"].endswith(TEXT)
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
