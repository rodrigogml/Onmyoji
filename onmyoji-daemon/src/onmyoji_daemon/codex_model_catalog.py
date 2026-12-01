"""Catálogo de modelos anunciado pelo App Server do Codex."""
from __future__ import annotations

import time
from collections.abc import Callable

from .codex_app_server import CodexProtocolError


def model_identifier(model: dict[str, object]) -> str:
    """Retorna a referência que o Codex aceita nas solicitações de execução."""
    for field in ("model", "id"):
        value = model.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def reasoning_efforts_for_model(model: dict[str, object]) -> list[str]:
    """Preserva os esforços distintos e a ordem anunciada para este modelo."""
    values = model.get("supportedReasoningEfforts")
    if not isinstance(values, list):
        return []
    efforts: list[str] = []
    for entry in values:
        effort = entry.get("reasoningEffort") if isinstance(entry, dict) else None
        if isinstance(effort, str) and effort.strip():
            efforts.append(effort.strip())
    return list(dict.fromkeys(efforts))


def preferred_reasoning_effort(model: dict[str, object]) -> str:
    """Retorna a opção padrão anunciada ou a primeira opção compatível disponível."""
    effort = model.get("defaultReasoningEffort")
    values = reasoning_efforts_for_model(model)
    if isinstance(effort, str) and effort.strip() in values:
        return effort.strip()
    return values[0] if values else ""


def fetch_models(request: Callable[..., dict[str, object]], *, timeout: float) -> list[dict[str, object]]:
    """Percorre todas as páginas visíveis dentro de um prazo único.

    Uma página ou cursor inválido gera CodexProtocolError para impedir a
    publicação de um catálogo parcial.
    """
    deadline = time.monotonic() + timeout
    params: dict[str, object] = {"limit": 100, "includeHidden": False}
    cursors: set[str] = set()
    models: dict[str, dict[str, object]] = {}
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CodexProtocolError("O catálogo de modelos não pôde ser concluído no prazo.")
        response = request("model/list", dict(params), timeout=remaining)
        data = response.get("data") if isinstance(response, dict) else None
        if not isinstance(data, list):
            raise CodexProtocolError("O Codex não retornou uma lista de modelos válida.")
        for entry in data:
            if isinstance(entry, dict) and entry.get("hidden") is not True:
                identifier = model_identifier(entry)
                if identifier:
                    models.setdefault(identifier, entry)
        cursor = response.get("nextCursor")
        if cursor is None or cursor == "":
            return list(models.values())
        if not isinstance(cursor, str) or cursor in cursors:
            raise CodexProtocolError("O Codex não retornou um cursor de catálogo válido.")
        cursors.add(cursor)
        params["cursor"] = cursor
