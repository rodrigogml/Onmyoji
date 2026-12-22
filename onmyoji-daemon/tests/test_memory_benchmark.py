"""Busca em português sobre tarefas sintéticas. O ensaio com modelo real é opcional."""
import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

import pytest

from onmyoji_daemon.mcp import runtime
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.memory import vector_runtime, vectors
from onmyoji_daemon.mcp.memory.service import MemoryService
from onmyoji_daemon.mcp.memory.store import MemoryStore


DATA = Path(__file__).parent / "fixtures" / "memory_retrieval.json"


@pytest.fixture
def sample(tmp_path):
    data = json.loads(DATA.read_text(encoding="utf-8"))
    admin = MemoryStore(tmp_path, project=None)
    labels = {admin.learn(*fields)["instruction"]["id"]: n for n, fields in enumerate(data["rules"], 1)}
    assert len(labels) == 20 and len(data["cases"]) == 50
    return admin, labels, data["cases"]


def measure(sample, *, hybrid):
    admin, labels, cases = sample
    reader = MemoryService(admin.root)
    hits = {"direta": 0, "livre": 0, "fora": 0}
    latencies = []
    for group, target, terms, intent in cases:
        start = perf_counter()
        result = reader.invoke("search_instructions", {"query": terms, "intent": intent, "limit": 3})
        latencies.append((perf_counter() - start) * 1000)
        assert result.get("retrieval") == ("hybrid" if hybrid else None)
        found = [labels[entry["id"]] for entry in result["instructions"]]
        assert len(set(found)) == len(found) <= 3
        # Contar candidatos nos negativos explicita a falta de um limiar de aplicabilidade.
        hits[group] += int(target in found if target else bool(found))
    print("Híbrida" if hybrid else "Textual", hits, "mediana (ms)", round(median(latencies), 2))
    return hits


def test_portuguese_lexical_sample(sample):
    scores = measure(sample, hybrid=False)
    assert scores["direta"] == 20 and scores["livre"] >= 17


@pytest.mark.skipif(os.environ.get("ONMYOJI_TEST_VECTORS") != "1", reason="Requer download explícito do modelo local")
def test_local_vector_install_and_retrieval(tmp_path, sample, monkeypatch):
    monkeypatch.setattr(runtime, "mcp_runtime_python", lambda root: Path(sys.executable))
    vector_runtime.install(tmp_path, print)
    model = vector_runtime.encoder(tmp_path)
    admin = sample[0]
    assert vectors.rebuild(admin, model) == 20
    assert vectors.status(admin) == {"active": 20, "indexed": 20, "installed": True}
    with admin.transaction() as db:
        model.attach(db)
        assert db.execute("SELECT vec_version()").fetchone()[0]
        assert len(model.encode("query: exemplo")) == 384 * 4
    lexical = measure(sample, hybrid=False)
    McpConfiguration(tmp_path).save_memory({"schema_version": 1, "enabled": True, "max_results": 3, "hybrid": True})
    scores = measure(sample, hybrid=True)
    assert scores["direta"] == 20 and scores["livre"] >= 19
    assert scores["livre"] >= lexical["livre"]
