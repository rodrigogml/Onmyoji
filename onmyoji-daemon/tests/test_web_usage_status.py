from threading import Event
import time
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.web_conversations.usage import WebCodexUsage, _read_usage


class UsageClient:
    def __init__(self, account, limits, epoch="processo-1"):
        self.account, self.limits = account, limits
        self.process_epoch = epoch
        self.calls = []

    def running(self):
        return True

    def request(self, method, params, *, timeout):
        self.calls.append((method, params))
        outputs = {"account/read": self.account, "account/rateLimits/read": self.limits}
        result = outputs[method]
        if isinstance(result, Exception):
            raise result
        return result() if callable(result) else result


def wait_for_snapshot(usage):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        snapshot = usage.public()
        if snapshot["status"] != "loading":
            return snapshot
        time.sleep(0.01)
    pytest.fail("A consulta da franquia não terminou.")


@pytest.mark.parametrize(("account", "expected"), [
    ({"account": {"type": "apiKey"}}, "unsupported"),
    ({"account": {"type": "amazonBedrock"}}, "unsupported"),
    ({"account": None, "requiresOpenaiAuth": False}, "unsupported"),
    ({"account": None, "requiresOpenaiAuth": True}, "signed_out"),
])
def test_modes_without_chatgpt_quota_skip_rate_limit_request(account, expected):
    client = UsageClient(account, None)

    snapshot = _read_usage(client)
    assert snapshot.public == {
        "status": expected, "buckets": [], "available_reset_credits": None, "ordinary_usage_allowed": None,
        "ordinary_usage_block_reason": None,
    }
    assert snapshot.account_status == expected
    assert client.calls == [("account/read", {"refreshToken": False})]


def test_missing_optional_account_rpc_does_not_hide_rate_limits():
    client = UsageClient(
        CodexProtocolError("Método indisponível", kind="rejected", rpc_code=-32601),
        {"rateLimitResetCredits": {"availableCount": 0}},
    )

    snapshot = _read_usage(client)
    assert snapshot.public["available_reset_credits"] == 0
    assert client.calls == [("account/read", {"refreshToken": False}), ("account/rateLimits/read", {})]


def test_worker_shares_reads_and_discards_snapshot_after_account_or_process_change():
    started = Event()
    release = Event()
    balances = iter([1, 2])

    def limits():
        count = next(balances)
        if count == 1:
            started.set()
            assert release.wait(5)
        return {"rateLimitResetCredits": {"availableCount": count}}

    client = UsageClient({"account": {"type": "chatgpt"}}, limits)
    gateway = SimpleNamespace(app_server=client, stop_event=Event())
    usage = WebCodexUsage(gateway)
    assert usage.public()["status"] == "loading"
    assert started.wait(5)
    try:
        assert usage.public()["status"] == "loading"
        assert len(client.calls) == 2
        usage.invalidate()
    finally:
        release.set()

    assert wait_for_snapshot(usage)["available_reset_credits"] == 2
    assert usage.public()["available_reset_credits"] == 2
    assert len(client.calls) == 4

    gateway.app_server = UsageClient({"account": {"type": "chatgpt"}},
                                     {"rateLimitResetCredits": {"availableCount": 3}}, "processo-2")
    assert usage.public()["status"] == "loading"
    assert wait_for_snapshot(usage)["available_reset_credits"] == 3
