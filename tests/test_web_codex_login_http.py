"""Exercita o login do portal pelo proxy PHP com um App Server simulado."""

from contextlib import closing
import json
from pathlib import Path
import shutil
import ssl
import time
from types import SimpleNamespace
import urllib.request

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in, tls_certificate
from webui import start


LOGIN = "/api/codex/login"
USAGE = "/api/codex/usage?details=1"


@pytest.mark.parametrize("secure", [False, True], ids=["local", "https"])
def test_panel_authorizes_codex_and_refreshes_account_without_live_conversations(tmp_path, monkeypatch, secure):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)

    epoch = "processo-login"
    current_email = None
    login_ids = []
    cancelled = []
    logouts = []

    def app_request(method, params, **options):
        nonlocal current_email
        if method == "account/read":
            assert params == {"refreshToken": False}
            account = {"type": "chatgpt", "email": current_email} if current_email else None
            return {"account": account, "requiresOpenaiAuth": True}
        if method == "account/rateLimits/read":
            return {"ordinaryUsageAllowed": False, "rateLimits": {
                "primary": {"usedPercent": 42, "windowDurationMins": 300},
                "credits": {"hasCredits": True, "unlimited": False, "balance": "12.5000"},
                "spendControlReached": True,
            }}
        assert options.get("process_epoch") == epoch
        if method == "account/login/start":
            assert params == {"type": "chatgptDeviceCode"}
            identifier = f"identificador-privado-{len(login_ids) + 1}"
            login_ids.append(identifier)
            return {"type": "chatgptDeviceCode", "loginId": identifier,
                    "verificationUrl": "https://auth.openai.com/codex/device", "userCode": "TEST-0007"}
        if method == "account/login/cancel":
            cancelled.append(params["loginId"])
            return {"status": "canceled"}
        if method == "account/logout":
            assert params == {}
            logouts.append(current_email)
            current_email = None
            return {}
        pytest.fail(f"RPC inesperado: {method}")

    client = SimpleNamespace(request=app_request, running=lambda: True, process_epoch=epoch)
    monkeypatch.setattr(gateway, "app_server", client)
    monkeypatch.setattr(gateway, "_app_client", lambda: client)
    handlers, tls_context = (), None
    if secure:
        certificate, key = tls_certificate(tmp_path)
        tls_context = start._tls_context(certificate, key)
        client_context = ssl.create_default_context(cafile=str(certificate))
        handlers = (urllib.request.HTTPSHandler(context=client_context),)
    browser, _ = new_browser(*handlers)
    guest, _ = new_browser(*handlers)
    api = start_web_conversations(gateway)
    assert api is not None and not api.server.conversations_enabled
    monkeypatch.setattr(gateway, "_web_conversations", api, raising=False)

    with closing(gateway.database), closing(api), panel(php, tmp_path, monkeypatch, tls_context=tls_context) as (url, process):
        assert request(guest, url, LOGIN)[0] == 401
        assert request(guest, url, LOGIN, {"action": "start"})[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))

        def wait_for(path, status):
            deadline = time.monotonic() + 5
            while True:
                http, body = request(browser, url, path)
                assert http == 200, body
                if body["status"] == status:
                    return body
                assert time.monotonic() < deadline, body
                time.sleep(0.05)

        def action(payload):
            return request(browser, url, LOGIN, payload, csrf=csrf)

        assert request(browser, url, LOGIN)[1]["status"] == "idle"
        assert request(browser, url, LOGIN, {"action": "start"})[0] == 403
        assert request(browser, url, LOGIN, {"action": "start"}, csrf=csrf,
                       headers={"Origin": "https://origin.example.test"})[0] == 403
        assert request(browser, url, LOGIN + "?unexpected=1")[0] == 400
        assert request(browser, url, LOGIN, method="PATCH", csrf=csrf)[0] == 405
        assert not login_ids
        assert wait_for(USAGE, "signed_out")["account_email"] is None

        assert action({"action": "start"})[0] == 202
        challenge = wait_for(LOGIN, "awaiting_authorization")
        assert challenge["url"] == "https://auth.openai.com/codex/device"
        assert challenge["code"] == "TEST-0007"
        assert login_ids[0] not in json.dumps(challenge) and challenge["job"]
        assert request(guest, url, LOGIN)[0] == 401

        gateway._app_event("account/login/completed", {"loginId": login_ids[0], "success": True},
                           {"process_epoch": "processo-antigo"})
        assert request(browser, url, LOGIN)[1]["status"] == "awaiting_authorization"
        current_email = "nova-conta@example.test"
        gateway._app_event("account/login/completed", {"loginId": login_ids[0], "success": True},
                           {"process_epoch": epoch})
        result = wait_for(LOGIN, "connected")
        assert "code" not in result and "url" not in result
        usage = wait_for(USAGE, "available")
        assert usage["account_email"] == current_email and usage["buckets"][0]["windows"][0]["used_percent"] == 42
        assert usage["buckets"][0]["credit_balance"] == "12.5000" and usage["ordinary_usage_block_reason"] == "spend_control"

        assert action({"action": "replace"})[0] == 202
        replacement = wait_for(LOGIN, "awaiting_authorization")
        assert replacement["job"] != challenge["job"]
        assert wait_for(USAGE, "available")["account_email"] == current_email
        assert action({"action": "cancel", "job": replacement["job"]})[0] == 202
        result = wait_for(LOGIN, "cancelled")
        assert "code" not in result and "url" not in result
        assert cancelled == [login_ids[1]]
        assert wait_for(USAGE, "available")["account_email"] == current_email

        disconnect = {"action": "logout", "confirm": True}
        assert request(guest, url, LOGIN, disconnect)[0] == 401
        assert request(browser, url, LOGIN, disconnect)[0] == 403
        assert action({"action": "logout"})[0] == 400
        assert action({"action": "logout", "confirm": 1})[0] == 400
        assert logouts == []
        status, accepted = action(disconnect)
        assert status == 202 and accepted["status"] == "signing_out"
        disconnected = wait_for(LOGIN, "signed_out")
        assert disconnected["job"] == accepted["job"] and logouts == ["nova-conta@example.test"]
        refreshed = wait_for(USAGE, "signed_out")
        assert refreshed["account_email"] is None and refreshed["buckets"] == []
