"""Exercita os contratos administrativos adicionais da memória."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Barrier

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration, MemoryConfigurationConflict
from onmyoji_daemon.mcp.memory.store import MemoryStore, MemoryStoreError
from onmyoji_daemon.mcp.memory.web import dispatch
from onmyoji_daemon.state_layout import telegram_state_path


def test_configuration_revision_prevents_overwrite_by_a_stale_form(tmp_path):
    config = McpConfiguration(tmp_path)
    initial = dispatch(config, "status", {})
    assert initial["enabled"] is False
    saved = dispatch(config, "save", {**initial, "enabled": True, "max_results": 6})
    assert config.memory()["max_results"] == 6
    assert saved["revision"] != initial["revision"]
    with pytest.raises(MemoryConfigurationConflict):
        dispatch(config, "save", {**initial, "max_results": 25})
    assert dispatch(config, "status", {}) == saved


def test_disabled_mcp_has_complete_paginated_administrative_search(tmp_path):
    config = McpConfiguration(tmp_path)
    store = MemoryStore(tmp_path)
    for number in range(52):
        store.learn(
            f"Quando revisar a agenda {number:02d} durante a reunião.",
            "Confira os compromissos da semana antes da reunião.",
            ["agenda", "revisão semanal", "reunião"],
        )
    assert not config.memory_tool_available()
    assert dispatch(config, "list", {})["total"] == 52
    pages = [dispatch(config, "list", {"query": "REUNIAO inexistente", "offset": offset}) for offset in (0, 20, 40)]
    assert [page["count"] for page in pages] == [20, 20, 12]
    assert {page["total"] for page in pages} == {52}
    assert len({item["id"] for page in pages for item in page["instructions"]}) == 52
    assert store.search("REUNIAO inexistente", 50)["count"] == 50
    with pytest.raises(MemoryStoreError) as error:
        dispatch(config, "list", {"query": "!"})
    assert error.value.code == "invalid_query"


def test_admin_revise_and_delete_check_revision_inside_the_write_transaction(tmp_path):
    config = McpConfiguration(tmp_path)
    store = MemoryStore(tmp_path)
    saved = store.learn(
        "Quando revisar a agenda semanal.", "Confira os compromissos da semana.", ["agenda, semana", "revisão", "prazo"],
    )["instruction"]
    identifier = saved["id"]
    current = dispatch(config, "get", {"id": identifier})
    form = {**current["instruction"], "revision": current["revision"]}
    ready = Barrier(2, timeout=10)

    def edit(text):
        ready.wait()
        try:
            return dispatch(config, "revise", {**form, "instruction": text})
        except MemoryStoreError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(edit, ["Consulte o calendário de trabalho.", "Consulte os compromissos extraordinários."]))
    assert results.count("stale_revision") == 1
    revised = dispatch(config, "get", {"id": identifier})
    assert revised in results
    assert revised["instruction"]["keywords"] == saved["keywords"]
    assert store.search("consulte", 10)["instructions"] == [revised["instruction"]]
    with pytest.raises(MemoryStoreError) as error:
        dispatch(config, "delete", {"id": identifier, "revision": current["revision"]})
    assert error.value.code == "stale_revision"
    assert dispatch(config, "delete", {"id": identifier, "revision": revised["revision"]})["deleted"]
    assert dispatch(config, "list", {"query": "consulte"})["total"] == 0


def test_create_scope_revoke_history_and_restore_from_administration(tmp_path):
    config = McpConfiguration(tmp_path)
    form = {"applies_when": "Quando listar os recibos.", "instruction": "Agrupe os recibos por tipo.",
            "keywords": ["recibo", "tipo", "agrupar"], "scope": "cedro"}
    with pytest.raises(MemoryStoreError) as error:
        dispatch(config, "create", form)
    assert error.value.code == "invalid_scope"
    path = telegram_state_path(tmp_path) / "gateway.sqlite3"
    assert not path.exists()
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as gateway, gateway:
        gateway.execute("CREATE TABLE web_projects (id TEXT PRIMARY KEY, name TEXT)")
        gateway.execute("INSERT INTO web_projects VALUES ('cedro','Cedro')")
    item = dispatch(config, "create", form)
    identifier = item["instruction"]["id"]
    assert dispatch(config, "list", {})["projects"] == {"cedro": "Cedro"}
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 0
    for i in range(10):
        item = dispatch(config, "revise", {**form, "scope": "", "instruction": f"Agrupe os recibos da lista {i}.",
                                         "id": identifier, "revision": item["revision"]})
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 1
    old = {"id": identifier, "revision": item["revision"]}
    disabled = dispatch(config, "revoke", old)
    assert not disabled["details"]["active"] and MemoryStore(tmp_path).list(10, 0)["total"] == 0
    with pytest.raises(MemoryStoreError) as conflict:
        dispatch(config, "restore", {**old, "version": 1})
    assert conflict.value.code == "stale_revision"
    identity = {"id": identifier, "revision": disabled["revision"]}
    assert dispatch(config, "history", identity)["more"]
    tail = dispatch(config, "history", {**identity, "offset": 10})
    assert [row["version"] for row in tail["versions"]] == [2, 1] and not tail["more"]
    restored = dispatch(config, "restore", {**identity, "version": 1})
    assert restored["details"]["version"] == 13 and restored["details"]["scope"] == "cedro"
    assert MemoryStore(tmp_path, project="cedro").get(identifier) == item["instruction"] | {"instruction": form["instruction"]}
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 0
