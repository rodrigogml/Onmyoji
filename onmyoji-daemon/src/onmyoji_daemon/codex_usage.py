"""Apresentação restrita dos limites de conta retornados pelo Codex App Server.

Não estima franquia a partir de tokens nem transforma campos ausentes em zero.
O contrato de entrada é ``account/rateLimits/read``; somente campos conhecidos
participam da resposta pública.
"""
from __future__ import annotations

from datetime import datetime, timezone as datetime_timezone, tzinfo
from decimal import Decimal
import math
import re
import time
from typing import Any

from .codex_reset import format_reset_credits, reset_credit_count


_PLANS = {
    "free": "Free", "go": "Go", "plus": "Plus", "pro": "Pro",
    "prolite": "Pro Lite", "promax": "Pro Max", "team": "Team",
    "self_serve_business_prolite": "Business Pro Lite",
    "self_serve_business_usage_based": "Business por uso", "business": "Business",
    "ent26": "Enterprise", "enterprise_cbp_automation": "Enterprise Automation",
    "enterprise_cbp_usage_based": "Enterprise por uso", "enterprise": "Enterprise",
    "edu": "Edu", "edu_plus": "Edu Plus", "edu_pro": "Edu Pro",
    "sci": "Sci", "sci_plus": "Sci Plus",
}
_LIMIT_STATES = {
    "rate_limit_reached": "Limite de uso atingido.",
    "workspace_owner_credits_depleted": "Créditos do workspace esgotados.",
    "workspace_member_credits_depleted": "Créditos do membro esgotados.",
    "workspace_owner_usage_limit_reached": "Limite de uso do workspace atingido.",
    "workspace_member_usage_limit_reached": "Limite de uso do membro atingido.",
}
_BUCKET_FIELDS = frozenset({"primary", "secondary", "credits", "planType", "rateLimitReachedType", "spendControlReached"})
_BALANCE = re.compile(r"[0-9]{1,24}(?:\.[0-9]{1,16})?\Z")
_MAX_WEB_BUCKETS = 20
_MAX_WEB_WINDOW_MINUTES = 10 * 365 * 24 * 60
_MAX_WEB_RESET_TIMESTAMP = 253_402_300_799  # 31/12/9999 23:59:59 UTC
_WEEK_MINUTES = 7 * 24 * 60


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def _number_text(value: int | float) -> str:
    return format(value, ".12g").replace(".", ",")


def _label(value: Any) -> str | None:
    """Aceita nomes curtos, sem controles, marcação ou aparência de segredo."""
    if not isinstance(value, str) or not value.strip() or len(value) > 72:
        return None
    value = value.strip()
    if not all(char.isalnum() or char in " _-().+/" for char in value):
        return None
    if re.search(r"(?i)(?:sk-|token|password|secret|api[_-]?key)|[A-Za-z0-9]{33,}", value):
        return None
    return "Codex" if value.casefold() == "codex" else value


def _duration(value: Any) -> str:
    minutes = _number(value)
    if minutes is None or minutes == 0:
        return "duração não informada"
    if minutes % 1440 == 0:
        count, unit = minutes / 1440, "dia"
    elif minutes % 60 == 0:
        count, unit = minutes / 60, "hora"
    else:
        count, unit = minutes, "minuto"
    return f"{_number_text(count)} {unit}{'' if count == 1 else 's'}"


def _reset(value: Any, zone: tzinfo | None) -> str:
    timestamp = _number(value)
    if timestamp is None:
        return "não informada"
    try:
        instant = datetime.fromtimestamp(timestamp, datetime_timezone.utc).astimezone(zone)
        offset = instant.strftime("%z")
        return f"{instant:%d/%m/%Y %H:%M} (UTC{offset[:3]}:{offset[3:5]})"
    except (OverflowError, OSError, ValueError):
        return "não informada"


def _window(name: str, value: Any, zone: tzinfo | None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{name}: consumo e franquia não informados."]
    used = _number(value.get("usedPercent"))
    heading = f"{name} ({_duration(value.get('windowDurationMins'))})"
    if used is None:
        summary = "consumo e franquia não informados"
    else:
        remaining = max(0, 100 - used)
        summary = f"{_number_text(used)}% consumido; {_number_text(remaining)}% disponível"
    return [f"{heading}: {summary}.", f"Renovação: {_reset(value.get('resetsAt'), zone)}."]


def _project_credits(value: Any) -> dict[str, bool | str | None]:
    has_credits = unlimited = balance = None
    if isinstance(value, dict):
        has_credits = value.get("hasCredits") if type(value.get("hasCredits")) is bool else None
        unlimited = value.get("unlimited") if type(value.get("unlimited")) is bool else None
        amount = value.get("balance")
        if (has_credits is not None and unlimited is False and isinstance(amount, str)
                and _BALANCE.fullmatch(amount) and (has_credits or Decimal(amount) == 0)):
            balance = amount
    return {"has_credits": has_credits, "unlimited_credits": unlimited, "credit_balance": balance}


def _credits(value: Any) -> str | None:
    projected = _project_credits(value)
    has_credits, unlimited = projected["has_credits"], projected["unlimited_credits"]
    if has_credits is None or unlimited is None:
        return None
    if unlimited:
        return "Créditos adicionais: ilimitados."
    balance = projected["credit_balance"]
    if isinstance(balance, str):
        text = format(Decimal(balance), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return f"Saldo de créditos adicionais: {text.replace('.', ',')}."
    if has_credits:
        return "Créditos adicionais disponíveis; saldo não informado."
    return "Créditos adicionais: não disponíveis."


def _buckets(response: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
    multiple = response.get("rateLimitsByLimitId")
    if isinstance(multiple, dict):
        buckets = [(key, value) for key, value in multiple.items()
                   if isinstance(value, dict) and _BUCKET_FIELDS.intersection(value)]
        if buckets:
            return buckets
    legacy = response.get("rateLimits")
    return [(None, legacy)] if isinstance(legacy, dict) and _BUCKET_FIELDS.intersection(legacy) else []


def _block_reason(bucket, windows, ordinary_allowed, now):
    if bucket.get("spendControlReached") is True:
        return "spend_control"
    state = bucket.get("rateLimitReachedType")
    if state is not None and (not isinstance(state, str) or state not in _LIMIT_STATES):
        return None
    if state is not None and state != "rate_limit_reached":
        return state
    exhausted = [window["duration_minutes"] for window in windows
                 if window["used_percent"] is not None and window["used_percent"] >= 100
                 and window["resets_at"] is not None and window["resets_at"] > now]
    if state == "rate_limit_reached" or (ordinary_allowed is False and exhausted):
        return "weekly_limit" if exhausted == [_WEEK_MINUTES] else "window_limit"
    return None


def project_rate_limits(response: Any, *, now: float | None = None) -> dict[str, Any]:
    """Projeta somente a franquia de exibição. IDs de cupons e dados da conta ficam no daemon."""
    response = response if isinstance(response, dict) else {}
    now = time.time() if now is None else now
    allowed = response.get("ordinaryUsageAllowed")
    projected = []
    for index, (key, bucket) in enumerate(_buckets(response)[:_MAX_WEB_BUCKETS], 1):
        windows = []
        for kind in ("primary", "secondary"):
            window = bucket.get(kind)
            if isinstance(window, dict):
                used = _number(window.get("usedPercent"))
                duration = window.get("windowDurationMins")
                reset = window.get("resetsAt")
                windows.append({
                    "kind": kind,
                    "used_percent": used if used is not None and used <= 1_000 else None,
                    "duration_minutes": duration if type(duration) is int and 0 < duration <= _MAX_WEB_WINDOW_MINUTES else None,
                    "resets_at": reset if type(reset) is int and 0 <= reset <= _MAX_WEB_RESET_TIMESTAMP else None,
                })
        plan = bucket.get("planType")
        projected.append({
            "name": _label(bucket.get("limitName")) or _label(bucket.get("limitId")) or _label(key) or f"Limite {index}",
            "plan": _PLANS.get(plan) if isinstance(plan, str) else None,
            "windows": windows,
            **_project_credits(bucket.get("credits")),
            "block_reason": _block_reason(bucket, windows, allowed, now),
        })
    block_reason = None
    if allowed is False:
        reasons = {bucket["block_reason"] for bucket in projected if bucket["block_reason"] is not None}
        block_reason = reasons.pop() if len(reasons) == 1 else "unknown"
    return {
        "buckets": projected,
        "available_reset_credits": reset_credit_count(response),
        "ordinary_usage_allowed": allowed if type(allowed) is bool else None,
        "ordinary_usage_block_reason": block_reason,
    }


def format_rate_limits(response: dict[str, Any], *, timezone: tzinfo | None = None) -> str:
    """Formata limites atuais; ``timezone=None`` usa o fuso local do host.

    A visão por bucket tem prioridade sobre a visão legada. Percentuais acima
    de 100 são preservados como consumo, com disponibilidade mínima de zero.
    Campos nulos, tipos inválidos e números não finitos não representam saldo.
    """
    lines = ["Consumo e franquia do Codex"]
    response = response if isinstance(response, dict) else {}
    if response.get("ordinaryUsageAllowed") is False:
        lines.append("Uso incluído bloqueado pelo Codex. Percentuais restantes e horários de renovação não confirmam sua liberação.")
    elif "ordinaryUsageAllowed" in response and response["ordinaryUsageAllowed"] is not True:
        lines.append("Permissão para uso incluído: não informada pelo Codex.")
    buckets = _buckets(response)
    if not buckets:
        lines.append("O Codex não informou dados de consumo ou franquia.")
    for index, (key, bucket) in enumerate(buckets, 1):
        name = _label(bucket.get("limitName")) or _label(bucket.get("limitId")) or _label(key) or f"Limite {index}"
        lines.extend(["", name])
        plan = bucket.get("planType")
        if isinstance(plan, str) and plan in _PLANS:
            lines.append(f"Plano: {_PLANS[plan]}.")
        windows = [("Janela principal", bucket.get("primary")), ("Janela secundária", bucket.get("secondary"))]
        reported = False
        for title, window in windows:
            if window is not None:
                lines.extend(_window(title, window, timezone))
                reported = True
        if not reported:
            lines.append("Consumo e franquia: não informados pelo Codex.")
        credit_text = _credits(bucket.get("credits"))
        if credit_text:
            lines.append(credit_text)
        state = bucket.get("rateLimitReachedType")
        if isinstance(state, str) and state in _LIMIT_STATES:
            lines.append(_LIMIT_STATES[state])
        if bucket.get("spendControlReached") is True:
            lines.append("Limite de gastos atingido. O percentual restante da janela não elimina esse bloqueio.")
    reset_text = format_reset_credits(response, timezone=timezone)
    if reset_text:
        lines.extend(["", reset_text])
    return "\n".join(lines)
