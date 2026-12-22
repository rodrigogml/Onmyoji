"""Fronteira administrativa do MCP Memória entre PHP e Python."""

from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys

import pytest

from onmyoji_daemon.mcp.memory.service import MemoryAdministration
from tests.test_web_conversations_http import panel, request
from tests.web_admin_http import csrf_from, create_admin, new_browser, sign_in


ROOT = Path(__file__).resolve().parents[1]
MEMORY_API = "/?section=mcp-memory&api=memory"


@contextmanager
def memory_panel(tmp_path, monkeypatch, *, tls_context=None):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon/src", tmp_path / "onmyoji-daemon/src",
                    ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        '[python]\nmode = "global"\nexecutable = ' + json.dumps(Path(sys.executable).as_posix()) + "\n",
        encoding="utf-8",
    )
    with panel(php, tmp_path, monkeypatch, tls_context=tls_context) as (base, server):
        yield base, server, MemoryAdministration(tmp_path)


def test_memory_admin_configuration_and_method_boundary(tmp_path, monkeypatch):
    with memory_panel(tmp_path, monkeypatch) as (base, server, _):
        browser, _ = new_browser()
        assert request(browser, base, MEMORY_API, {"action": "status"})[0] == 401
        csrf = csrf_from(sign_in(browser, base, server=server))
        assert request(browser, base, MEMORY_API, method="GET")[0] == 405
        status, reply = request(browser, base, MEMORY_API, {"action": "status", "csrf": "invalid"})
        assert status == 403 and reply["code"] == "invalid_csrf"

        status, reply = request(browser, base, MEMORY_API, {"action": "status", "csrf": csrf})
        assert status == 200 and reply["ok"]
        original = reply["data"]
        assert original["enabled"] is False and original["max_results"] == 50 and not original["hybrid"]
        status, reply = request(browser, base, MEMORY_API, {"action": "vectors", "csrf": csrf})
        assert status == 200 and reply["data"] == {"installed": False, "indexed": 0, "active": 0}
        form = {"action": "save", "csrf": csrf, "enabled": True, "revision": original["revision"]}
        assert request(browser, base, MEMORY_API, {**form, "max_results": 51})[0] == 422
        assert request(browser, base, MEMORY_API, {**form, "hybrid": True, "max_results": 12})[0] == 422
        status, reply = request(browser, base, MEMORY_API, {**form, "max_results": 12})
        assert status == 200 and reply["data"]["enabled"] is True and reply["data"]["max_results"] == 12
        status, reply = request(browser, base, MEMORY_API, {**form, "max_results": 14})
        assert status == 409 and reply["code"] == "stale_revision"


def test_memory_admin_search_and_mutation_while_module_is_disabled(tmp_path, monkeypatch):
    with memory_panel(tmp_path, monkeypatch) as (base, server, memory):
        example = {
            "applies_when": "Quando revisar operações pendentes",
            "instruction": "Consulte o responsável antes de alterar o cadastro.",
            "keywords": ["operações", "cadastro", "responsável, titular"],
        }
        seed = memory.invoke("learn_instruction", {**example, "confirm": True})["instruction"]
        browser, _ = new_browser()
        csrf = csrf_from(sign_in(browser, base, server=server))

        def operation(action, **fields):
            return request(browser, base, MEMORY_API, {"action": action, "csrf": csrf, **fields})

        status, reply = operation("list", query="OPERACOES", offset=0)
        assert status == 200 and reply["data"]["total"] == 1
        assert reply["data"]["instructions"] == [seed]
        status, reply = operation("get", id=seed["id"])
        assert status == 200 and reply["data"]["instruction"] == seed
        revision = reply["data"]["revision"]
        edited = {**example, "instruction": "Consulte o responsável e registre a decisão."}
        status, reply = operation("revise", id=seed["id"], revision=revision, **edited)
        assert status == 200 and reply["data"]["instruction"] == {"id": seed["id"], **edited}
        new_revision = reply["data"]["revision"]
        assert new_revision != revision
        assert operation("delete", id=seed["id"], revision=revision)[0] == 409
        assert operation("delete", id=seed["id"], revision=new_revision)[0] == 200
        assert operation("get", id=seed["id"])[0] == 404
        assert operation("list", query="OPERACOES", offset=0)[1]["data"]["total"] == 0
