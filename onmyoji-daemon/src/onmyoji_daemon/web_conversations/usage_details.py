"""Projeta a conta e os cupons que a administração da instância pode exibir."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
import time
from typing import Any

from ..codex_reset import (
    reset_credit_count,
    reset_credit_rows,
    safe_reset_credit_title,
    window_reset_needed,
)


_EMAIL_ATOM = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+")
_DOMAIN_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_OTHER_ACCOUNT_TYPES = ("apiKey", "amazonBedrock", "gcp")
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


@dataclass(frozen=True)
class _ResetCredit:
    position: int
    row: Mapping[str, Any]
    expires_at: int | None
    expiry_known: bool

    def expiry_order(self) -> tuple[int, int]:
        if self.expires_at is not None:
            return 0, self.expires_at
        return (1 if self.expiry_known else 2), 0


def _ordered_available_credits(limits: Any, *, now: float) -> tuple[list[_ResetCredit] | None, bool]:
    rows = reset_credit_rows(limits)
    count = reset_credit_count(limits)
    if rows is None or (not rows and count is not None and count > 0):
        return None, False
    result = []
    seen = set()
    complete = True
    for position, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            complete = False
            continue
        identifier = row.get("id")
        valid_id = isinstance(identifier, str) and 0 < len(identifier) <= 512 and identifier.isprintable()
        if valid_id:
            if identifier in seen:
                complete = False
            seen.add(identifier)
        status = row.get("status")
        if status != "available":
            if status not in ("redeeming", "redeemed"):
                complete = False
            continue
        expiry = row.get("expiresAt")
        valid_expiry = type(expiry) is int and 0 <= expiry <= _MAX_EXPIRY_TIMESTAMP
        if valid_expiry and expiry <= now:
            continue
        expiry_known = valid_expiry or (expiry is None and "expiresAt" in row)
        granted = row.get("grantedAt")
        if (not valid_id or row.get("resetType") != "codexRateLimits"
                or type(granted) is not int or granted < 0 or not expiry_known):
            complete = False
        result.append(_ResetCredit(position, row, expiry if valid_expiry else None, expiry_known))
    result.sort(key=_ResetCredit.expiry_order)
    return result, complete and count == len(result)


def first_redeemable_credit(limits: Any, *, now: float | None = None) -> tuple[int, str] | None:
    """Retorna o primeiro cupom vigente de uma lista confirmada pelo Codex."""
    credits, complete = _ordered_available_credits(limits, now=time.time() if now is None else now)
    if complete and credits and credits[0].expiry_known:
        first = credits[0]
        return first.position, first.row["id"]
    return None


def project_reset_details(
    limits: Any, references: Mapping[int, str], *, now: float | None = None,
) -> dict[str, Any]:
    """Transforma o retrato do Codex em detalhes e referências locais de seleção.

    As referências usam a posição original do cupom, começando em um. O
    chamador fornece a referência opaca do primeiro cupom elegível. A lista
    omite créditos vencidos ou indisponíveis e começa pelos vencimentos mais
    próximos. Datas desconhecidas aparecem depois dos cupons sem vencimento.
    """
    now = time.time() if now is None else now
    window_exhausted, reason = window_reset_needed(limits, now=now)
    credits, complete = _ordered_available_credits(limits, now=now)
    details = None
    if credits is not None:
        details = []
        identifiers = {
            row["id"] for row in (reset_credit_rows(limits) or [])
            if isinstance(row, Mapping) and isinstance(row.get("id"), str) and row["id"]
        }
        for offset, credit in enumerate(credits):
            fallback = f"Cupom {credit.position}"
            title = safe_reset_credit_title(credit.row, fallback)
            if any(identifier in title for identifier in identifiers):
                title = fallback
            reference = references.get(credit.position) if offset == 0 and complete and credit.expiry_known else None
            if reference in identifiers:
                reference = None
            details.append({
                "ref": reference,
                "title": title,
                "status": "available",
                "expires_at": credit.expires_at,
                "expiry_known": credit.expiry_known,
            })
    return {
        "reset_credits": details,
        "reset_window_exhausted": window_exhausted,
        "reset_block_reason": None if window_exhausted else reason,
    }
