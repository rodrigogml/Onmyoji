"""Catálogo de modelos anunciado pelo App Server do Codex."""
from __future__ import annotations

import re
import time
from collections.abc import Callable

from .codex_app_server import CodexProtocolError


def valid_service_tier(value: object) -> bool:
    """Valida o identificador de velocidade aceito na configuração da instância."""
    return isinstance(value, str) and (not value or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", value) is not None)


def service_tiers_for_model(model: dict[str, object]) -> list[dict[str, str]]:
    """Projeta as velocidades anunciadas, além da opção padrão da interface."""
    values = model.get("serviceTiers")
    if not isinstance(values, list):
        return []
    tiers = {}
    for entry in values:
        if not isinstance(entry, dict):
            continue
        identifier, name = entry.get("id"), entry.get("name")
        if valid_service_tier(identifier) and identifier not in ("", "default"):
            label = name.strip() if isinstance(name, str) and 0 < len(name.strip()) <= 80 and name.isprintable() else identifier
            tiers.setdefault(identifier, {"id": identifier, "label": label})
    return list(tiers.values())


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
