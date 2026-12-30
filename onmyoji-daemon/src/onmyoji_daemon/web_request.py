"""Diagnóstico das rotas de conversa sem registrar caminhos ou conteúdo privados."""

from datetime import datetime, timezone
import json
import re


_HISTORY = re.compile(r"/api/conversations/[a-zA-Z0-9_-]{16,64}/messages")


def conversation_operation(method: str, target: str) -> str | None:
    path, _, query = target.partition("?")
    if path == "/api/conversations/options" and method == "GET" and query in {"", "refresh=1"}:
        return "models"
    if path == "/api/conversations":
        return {"GET": "catalog", "POST": "create"}.get(method)
    if _HISTORY.fullmatch(path) and "goal=1" not in query.split("&"):
        return {"GET": "history", "POST": "submit"}.get(method)
    return None


def log_web_request(layer: str, request_id: str, operation: str, status: int, elapsed_ms: int,
                    *, reason: str = "", timings: str = "") -> None:
    if status < 500 and elapsed_ms < 1000 and not reason:
        return
    record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "layer": layer,
              "request_id": request_id, "operation": operation, "status": status, "duration_ms": elapsed_ms}
    if reason:
        record["reason"] = reason
    if timings:
        record["timings"] = timings
    try:
        print("web_request " + json.dumps(record, separators=(",", ":")), flush=True)
    except OSError:
        pass
