"""Cliente autenticado do OAuth remoto para integrações MCP."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..rpc import call


def invoke_oauth(root: Path, action: str, params: dict[str, Any]) -> Any:
    """Envia a operação ao daemon e sinaliza falhas de acesso com ValueError."""
    from ..supervisor import endpoint

    try:
        host, port, token = endpoint(root)
        timeout = 10 if action == "callback-url" else 200
        return call(host, port, token, "callbacks.oauth." + action, params, timeout=timeout)
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError("Serviço de Callbacks indisponível ou recusou a operação.") from error
