"""Confere a fronteira entre o painel administrativo e as sessões privadas de Callbacks."""
from __future__ import annotations

from io import StringIO
import json
import runpy
import sys
from urllib.parse import urlencode

import pytest

from onmyoji_daemon import rpc, supervisor
from onmyoji_daemon.mcp import web_oauth as web
from onmyoji_daemon.mcp.configuration import ProfileCatalogError, profile_catalog_revision


ORIGIN = "https://portal.example.test"
DOCUMENT = {"profiles": {"conta": {}}}
PROFILE = {"name": "conta", "revision": profile_catalog_revision(DOCUMENT)}
SESSION = "b" * 32
STATUS = {"integration": "google", "profile": "conta", "id": SESSION, "status": "awaiting"}


@pytest.fixture
def remote(monkeypatch):
    calls = []
    response = {}

    def call(host, port, token, method, params, timeout):
        calls.append((method, params, timeout))
        if "error" in response:
            raise response["error"]
        return response.get("result")

    monkeypatch.setattr(web, "callback_origin", lambda root: ORIGIN)
    monkeypatch.setattr(web, "endpoint", lambda root: ("127.0.0.1", 1234, "private"))
    monkeypatch.setattr(web, "call", call)
    for provider in ("google", "spotify"):
        monkeypatch.setattr(web.McpConfiguration, provider, lambda self: DOCUMENT)
    return calls, response


@pytest.mark.parametrize("provider, action, data, code", [
    (None, "active", PROFILE, "invalid_form"),
    ("email", "active", PROFILE, "invalid_form"),
    ("google", [], PROFILE, "invalid_form"),
    ("google", "other", PROFILE, "invalid_form"),
    ("google", "active", None, "invalid_form"),
    ("google", "active", dict(PROFILE, name="../conta"), "invalid_form"),
    ("google", "active", dict(PROFILE, name=1), "invalid_form"),
    ("google", "active", dict(PROFILE, token="private"), "invalid_form"),
    ("spotify", "status", dict(PROFILE, session_id="other"), "invalid_session"),
    ("spotify", "cancel", dict(PROFILE, confirm="0", session_id=SESSION), "confirmation_required"),
    ("spotify", "start", dict(PROFILE, name="outra", confirm="1", callback_url=ORIGIN), "stale_revision"),
    ("google", "start", dict(PROFILE, revision="old", confirm="1", callback_url=ORIGIN), "stale_revision"),
    ("google", "start", dict(PROFILE, confirm="1", callback_url=ORIGIN), "callback_changed"),
])
def test_rejects_invalid_commands_before_rpc(tmp_path, remote, provider, action, data, code):
    with pytest.raises(ProfileCatalogError) as error:
        web.dispatch(tmp_path, provider, action, data)
    assert error.value.code == code
    assert not remote[0]


def test_no_published_host_prevents_start(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(web, "callback_origin", lambda root: None)
    assert web.callback_url(tmp_path, "google") is None
    with pytest.raises(ProfileCatalogError) as error:
        web.dispatch(tmp_path, "google", "start", dict(PROFILE, confirm="1", callback_url=""))
    assert error.value.code == "callback_changed" and not remote[0]


@pytest.mark.parametrize("provider", ["google", "spotify"])
def test_start_sends_validated_callback_and_returns_only_consent_fields(tmp_path, remote, provider):
    calls, response = remote
    uri = ORIGIN + f"/oauth/mcp/{provider}/callback"
    form = dict(PROFILE, confirm="1", callback_url=uri)
    endpoint = "https://accounts.google.com/o/oauth2/v2/auth" if provider == "google" else "https://accounts.spotify.com/authorize"
    params = {"response_type": "code", "redirect_uri": uri, "client_id": "public", "scope": "public",
              "state": "opaque", "code_challenge": "challenge", "code_challenge_method": "S256"}
    if provider == "google":
        params.update(access_type="offline", prompt="consent")
    url = endpoint + "?" + urlencode(params)
    public = {"sessionId": SESSION, "status": "awaiting", "authorizationUrl": url}
    response["result"] = dict(public, callbackUrl=uri, extra="private")
    assert web.dispatch(tmp_path, provider, "start", form) == public
    assert calls == [("callbacks.oauth.start", {"profile": "conta", "integration": provider, "confirm": True,
                                               "expected_callback": uri}, 200)]
    for bad in (None, url + "#extra", url + " ", url + "&state=another", url + "&client_secret=private",
                url.replace("S256", "plain"), url.replace("opaque", ""), url.replace("redirect_uri", "redirect"),
                url.replace("accounts.", "other."), url.replace("portal.", "other.")):
        response["result"]["authorizationUrl"] = bad
        with pytest.raises(ProfileCatalogError) as error:
            web.dispatch(tmp_path, provider, "start", form)
        assert error.value.code == "invalid_response"


def test_session_status_and_cancellation_keep_the_profile_and_hide_provider_messages(tmp_path, remote):
    calls, response = remote
    assert web.dispatch(tmp_path, "google", "active", PROFILE) == {"status": "idle"}
    response["result"] = dict(STATUS, authorizationUrl="private", errorCode="unknown")
    assert web.dispatch(tmp_path, "google", "active", PROFILE) == {"sessionId": SESSION, "status": "awaiting"}
    form = dict(PROFILE, session_id=SESSION)
    response["result"] = dict(STATUS, status="failed", errorCode="oauth_refresh_missing", message="private")
    assert web.dispatch(tmp_path, "google", "status", form) == {
        "sessionId": SESSION, "status": "failed", "detail": web.ERRORS["oauth_refresh_missing"]}
    response["result"] = dict(STATUS, status="cancelled")
    assert web.dispatch(tmp_path, "google", "cancel", dict(form, confirm="1")) == {"sessionId": SESSION, "status": "cancelled"}
    assert calls[-1] == ("callbacks.oauth.cancel", {"integration": "google", "profile": "conta",
                                                  "session_id": SESSION, "confirm": True}, 200)


@pytest.mark.parametrize("invalid", [
    None, {}, dict(STATUS, status="unknown"), dict(STATUS, id="invalid"), dict(STATUS, id="a" * 32),
    dict(STATUS, profile="outra"), dict(STATUS, integration="spotify"),
])
def test_wrong_session_cannot_be_reported(tmp_path, remote, invalid):
    remote[1]["result"] = invalid
    with pytest.raises(ProfileCatalogError) as error:
        web.dispatch(tmp_path, "google", "status", dict(PROFILE, session_id=SESSION))
    assert error.value.code == "invalid_response"


@pytest.mark.parametrize("error, code", [(rpc.RpcError("private", "authorization_active"), "authorization_active"),
                                         (OSError("private"), "oauth_unavailable")])
def test_rpc_failures_do_not_expose_server_output(tmp_path, remote, error, code):
    remote[1]["error"] = error
    with pytest.raises(ProfileCatalogError) as caught:
        web.dispatch(tmp_path, "google", "active", PROFILE)
    assert caught.value.code == code and "private" not in str(caught.value)


@pytest.mark.parametrize("raw, code", [(json.dumps(PROFILE), None), ("{}", "invalid_form"), ("{", "oauth_unavailable")])
def test_web_command_uses_a_single_json_envelope(tmp_path, monkeypatch, capsys, raw, code):
    monkeypatch.setattr(sys, "argv", ["web_oauth", "--home", str(tmp_path), "google:active"])
    monkeypatch.setattr(sys, "stdin", StringIO(raw))
    monkeypatch.setattr(supervisor, "endpoint", lambda root: ("127.0.0.1", 1234, "private"))
    monkeypatch.setattr(rpc, "call", lambda *args, **kwargs: None)
    monkeypatch.delitem(sys.modules, web.__name__)
    with pytest.raises(SystemExit) as exit_status:
        runpy.run_module(web.__name__, run_name="__main__")
    result = json.loads(capsys.readouterr().out)
    assert exit_status.value.code == int(bool(code))
    assert result["ok"] == (code is None)
    if code:
        assert result["error"]["code"] == code
    else:
        assert result["data"] == {"status": "idle"}
