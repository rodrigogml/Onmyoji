from __future__ import annotations

from types import SimpleNamespace

import pytest

from onmyoji_daemon import setup_codex_login as login
from onmyoji_daemon.codex_app_server import CodexAppServer, CodexProtocolError
from onmyoji_daemon.state_layout import codex_home


@pytest.fixture
def device(monkeypatch):
    fixture = SimpleNamespace(
        calls=[], reports=[], verification=[], stopped=False, started=False, authenticated=True,
        response={
            "type": "chatgptDeviceCode", "loginId": "login-1",
            "verificationUrl": "https://auth.openai.com/codex/device", "userCode": "TEST-0001",
            "token": "não publicar",
        },
        during_start=lambda: None,
    )

    class AppServer:
        process_epoch = "setup-epoch"

        def __init__(self, settings, *, launch, event_workers, notification_methods):
            self.launch = launch
            fixture.client = self
            assert notification_methods == {login.LOGIN_COMPLETED}

        def start(self):
            fixture.command, fixture.cwd, fixture.environment = self.launch()
            fixture.started = True

        def request(self, method, params, timeout, *, process_epoch):
            fixture.calls.append((method, params, process_epoch))
            if method == "account/login/start":
                fixture.during_start()
                return fixture.response
            return {"status": "canceled"}

        def wait_events(self, epoch, timeout):
            assert epoch == self.process_epoch
            return True

        def stop(self):
            fixture.stopped = True

    def complete(success=True, login_id="login-1", epoch="setup-epoch"):
        fixture.client.event_handler(login.LOGIN_COMPLETED, {
            "loginId": login_id, "success": success, "error": "mensagem potencialmente sensível",
        }, {"process_epoch": epoch})

    def verify(root, data):
        fixture.verification.append((root, data))
        return fixture.authenticated, "mensagem potencialmente sensível"

    fixture.complete = complete
    monkeypatch.setattr(login, "CodexAppServer", AppServer)
    monkeypatch.setattr(login, "validate_codex_login", verify)
    return fixture


def test_authorization_publishes_only_the_validated_challenge(tmp_path, device):
    root = tmp_path / "instância"
    executable = str(tmp_path / "Codex")

    def report(challenge):
        device.reports.append(challenge)
        device.complete()

    login.login_codex(root, executable, report, lambda: False)

    assert len(device.reports) == 1
    challenge = device.reports[0]
    assert set(challenge) == {"status", "message", "url", "code"}
    assert challenge["status"] == "awaiting_authorization"
    assert challenge["url"] == "https://auth.openai.com/codex/device"
    assert challenge["code"] == "TEST-0001"
    assert device.command == [executable, *login.APP_SERVER_ARGUMENTS]
    assert device.cwd == root / "tmp" / "codex-cli"
    assert device.environment["CODEX_HOME"] == str(codex_home(root))
    assert device.environment["CODEX_SQLITE_HOME"] == device.environment["CODEX_HOME"]
    assert device.environment["ONMYOJI_ROOT"] == str(root)
    assert device.verification == [(root, {"executable": executable})]
    assert device.stopped
    assert device.calls == [("account/login/start", {"type": "chatgptDeviceCode"}, "setup-epoch")]


def test_already_received_completion_is_correlated_before_showing_challenge(tmp_path, device):
    def during_start():
        device.complete(False, "another-login")
        device.complete(False, epoch="older-process")
        device.complete()

    device.during_start = during_start
    login.login_codex(tmp_path, "codex", device.reports.append, lambda: False)
    assert not device.reports
    assert device.verification
    assert device.stopped


@pytest.mark.parametrize(("field", "bad_value"), [
    ("verificationUrl", "http://auth.openai.com/codex/device"),
    ("verificationUrl", "https://auth.openai.com.example.org/codex/device"),
    ("verificationUrl", "https://auth.openai.com:123/codex/device"),
    ("verificationUrl", "https://anything@auth.openai.com/codex/device"),
    ("verificationUrl", "https://auth.openai.com/codex/device?credential=do-not-print"),
    ("verificationUrl", "https://auth.openai.com/codex/device#credential"),
    ("verificationUrl", "https://auth.openai.com/credential\n"),
    ("userCode", "do not print"),
    ("type", "unrecognized"),
])
def test_invalid_challenge_is_cancelled_without_exposing_payload(tmp_path, device, field, bad_value):
    device.response[field] = bad_value
    with pytest.raises(login.CodexLoginError) as error:
        login.login_codex(tmp_path, "codex", device.reports.append, lambda: False)

    assert error.value.code == "codex_login_failed"
    assert bad_value not in str(error.value)
    assert not device.reports
    assert not device.verification
    assert device.calls[-1] == ("account/login/cancel", {"loginId": "login-1"}, "setup-epoch")
    assert device.stopped


@pytest.mark.parametrize("outcome", ["declined", "unconfirmed", "transport"])
def test_unverified_or_interrupted_authorization_is_reported_as_failed(tmp_path, device, outcome):
    device.authenticated = False

    def report(_):
        if outcome == "transport":
            device.client.event_handler(login.TRANSPORT_LOST, {}, {"process_epoch": "setup-epoch"})
        else:
            device.complete(outcome != "declined")

    with pytest.raises(login.CodexLoginError) as error:
        login.login_codex(tmp_path, "codex", report, lambda: False)

    assert error.value.code == "codex_login_failed"
    assert "potencialmente sensível" not in str(error.value)
    assert bool(device.verification) == (outcome == "unconfirmed")
    assert device.stopped


@pytest.mark.parametrize("reason", ["login_expired", "login_cancelled"])
def test_timeout_and_cancellation_abort_the_open_challenge(tmp_path, monkeypatch, device, reason):
    clock = SimpleNamespace(value=0)
    monkeypatch.setattr(login, "time", SimpleNamespace(monotonic=lambda: clock.value))

    def report(challenge):
        device.reports.append(challenge)
        if reason == "login_expired":
            clock.value = login.LOGIN_TIMEOUT_SECONDS + 1

    with pytest.raises(login.CodexLoginError) as error:
        login.login_codex(tmp_path, "codex", report, lambda: reason == "login_cancelled" and bool(device.reports))
    assert error.value.code == reason
    assert not device.verification
    assert device.calls[-1] == ("account/login/cancel", {"loginId": "login-1"}, "setup-epoch")
    assert device.stopped


def test_pinned_request_does_not_start_a_new_transport(tmp_path):
    def unexpected_launch():
        pytest.fail("Uma requisição vinculada à sessão não pode iniciar outro processo.")

    client = CodexAppServer(SimpleNamespace(root=tmp_path), launch=unexpected_launch)
    with pytest.raises(CodexProtocolError) as error:
        client.request("account/login/cancel", {"loginId": "old"}, process_epoch="lost")
    assert error.value.kind == "not_sent"
