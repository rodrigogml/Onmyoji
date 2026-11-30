"""Operações verificadas sobre uma thread pertencente ao CODEX_HOME da instância."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .codex_app_server import CodexProtocolError


def _read_thread(client: Any, thread: str, home: Path) -> tuple[bool, bool] | None:
    try:
        result = client.request("thread/read", {"threadId": thread, "includeTurns": False}, timeout=5)
    except CodexProtocolError as error:
        detail = str(error).removeprefix("Codex App Server recusou thread/read: ").casefold()
        target = thread.casefold()
        if (error.definitive_rejection and error.rpc_code == -32600 and detail in {
            f"thread not loaded: {target}", f"thread not found: {target}",
        }):
            return None
        raise
    entry = result.get("thread") if isinstance(result, dict) else None
    if not isinstance(entry, dict) or entry.get("id") != thread or not isinstance(entry.get("path"), str):
        raise CodexProtocolError("O App Server não confirmou a identidade ou o caminho do contexto.")
    path = Path(entry["path"])
    try:
        relative = path.resolve().relative_to(home.resolve())
    except (OSError, RuntimeError, ValueError) as error:
        raise CodexProtocolError("O contexto não pertence ao CODEX_HOME da instância.") from error
    if not path.is_absolute() or len(relative.parts) < 2 or relative.parts[0].casefold() not in {"sessions", "archived_sessions"}:
        raise CodexProtocolError("O contexto não pertence ao armazenamento de threads da instância.")
    status = entry.get("status")
    state = status.get("type") if isinstance(status, dict) else None
    if state not in {"idle", "notLoaded", "active", "systemError"}:
        raise CodexProtocolError("O App Server não confirmou o estado de execução do contexto.")
    return relative.parts[0].casefold() == "archived_sessions", state == "active"


def apply_thread_lifecycle(client: Any, action: str, thread: str, *, home: Path) -> bool:
    """Retorna verdadeiro quando o App Server confirma a ausência da thread.

    Verifica a identidade, pasta e inatividade antes da mutação. Se faltar a
    confirmação, consulta o estado real em vez de repetir a ação às cegas.
    """
    if action not in {"archive", "unarchive", "delete"}:
        raise ValueError("Operação de ciclo de vida inválida.")
    try:
        before = _read_thread(client, thread, home)
    except (OSError, CodexProtocolError) as error:
        raise CodexProtocolError("Não foi possível verificar o contexto antes da operação.", kind="not_sent") from error
    if before is None:
        return True
    archived, active = before
    if active:
        raise CodexProtocolError("O contexto Codex ainda tem atividade.", kind="not_sent")
    if action != "delete" and archived == (action == "archive"):
        return False
    try:
        response = client.request(f"thread/{action}", {"threadId": thread}, timeout=12)
        if not isinstance(response, dict):
            raise CodexProtocolError("O App Server não confirmou a operação.")
        if action == "unarchive":
            entry = response.get("thread")
            if not isinstance(entry, dict) or entry.get("id") != thread:
                raise CodexProtocolError("O App Server não confirmou a identidade do contexto restaurado.")
    except CodexProtocolError as error:
        if error.kind == "not_sent" or error.rpc_code == -32601:
            raise
        try:
            after = _read_thread(client, thread, home)
        except (OSError, CodexProtocolError):
            raise error from None
        if after is None:
            return True
        if action != "delete" and after[0] == (action == "archive"):
            return False
        raise
    return False
