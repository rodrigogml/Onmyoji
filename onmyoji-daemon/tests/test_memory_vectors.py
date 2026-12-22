"""Camada vetorial com CPU e rede substituídas, usando o SQLite real."""
from __future__ import annotations

from io import BytesIO
import hashlib
import json
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from onmyoji_daemon.mcp import runtime
from onmyoji_daemon.mcp.configuration import McpConfiguration, McpConfigurationError, MemoryConfigurationConflict
from onmyoji_daemon.mcp.memory import vector_runtime, vectors
from onmyoji_daemon.mcp.memory.service import MemoryError, MemoryService
from onmyoji_daemon.mcp.memory.store import MemoryStore
from onmyoji_daemon.mcp.memory.tools import MemoryToolRegistry
from onmyoji_daemon.mcp.memory.web import dispatch


RULE = ("Quando preparar relatórios de gastos.", "Confira as despesas do período.", ["gastos", "despesas", "meses"])
OTHER = ("Quando atualizar a agenda de reuniões.", "Consulte os horários disponíveis.", ["agenda", "horário", "reunião"])


class Model:
    def __init__(self):
        self.inputs = []

    def encode(self, text):
        self.inputs.append(text)
        axis = int(any(word in text for word in ("gastos", "custos")))
        return struct.pack("<384f", axis, 1 - axis, *([0] * 382))

    def attach(self, db):
        db.create_function("vec_distance_cosine", 2, lambda a, b: int(a != b))


@pytest.fixture
def hybrid(tmp_path, monkeypatch):
    model = Model()
    monkeypatch.setattr(vectors, "encoder", lambda root: model)
    config = McpConfiguration(tmp_path)
    config.save_memory({"schema_version": 1, "enabled": True, "max_results": 4, "hybrid": True})
    return model


def test_lexical_does_not_load_or_create_vectors_and_intent_is_bounded(tmp_path, monkeypatch):
    store = MemoryStore(tmp_path)
    item = store.learn(*RULE)["instruction"]
    monkeypatch.setattr(vectors, "encoder", lambda *a: pytest.fail("modelo desativado"))
    assert store.search("custos", 3, intent="gastos") == {"instructions": [], "count": 0}
    assert store.search("gastos", 3)["instructions"] == [item]
    with store.transaction() as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='instruction_vectors'").fetchone()
    for intent in (42, "a", " " * 12, "x" * 241):
        with pytest.raises(MemoryError, match="intent"):
            MemoryService(tmp_path).invoke("search_instructions", {"query": "gastos", "intent": intent})


def test_hybrid_uses_intent_for_semantics_and_keyword_for_fts(tmp_path, hybrid):
    store = MemoryStore(tmp_path)
    store.learn(*OTHER)
    expected = store.learn(*RULE)["instruction"]
    registry = MemoryToolRegistry(McpConfiguration(tmp_path))
    result = registry.call("memory.search_instructions", {"query": "balanço", "intent": "Rever custos", "limit": 1})
    assert result == {"instructions": [expected], "count": 1, "retrieval": "hybrid"}
    assert hybrid.inputs[0] == "query: Rever custos"
    assert sum(v.startswith("passage: ") for v in hybrid.inputs) == 2
    assert store.search("custos", 2)["count"] == 2
    assert hybrid.inputs[-1] == "query: custos" and len(hybrid.inputs) == 4
    assert store.search_page("custos", 3, 0)["total"] == 0
    with pytest.raises(MemoryError, match="termo"):
        MemoryService(tmp_path).invoke("search_instructions", {"query": "!!!", "intent": "ação"})
    assert len(hybrid.inputs) == 4


def test_rrf_retains_lexical_tail_and_breaks_ties_deterministically():
    assert vectors.combine(list("abcdefg"), list("xcdfe"), 10) == list("cdeaxbfg")
    assert vectors.combine(["x"], ["y"], 1) == ["x"]
    assert vectors.combine([], list("abcdefg"), 50) == list("abcde")


def test_both_rankings_exclude_other_projects_superseded_and_revoked_rules(tmp_path, hybrid):
    admin = MemoryStore(tmp_path, project=None)
    global_item = admin.learn(*RULE)["instruction"]
    project_item = admin.learn(RULE[0], "Siga a tabela de gastos do projeto.", RULE[2], scope="A")
    for n in range(8):
        admin.learn(RULE[0] + str(n), RULE[1], RULE[2], scope="B")
    assert vectors.rebuild(admin, hybrid) == 10
    scoped = MemoryStore(tmp_path, project="A")
    for term in ("gastos", "custos"):
        assert scoped.search(term, 20)["instructions"] == [project_item["instruction"]]
        assert MemoryStore(tmp_path).search(term, 20)["instructions"] == [global_item]
    admin.revoke(project_item["instruction"]["id"], expected_revision=project_item["revision"])
    assert vectors.status(admin)["indexed"] == 9
    assert scoped.search("custos", 20)["instructions"] == [global_item]
    with pytest.raises(vector_runtime.VectorError):
        vectors.rebuild(scoped, hybrid)


def test_vector_invalidation_restore_and_deletion_are_transactional(tmp_path, hybrid):
    admin = MemoryStore(tmp_path, project=None)
    identifier = admin.learn(*RULE)["instruction"]["id"]
    assert vectors.refresh(admin) == 1
    assert vectors.refresh(admin) == 0
    admin.revise(identifier, *OTHER, scope="P")
    assert vectors.status(admin)["indexed"] == 0
    assert MemoryStore(tmp_path).search("gastos", 5)["instructions"] == []
    assert vectors.refresh(admin) == 1
    changed = admin.revoke(identifier, expected_revision=admin.inspect(identifier)["revision"])
    assert vectors.status(admin)["active"] == vectors.status(admin)["indexed"] == 0
    admin.restore(identifier, 1, expected_revision=changed["revision"])
    assert vectors.refresh(admin) == 1
    with admin.transaction() as db:
        assert db.execute("SELECT version FROM instruction_vectors").fetchone()[0] == 4
    admin.delete(identifier)
    with admin.transaction() as db:
        assert not db.execute("SELECT * FROM instruction_vectors").fetchall()


def test_index_generation_observes_concurrent_revision_and_rebuild_failure(tmp_path, hybrid, monkeypatch):
    admin = MemoryStore(tmp_path, project=None)
    identifier = admin.learn(*RULE)["instruction"]["id"]
    encode = hybrid.encode

    def concurrent(text):
        admin.revise(identifier, *OTHER)
        return encode(text)

    monkeypatch.setattr(hybrid, "encode", concurrent)
    assert vectors.refresh(admin) == 0
    assert vectors.status(admin)["indexed"] == 0
    monkeypatch.setattr(hybrid, "encode", encode)
    vectors.rebuild(admin, hybrid)
    monkeypatch.setattr(hybrid, "encode", lambda text: b"invalid")
    with pytest.raises(sqlite3.IntegrityError):
        vectors.rebuild(admin, hybrid)
    assert vectors.status(admin)["indexed"] == 1


def test_rebuild_preserves_newer_concurrently_published_vectors(tmp_path, hybrid, monkeypatch):
    admin = MemoryStore(tmp_path, project=None)
    item = admin.learn(*RULE)["instruction"]
    vectors.refresh(admin)
    encode = hybrid.encode

    def concurrent(text):
        admin.revise(item["id"], *OTHER)
        assert vectors.refresh(admin, Model()) == 1
        return encode(text)

    monkeypatch.setattr(hybrid, "encode", concurrent)
    assert vectors.rebuild(admin, hybrid) == 0
    with admin.transaction() as db:
        assert db.execute("SELECT version FROM instruction_vectors").fetchone()[0] == 2


def test_fallback_keeps_scope_and_fts_if_model_or_extension_fails(tmp_path, hybrid, monkeypatch):
    admin = MemoryStore(tmp_path, project=None)
    item = admin.learn(*RULE)["instruction"]
    admin.learn(*RULE, scope="other")

    def unavailable(*args):
        raise OSError("detalhe privado")

    expected = {"count": 1, "instructions": [item], "retrieval": "lexical_fallback"}
    monkeypatch.setattr(hybrid, "attach", unavailable)
    assert MemoryStore(tmp_path).search("gastos", 4) == expected
    monkeypatch.setattr(vectors, "encoder", unavailable)
    assert MemoryStore(tmp_path).search("gastos", 4) == expected


def test_panel_defaults_installation_and_concurrent_revision(tmp_path, monkeypatch):
    config = McpConfiguration(tmp_path)
    initial = dispatch(config, "status", {})
    assert initial["hybrid"] is False
    assert dispatch(config, "vectors", {}) == {"installed": False, "indexed": 0, "active": 0}
    assert not MemoryStore(tmp_path).path.exists()
    for value in ("true", 1, True):
        with pytest.raises(McpConfigurationError):
            dispatch(config, "save", {**initial, "hybrid": value})
    monkeypatch.setattr(vector_runtime, "installed", lambda root: root)
    new = dispatch(config, "save", {**initial, "hybrid": True})
    assert new["revision"] != initial["revision"] and not new["enabled"]
    with pytest.raises(MemoryConfigurationConflict):
        dispatch(config, "save", {**initial, "max_results": 9})
    saved = dispatch(config, "save", {"enabled": True, "max_results": 3, "revision": new["revision"]})
    assert saved["hybrid"] is True
    monkeypatch.setattr(vector_runtime, "installed", lambda root: None)
    assert dispatch(config, "save", {**saved, "hybrid": False})["hybrid"] is False


def test_private_installer_probes_before_publishing_and_preserves_previous_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "mcp_runtime_python", lambda root: Path(sys.executable))
    payload = b"modelo"
    contents = {"model.onnx": ("model", len(payload), hashlib.sha256(payload).hexdigest())}
    monkeypatch.setattr(vector_runtime, "FILES", contents)
    launches = []

    class Response(BytesIO):
        def geturl(self):
            return "https://example.test/model"

    def execute(command, **kwargs):
        launches.append(command)
        assert Path(kwargs["cwd"]).is_relative_to(tmp_path / "tmp")
        if "--target" in command:
            folder = Path(command[command.index("--target") + 1])
            extension = vector_runtime._extension(folder.parent)
            extension.parent.mkdir(parents=True)
            extension.touch()
        elif len(launches) > 2:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(vector_runtime.subprocess, "run", execute)
    monkeypatch.setattr(vector_runtime, "urlopen", lambda *a, **kw: Response(payload))
    vector_runtime.install(tmp_path, lambda msg: None)
    previous = vector_runtime.installed(tmp_path)
    assert previous.parent == tmp_path / "state" / "mcp" / "memory" / "encoder"
    assert not (tmp_path / "configs").exists()
    assert "-I" in launches[1] and "--only-binary=:all:" in launches[0]
    with pytest.raises(subprocess.CalledProcessError):
        vector_runtime.install(tmp_path, lambda msg: None)
    assert vector_runtime.installed(tmp_path) == previous
    for data in (b"curto", b"errado", b"excessivo"):
        monkeypatch.setattr(vector_runtime, "urlopen", lambda *a, **kw: Response(data))
        with pytest.raises(vector_runtime.VectorError):
            vector_runtime.install(tmp_path, lambda msg: None)
        assert vector_runtime.installed(tmp_path) == previous
    marker = previous.parent / "installed.json"
    marker.write_text(json.dumps({"model": vector_runtime.MODEL, "release": "../fora"}))
    assert vector_runtime.installed(tmp_path) is None
    assert not list((tmp_path / "tmp" / "memory-install").iterdir())
