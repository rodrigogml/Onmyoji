"""Consumo explícito de uma renovação de franquia confirmada no painel."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import uuid4

from ..codex_app_server import CodexProtocolError
from ..codex_execution import CodexExecutionError
from ..codex_reset import window_reset_needed
from ..telegram_process import ProcessRecoveryError
from .repository import WebConversationError
from .usage_details import first_redeemable_credit, project_account


_RPC_TIMEOUT = 8


@dataclass(frozen=True)
class WebResetSelection:
    """Vincula o cupom da confirmação à conta e ao processo que o informaram."""

    credit_id: str
    epoch: object
    account_id: str | None
    account_email: str | None


def _unsupported(error: CodexProtocolError) -> bool:
    return error.definitive_rejection and error.rpc_code in (-32600, -32601)


def _verify_selection(gateway, client, selection: WebResetSelection, still_current: Callable[[], bool]) -> None:
    if (gateway.stop_event.is_set() or gateway.app_server is not client or not client.running()
            or client.process_epoch != selection.epoch or not still_current()):
        raise WebConversationError("reset_selection_stale", "O Codex mudou desde a consulta. Confira os limites novamente.")


def _read_for_redemption(client, selection: WebResetSelection):
    try:
        account_state = client.request(
            "account/read", {"refreshToken": False}, timeout=_RPC_TIMEOUT, process_epoch=selection.epoch,
        )
        status, email = project_account(account_state)
        if status == "unsupported":
            raise WebConversationError("reset_unsupported", "Esta conta não oferece renovações de franquia do Codex.")
        if status != "connected":
            raise WebConversationError("reset_unavailable", "O Codex não confirmou uma conta autenticada.")
        limits = client.request("account/rateLimits/read", {}, timeout=_RPC_TIMEOUT, process_epoch=selection.epoch)
    except CodexProtocolError as error:
        if _unsupported(error):
            raise WebConversationError("reset_unsupported", "O Codex em uso não oferece a consulta necessária para resgatar cupons.") from error
        raise WebConversationError("reset_unavailable", "Não foi possível consultar a conta e a franquia atuais.") from error
    except OSError as error:
        raise WebConversationError("reset_unavailable", "Não foi possível consultar a conta e a franquia atuais.") from error
    if not isinstance(limits, dict):
        raise WebConversationError("reset_unavailable", "O Codex não retornou limites válidos.")
    if ((not selection.account_id and not selection.account_email)
            or (selection.account_id and limits.get("accountId") != selection.account_id)
            or (selection.account_email and email != selection.account_email)):
        raise WebConversationError("reset_selection_stale", "A conta Codex mudou desde a consulta. Confira os limites novamente.")
    return limits


def _redeem(client, selection: WebResetSelection) -> dict[str, str]:
    try:
        result = client.request(
            "account/rateLimitResetCredit/consume",
            {"creditId": selection.credit_id, "idempotencyKey": str(uuid4())},
            timeout=_RPC_TIMEOUT, process_epoch=selection.epoch,
        )
    except CodexProtocolError as error:
        if _unsupported(error):
            raise WebConversationError("reset_unsupported", "O Codex em uso não oferece resgate de cupons.") from error
        if not error.acceptance_unknown:
            raise WebConversationError("reset_failed", "O Codex não aceitou o resgate. Confira os limites novamente.") from error
        raise WebConversationError("reset_uncertain", "O Codex não confirmou o resultado. Confira os limites antes de tentar novamente.") from error
    except OSError as error:
        raise WebConversationError("reset_uncertain", "O Codex não confirmou o resultado. Confira os limites antes de tentar novamente.") from error
    outcome = result.get("outcome") if isinstance(result, dict) else None
    if outcome in ("reset", "alreadyRedeemed"):
        return {"status": "reset", "message": "Renovação extra da franquia aplicada."}
    if outcome == "nothingToReset":
        raise WebConversationError("reset_not_eligible", "O Codex informou que nenhuma janela está elegível para renovação.")
    if outcome == "noCredit":
        raise WebConversationError("reset_credit_unavailable", "O Codex não encontrou renovações extras disponíveis.")
    raise WebConversationError("reset_uncertain", "O Codex não confirmou o resultado. Confira os limites antes de tentar novamente.")


def consume_reset_credit(gateway, selection: WebResetSelection, *, still_current: Callable[[], bool]) -> dict[str, str]:
    """Consome o cupom uma vez, desde que conta, janela e autorização permaneçam atuais."""
    if not gateway.settings.app_server_enabled:
        raise WebConversationError("reset_unsupported", "O resgate exige o Codex App Server habilitado.")
    with gateway._reset_usage_lock:
        if gateway._reset_usage_inflight:
            raise WebConversationError("reset_busy", "Já existe um resgate de cupom em andamento.")
        gateway._reset_usage_inflight = True
    try:
        if not selection.epoch or gateway.stop_event.is_set() or not still_current():
            raise WebConversationError("reset_selection_stale", "A consulta expirou. Confira os limites novamente.")
        try:
            client = gateway._app_client()
        except (CodexProtocolError, CodexExecutionError, ProcessRecoveryError, OSError) as error:
            raise WebConversationError("reset_unavailable", "Não foi possível consultar o Codex em uso.") from error
        _verify_selection(gateway, client, selection, still_current)
        if not gateway._login_lock.acquire(blocking=False):
            raise WebConversationError("reset_busy", "Aguarde a operação atual da conta do Codex.")
        try:
            if gateway._login_pending():
                raise WebConversationError("reset_busy", "Aguarde a operação atual da conta do Codex.")
            limits = _read_for_redemption(client, selection)
            needed, reason = window_reset_needed(limits)
            if not needed:
                raise WebConversationError("reset_not_eligible", reason)
            first = first_redeemable_credit(limits)
            if first is None or first[1] != selection.credit_id:
                raise WebConversationError("reset_credit_unavailable", "O cupom selecionado deixou de ser o primeiro elegível. Confira os cupons novamente.")
            _verify_selection(gateway, client, selection, still_current)
            return _redeem(client, selection)
        finally:
            gateway._login_lock.release()
    finally:
        with gateway._reset_usage_lock:
            gateway._reset_usage_inflight = False
