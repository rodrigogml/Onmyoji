"""Contrato do broker com as autorizações remotas de Google e Spotify."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
from io import BytesIO, StringIO
import json
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from onmyoji_daemon.mcp import profile_oauth as remote
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver
from onmyoji_daemon.mcp.oauth_broker import McpOAuthBroker, OAuthError


ORIGIN = "https://portal.example.org:8443"
PROFILE = "principal"
STATE = "random-fixture-state-for-provider"
SESSION = "a" * 32
PREVIOUS = {"version": 1, "profiles": {"outra": {"refresh_token": "preservar"},
                                       "titular": {"refresh_token": "anterior", "info": "extra"}}}


def configure(root, provider):
    config = McpConfiguration(root)
    document = getattr(config, provider)()
    profile = {"enabled": False, "description": "Consentimento pendente", "credential_profile": "vault",
               "credential_entry_path": provider, "client_id_field": "username"}
    if provider == "google":
        profile.update(oauth_profile="titular", user_id="me", client_secret_field="password",
                       readable_roots=[], writable_roots=[])
    else:
        profile.update(refresh_token_field="password", callback_port=8888)
    document["profiles"][PROFILE] = profile
    getattr(config, "save_" + provider)(document)
    return document


def payload(provider, action="start", **extra):
    data = {"version": 1, "profile": PROFILE, "action": action}
    if action != "cancel":
        data["redirectUri"] = ORIGIN + "/oauth/mcp/" + provider + "/callback"
    if action != "describe":
        data["sessionId"] = SESSION
    if action in ("start", "complete"):
        data["state"] = STATE
    if action == "complete":
        data["code"] = "private-code"
    return {**data, **extra}


@pytest.fixture
def vault(monkeypatch):
    fields = {"UserName": "public-client", "Password": "private-client", "Notes": json.dumps(PREVIOUS)}

    def inspect(self, vault, entry, attributes):
        assert vault == "vault" and entry in ("google", "spotify")
        return True, {key: fields.get(key, "") for key in attributes}, dict(fields)

    @contextmanager
    def save(self, vault, entry, values, *, expected_revision, replace):
        assert replace
        if fields != expected_revision:
            raise CredentialError("vault_changed", "O cofre mudou.")
        yield
        fields.update(values)

    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", inspect)
    monkeypatch.setattr(KeePassCredentialResolver, "managed_fields_update", save)
    return fields


@pytest.mark.parametrize("provider", ["google", "spotify"])
def test_real_encrypted_vault_and_broker_preserve_existing_profiles(tmp_path, monkeypatch, provider):
    from pykeepass import PyKeePass, create_database

    database = tmp_path / "encrypted.kdbx"
    keepass = create_database(str(database), password="master-fixture")
    notes = json.dumps(PREVIOUS) if provider == "google" else "Notas que devem permanecer intactas"
    keepass.add_entry(keepass.root_group, provider, "public-client", "private-value", notes=notes)
    keepass.save()
    settings = {"database": {"windows": str(database), "linux": str(database)}}
    monkeypatch.setattr(KeePassCredentialResolver, "_settings", lambda *_: ({}, {}, settings))
    monkeypatch.setattr(KeePassCredentialResolver, "_master_password", lambda *_: "master-fixture")
    document = configure(tmp_path, provider)
    broker = McpOAuthBroker(tmp_path, lambda: ORIGIN)

    def adapter(integration, profile, action, **options):
        return remote.dispatch(integration, tmp_path, {"version": 1, "action": action, "profile": profile, **options})

    monkeypatch.setattr(broker, "adapter", adapter)
    started = broker.start(provider, PROFILE, True)
    url = urlsplit(started["authorizationUrl"])
    params = parse_qs(url.query)
    assert url.scheme == "https"
    assert (url.netloc, url.path) == (("accounts.google.com", "/o/oauth2/v2/auth") if provider == "google"
                                      else ("accounts.spotify.com", "/authorize"))
    assert params["redirect_uri"] == [payload(provider)["redirectUri"]]
    assert params["scope"] == [" ".join(document["defaults"]["scopes"])]
    assert params["client_id"] == ["public-client"]
    assert params["code_challenge_method"] == ["S256"]
    assert "private-value" not in started["authorizationUrl"] and "code_verifier" not in params
    if provider == "google":
        assert params["prompt"] == ["consent"] and params["access_type"] == ["offline"]
    pending_field = f"Onmyoji.{provider}.OAuth.Pending"
    entry = PyKeePass(str(database), password="master-fixture").find_entries(title=provider, first=True)
    assert entry.password == "private-value" and entry.notes == notes
    pending = next(iter(json.loads(entry.get_custom_property(pending_field)).values()))
    verifier = pending["verifier"]
    assert params["code_challenge"] == [base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")]
    assert params["state"][0] not in json.dumps(pending)
    assert verifier not in started["authorizationUrl"]

    def exchange(req, timeout):
        endpoint = "https://oauth2.googleapis.com/token" if provider == "google" else "https://accounts.spotify.com/api/token"
        assert req.full_url == endpoint and req.method == "POST" and timeout == document["defaults"]["timeout_seconds"]
        fields = parse_qs(req.data.decode())
        assert fields["code_verifier"] == [verifier] and fields["code"] == ["private-code"]
        assert fields["client_id"] == params["client_id"] and fields["redirect_uri"] == params["redirect_uri"]
        assert fields.get("client_secret") == (["private-value"] if provider == "google" else None)
        return BytesIO(b'{"access_token":"private-access","refresh_token":"private-refresh"}')

    monkeypatch.setattr(remote.request, "build_opener", lambda _: SimpleNamespace(open=exchange))
    session = broker.callback(provider, {"state": params["state"], "code": ["private-code"]}, observed_origin=ORIGIN)
    assert session == started["sessionId"] and broker.status(session)["status"] == "completed"
    entry = PyKeePass(str(database), password="master-fixture").find_entries(title=provider, first=True)
    assert json.loads(entry.get_custom_property(pending_field)) == {}
    assert entry.username == "public-client"
    if provider == "google":
        assert entry.password == "private-value"
        assert json.loads(entry.notes)["profiles"] == {"titular": {"refresh_token": "private-refresh", "info": "extra"},
                                                       "outra": {"refresh_token": "preservar"}}
    else:
        assert entry.password == "private-refresh" and entry.notes == notes
    assert all(secret.encode() not in path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()
               for secret in (verifier, "private-code", "private-access", "private-refresh"))


@pytest.mark.parametrize("provider", ["google", "spotify"])
def test_cancel_and_expiry_only_clear_the_matching_session(tmp_path, monkeypatch, vault, provider):
    configure(tmp_path, provider)
    credentials = dict(vault)
    remote.dispatch(provider, tmp_path, payload(provider))
    pending = dict(vault)
    remote.dispatch(provider, tmp_path, payload(provider, "cancel", sessionId="b" * 32))
    assert vault == pending
    with pytest.raises(OAuthError) as active:
        remote.dispatch(provider, tmp_path, payload(provider, sessionId="b" * 32))
    assert active.value.code == "oauth_active"
    now = remote.time.time()
    monkeypatch.setattr(remote.time, "time", lambda: now + remote.LIFETIME + 1)
    with pytest.raises(OAuthError) as expired:
        remote.dispatch(provider, tmp_path, payload(provider, "complete"))
    assert expired.value.code == "oauth_session_invalid"
    remote.dispatch(provider, tmp_path, payload(provider, sessionId="c" * 32))
    assert remote.dispatch(provider, tmp_path, payload(provider, "cancel", sessionId="c" * 32)) == {"cancelled": True}
    assert all(vault[key] == value for key, value in credentials.items())
    with pytest.raises(OAuthError):
        remote.dispatch(provider, tmp_path, payload(provider, "complete", sessionId="c" * 32))


@pytest.mark.parametrize("change", ["state", "session", "redirect", "client", "secret", "profile", "token"])
def test_changed_context_fails_before_the_exchange(tmp_path, monkeypatch, vault, change):
    document = configure(tmp_path, "google")
    remote.dispatch("google", tmp_path, payload("google"))
    complete = payload("google", "complete")
    if change == "state":
        complete["state"] += "changed"
    elif change == "session":
        complete["sessionId"] = "b" * 32
    elif change == "redirect":
        complete["redirectUri"] = complete["redirectUri"].replace("portal", "changed")
    elif change == "client":
        vault["UserName"] = "changed-client"
    elif change == "secret":
        vault["Password"] = "changed-secret"
    elif change == "profile":
        document["profiles"][PROFILE]["user_id"] = "other"
        McpConfiguration(tmp_path).save_google(document)
    else:
        vault["Notes"] = vault["Notes"].replace("anterior", "novo")
    monkeypatch.setattr(remote, "_exchange", lambda *_: pytest.fail("O código não deveria ser enviado."))
    before = dict(vault)
    with pytest.raises(OAuthError) as changed:
        remote.dispatch("google", tmp_path, complete)
    assert changed.value.code == "oauth_session_invalid" and vault == before


def test_existing_token_changed_during_exchange_is_never_overwritten(tmp_path, monkeypatch, vault):
    configure(tmp_path, "spotify")
    remote.dispatch("spotify", tmp_path, payload("spotify"))

    def exchange(*_):
        vault["Password"] = "updated"
        return "new-token"

    monkeypatch.setattr(remote, "_exchange", exchange)
    with pytest.raises(OAuthError):
        remote.dispatch("spotify", tmp_path, payload("spotify", "complete"))
    assert vault["Password"] == "updated"


@pytest.mark.parametrize("reply", [b"invalid", b'{"access_token":"private-access"}', b'{"error":"denied"}', None])
def test_exchange_failure_consumes_the_session_and_preserves_token(tmp_path, monkeypatch, vault, reply):
    configure(tmp_path, "spotify")
    remote.dispatch("spotify", tmp_path, payload("spotify"))

    def exchange(req, timeout):
        if reply is None:
            remote._NoRedirect().redirect_request(req)
        return BytesIO(reply)

    monkeypatch.setattr(remote.request, "build_opener", lambda _: SimpleNamespace(open=exchange))
    with pytest.raises(OAuthError) as failure:
        remote.dispatch("spotify", tmp_path, payload("spotify", "complete"))
    assert failure.value.code in {"oauth_exchange_failed", "oauth_refresh_missing"}
    assert vault["Password"] == "private-client"
    with pytest.raises(OAuthError) as replay:
        remote.dispatch("spotify", tmp_path, payload("spotify", "complete"))
    assert replay.value.code == "oauth_session_invalid"


@pytest.mark.parametrize("notes", ["pessoal", "[]", "{}", '{"version":1,"profiles":{"titular":"old"}}'])
def test_invalid_google_notes_are_preserved(tmp_path, vault, notes):
    configure(tmp_path, "google")
    vault["Notes"] = notes
    with pytest.raises(OAuthError) as failure:
        remote.dispatch("google", tmp_path, payload("google"))
    assert failure.value.code == "invalid_vault_notes" and vault["Notes"] == notes


def test_empty_google_notes_initialize_a_new_token_slot(tmp_path, monkeypatch, vault):
    configure(tmp_path, "google")
    vault["Notes"] = ""
    remote.dispatch("google", tmp_path, payload("google"))
    monkeypatch.setattr(remote, "_exchange", lambda *_: "new-token")
    remote.dispatch("google", tmp_path, payload("google", "complete"))
    assert json.loads(vault["Notes"]) == {"version": 1, "profiles": {"titular": {"refresh_token": "new-token"}}}


def test_distinct_google_slots_in_one_entry_can_authorize_independently(tmp_path, monkeypatch, vault):
    config = configure(tmp_path, "google")
    config["profiles"]["segunda"] = {**config["profiles"][PROFILE], "oauth_profile": "outra"}
    McpConfiguration(tmp_path).save_google(config)
    field = "Onmyoji.google.OAuth.Pending"
    vault[field] = json.dumps({"expirada": {"expires": 0}})
    remote.dispatch("google", tmp_path, payload("google"))
    other = {"profile": "segunda", "sessionId": "b" * 32}
    remote.dispatch("google", tmp_path, payload("google", **other))
    assert set(json.loads(vault[field])) == {"titular", "outra"}
    monkeypatch.setattr(remote, "_exchange", lambda *_: "new-token")
    remote.dispatch("google", tmp_path, payload("google", "complete"))
    assert set(json.loads(vault[field])) == {"outra"}
    remote.dispatch("google", tmp_path, payload("google", "cancel", **other))
    assert json.loads(vault[field]) == {}
    assert json.loads(vault["Notes"])["profiles"]["outra"]["refresh_token"] == "preservar"


def test_spotify_respects_the_selected_keepass_fields(tmp_path, monkeypatch, vault):
    config = configure(tmp_path, "spotify")
    config["profiles"][PROFILE].update(client_id_field="url", refresh_token_field="notes")
    McpConfiguration(tmp_path).save_spotify(config)
    vault.update(URL="spotify-client", Notes="spotify-old-token")
    started = remote.dispatch("spotify", tmp_path, payload("spotify"))
    assert parse_qs(urlsplit(started["authorizationUrl"]).query)["client_id"] == ["spotify-client"]
    monkeypatch.setattr(remote, "_exchange", lambda *_: "spotify-new-token")
    remote.dispatch("spotify", tmp_path, payload("spotify", "complete"))
    assert vault["Notes"] == "spotify-new-token" and vault["Password"] == "private-client"


@pytest.mark.parametrize("provider", ["google", "spotify"])
def test_broker_launches_the_registered_adapter_and_reports_missing_profile(tmp_path, monkeypatch, provider):
    monkeypatch.setattr("onmyoji_daemon.mcp.runtime.mcp_runtime_python", lambda _: sys.executable)
    broker = McpOAuthBroker(tmp_path, lambda: ORIGIN)
    with pytest.raises(OAuthError) as failure:
        broker.describe(provider, "missing")
    assert failure.value.code == "profile_not_found"


@pytest.mark.parametrize("bad", [None, {}, {"version": True}, payload("google", "other"), payload("google", code="unexpected"),
                                 payload("google", state=None), payload("google", redirectUri=ORIGIN + "/oauth/mcp/spotify/callback"),
                                 payload("google", redirectUri="http://host.example.org/oauth/mcp/google/callback")])
def test_dispatch_rejects_invalid_requests_before_any_vault_access(tmp_path, bad):
    with pytest.raises(ValueError):
        remote.dispatch("google", tmp_path, bad)
    assert not list(tmp_path.iterdir())


def test_cli_emits_only_sanitized_results(tmp_path, vault, monkeypatch, capsys):
    configure(tmp_path, "google")
    arguments = ["--onmyoji-root", str(tmp_path)]
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(payload("google", "describe"))))
    assert remote.main_for("google", arguments) == 0
    result = capsys.readouterr()
    assert json.loads(result.out)["ok"] and not result.err
    assert "private-client" not in result.out and "anterior" not in result.out
    for raw, error in (("private-input", "oauth_adapter_failed"), ("x" * 16385, "invalid_request")):
        monkeypatch.setattr(sys, "stdin", StringIO(raw))
        assert remote.main_for("google", arguments) == 2
        result = capsys.readouterr()
        assert json.loads(result.out) == {"ok": False, "error": {"code": error}} and not result.err
