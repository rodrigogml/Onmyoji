"""Autorização Web no App Server compartilhado, sem login externo real."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.telegram_login import TelegramLogin
from onmyoji_daemon.web_conversations import account_login
from onmyoji_daemon.web_conversations.repository import WebConversationError


OWNER = "a" * 64
OTHER = "b" * 64
LOGIN_ID = "login-private"
EPOCH = "process-epoch"


class Client:
    def __init__(self, gateway):
        self.gateway = gateway
        self.process_epoch = EPOCH
        self.calls = []
        self.url = "https://auth.openai.com/codex/device"
        self.code = "TEST-1234"
        self.start_hook = lambda: None
        self.cancel_hook = lambda: None
        self.logout_hook = lambda: setattr(self, "account", None)
        self.cancel_status = "canceled"
        self.account = {"type": "chatgpt", "email": "previous@example.test"}

    def running(self):
        return True

    def complete(self, *, identifier=LOGIN_ID, epoch=EPOCH, success=True):
        self.gateway._login_event(
            "account/login/completed", {"loginId": identifier, "success": success}, {"process_epoch": epoch},
        )

    def request(self, method, params, *, timeout, process_epoch):
        self.calls.append((method, params, process_epoch))
        assert process_epoch == EPOCH
        if method == "account/login/start":
            self.start_hook()
            return {"type": "chatgptDeviceCode", "loginId": LOGIN_ID, "verificationUrl": self.url, "userCode": self.code}
        if method == "account/login/cancel":
            self.cancel_hook()
            return {"status": self.cancel_status}
        if method == "account/logout":
            self.logout_hook()
            return {}
        assert method == "account/read"
        return {"account": self.account, "requiresOpenaiAuth": True}


class Gateway(TelegramLogin):
    def __init__(self):
        self.settings = SimpleNamespace(app_server_enabled=True)
        self.stop_event = threading.Event()
        self.database_lock, self._reset_usage_lock, self.app_server_lock = (threading.RLock() for _ in range(3))
        self.workers_changed = threading.Condition()
        self._codex_update_pending = threading.Event()
        self._reset_usage_inflight = False
        self._slots, self.app_turns = {}, {}
        self.related_work = SimpleNamespace(has_pending=lambda _epoch: False)
        self.messages = []
        self._initialize_login()
        self.app_server = Client(self)

    def _app_client(self):
        return self.app_server

    def _codex_switch_pending(self, _client):
        return False

    def _has_uncertain_runtime(self):
        return False

    def _login_reply(self, _conversation, text):
        self.messages.append(text)


@pytest.fixture
def fixture():
    gateway = Gateway()
    revisions = []
    login = account_login.WebCodexLogin(gateway, lambda: revisions.append("invalidate"))
    try:
        yield gateway, gateway.app_server, login, revisions
    finally:
        login.close()


def wait_status(login, state):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        result = login.public(OWNER)
        if result["status"] == state:
            return result
        time.sleep(0.025)
    pytest.fail(f"O estado {state} não foi observado: {login.public(OWNER)['status']}")


def test_device_code_is_private_and_only_matching_completion_verifies_the_new_account(fixture):
    gateway, client, login, revisions = fixture
    assert login.start(OWNER)["status"] == "starting"
    challenge = wait_status(login, "awaiting_authorization")
    assert challenge["url"] == client.url and challenge["code"] == client.code
    assert challenge["job"] != LOGIN_ID and login.public(OTHER)["status"] == "idle"
    assert client.account["email"] == "previous@example.test" and gateway._login_pending()
    with pytest.raises(WebConversationError) as missing:
        login.cancel(OTHER, challenge["job"])
    assert missing.value.code == "login_job_missing"
    gateway._login_cancel("9")
    assert "painel" in gateway.messages[-1] and login.public(OWNER)["status"] == "awaiting_authorization"
    client.complete(identifier="wrong-id")
    client.complete(epoch="old-epoch")
    assert client.calls == [("account/login/start", {"type": "chatgptDeviceCode"}, EPOCH)]
    client.account = {"type": "chatgpt", "email": "connected@example.test"}
    client.complete()
    finished = wait_status(login, "connected")
    assert "url" not in finished and "code" not in finished
    assert client.calls[-1] == ("account/read", {"refreshToken": False}, EPOCH)
    assert not gateway._login_pending() and revisions == ["invalidate"]


def test_completion_before_start_response_is_confirmed_without_leaking_code(fixture):
    gateway, client, login, _revisions = fixture
    client.start_hook = client.complete
    login.start(OWNER)
    assert "code" not in wait_status(login, "connected")
    assert [method for method, *_ in client.calls] == ["account/login/start", "account/read"]
    assert not gateway._login_pending()


def test_cancel_clears_device_code_and_leaves_the_existing_account_unchanged(fixture):
    gateway, client, login, _revisions = fixture
    job = login.start(OWNER)
    wait_status(login, "awaiting_authorization")
    cancellation = login.cancel(OWNER, job["job"])
    assert cancellation["status"] == "cancelling" and "code" not in cancellation
    wait_status(login, "cancelled")
    assert [method for method, *_ in client.calls] == ["account/login/start", "account/login/cancel"]
    assert client.account["email"] == "previous@example.test" and not gateway._login_pending()


def test_not_found_while_cancelling_uses_matching_success_if_authorization_won_race(fixture):
    _gateway, client, login, _revisions = fixture
    client.cancel_status = "notFound"
    client.cancel_hook = client.complete
    job = login.start(OWNER)
    wait_status(login, "awaiting_authorization")
    login.cancel(OWNER, job["job"])
    wait_status(login, "connected")
    assert [method for method, *_ in client.calls] == ["account/login/start", "account/login/cancel", "account/read"]


def test_not_found_without_completion_does_not_report_confirmed_cancellation(fixture):
    gateway, client, login, _revisions = fixture
    client.cancel_status = "notFound"
    job = login.start(OWNER)
    wait_status(login, "awaiting_authorization")
    login.cancel(OWNER, job["job"])
    assert "não confirmou o cancelamento" in wait_status(login, "failed")["message"]
    assert [method for method, *_ in client.calls] == ["account/login/start", "account/login/cancel"]
    assert not gateway._login_pending()


def test_success_notification_alone_does_not_prove_account_login(fixture):
    _gateway, client, login, revisions = fixture
    client.account = None
    login.start(OWNER)
    wait_status(login, "awaiting_authorization")
    client.complete()
    assert "não confirmou" in wait_status(login, "failed")["message"]
    assert len(revisions) == 1


def test_untrusted_challenge_is_never_published_and_is_cancelled(fixture):
    gateway, client, login, _revisions = fixture
    client.url = "https://auth.openai.com@third-party.invalid/code"
    login.start(OWNER)
    status = wait_status(login, "failed")
    assert "url" not in status and "code" not in status
    assert [method for method, *_ in client.calls] == ["account/login/start", "account/login/cancel"]
    assert not gateway._login_pending()


def test_expiry_cancels_challenge_and_clears_admission(fixture, monkeypatch):
    gateway, client, login, _revisions = fixture
    monkeypatch.setattr(account_login, "LOGIN_TIMEOUT_SECONDS", 0.25)
    login.start(OWNER)
    assert "code" not in wait_status(login, "expired")
    assert [method for method, *_ in client.calls] == ["account/login/start", "account/login/cancel"]
    assert not gateway._login_pending()


def test_polling_at_expiry_does_not_publish_an_incomplete_challenge():
    job = account_login._LoginJob(
        OWNER, deadline=time.monotonic() - 1, status="awaiting_authorization",
        challenge=("https://auth.openai.com/codex/device", "TEST-1234"),
    )
    status = job.public()
    assert status["status"] == "cancelling" and not {"url", "code"} & status.keys()


def test_start_cannot_race_an_existing_login_execution_or_pending_switch(fixture, monkeypatch):
    gateway, client, login, _revisions = fixture
    gateway._login_session = {"state": "pending"}
    with pytest.raises(WebConversationError) as busy:
        login.start(OWNER)
    assert busy.value.code == "login_busy"
    gateway._login_session = None
    gateway.app_turns["active"] = object()
    with pytest.raises(WebConversationError) as busy:
        login.start(OWNER)
    assert busy.value.code == "login_runtime_busy"
    gateway.app_turns.clear()
    monkeypatch.setattr(gateway, "_codex_switch_pending", lambda _client: True)
    with pytest.raises(WebConversationError) as updating:
        login.start(OWNER)
    assert updating.value.code == "login_updating" and client.calls == []


def test_logout_reserves_the_shared_account_until_read_back_verification(fixture):
    gateway, client, login, revisions = fixture
    entered, release = threading.Event(), threading.Event()

    def disconnect():
        entered.set()
        assert release.wait(timeout=2)
        client.account = None

    client.logout_hook = disconnect
    result = login.logout(OWNER)
    try:
        assert result["status"] == "signing_out" and entered.wait(timeout=2)
        assert gateway._login_pending() and login.public(OTHER)["status"] == "idle"
        with pytest.raises(WebConversationError) as blocked:
            login.start(OTHER)
        assert blocked.value.code == "login_busy"
        assert login.cancel(OWNER, result["job"])["status"] == "signing_out"
    finally:
        release.set()
    accepted = wait_status(login, "signed_out")
    assert accepted["job"] == result["job"]
    assert client.calls == [("account/read", {"refreshToken": False}, EPOCH), ("account/logout", {}, EPOCH),
                            ("account/read", {"refreshToken": False}, EPOCH)]
    assert not gateway._login_pending() and revisions == ["invalidate"]


def test_logout_blocks_without_mutation_during_a_turn_or_coupon_redemption(fixture):
    gateway, client, login, revisions = fixture
    gateway.app_turns["active"] = object()
    with pytest.raises(WebConversationError) as turn:
        login.logout(OWNER)
    assert turn.value.code == "login_runtime_busy"
    gateway.app_turns.clear()
    gateway._reset_usage_inflight = True
    with pytest.raises(WebConversationError) as coupon:
        login.logout(OWNER)
    assert coupon.value.code == "login_runtime_busy"
    assert client.calls == [] and not gateway._login_pending() and revisions == []


@pytest.mark.parametrize(("account", "outcome"), [(None, "signed_out"), ({"type": "apiKey"}, "failed")])
def test_logout_never_mutates_an_already_signed_out_or_non_chatgpt_account(fixture, account, outcome):
    gateway, client, login, _revisions = fixture
    client.account = account
    login.logout(OWNER)
    wait_status(login, outcome)
    assert [method for method, *_ in client.calls] == ["account/read"]
    assert not gateway._login_pending()


@pytest.mark.parametrize(("disconnect", "outcome"), [(True, "signed_out"), (False, "failed")])
def test_uncertain_logout_checks_the_active_account_without_retrying(fixture, disconnect, outcome):
    gateway, client, login, revisions = fixture

    def timeout():
        if disconnect:
            client.account = None
        raise CodexProtocolError("internal-private-details", kind="uncertain")

    client.logout_hook = timeout
    login.logout(OWNER)
    assert "internal-private-details" not in wait_status(login, outcome)["message"]
    assert [method for method, *_ in client.calls] == ["account/read", "account/logout", "account/read"]
    assert not gateway._login_pending() and revisions == ["invalidate"]


def test_logout_does_not_report_success_from_an_obsolete_process(fixture):
    gateway, client, login, _revisions = fixture

    def replace_process():
        client.account = None
        gateway.app_server = Client(gateway)

    client.logout_hook = replace_process
    login.logout(OWNER)
    wait_status(login, "failed")
    assert gateway.app_server.calls == []
    assert not gateway._login_pending()
