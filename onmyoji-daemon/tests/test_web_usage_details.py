"""Fixa os detalhes de conta e cupons permitidos na projeção administrativa."""

import json

import pytest

from onmyoji_daemon.codex_reset import MAX_VISIBLE_CREDITS
from onmyoji_daemon.web_conversations.usage_details import project_account, project_reset_details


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


def test_coupon_projection_preserves_status_and_distinguishes_missing_expiry_from_no_expiry():
    limits = {
        "rateLimits": {"primary": {"usedPercent": 100, "resetsAt": 200}},
        "rateLimitResetCredits": {"availableCount": 3, "credits": [
            {"id": "private-first", "title": "Renovação de 5 horas", "status": "available", "expiresAt": None},
            {"id": "private-second", "title": "private-first", "status": "available"},
            {"id": "private-third", "title": "private-third", "status": "available", "expiresAt": 100},
            {"id": "private-fourth", "title": "sk-secret", "status": "redeeming", "expiresAt": 100},
            {"id": "private-fifth", "status": "redeemed", "expiresAt": "100"},
            {"id": "private-sixth", "status": "future", "expiresAt": 253_402_300_800},
        ]},
    }
    details = project_reset_details(limits, {1: "ref-first", 2: "ref-second", 3: "ref-third", 4: "ref-fourth"}, now=100)
    assert details == {
        "reset_credits": [
            {"ref": "ref-first", "title": "Renovação de 5 horas", "status": "available", "expires_at": None, "expiry_known": True},
            {"ref": None, "title": "Cupom 2", "status": "available", "expires_at": None, "expiry_known": False},
            {"ref": None, "title": "Cupom 3", "status": "expired", "expires_at": 100, "expiry_known": True},
            {"ref": None, "title": "Cupom 4", "status": "redeeming", "expires_at": 100, "expiry_known": True},
            {"ref": None, "title": "Cupom 5", "status": "redeemed", "expires_at": None, "expiry_known": False},
            {"ref": None, "title": "Cupom 6", "status": "unknown", "expires_at": None, "expiry_known": False},
        ],
        "reset_window_exhausted": True,
        "reset_block_reason": None,
    }
    assert "private-" not in json.dumps(details)


def test_coupon_projection_caps_rows_and_redacts_raw_ids_from_references():
    credits = [
        {"id": f"private-{index}", "status": "available", "expiresAt": 120}
        for index in range(MAX_VISIBLE_CREDITS + 1)
    ]
    details = project_reset_details(
        {"ordinaryUsageAllowed": True, "rateLimitResetCredits": {"credits": credits}},
        {1: "private-0", 2: "ref-second"}, now=100,
    )
    rows = details["reset_credits"]
    assert len(rows) == MAX_VISIBLE_CREDITS
    assert rows[0]["ref"] is None
    assert rows[1]["ref"] == "ref-second"
    assert not details["reset_window_exhausted"]
    assert details["reset_block_reason"]
