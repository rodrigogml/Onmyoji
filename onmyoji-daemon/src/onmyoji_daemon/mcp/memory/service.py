"""Contrato funcional da memória de instruções do MCP."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .store import MemoryStore, MemoryStoreError


class MemoryError(ValueError):
    """Erro sanitizado da memória de instruções."""


class MemoryService:
    """Executa operações globais ou vinculadas ao projeto da sessão."""

    def __init__(self, root: Path, *, max_results: int = 50, project: str = ""):
        self.store = MemoryStore(root, project=project or "")
        self.max_results = max_results

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, object]:
        try:
            if operation == "search_instructions":
                limit = arguments.get("limit", self.max_results)
                if type(limit) is not int or not 1 <= limit <= 50:
                    raise MemoryError("limit deve estar entre 1 e 50.")
                return self.store.search(arguments.get("query"), limit, intent=arguments.get("intent"))
            if operation == "get_instruction":
                item = self.store.inspect(arguments.get("id"))
                return item if self.store.project is None else {"instruction": item["instruction"]}
            if operation == "list_instructions":
                limit, offset = arguments.get("limit", 20), arguments.get("offset", 0)
                if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 2**31:
                    raise MemoryError("Paginação inválida.")
                return self.store.list(limit, offset)
            raise MemoryError("A memória do agente é somente leitura.")
        except MemoryStoreError as error:
            raise MemoryError(str(error)) from error


class MemoryAdministration(MemoryService):
    """Serviço local do operador, sem registro de ferramentas MCP."""

    def __init__(self, root: Path, *, max_results: int = 50):
        self.store = MemoryStore(root, project=None)
        self.max_results = max_results

    def invoke(
        self, operation: str, arguments: dict[str, Any], *, expected_revision: str | None = None,
    ) -> dict[str, object]:
        if operation not in ("learn_instruction", "revise_instruction", "delete_instruction"):
            return super().invoke(operation, arguments)
        if arguments.get("confirm") is not True:
            raise MemoryError("A operação administrativa exige confirm=true.")
        try:
            if operation == "delete_instruction":
                return self.store.delete(arguments.get("id"), expected_revision=expected_revision)
            fields = arguments.get("applies_when"), arguments.get("instruction"), arguments.get("keywords")
            if operation == "learn_instruction":
                return self.store.learn(*fields)
            return self.store.revise(arguments.get("id"), *fields, expected_revision=expected_revision)
        except MemoryStoreError as error:
            raise MemoryError(str(error)) from error
