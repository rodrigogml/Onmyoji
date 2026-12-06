"""Operações compartilhadas pela seleção do cloudflared."""
from __future__ import annotations

import hashlib
from typing import Any

from ..rpc import RpcError
from .exception import TunnelError


def active_binary_revision(settings: dict[str, Any], executable: str) -> str:
    """Vincula a confirmação da atualização à seleção e ao caminho resolvido."""
    if not executable:
        return ""
    configured = str(settings.get("cloudflared_executable") or "cloudflared")
    return hashlib.sha256(f"{configured}\0{executable}".encode()).hexdigest()


def require_active_binary_revision(settings: dict[str, Any], executable: str, revision: str) -> str:
    """Retorna a seleção confirmada ou lança stale_binary_selection se tiver mudado."""
    if not executable or active_binary_revision(settings, executable) != revision:
        raise TunnelError("stale_binary_selection", "O executável selecionado mudou. Atualize a página antes de confirmar novamente.")
    return executable


def release_catalog_executable(executable: str, release) -> None:
    """Pausa usuários do arquivo no catálogo ou confirma que seu serviço está parado."""
    try:
        result = release({"executable": executable, "confirm": True})
        if not isinstance(result, dict) or result.get("released") is not True:
            raise ValueError("release-executable")
    except (RpcError, TunnelError, OSError, TypeError, ValueError) as error:
        if isinstance(error, RpcError) and error.code in {"service_not_registered", "service_unavailable"}:
            return
        raise TunnelError("executable_in_use", "Não foi possível liberar o executável nos conectores do catálogo. Tente novamente.") from error
