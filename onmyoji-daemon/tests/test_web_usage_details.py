"""Fixa os detalhes de conta e cupons permitidos na projeção administrativa."""

import json

import pytest

from onmyoji_daemon.codex_reset import MAX_VISIBLE_CREDITS
from onmyoji_daemon.web_conversations.usage_details import first_redeemable_credit, project_account, project_reset_details


@pytest.mark.parametrize(("response", "expected"), [
    (None, ("unavailable", None)),
    ({"requiresOpenaiAuth": True}, ("unavailable", None)),
    ({"account": None, "requiresOpenaiAuth": True}, ("signed_out", None)),
    ({"account": None, "requiresOpenaiAuth": False}, ("unsupported", None)),
    ({"account": None, "requiresOpenaiAuth": 1}, ("unavailable", None)),
    ({"account": {"type": "apiKey", "email": "user@example.test"}}, ("unsupported", None)),
    ({"account": {"type": "amazonBedrock"}}, ("unsupported", None)),
    ({"account": {"type": "gcp"}}, ("unsupported", None)),
    ({"account": {"type": "future"}}, ("unavailable", None)),
    ({"account": {"type": "chatgpt", "email": "User+tag@example.test"}}, ("connected", "User+tag@example.test")),
    ({"account": {"type": "chatgpt", "email": None}}, ("connected", None)),
    ({"account": {"type": "chatgpt", "email": "texto\n@example.test"}}, ("connected", None)),
    ({"account": {"type": "chatgpt", "email": "user@-example.test"}}, ("connected", None)),
    ({"account": {"type": "chatgpt", "email": "a" * 65 + "@example.test"}}, ("connected", None)),
])
def test_account_projects_only_valid_chatgpt_email(response, expected):
    assert project_account(response) == expected


def test_coupon_projection_differentiates_missing_and_empty_lists():
    assert project_reset_details({"rateLimitResetCredits": {"availableCount": 3}}, {})["reset_credits"] is None
    assert project_reset_details({"rateLimitResetCredits": {"credits": []}}, {})["reset_credits"] == []
    count_only = {"rateLimitResetCredits": {"availableCount": 2, "credits": []}}
    assert project_reset_details(count_only, {})["reset_credits"] is None
    filtered = {"rateLimitResetCredits": {"availableCount": 2, "credits": [{"status": "redeemed"}]}}
    assert project_reset_details(filtered, {})["reset_credits"] == []


def _coupon(identifier, **detail):
    return {"id": identifier, "resetType": "codexRateLimits", "grantedAt": 50,
            "status": "available", **detail}


def test_coupon_projection_shows_only_current_coupons_in_expiry_order():
    limits = {
        "rateLimits": {"primary": {"usedPercent": 100, "resetsAt": 200}},
        "rateLimitResetCredits": {"availableCount": 5, "credits": [
            _coupon("private-first", title="Sem prazo", expiresAt=None),
            _coupon("private-second", title="private-first"),
            _coupon("private-third", title="Cupom vencido", expiresAt=100),
            _coupon("private-fourth", title="sk-secret", status="redeeming", expiresAt=110),
            _coupon("private-fifth", status="redeemed", expiresAt=105),
            _coupon("private-sixth", title="Cupom mais distante", expiresAt=130),
            _coupon("private-z", title="Primeiro empate", expiresAt=115),
            _coupon("private-a", title="Segundo empate", expiresAt=115),
        ]},
    }
    details = project_reset_details(limits, {1: "ref-no-expiry", 7: "ref-first", 8: "ref-second"}, now=100)
    assert details == {
        "reset_credits": [
            {"ref": None, "title": "Primeiro empate", "status": "available", "expires_at": 115, "expiry_known": True},
            {"ref": None, "title": "Segundo empate", "status": "available", "expires_at": 115, "expiry_known": True},
            {"ref": None, "title": "Cupom mais distante", "status": "available", "expires_at": 130, "expiry_known": True},
            {"ref": None, "title": "Sem prazo", "status": "available", "expires_at": None, "expiry_known": True},
            {"ref": None, "title": "Cupom 2", "status": "available", "expires_at": None, "expiry_known": False},
        ],
        "reset_window_exhausted": True,
        "reset_block_reason": None,
    }
    assert "private-" not in json.dumps(details)
    assert first_redeemable_credit(limits, now=100) is None
    limits["rateLimitResetCredits"]["credits"][1]["expiresAt"] = None
    assert first_redeemable_credit(limits, now=100) == (7, "private-z")
    rows = project_reset_details(limits, {7: "ref-first", 8: "ref-second"}, now=100)["reset_credits"]
    assert [row["ref"] for row in rows] == ["ref-first", None, None, None, None]


def test_coupon_projection_ranks_entries_beyond_the_telegram_limit():
    credits = [
        _coupon(f"private-{index}", expiresAt=120)
        for index in range(MAX_VISIBLE_CREDITS)
    ]
    credits.extend([_coupon("private-later", expiresAt=120), _coupon("private-earliest", expiresAt=110)])
    limits = {"ordinaryUsageAllowed": True, "rateLimitResetCredits": {"availableCount": len(credits), "credits": credits}}
    position = MAX_VISIBLE_CREDITS + 2
    details = project_reset_details(
        limits, {position: "private-0", 2: "ref-second"}, now=100,
    )
    rows = details["reset_credits"]
    assert len(rows) == len(credits)
    assert rows[0]["expires_at"] == 110
    assert all(row["ref"] is None for row in rows)
    assert first_redeemable_credit(limits, now=100) == (position, "private-earliest")
    assert not details["reset_window_exhausted"]
    assert details["reset_block_reason"] == "O Codex ainda permite o uso incluído. Não há necessidade confirmada de renovar."


@pytest.mark.parametrize("count,more", [
    (2, []),
    (1, [_coupon("first", status="redeemed")]),
    (1, [None]),
    (2, [_coupon("other", expiresAt="malformed")]),
])
def test_incomplete_or_malformed_coupon_list_has_no_redeemable_reference(count, more):
    limits = {"rateLimitResetCredits": {"availableCount": count,
                                       "credits": [_coupon("first", expiresAt=110), *more]}}
    assert first_redeemable_credit(limits, now=100) is None
    assert project_reset_details(limits, {1: "ref-first"}, now=100)["reset_credits"][0]["ref"] is None


def test_coupon_lacking_expiry_can_be_displayed_but_not_redeemed():
    limits = {"rateLimitResetCredits": {"availableCount": 2,
                                       "credits": [_coupon("untimed"), _coupon("timeless", expiresAt=None)]}}
    assert first_redeemable_credit(limits, now=100) is None
    timeless, credit = project_reset_details(limits, {1: "ref-untimed", 2: "ref-timeless"}, now=100)["reset_credits"]
    assert timeless["expiry_known"] and timeless["ref"] is None
    assert credit["status"] == "available" and not credit["expiry_known"] and credit["ref"] is None
