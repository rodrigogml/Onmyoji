"""Operações privadas do painel administrativo de memória."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys

from ..configuration import McpConfiguration, McpConfigurationError, MemoryConfigurationConflict, memory_configuration_revision
from ..reconciliation import McpReconciliationError
from .store import MemoryStore, MemoryStoreError, instruction_revision


FIELDS = {
    "status": set(),
    "save": {"enabled", "max_results", "revision"},
    "list": {"query", "offset"},
    "get": {"id"},
    "revise": {"id", "revision", "applies_when", "instruction", "keywords"},
    "delete": {"id", "revision"},
}
PAGE_SIZE = 20


def _configuration(document: dict) -> dict:
    return {
        "enabled": document["enabled"], "max_results": document["max_results"],
        "revision": memory_configuration_revision(document),
    }


def _instruction(instruction: dict) -> dict:
    return {"instruction": instruction, "revision": instruction_revision(instruction)}


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    """Executa uma operação autorizada pelo portal, mesmo com o MCP desativado."""
    if action not in FIELDS or not isinstance(form, dict) or form.keys() - FIELDS[action]:
        raise MemoryStoreError("Operação de memória inválida.", code="invalid_form")
    revision = form.get("revision")
    if action in {"save", "revise", "delete"} and (
        not isinstance(revision, str) or re.fullmatch(r"[a-f0-9]{64}", revision) is None
    ):
        raise MemoryStoreError("Reabra os dados antes de continuar.", code="invalid_form")

    if action == "status":
        document = config.memory()
        config.validate_memory(document)
        return _configuration(document)
    if action == "save":
        document = {"schema_version": 1, "enabled": form.get("enabled"), "max_results": form.get("max_results")}
        config.save_memory(document, expected_revision=revision)
        return _configuration(document)

    store = MemoryStore(config.root)
    if action == "list":
        query, offset = form.get("query", ""), form.get("offset", 0)
        if not isinstance(query, str) or len(query) > 500:
            raise MemoryStoreError("Use até 500 caracteres na busca.", code="invalid_query")
        if type(offset) is not int or not 0 <= offset <= (1 << 63) - 1:
            raise MemoryStoreError("Página inválida.", code="invalid_form")
        return store.search_page(query, PAGE_SIZE, offset) if query.strip() else store.list(PAGE_SIZE, offset)

    identifier = form.get("id")
    if action == "get":
        return _instruction(store.get(identifier))
    if action == "revise":
        result = store.revise(
            identifier, form.get("applies_when"), form.get("instruction"), form.get("keywords"),
            expected_revision=revision,
        )
        return _instruction(result["instruction"])
    return store.delete(identifier, expected_revision=revision)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=FIELDS)
    args = parser.parse_args()
    reads_configuration = args.action in {"status", "save"}
    try:
        result = {"ok": True, "data": dispatch(McpConfiguration(args.home), args.action, json.load(sys.stdin))}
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
