"""Disponibilidade do serviço local que recebe as provas e os retornos OAuth da Web UI."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPSConnection
from pathlib import Path
import ssl

from ..registry import CALLBACKS_HTTPS_PORT
from ..rpc import RpcError, call
from ..state_layout import service_tls_path
from .exception import PublicHostError
from .oauth import callback_status


DAEMON_UNAVAILABLE = "Não foi possível consultar o daemon da instância. Confira se ele está em execução e atualizado."
START_FAILED = "O serviço Callbacks falhou ao iniciar. Confira a porta HTTPS local e o registro de Callbacks no daemon."
TLS_FAILED = "O serviço Callbacks não respondeu por HTTPS local. Confira a porta e o certificado da instância."


@dataclass(frozen=True)
class CallbackReadiness:
    """Estado público para o operador, sem caminhos, credenciais ou saída dos processos."""

    running: bool = False
    origin: str | None = None
    message: str = ""
    can_start: bool = False


def callback_connection(root: Path, port: int, *, timeout: float) -> HTTPSConnection:
    """Usa o mesmo destino local e a mesma CA da instância no diagnóstico e no encaminhamento."""
    context = ssl.create_default_context(cafile=service_tls_path(root, "callbacks") / "ca.pem")
    return HTTPSConnection("127.0.0.1", port, context=context, timeout=timeout)


def _service(root: Path, action: str) -> dict:
    from ..supervisor import endpoint

    try:
        result = call(*endpoint(root), action, {"service": "callbacks"}, timeout=18 if action == "start" else 2)
    except (OSError, ValueError, RpcError) as error:
        raise PublicHostError("daemon_unavailable", DAEMON_UNAVAILABLE) from error
    if not isinstance(result, dict) or result.get("name") != "callbacks":
        raise PublicHostError("daemon_unavailable", DAEMON_UNAVAILABLE)
    return result


def callback_readiness(root: Path) -> CallbackReadiness:
    """Verifica o HTTPS local antes da prova, mesmo sem uma origem pública já validada."""
    running, origin = callback_status(root)
    if running:
        try:
            with closing(callback_connection(root, CALLBACKS_HTTPS_PORT, timeout=2)) as connection:
                connection.connect()
        except (OSError, ValueError):
            return CallbackReadiness(message=TLS_FAILED)
        return CallbackReadiness(True, origin)
    try:
        service = _service(root, "status")
    except PublicHostError as error:
        return CallbackReadiness(message=str(error))
    state = service.get("state")
    if state == "failed":
        return CallbackReadiness(message=START_FAILED, can_start=True)
    if state == "stopped":
        reason = "parado" if service.get("enabled") else "desabilitado"
        return CallbackReadiness(message=f"O serviço Callbacks está {reason}. Inicie-o antes de validar a rota.", can_start=True)
    return CallbackReadiness(message="O serviço Callbacks ainda não está pronto. Aguarde e atualize a página.")


def enable_callbacks(root: Path, confirm: bool) -> None:
    """Habilita a retomada e confirma que o listener iniciou antes de liberar a validação."""
    if confirm is not True:
        raise PublicHostError("confirmation_required", "Confirme a habilitação do serviço Callbacks.")
    if _service(root, "enable").get("enabled") is not True:
        raise PublicHostError("callbacks_unavailable", "O daemon não confirmou a habilitação de Callbacks.")
    if _service(root, "start").get("state") != "running":
        raise PublicHostError("callbacks_unavailable", START_FAILED)
    require_callbacks(root)


def require_callbacks(root: Path) -> None:
    readiness = callback_readiness(root)
    if not readiness.running:
        raise PublicHostError("callbacks_unavailable", readiness.message)
