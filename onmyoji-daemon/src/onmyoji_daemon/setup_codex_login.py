"""Autorização do Codex por dispositivo durante a instalação local."""
from __future__ import annotations

import queue
import re
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from .codex_app_server import CodexAppServer, CodexProtocolError
from .codex_execution import APP_SERVER_ARGUMENTS
from .mcp.reconciliation import McpReconciliationError
from .setup_initial import codex_setup_directory, codex_setup_environment, validate_codex_login

LOGIN_TIMEOUT_SECONDS = 600
LOGIN_COMPLETED = "account/login/completed"
TRANSPORT_LOST = "transport/lost"


class CodexLoginError(RuntimeError):
    """Uma falha pública do login, sem conteúdo das respostas do Codex."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def device_login_challenge(response: dict[str, object]) -> tuple[str, str]:
    """Valida o endereço e o código que podem ser mostrados ao operador."""
    url, code = response.get("verificationUrl"), response.get("userCode")
    if (
        response.get("type") != "chatgptDeviceCode"
        or not isinstance(url, str)
        or len(url) > 2048
        or re.search(r"[\x00-\x20\x7f\\]", url)
        or not isinstance(code, str)
        or not re.fullmatch(r"[A-Za-z0-9-]{4,32}", code)
    ):
        raise ValueError("Desafio de dispositivo inválido.")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() not in {"auth.openai.com", "auth.openai.com:443"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Origem do desafio de dispositivo inválida.")
    return url, code


def _completion(
    events: queue.Queue[tuple[str, object, bool, object]], epoch: str, login_id: str, timeout: float,
) -> bool | None:
    deadline = time.monotonic() + timeout
    for _ in range(events.maxsize):
        try:
            method, event_login_id, success, event_epoch = events.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            return None
        if event_epoch != epoch:
            continue
        if method == TRANSPORT_LOST:
            raise CodexLoginError("codex_login_failed", "O processo do Codex encerrou antes de confirmar a autorização.")
        if event_login_id == login_id:
            return success
    return None


def _remaining(deadline: float, cancelled: Callable[[], bool]) -> float:
    if cancelled():
        raise CodexLoginError("login_cancelled", "A autorização do Codex foi interrompida.")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CodexLoginError("login_expired", "O tempo para autorizar o Codex terminou. Inicie um novo login.")
    return remaining


def login_codex(
    root: Path, executable: str, report: Callable[[dict[str, str]], None], cancelled: Callable[[], bool],
) -> None:
    """Confirma o login no CODEX_HOME da instância ou relata uma falha sanitizada.

    O chamador fixa o executável descoberto e controla a duração do processo
    externo. Somente o desafio necessário à autorização é publicado em report.
    """
    root = root.resolve()
    deadline = time.monotonic() + LOGIN_TIMEOUT_SECONDS
    _remaining(deadline, cancelled)
    events: queue.Queue[tuple[str, object, bool, object]] = queue.Queue(maxsize=32)

    def event(method: str, params: dict[str, object], context: dict[str, object]) -> None:
        if method in {LOGIN_COMPLETED, TRANSPORT_LOST}:
            events.put_nowait((method, params.get("loginId"), params.get("success") is True, context.get("process_epoch")))

    def launch() -> tuple[list[str], Path, dict[str, str]]:
        return [executable, *APP_SERVER_ARGUMENTS], codex_setup_directory(root), codex_setup_environment(root)

    client = CodexAppServer(
        SimpleNamespace(root=root), launch=launch, event_workers=1,
        notification_methods=frozenset({LOGIN_COMPLETED}),
    )
    client.event_handler = event
    login_id, epoch, settled = "", "", False
    try:
        client.start()
        epoch = client.process_epoch
        if not epoch:
            raise CodexLoginError("codex_login_unavailable", "O App Server do Codex não está disponível para autorização.")
        response = client.request(
            "account/login/start", {"type": "chatgptDeviceCode"},
            timeout=min(30, _remaining(deadline, cancelled)), process_epoch=epoch,
        )
        received_id = response.get("loginId")
        if not isinstance(received_id, str) or not received_id or len(received_id) > 256:
            raise ValueError("Identificador de login inválido.")
        login_id = received_id
        url, code = device_login_challenge(response)
        client.wait_events(epoch, timeout=0.25)
        completed = _completion(events, epoch, login_id, 0)
        if completed is None:
            _remaining(deadline, cancelled)
            report({
                "status": "awaiting_authorization",
                "message": "Abra o endereço da OpenAI e informe o código para autorizar o Codex.",
                "url": url, "code": code,
            })
            while completed is None:
                completed = _completion(events, epoch, login_id, min(0.25, _remaining(deadline, cancelled)))
        settled = True
        if not completed:
            raise CodexLoginError("codex_login_failed", "A autorização do Codex não foi concluída. Tente novamente.")
        authenticated, _ = validate_codex_login(root, {"executable": executable})
        if not authenticated:
            raise CodexLoginError("codex_login_failed", "O Codex não confirmou a conta para esta instância.")
    except (OSError, ValueError, CodexProtocolError, McpReconciliationError):
        _remaining(deadline, cancelled)
        code = "codex_login_failed" if login_id else "codex_login_unavailable"
        raise CodexLoginError(code, "Não foi possível autorizar o Codex por dispositivo. Confira a instalação e a permissão de login por dispositivo.") from None
    finally:
        try:
            if login_id and not settled:
                client.request("account/login/cancel", {"loginId": login_id}, timeout=5, process_epoch=epoch)
        except (CodexProtocolError, OSError):
            pass
        finally:
            client.stop()
