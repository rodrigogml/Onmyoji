"""Configuração de eventos do monitor no RPC autenticado do daemon."""
from __future__ import annotations

import json
from pathlib import Path
import re
import tomllib

from ..rpc import RpcError, call


EXECUTION_FIELDS = ("model", "reasoning_effort", "service_tier")
RESTRICTED_TURN = "restricted"
FULL_TURN = "full"
WEB_CHANNELS = {"web_new", "web_existing"}
WEB_NOTIFICATION_THREAD = "email-notification:web-input-v6"


def monitor_rpc(root: Path, method: str, payload: dict):
    """Usa o endpoint autenticado da instância que agendou a checagem."""
    from ..supervisor import endpoint

    return call(*endpoint(root), f"notification.monitor-{method}", payload, timeout=35)


def web_recipient(root: Path) -> dict[str, str]:
    """Identifica a conta autorizada pelo painel sem retornar credenciais."""
    from ..web_conversations.service import CONFIGURATION

    try:
        state = json.loads((root / "configs" / "web-ui" / "admin-auth.json").read_text(encoding="utf-8"))
        channel = tomllib.loads((root / CONFIGURATION).read_text(encoding="utf-8"))
        if (channel.get("enabled") is True and state.get("version") == 1
                and re.fullmatch(r"[a-f0-9]{64}", state["id"]) and isinstance(state.get("username"), str)):
            return {"id": state["id"], "username": state["username"]}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    raise RpcError("Habilite as conversas Web e configure a conta administrativa.", "destination_unavailable")
