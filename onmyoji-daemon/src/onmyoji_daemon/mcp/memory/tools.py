"""Publicação das operações de memória como ferramentas MCP."""
from __future__ import annotations

import os
from typing import Any

from ..configuration import McpConfiguration
from .service import MemoryService


class MemoryToolRegistry:
    """Expõe a memória somente quando seu único estado estiver habilitado."""

    def __init__(self, configuration: McpConfiguration): self.configuration = configuration

    def definitions(self) -> list[dict[str, Any]]:
        if not self.configuration.memory_tool_available(): return []
        identity = {"id": {"type": "string", "minLength": 1, "maxLength": 100}}
        return [
            {
                "name": "memory.search_instructions",
                "description": ("Consulte antes de decidir, agir ou perguntar ao usuário ou a terceiros. "
                                "Leia workflows.read com id=memory-decision para montar consultas, "
                                "reformular buscas e avaliar condições."),
                "input_schema": {"type": "object", "properties": {
                    "query": {"type": "string", "minLength": 2, "maxLength": 500,
                              "description": "Poucos termos distintivos do assunto. A busca textual combina-os por OU."},
                    "intent": {"type": "string", "minLength": 2, "maxLength": 240,
                               "description": "Resumo curto da ação e dos dados relevantes para a busca semântica local."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 50},
                }, "required": ["query"], "additionalProperties": False},
            },
            {"name": "memory.get_instruction", "description": "Obtém uma instrução específica pelo identificador retornado pela busca ou listagem.", "input_schema": {"type": "object", "properties": identity, "required": ["id"], "additionalProperties": False}},
            {"name": "memory.list_instructions", "description": "Lista instruções vigentes para inspeção ou manutenção; não substitui a busca contextual antes de agir.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}, "offset": {"type": "integer", "minimum": 0, "default": 0}}, "additionalProperties": False}},
        ]

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, object]:
        if not self.configuration.memory_tool_available() or name not in {d["name"] for d in self.definitions()}:
            raise ValueError("Tool de memória indisponível.")
        if "ONMYOJI_MEMORY_SESSION" in os.environ:
            from .session import remote_call

            return remote_call(name, arguments)
        return MemoryService(self.configuration.root, max_results=self.configuration.memory()["max_results"]).invoke(name.removeprefix("memory."), arguments)
