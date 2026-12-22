"""Migração da memória real em uma instância inteiramente descartável."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

import pytest

from onmyoji_daemon import state_layout
from onmyoji_daemon.mcp.memory import schema
from onmyoji_daemon.mcp.memory.store import MemoryStore, MemoryStoreError


RULE = ("Quando editar a agenda da equipe.", "Confira os horários de Brasília.", ["agenda", "reunião", "equipe"])


def legacy(path: Path, *, bad=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE instructions (
            id TEXT PRIMARY KEY, applies_when TEXT NOT NULL, instruction TEXT NOT NULL,
            keywords_json TEXT NOT NULL, applies_when_normalized TEXT NOT NULL UNIQUE)""")
        db.execute(schema.FTS)
        db.execute("INSERT INTO instructions VALUES (?,?,?,?,?)",
                   ("original", RULE[0], RULE[1], "{" if bad else json.dumps(RULE[2]), RULE[0].casefold()))


@pytest.mark.parametrize("in_configs", [False, True])
def test_upgrade_keeps_rule_and_index_and_can_restore_original(tmp_path, in_configs):
    root = tmp_path
    state_layout.migrate(root)
    path = schema.database_path(root)
    legacy(root / "configs/mcp/memory/instructions.sqlite3" if in_configs else path)
    admin = MemoryStore(root, project=None) if not in_configs else None
    if admin:
        with pytest.raises(state_layout.StateLayoutError):
            admin.list(10, 0)
    state_layout.migrate_installation(root)
    admin = MemoryStore(root, project=None)
    saved = admin.inspect("original")
    assert saved["instruction"] == dict(id="original", applies_when=RULE[0], instruction=RULE[1], keywords=RULE[2])
    assert saved["details"]["origin"] == "legacy"
    assert saved["details"]["created_at"] is None
    assert MemoryStore(root).search("reuniao", 1)["instructions"] == [saved["instruction"]]
    assert not (root / "configs/mcp/memory").exists()
    assert state_layout.migrate_installation(root) == []
    assert len(admin.history("original")) == 1
    backup, = path.parent.glob("instructions-before-*.sqlite3")
    with closing(sqlite3.connect(backup)) as copy, closing(sqlite3.connect(":memory:")) as restored:
        copy.backup(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 0
        assert restored.execute("SELECT id, instruction FROM instructions").fetchone() == ("original", RULE[1])


def test_upgrade_sees_uncheckpointed_wal_on_current_layout(tmp_path):
    state_layout.migrate(tmp_path)
    path = schema.database_path(tmp_path)
    legacy(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("UPDATE instructions SET instruction='Leia a agenda atualizada.'")
        db.commit()
        backup = schema.migrate_memory(tmp_path, active=False)
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("SELECT instruction FROM instructions").fetchone()[0] == "Leia a agenda atualizada."
    assert MemoryStore(tmp_path).get("original")["instruction"] == "Leia a agenda atualizada."


def test_upgrade_refuses_active_daemon_even_on_current_layout(tmp_path):
    state_layout.migrate(tmp_path)
    path = schema.database_path(tmp_path)
    legacy(path)
    lock = state_layout.daemon_runtime_path(tmp_path) / "supervisor.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"root": str(tmp_path.resolve()), "pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(state_layout.StateLayoutError, match="Pare o daemon"):
        state_layout.migrate_installation(tmp_path)
    assert not list(path.parent.glob("instructions-before-*"))


def test_malformed_legacy_data_rolls_back_without_overwriting_backups(tmp_path):
    path = schema.database_path(tmp_path)
    legacy(path, bad=True)
    old = path.with_name("instructions-before-v1-old.sqlite3")
    old.write_bytes(b"anterior")
    with pytest.raises(state_layout.StateLayoutError):
        state_layout.migrate_installation(tmp_path)
    assert old.read_bytes() == b"anterior"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert db.execute("SELECT keywords_json FROM instructions").fetchone()[0] == "{"
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='instruction_history'").fetchone()
        db.execute("UPDATE instructions SET keywords_json=?", (json.dumps(RULE[2]),))
        db.commit()
    state_layout.migrate_installation(tmp_path)
    assert MemoryStore(tmp_path).get("original")["keywords"] == RULE[2]


def test_future_schema_is_never_replaced(tmp_path):
    path = schema.database_path(tmp_path)
    legacy(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version=777")
    with pytest.raises(state_layout.StateLayoutError):
        state_layout.migrate_installation(tmp_path)
    with pytest.raises(state_layout.StateLayoutError):
        MemoryStore(tmp_path).list(1, 0)


def test_scope_precedence_before_limit_list_total_and_direct_id(tmp_path):
    base = MemoryStore(tmp_path)
    alpha = MemoryStore(tmp_path, project="alpha")
    beta = MemoryStore(tmp_path, project="beta")
    shared = base.learn(*RULE)["instruction"]
    scoped = alpha.learn(RULE[0], "Use o fuso de Manaus.", RULE[2])["instruction"]
    assert alpha.search("agenda", 1)["instructions"] == [scoped]
    assert alpha.list(10, 0)["total"] == 1
    assert beta.list(10, 0)["instructions"] == [shared]
    assert beta.search("Manaus", 10)["count"] == 0
    for store, identifier in [(alpha, shared["id"]), (beta, scoped["id"]), (base, scoped["id"])]:
        with pytest.raises(MemoryStoreError, match="não encontrada"):
            store.get(identifier)
    with pytest.raises(MemoryStoreError, match="Escopo"):
        beta.revise(shared["id"], *RULE)
    assert MemoryStore(tmp_path, project=None).list(10, 0)["total"] == 2


def test_revoke_restore_preserves_identity_but_invalidates_previous_revision(tmp_path):
    admin = MemoryStore(tmp_path, project=None)
    created = admin.learn(*RULE)
    identifier = created["instruction"]["id"]
    disabled = admin.revoke(identifier, expected_revision=created["revision"])
    reader = MemoryStore(tmp_path)
    assert not reader.search("agenda", 10)["count"] and not reader.list(10, 0)["total"]
    with pytest.raises(MemoryStoreError, match="Já existe"):
        reader.learn(*RULE)
    restored = admin.restore(identifier, 1, expected_revision=disabled["revision"])
    assert restored["revision"] != created["revision"]
    assert reader.get(identifier) == created["instruction"]
    with pytest.raises(MemoryStoreError, match="mudou"):
        admin.delete(identifier, expected_revision=created["revision"])
    assert [r["operation"] for r in admin.history(identifier)] == ["restore", "revoke", "create"]
    admin.delete(identifier, expected_revision=restored["revision"])
    with admin.transaction() as db:
        assert not db.execute("SELECT * FROM instruction_history").fetchall()
