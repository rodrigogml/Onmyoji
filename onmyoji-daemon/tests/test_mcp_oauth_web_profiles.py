"""Catálogos da Web UI para perfis Google e Spotify, antes e depois do OAuth."""
from __future__ import annotations

from contextlib import contextmanager
import io
import json
from urllib import request
from urllib.parse import parse_qs

import pytest

from onmyoji_daemon.mcp import web_oauth
from onmyoji_daemon.mcp.configuration import (
    McpConfiguration, McpConfigurationError, ProfileCatalogConflict, ProfileCatalogError,
)
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver
from onmyoji_daemon.mcp.google import GoogleError
from onmyoji_daemon.mcp.spotify import SpotifyError
from onmyoji_daemon.mcp.web_profile_catalog import CATALOGS, OAuthConnectionCredentials, dispatch


@pytest.fixture(params=["google", "spotify"])
def catalog(tmp_path, monkeypatch, request):
    config = McpConfiguration(tmp_path)
    service = CATALOGS[request.param]
    monkeypatch.setattr(config, "credentials", lambda: {"profiles": {"vault": {"vault": "principal"}}})
    entry = {}

    def inspect(_self, vault, path, fields):
        assert vault == "vault"
        assert path == f"{tmp_path.name}/MCP/{service.label}:work:OAuth"
        return bool(entry), {field: entry.get(field, "") for field in fields}, json.dumps(entry)

    @contextmanager
    def update(_self, vault, path, values, *, expected_revision, replace):
        _, _, current = inspect(_self, vault, path, values)
        assert expected_revision == current
        assert replace or all(not entry.get(key) or entry[key] == value for key, value in values.items())
        before = entry.copy()
        entry.update(values)
        try:
            yield
        except Exception:
            entry.clear()
            entry.update(before)
            raise

    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", inspect)
    monkeypatch.setattr(KeePassCredentialResolver, "managed_fields_update", update)
    status = dispatch(config, service, "status", {})
    assert status["oauth_callback"] is None and not status["profiles"] and not (config.root / "configs").exists()
    form = {"revision": status["revision"], "name": "work", "description": "Uso pessoal", "credential_profile": "vault"}
    return config, service, form, entry


def authorize(service, entry):
    if service.oauth == "google":
        entry["Notes"] = json.dumps({"version": 1, "profiles": {"work": {"refresh_token": "token-teste"}}})
    else:
        entry["Password"] = "token-teste"


@pytest.fixture
def saved(catalog):
    config, service, form, entry = catalog
    secrets = {"client_id": "id-teste"}
    if service.oauth == "google":
        secrets["client_secret"] = "segredo-teste"
    report = dispatch(config, service, "inspect", form | {"editor_action": "create"})
    assert report["entry"]["state"] == "missing"
    dispatch(config, service, "create", form | secrets | {"credential_ticket": report["entry"]["ticket"]})
    assert entry["UserName"] == "id-teste"
    status = dispatch(config, service, "status", {})
    assert not status["profiles"][0]["enabled"]
    assert status["scopes"] == service.load(config)["defaults"]["scopes"]
    serialized = json.dumps(status) + getattr(config, service.oauth + "_path").read_text(encoding="utf-8")
    assert all(value not in serialized for value in secrets.values())
    form["revision"] = status["revision"]
    return config, service, form, entry


def test_offline_setup_edits_and_removes_only_the_profile(saved, monkeypatch):
    config, service, form, entry = saved
    record = service.load(config)["profiles"]["work"]
    if service.oauth == "google":
        assert record["oauth_profile"] == "work" and record["user_id"] == "me"
        assert entry == {"UserName": "id-teste", "Password": "segredo-teste"}
        changes = {"oauth_profile": "pessoal", "user_id": "eu@example.test", "readable_roots": "a\n \n b",
                   "writable_roots": "saida"}
    else:
        assert record["callback_port"] == 8888 and record["refresh_token_field"] == "password"
        assert entry == {"UserName": "id-teste"}
        changes = {"callback_port": "1024", "refresh_token_field": "notes"}
    original = entry.copy()
    dispatch(config, service, "edit", form | changes)
    monkeypatch.setattr(web_oauth, "callback_origin", lambda _: "https://portal.example.com")
    status = dispatch(config, service, "status", {})
    assert status["oauth_callback"] == f"https://portal.example.com/oauth/mcp/{service.oauth}/callback"
    current = status["profiles"][0]
    if service.oauth == "google":
        assert current["oauth_profile"] == "pessoal" and current["user_id"] == "eu@example.test"
        assert current["readable_roots"] == ["a", "b"] and current["writable_roots"] == ["saida"]
    else:
        assert current["callback_port"] == 1024 and current["refresh_token_field"] == "notes"
    with pytest.raises(ProfileCatalogConflict):
        dispatch(config, service, "remove", form | {"confirm": "1"})
    with pytest.raises(ProfileCatalogConflict):
        service.save(config, service.load(config), expected_revision=form["revision"])
    dispatch(config, service, "remove", form | {"revision": status["revision"], "confirm": "1"})
    assert not service.load(config)["profiles"] and entry == original


def test_authorization_required_before_testing_or_enabling(saved, monkeypatch):
    config, service, form, _ = saved
    monkeypatch.setattr(request, "urlopen", lambda *_args, **_kwargs: pytest.fail("Chamada sem autorização."))
    for action in ("test", "enable"):
        with pytest.raises((GoogleError, SpotifyError)) as caught:
            dispatch(config, service, action, form)
        assert caught.value.code == "oauth_required"
        assert not service.load(config)["profiles"]["work"]["enabled"]


def test_enable_checks_the_selected_account_and_keeps_rotated_tokens(saved, monkeypatch):
    config, service, form, entry = saved
    authorize(service, entry)
    requests = []

    def provider(req, timeout):
        requests.append(req.full_url)
        if req.full_url.endswith("/token"):
            body = parse_qs(req.data.decode())
            assert body["client_id"] == ["id-teste"] and body["refresh_token"] == ["token-teste"]
            if service.oauth == "google":
                assert body["client_secret"] == ["segredo-teste"]
            else:
                assert "client_secret" not in body
            return io.BytesIO(b'{"access_token":"access","refresh_token":"novo-token"}')
        assert req.headers["Authorization"] == "Bearer access"
        return io.BytesIO(b'{"id":"privado","emailAddress":"teste@example.test"}')

    monkeypatch.setattr(request, "urlopen", provider)
    result = dispatch(config, service, "enable", form)
    assert "privado" not in json.dumps(result) and "teste@example.test" not in json.dumps(result)
    if service.oauth == "google":
        assert requests == ["https://oauth2.googleapis.com/token", "https://www.googleapis.com/gmail/v1/users/me/profile"]
        assert "token-teste" in entry["Notes"]
    else:
        assert requests == ["https://accounts.spotify.com/api/token", "https://api.spotify.com/v1/me"]
        assert entry["Password"] == "novo-token"
    active = dispatch(config, service, "status", {})
    assert active["profiles"][0]["enabled"]
    assert "token-teste" not in json.dumps(active) and "novo-token" not in json.dumps(active)
    form["revision"] = active["revision"]
    with pytest.raises(ProfileCatalogError, match="Desative"):
        dispatch(config, service, "edit", form | {"client_id": "outra-conta"})
    dispatch(config, service, "edit", form | {"description": "Nova descrição"})
    assert service.load(config)["profiles"]["work"]["enabled"] and len(requests) == 2
    form["revision"] = dispatch(config, service, "status", {})["revision"]
    dispatch(config, service, "disable", form)
    assert not service.load(config)["profiles"]["work"]["enabled"]


@pytest.mark.parametrize("data", [b"", b"{}", b'{"emailAddress": " ", "id": ""}'])
def test_invalid_account_response_never_activates_a_profile(saved, data, monkeypatch):
    config, service, form, entry = saved
    authorize(service, entry)
    replies = iter((b'{"access_token":"access","refresh_token":"rotacionado"}', data))
    monkeypatch.setattr(request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(next(replies)))
    with pytest.raises((SpotifyError, GoogleError)) as caught:
        dispatch(config, service, "enable", form)
    assert caught.value.code == "invalid_response"
    assert not service.load(config)["profiles"]["work"]["enabled"]
    if service.oauth == "spotify":
        assert entry["Password"] == "rotacionado"


def test_credential_ticket_is_bound_to_entry_revision_and_preserves_oauth(saved):
    config, service, form, entry = saved
    report = dispatch(config, service, "inspect", form | {"editor_action": "edit"})["entry"]
    assert report["state"] == "saved" and "id-teste" not in json.dumps(report)
    edit = form | {"client_id": "novo-id", "credential_ticket": report["ticket"]}
    with pytest.raises(ProfileCatalogError, match="substituição"):
        dispatch(config, service, "edit", edit)
    authorize(service, entry)
    with pytest.raises(CredentialError, match="cofre mudou"):
        dispatch(config, service, "edit", edit | {"replace_credentials": "1"})
    original = entry.copy()
    ticket = dispatch(config, service, "inspect", form | {"editor_action": "edit"})["entry"]["ticket"]
    dispatch(config, service, "edit", edit | {"credential_ticket": ticket, "replace_credentials": "1"})
    assert entry == original | {"UserName": "novo-id"}


def test_invalid_fields_and_profile_limits_do_not_touch_vault(catalog):
    config, service, form, entry = catalog
    invalid = [{"client_id_field": "totp"}, {"client_id_field": "password"}, {"description": ""},
               {"credential_profile": "outro"}, {"client_id": None}]
    if service.oauth == "spotify":
        invalid.extend({"callback_port": port} for port in ("", "abc", "1023", "65536"))
        invalid.append({"refresh_token_field": "totp"})
    else:
        invalid.extend([{"client_secret_field": "notes"}, {"user_id": ""}])
    for settings in invalid:
        with pytest.raises((ProfileCatalogError, McpConfigurationError)):
            dispatch(config, service, "create", form | settings)
    assert not entry and not service.load(config)["profiles"]


def test_client_id_cannot_be_rebound_to_a_secret(saved):
    config, service, form, entry = saved
    authorize(service, entry)
    secret = "client_secret_field" if service.oauth == "google" else "refresh_token_field"
    with pytest.raises(ProfileCatalogError, match="Client ID"):
        dispatch(config, service, "edit", form | {"client_id_field": "password", secret: "url"})
    assert service.load(config)["profiles"]["work"]["client_id_field"] == "username"


def test_active_shared_credential_is_protected_from_an_inactive_profile(saved):
    config, service, form, entry = saved
    document = service.load(config)
    document["profiles"]["principal"] = dict(document["profiles"]["work"], enabled=True)
    service.save(config, document)
    form["revision"] = dispatch(config, service, "status", {})["revision"]
    inspected = dispatch(config, service, "inspect", form | {"editor_action": "edit"})["entry"]
    assert inspected["shared"] == ["principal"]
    with pytest.raises(ProfileCatalogError, match="outros perfis ativos"):
        dispatch(config, service, "edit", form | {"client_id": "substituto", "replace_credentials": "1",
                                                  "credential_ticket": inspected["ticket"]})
    assert entry["UserName"] == "id-teste"
    assert service.load(config) == document


def test_new_client_is_not_published_if_configuration_write_fails(catalog, monkeypatch):
    config, service, form, entry = catalog

    def fail(*_args):
        assert entry["UserName"] == "novo-id"
        raise OSError("Publicação interrompida")

    monkeypatch.setattr(config, "_save", fail)
    with pytest.raises(OSError, match="Publicação interrompida"):
        dispatch(config, service, "create", form | {"client_id": "novo-id", "client_secret": "novo-segredo"})
    assert not entry and service.load(config)["profiles"] == {}


def test_testing_an_inactive_profile_does_not_enable_or_disclose_it(saved, monkeypatch):
    config, service, form, entry = saved
    authorize(service, entry)
    replies = iter((b'{"access_token":"access"}', b'{"emailAddress":"private@example.test","id":"private"}'))
    monkeypatch.setattr(request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(next(replies)))
    assert dispatch(config, service, "test", form) == {"message": f"Conexão autenticada com {service.label}."}
    assert not service.load(config)["profiles"]["work"]["enabled"]


def test_token_rotation_refuses_another_field_or_an_unexpected_change(tmp_path, monkeypatch):
    resolver = KeePassCredentialResolver(tmp_path)
    view = OAuthConnectionCredentials(resolver, "vault", "entry", {"password": "previous"}, "revision", "password")
    with pytest.raises(CredentialError, match="destino"):
        view.save_field("vault", "entry", "username", "novo")

    @contextmanager
    def published(*_args, **_kwargs):
        yield

    monkeypatch.setattr(resolver, "managed_fields_update", published)
    monkeypatch.setattr(resolver, "inspect_managed_fields", lambda *_: (True, {"Password": "externo"}, "outra"))
    with pytest.raises(CredentialError, match="renovação"):
        view.save_field("vault", "entry", "password", "novo")
