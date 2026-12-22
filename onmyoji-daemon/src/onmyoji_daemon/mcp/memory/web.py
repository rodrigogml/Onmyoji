"""Operações privadas do painel administrativo de memória."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys

from ...state_layout import StateLayoutError, telegram_state_path
from ..configuration import McpConfiguration, McpConfigurationError, MemoryConfigurationConflict, memory_configuration_revision
from ..reconciliation import McpReconciliationError
from .store import MemoryStore, MemoryStoreError


FIELDS = {
    "status": set(),
    "save": {"enabled", "max_results", "revision", "hybrid"},
    "vectors": set(),
    "list": {"query", "offset"},
    "get": {"id"},
    "create": {"applies_when", "instruction", "keywords", "scope"},
    "revise": {"id", "revision", "applies_when", "instruction", "keywords", "scope"},
    "history": {"id", "revision", "offset"},
    "restore": {"id", "revision", "version"},
    "revoke": {"id", "revision"},
    "delete": {"id", "revision"},
}
PAGE_SIZE = 20


def _configuration(document: dict) -> dict:
    return {
        "enabled": document["enabled"], "max_results": document["max_results"],
        "revision": memory_configuration_revision(document), "hybrid": document.get("hybrid", False),
    }


def projects(root):
    """Consulta o catálogo local só para o painel administrativo. O Gateway pode estar parado."""
    path = telegram_state_path(root.resolve()) / "gateway.sqlite3"
    if not path.is_file() or path.resolve() != path:
        return {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as gateway:
            return dict(gateway.execute("SELECT id,name FROM web_projects ORDER BY name,id"))
    except sqlite3.Error:
        return {}


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    """Executa uma operação autorizada pelo portal, mesmo com o MCP desativado."""
    if action not in FIELDS or not isinstance(form, dict) or form.keys() - FIELDS[action]:
        raise MemoryStoreError("Operação de memória inválida.", code="invalid_form")
    revision = form.get("revision")
    if "revision" in FIELDS[action] and (
        not isinstance(revision, str) or re.fullmatch(r"[a-f0-9]{64}", revision) is None
    ):
        raise MemoryStoreError("Reabra os dados antes de continuar.", code="invalid_form")

    if action == "status":
        document = config.memory()
        config.validate_memory(document)
        return _configuration(document)
    if action == "save":
        document = {"schema_version": 1, "enabled": form.get("enabled"), "max_results": form.get("max_results")}
        if "hybrid" in form:
            document["hybrid"] = form["hybrid"]
            if form["hybrid"] is True and not config.memory().get("hybrid"):
                from .vector_runtime import installed

                if not installed(config.root):
                    raise McpConfigurationError("Abra MCP → Memória → Configurações no painel Web e prepare a busca híbrida.")
        config.save_memory(document, expected_revision=revision)
        return _configuration(document)

    store = MemoryStore(config.root, project=None)
    if action == "vectors":
        from .schema import inspect_memory
        from .vectors import status

        snapshot = inspect_memory(config.root)
        if snapshot.pending:
            raise StateLayoutError("O catálogo exige migração.")
        if snapshot.kind == "empty":
            from .vector_runtime import installed

            return {"installed": bool(installed(config.root)), "active": 0, "indexed": 0}
        return status(store)
    if action == "list":
        query, offset = form.get("query", ""), form.get("offset", 0)
        if not isinstance(query, str) or len(query) > 500:
            raise MemoryStoreError("Use até 500 caracteres na busca.", code="invalid_query")
        if type(offset) is not int or not 0 <= offset <= (1 << 63) - 1:
            raise MemoryStoreError("Página inválida.", code="invalid_form")
        page = store.search_page(query, PAGE_SIZE, offset) if query.strip() else store.list(PAGE_SIZE, offset)
        return {**page, "projects": projects(config.root)}

    if action in ("create", "revise") and "scope" in form:
        if MemoryStore.scope(form["scope"]) and form["scope"] not in projects(config.root):
            raise MemoryStoreError("Projeto indisponível. Atualize o catálogo.", code="invalid_scope")
    if action == "create":
        result = store.learn(form.get("applies_when"), form.get("instruction"), form.get("keywords"),
                             scope=form.get("scope", ""))
        if not result["created"]:
            raise MemoryStoreError("Essa instrução já existe no catálogo.", code="duplicate_condition")
        return result

    identifier = store._text(form.get("id"), "id", 1, 100)
    if action == "history":
        offset = form.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= 2**31:
            raise MemoryStoreError("Página inválida.", code="invalid_form")
        versions = store.history(identifier, limit=11, offset=offset, expected_revision=revision)
        return {"versions": versions[:10], "more": len(versions) > 10}
    if action == "revoke":
        return store.revoke(identifier, expected_revision=revision)
    if action == "restore":
        return store.restore(identifier, form.get("version"), expected_revision=revision)
    if action == "get":
        return store.inspect(identifier)
    if action == "revise":
        result = store.revise(
            identifier, form.get("applies_when"), form.get("instruction"), form.get("keywords"),
            expected_revision=revision, scope=form.get("scope"),
        )
        result.pop("revised")
        return result
    return store.delete(identifier, expected_revision=revision)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=FIELDS)
    args = parser.parse_args()
    reads_configuration = args.action in {"status", "save"}
    try:
        result = {"ok": True, "data": dispatch(McpConfiguration(args.home), args.action, json.load(sys.stdin))}
    except StateLayoutError:
        result = {"ok": False, "error": {"code": "migration_required",
                  "message": "Confira a migração da memória no painel Web em MCP → Memória."}}
    except (MemoryStoreError, MemoryConfigurationConflict, McpConfigurationError) as error:
        if isinstance(error, MemoryStoreError):
            code = error.code
        else:
            code = "stale_revision" if isinstance(error, MemoryConfigurationConflict) else "invalid_config"
        message = {
            "invalid_applies_when": "Informe uma condição de 10 a 500 caracteres.",
            "invalid_instruction": "Informe uma instrução de 10 a 2.000 caracteres.",
        }.get(code, str(error))
        result = {"ok": False, "error": {"code": code, "message": message}}
    except (OSError, sqlite3.Error, McpReconciliationError, ValueError, TypeError, KeyError):
        code, message = (
            ("config_unavailable", "Não foi possível acessar ou gravar as configurações da memória.")
            if reads_configuration
            else ("storage_unavailable", "Não foi possível acessar ou gravar as memórias.")
        )
        result = {"ok": False, "error": {"code": code, "message": message}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
