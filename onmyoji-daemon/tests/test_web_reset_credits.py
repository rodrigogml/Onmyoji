"""Revalidação e consumo único de cupons Web, sem RPC real."""
from __future__ import annotations

from dataclasses import replace
import threading
import time
from types import SimpleNamespace
from uuid import UUID

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.reset_credits import WebResetSelection, consume_reset_credit
from onmyoji_daemon.web_conversations.usage import WebCodexUsage


ACCOUNT = "account-private"
EMAIL = "codex@example.test"
EPOCH = "process-a"
CREDIT = "credit-opaque"
CONSUME = "account/rateLimitResetCredit/consume"


class AppServer:
    def __init__(self):
        now = int(time.time())
        self.process_epoch = EPOCH
        self.calls = []
        self.responses = {
            "account/read": {"account": {"type": "chatgpt", "email": EMAIL}},
            "account/rateLimits/read": {
                "accountId": ACCOUNT,
                "rateLimits": {"secondary": {"usedPercent": 100, "resetsAt": now + 3600}},
                "rateLimitResetCredits": {"availableCount": 1, "credits": [{
                    "id": CREDIT, "status": "available", "resetType": "codexRateLimits",
                    "grantedAt": now - 30, "expiresAt": now + 3600,
                }]},
            },
            CONSUME: {"outcome": "reset"},
        }

    def running(self):
        return True

    def request(self, method, params, *, timeout, process_epoch=None):
        self.calls.append((method, params, process_epoch))
        outcome = self.responses[method]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def scenario():
    client = AppServer()
    gateway = SimpleNamespace(
        _app_client=lambda: client, app_server=client, stop_event=threading.Event(),
        settings=SimpleNamespace(app_server_enabled=True), _reset_usage_lock=threading.RLock(), _reset_usage_inflight=False,
        _login_lock=threading.RLock(), _login_pending=lambda: False,
    )
    selection = WebResetSelection(CREDIT, EPOCH, ACCOUNT, EMAIL)
    return gateway, client, selection


@pytest.mark.parametrize("outcome", ["reset", "alreadyRedeemed"])
def test_confirms_fresh_account_and_exhausted_window_then_consumes_only_selected_credit(scenario, outcome):
    gateway, client, selection = scenario
    client.responses[CONSUME] = {"outcome": outcome}
    result = consume_reset_credit(gateway, selection, still_current=lambda: True)
    assert result["status"] == "reset"
    assert [call[0] for call in client.calls] == ["account/read", "account/rateLimits/read", CONSUME]
    assert all(epoch == EPOCH for _, _, epoch in client.calls)
    payload = client.calls[-1][1]
    assert payload["creditId"] == CREDIT and UUID(payload["idempotencyKey"]).version == 4
    assert not gateway._reset_usage_inflight


def test_summary_refresh_keeps_the_detailed_confirmation(scenario):
    gateway, client, _ = scenario
    usage = WebCodexUsage(gateway)
    usage._load(usage.revision)
    reference = usage.public(details=True, owner="operator")["reset_credits"][0]["ref"]
    assert reference

    limits = client.responses["account/rateLimits/read"]
    client.responses["account/rateLimits/read"] = {**limits, "ordinaryUsageAllowed": False}
    with usage.lock:
        usage.expires = 0
    assert usage.public()["status"] == "loading"
    deadline = time.monotonic() + 5
    while (summary := usage.public())["status"] == "loading" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert summary["status"] == "available" and summary["ordinary_usage_allowed"] is False

    with pytest.raises(WebConversationError) as error:
        usage.redeem("another-operator", reference)
    assert error.value.code == "reset_selection_stale"
    assert usage.redeem("operator", reference)["status"] == "reset"
    assert [call[0] for call in client.calls[-3:]] == ["account/read", "account/rateLimits/read", CONSUME]
    assert all(epoch == EPOCH for _, _, epoch in client.calls[-3:])
    with pytest.raises(WebConversationError) as error:
        usage.redeem("operator", reference)
    assert error.value.code == "reset_selection_stale"
    assert sum(call[0] == CONSUME for call in client.calls) == 1


@pytest.mark.parametrize("change,code", [
    ("flag_only", "reset_not_eligible"),
    ("expired_credit", "reset_credit_unavailable"),
    ("other_account", "reset_selection_stale"),
    ("other_email", "reset_selection_stale"),
    ("api_key", "reset_unsupported"),
    ("signed_out", "reset_unavailable"),
])
def test_preflight_failure_never_calls_consume(scenario, change, code):
    gateway, client, selection = scenario
    limits = client.responses["account/rateLimits/read"]
    account_state = client.responses["account/read"]
    if change == "flag_only":
        limits["rateLimits"] = {"rateLimitReachedType": "rate_limit_reached"}
    elif change == "expired_credit":
        limits["rateLimitResetCredits"]["credits"][0]["expiresAt"] = 0
    elif change == "other_account":
        limits["accountId"] = "another"
    elif change == "other_email":
        account_state["account"]["email"] = "another@example.test"
    elif change == "api_key":
        account_state["account"]["type"] = "apiKey"
    elif change == "signed_out":
        account_state["account"] = None
    with pytest.raises(WebConversationError) as error:
        consume_reset_credit(gateway, selection, still_current=lambda: True)
    assert error.value.code == code
    assert all(call[0] != CONSUME for call in client.calls)
    assert not gateway._reset_usage_inflight


def test_epoch_and_selection_fence_are_rechecked_before_consumption(scenario):
    gateway, client, selection = scenario
    with pytest.raises(WebConversationError) as error:
        consume_reset_credit(gateway, replace(selection, epoch="old-process"), still_current=lambda: True)
    assert error.value.code == "reset_selection_stale" and client.calls == []

    checks = iter([True, True, False])
    with pytest.raises(WebConversationError) as error:
        consume_reset_credit(gateway, selection, still_current=lambda: next(checks))
    assert error.value.code == "reset_selection_stale"
    assert [call[0] for call in client.calls] == ["account/read", "account/rateLimits/read"]


def test_telegram_reservation_prevents_web_redemption(scenario):
    gateway, client, selection = scenario
    gateway._reset_usage_inflight = True
    with pytest.raises(WebConversationError) as error:
        consume_reset_credit(gateway, selection, still_current=lambda: True)
    assert error.value.code == "reset_busy"
    assert gateway._reset_usage_inflight and client.calls == []


def test_app_server_disabled_is_rejected_without_contacting_codex(scenario):
    gateway, client, selection = scenario
    gateway.settings.app_server_enabled = False
    with pytest.raises(WebConversationError) as error:
        consume_reset_credit(gateway, selection, still_current=lambda: True)
    assert error.value.code == "reset_unsupported" and client.calls == []


@pytest.mark.parametrize("method,outcome,code", [
    ("account/read", CodexProtocolError("unsupported", kind="rejected", rpc_code=-32601), "reset_unsupported"),
    (CONSUME, CodexProtocolError("unsupported", kind="rejected", rpc_code=-32601), "reset_unsupported"),
    (CONSUME, CodexProtocolError("not transmitted", kind="not_sent"), "reset_failed"),
    (CONSUME, CodexProtocolError("missing acknowledgement"), "reset_uncertain"),
    (CONSUME, {"outcome": "nothingToReset"}, "reset_not_eligible"),
    (CONSUME, {"outcome": "noCredit"}, "reset_credit_unavailable"),
    (CONSUME, {}, "reset_uncertain"),
])
def test_outcomes_have_distinct_errors_and_are_never_retried(scenario, method, outcome, code):
    gateway, client, selection = scenario
    client.responses[method] = outcome
    with pytest.raises(WebConversationError) as error:
        consume_reset_credit(gateway, selection, still_current=lambda: True)
    assert error.value.code == code
    assert sum(call[0] == method for call in client.calls) == 1
    assert not gateway._reset_usage_inflight
