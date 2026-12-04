"""Exercita confirmação, franquia atual e privacidade do resgate no painel."""

from contextlib import closing
import hmac
import json
from pathlib import Path
import shutil
import time
from types import SimpleNamespace
from uuid import UUID

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in


USAGE = "/api/codex/usage"


def test_panel_revalidates_an_exhausted_window_before_redeeming_the_confirmed_credit(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)

    email, account_id = "operator@example.test", "private-account-id"
    credit_id = "private-credit-id"
    later_id = "private-later-credit-id"
    now = int(time.time())
    later_expiry = now + 10800
    used = 70
    redeem_calls = []
    limit_reads = []
    show_details = True

    def app_request(method, params, **options):
        if method == "account/read":
            assert params == {"refreshToken": False}
            return {"account": {"type": "chatgpt", "email": email}}
        if method == "account/rateLimits/read":
            limit_reads.append(used)
            return {
                "accountId": account_id,
                "ordinaryUsageAllowed": False,
                "rateLimits": {
                    "primary": {"usedPercent": used, "windowDurationMins": 300, "resetsAt": now - 60},
                    "secondary": {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": now + 86400},
                    "rateLimitReachedType": "workspace_owner_credits_depleted",
                },
                "rateLimitResetCredits": {
                    "availableCount": 1 if redeem_calls or not show_details else 2,
                    "credits": [] if not show_details else [
                        {"id": later_id, "title": "Cupom posterior", "resetType": "codexRateLimits",
                         "status": "available", "grantedAt": now - 86400, "expiresAt": later_expiry},
                        {"id": credit_id, "title": "Renovação extra", "resetType": "codexRateLimits",
                         "status": "redeemed" if redeem_calls else "available",
                         "grantedAt": now - 86400, "expiresAt": now + 7200},
                    ],
                },
            }
        assert method == "account/rateLimitResetCredit/consume"
        assert options["process_epoch"] == "epoch-reset"
        redeem_calls.append(params)
        return {"outcome": "reset"}

    client = SimpleNamespace(request=app_request, running=lambda: True, process_epoch="epoch-reset")
    monkeypatch.setattr(gateway, "app_server", client)
    monkeypatch.setattr(gateway, "_app_client", lambda: client)
    browser, _ = new_browser()
    guest, _ = new_browser()
    api = start_web_conversations(gateway)
    assert api is not None
    with closing(gateway.database), closing(api), panel(php, tmp_path, monkeypatch) as (url, process):
        assert request(guest, url, USAGE + "?details=1")[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))

        def details():
            deadline = time.monotonic() + 5
            while True:
                status, body = request(browser, url, USAGE + "?details=1")
                assert status == 200
                if body["status"] != "loading":
                    return body
                assert time.monotonic() < deadline, body
                time.sleep(0.05)

        def confirm(reference, *, confirmed=True):
            return request(browser, url, USAGE, {"credit": reference, "confirm": confirmed}, csrf=csrf)

        current = details()
        assert current["account_email"] == email
        assert current["available_reset_credits"] == 2 and not current["reset_window_exhausted"]
        credit, later = current["reset_credits"]
        assert credit["expires_at"] == now + 7200 and credit["status"] == "available"
        assert later["expires_at"] == now + 10800 and later["ref"] is None
        assert credit_id not in json.dumps(current) and account_id not in json.dumps(current)
        reference = credit["ref"]
        assert reference and confirm(reference)[1]["error"]["code"] == "reset_not_eligible"
        assert not redeem_calls

        used = 100
        api.server.usage.invalidate()
        current = details()
        assert current["reset_window_exhausted"]
        assert current["reset_block_reason"] is None
        assert current["ordinary_usage_block_reason"] == "workspace_owner_credits_depleted"
        reference = current["reset_credits"][0]["ref"]
        assert request(browser, url, USAGE, {"credit": reference, "confirm": True})[0] == 403
        assert confirm(reference, confirmed=False)[0] == 400
        assert confirm(credit_id)[0] == 400
        owner = json.loads((tmp_path / "configs" / "web-ui" / "admin-auth.json").read_text(encoding="utf-8"))["id"]
        with api.server.usage.lock:
            key = api.server.usage.snapshot.key
        later_reference = hmac.digest(key, f"{owner}:1:{later_id}".encode(), "sha256").hex()
        status, result = confirm(later_reference)
        assert status == 409 and result["error"]["code"] == "reset_selection_stale"
        assert not redeem_calls
        used = 99
        status, result = confirm(reference)
        assert status == 409 and result["error"]["code"] == "reset_not_eligible"
        assert limit_reads[-1] == 99 and not redeem_calls

        used = 100
        api.server.usage.invalidate()
        current = details()
        reference = current["reset_credits"][0]["ref"]
        later_expiry = now + 1800
        status, result = confirm(reference)
        assert status == 409 and result["error"]["code"] == "reset_credit_unavailable"
        assert not redeem_calls

        later_expiry = now + 10800
        api.server.usage.invalidate()
        current = details()
        reference = current["reset_credits"][0]["ref"]
        with api.server.usage.lock:
            api.server.usage.expires = time.monotonic() - 1
        status, result = confirm(reference)
        assert status == 200 and result["status"] == "reset"
        assert len(redeem_calls) == 1 and redeem_calls[0]["creditId"] == credit_id
        assert UUID(redeem_calls[0]["idempotencyKey"]).version == 4
        assert confirm(reference)[1]["error"]["code"] == "reset_selection_stale"
        current = details()
        assert current["available_reset_credits"] == 1
        later, = current["reset_credits"]
        assert later["title"] == "Cupom posterior" and later["ref"]

        show_details = False
        api.server.usage.invalidate()
        current = details()
        assert current["available_reset_credits"] == 1 and current["reset_credits"] is None
        assert len(redeem_calls) == 1
