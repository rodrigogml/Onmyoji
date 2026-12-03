"""Projeta a conta e os cupons que a administração da instância pode exibir."""
from __future__ import annotations

from collections.abc import Mapping
import re
import time
from typing import Any

from ..codex_reset import (
    MAX_VISIBLE_CREDITS,
    reset_credit_rows,
    safe_reset_credit_title,
    window_reset_needed,
)


_EMAIL_ATOM = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+")
_DOMAIN_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_OTHER_ACCOUNT_TYPES = ("apiKey", "amazonBedrock", "gcp")
_CREDIT_STATUS = ("available", "redeeming", "redeemed")
_MAX_EXPIRY_TIMESTAMP = 253_402_300_799  # 31/12/9999 23:59:59 UTC


def _email(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > 254:
        return None
    local, _, domain = value.partition("@")
    if (
        not 1 <= len(local) <= 64
        or not _EMAIL_ATOM.fullmatch(local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or not all(_DOMAIN_LABEL.fullmatch(label) for label in domain.split("."))
    ):
        return None
    return value


def project_account(account_state: Any) -> tuple[str, str | None]:
    """Classifica a conta do App Server sem publicar outros dados de identidade."""
    if not isinstance(account_state, Mapping):
        return "unavailable", None
    account = account_state.get("account")
    if isinstance(account, Mapping):
        account_type = account.get("type")
        if account_type == "chatgpt":
            return "connected", _email(account.get("email"))
        if account_type in _OTHER_ACCOUNT_TYPES:
            return "unsupported", None
    elif "account" in account_state and account is None:
        requires_auth = account_state.get("requiresOpenaiAuth")
        if requires_auth is True:
            return "signed_out", None
        if requires_auth is False:
            return "unsupported", None
    return "unavailable", None


def project_reset_details(
    limits: Any, references: Mapping[int, str], *, now: float | None = None,
) -> dict[str, Any]:
    """Transforma o retrato do Codex em detalhes e referências locais de seleção.

    As referências usam a posição original do cupom, começando em um. O
    chamador fornece apenas referências opacas de cupons elegíveis. Uma data
    ausente ou inválida tem ``expiry_known=false``; um nulo explícito informa
    que o cupom não expira.
    """
    now = time.time() if now is None else now
    window_exhausted, reason = window_reset_needed(limits, now=now)
    rows = reset_credit_rows(limits)
    details = None
    if rows is not None:
        details = []
        visible = rows[:MAX_VISIBLE_CREDITS]
        identifiers = {
            row["id"] for row in visible
            if isinstance(row, Mapping) and isinstance(row.get("id"), str) and row["id"]
        }
        for position, row in enumerate(visible, start=1):
            if not isinstance(row, Mapping):
                continue
            expiry = row.get("expiresAt")
            valid_expiry = type(expiry) is int and 0 <= expiry <= _MAX_EXPIRY_TIMESTAMP
            expiry_known = valid_expiry or (expiry is None and "expiresAt" in row)
            status = row.get("status")
            if status not in _CREDIT_STATUS:
                status = "unknown"
            elif status == "available" and valid_expiry and expiry <= now:
                status = "expired"
            fallback = f"Cupom {position}"
            title = safe_reset_credit_title(row, fallback)
            if any(identifier in title for identifier in identifiers):
                title = fallback
            reference = references.get(position) if status == "available" and expiry_known else None
            if reference in identifiers:
                reference = None
            details.append({
                "ref": reference,
                "title": title,
                "status": status,
                "expires_at": expiry if valid_expiry else None,
                "expiry_known": expiry_known,
            })
    return {
        "reset_credits": details,
        "reset_window_exhausted": window_exhausted,
        "reset_block_reason": None if window_exhausted else reason,
    }
