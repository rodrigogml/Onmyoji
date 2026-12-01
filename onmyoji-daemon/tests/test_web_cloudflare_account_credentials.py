"""Validação da conta Cloudflare pelo portal, com API e KeePass simulados."""
from __future__ import annotations

from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel import web
from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver


SECRET = "private-fixture-api-token-from-form"
ACCOUNT_ID = "a" * 32
CONFIRMATION_KEY = "1" * 64


@pytest.fixture
def account_setup(tmp_path, monkeypatch):
    root = tmp_path / "Shikigami-Akuma"
    root.mkdir()
    setup = web.CloudflareWebSetup(root)
    vault = Mock()
    vault.resolve.return_value = SECRET
    monkeypatch.setattr(setup.configuration, "credentials", vault)
    calls = []

    def cloudflare(client, method, endpoint):
        assert client.token == SECRET
        calls.append((method, endpoint))
        assert endpoint == f"/accounts/{ACCOUNT_ID}/tokens/verify"
        return {"status": "active"}

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    return setup, vault, calls


def account_values(**additional):
    return {"alias": "Empresa", "account_id": ACCOUNT_ID.upper(), "credential_profile": "vault",
            "credential_path_mode": "standard", "credential_mode": "provided",
            "api_token": SECRET, "credential_entry_path": "submitted/unused", **additional}


def test_read_only_test_validates_account_access_using_saved_credential(account_setup):
    setup, vault, calls = account_setup
    payload = account_values(credential_mode="existing", api_token="", credential_path_mode="custom",
                             credential_entry_path=r"Instância\API\Cloudflare")

    result = setup.perform("test_account_credentials", payload)

    assert result == {"alias": "empresa", "account_id": ACCOUNT_ID, "authenticated": True, "token_status": "active"}
    vault.resolve.assert_called_once_with("vault", "Instância/API/Cloudflare", "password")
    vault.save_password_with_username.assert_not_called()
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify")]
    assert not CloudflareManagementCatalog(setup.root).path.exists()


def test_test_and_save_provided_token_use_server_path_without_daemon_or_secret_echo(account_setup, monkeypatch):
    setup, vault, calls = account_setup
    monkeypatch.setattr(setup, "_call", lambda *_args, **_kwargs: pytest.fail("O cadastro não depende do Daemon."))
    catalog = CloudflareManagementCatalog(setup.root)

    tested = setup.perform("test_account_credentials", account_values())
    assert tested["authenticated"] and not catalog.path.exists()
    vault.save_password_with_username.assert_not_called()

    saved = setup.perform("save_account", account_values(revision=0, confirm=True))

    entry = "Akuma/Serviço/Cloudflare:Conta:empresa"
    vault.save_password_with_username.assert_called_once_with("vault", entry, ACCOUNT_ID, SECRET)
    assert saved == {"alias": "empresa", "account_id": ACCOUNT_ID, "saved": True, "verified": True}
    state = catalog.read()
    assert state["accounts"] == {"empresa": {"alias": "empresa", "account_id": ACCOUNT_ID, "credential_profile": "vault",
                                               "credential_entry_path": entry}}
    assert state["revision"] == 1
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify")] * 2
    assert SECRET not in json.dumps(tested)
    assert SECRET not in json.dumps(saved)
    assert SECRET not in catalog.path.read_text(encoding="utf-8")


def test_status_and_new_account_share_configured_identity_template(account_setup):
    setup, _vault, _calls = account_setup
    system = setup.root / "configs" / "onmyoji-system.toml"
    system.parent.mkdir()
    system.write_text('[shikigami]\nidentity = "Ambiente Akuma"\n', encoding="utf-8")

    status = setup.perform("status", {})
    setup.perform("save_account", account_values(revision=0, confirm=True))

    assert status["account_entry_path_template"] == "Ambiente Akuma/Serviço/Cloudflare:Conta:{alias}"
    account = CloudflareManagementCatalog(setup.root).read()["accounts"]["empresa"]
    assert account["credential_entry_path"] == status["account_entry_path_template"].replace("{alias}", "empresa")


def test_read_permission_can_confirm_access_when_verify_endpoint_is_unavailable(account_setup, monkeypatch):
    setup, _vault, calls = account_setup

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        if endpoint.endswith("/tokens/verify"):
            raise CloudflareHTTPError(403, method, endpoint, {})
        return {"id": ACCOUNT_ID}

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)

    result = setup.perform("test_account_credentials", account_values())

    assert result["authenticated"] and result["token_status"] == "unverified"
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify"), ("GET", f"/accounts/{ACCOUNT_ID}")]


@pytest.mark.parametrize(("condition", "code"), [
    ("duplicate", "duplicate_account_alias"),
    ("stale", "stale_config"),
    ("existing-password", "credential_already_exists"),
    ("existing-username", "credential_username_conflict"),
])
def test_inclusion_rejects_conflicts_before_contacting_cloudflare_or_writing_vault(account_setup, condition, code):
    setup, vault, calls = account_setup
    revision = 0
    if condition == "duplicate":
        catalog = CloudflareManagementCatalog(setup.root)
        catalog.save("account", {"alias": "empresa", "account_id": ACCOUNT_ID, "credential_profile": "vault",
                                 "credential_entry_path": "existing/path", "confirm": True})
        revision = 1
    elif condition == "stale":
        revision = 8
    else:
        vault.check_password_destination.side_effect = CredentialError(
            "secret_already_exists" if condition == "existing-password" else "username_conflict", "test fixture",
        )

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", account_values(revision=revision, confirm=True, confirmation_key=CONFIRMATION_KEY))

    assert failure.value.code == code
    assert calls == []
    assert not isinstance(failure.value, web.AccountConfirmationRequired)
    vault.save_password_with_username.assert_not_called()


def test_cloudflare_error_cannot_echo_exact_token_or_commit_account(account_setup, monkeypatch):
    setup, vault, _calls = account_setup

    def cloudflare(_client, _method, _endpoint):
        raise web.TunnelError("cloudflare_rejected", f"O servidor ecoou {SECRET}.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", account_values(revision=0, confirm=True))

    assert "redigido" in str(failure.value) and SECRET not in str(failure.value)
    assert not CloudflareManagementCatalog(setup.root).path.exists()
    vault.save_password_with_username.assert_not_called()


@pytest.mark.parametrize("code", ["profile_not_found", "vault_not_found", "secret_not_found", "auth_unavailable", "cli_not_found", "timeout"])
def test_test_account_preserves_known_sanitized_vault_cause(account_setup, code):
    setup, vault, calls = account_setup
    vault.resolve.side_effect = CredentialError(code, f"raw provider detail: {SECRET}")

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("test_account_credentials", account_values(credential_mode="existing", api_token=""))

    assert failure.value.code == code
    assert SECRET not in str(failure.value)
    assert calls == []


def test_catalog_persistence_failure_can_retry_same_vault_pair_without_overwriting(account_setup, monkeypatch):
    setup, _vault, _calls = account_setup
    resolver = KeePassCredentialResolver(setup.root)
    fields, writes = {}, []
    monkeypatch.setattr(setup.configuration, "credentials", resolver)
    monkeypatch.setattr(resolver, "_settings", lambda _name: ({}, {}, {}))
    monkeypatch.setattr(resolver, "_command_settings", lambda *_args: ([], str(setup.root / "fixture.kdbx"), 5))
    monkeypatch.setattr(resolver, "_master_password", lambda _profile: "mock-master")
    monkeypatch.setattr(resolver, "_entry_exists", lambda *_args: bool(fields))
    monkeypatch.setattr(resolver, "_read_secret", lambda _vault, _defaults, _entry, field, _password: fields[field])
    monkeypatch.setattr(resolver, "_ensure_parent_groups", lambda *_args: None)

    def write(_vault, _defaults, arguments, _password, extra, **_kwargs):
        writes.append(arguments[0])
        fields.update({"username": arguments[arguments.index("--username") + 1], "password": extra.rstrip("\n")})

    monkeypatch.setattr(resolver, "_run_write_command", write)

    def cannot_write(*_args):
        raise PermissionError("catalog")

    with monkeypatch.context() as patch:
        patch.setattr("onmyoji_daemon.cloudflare_tunnel.management.catalog.write_local_json", cannot_write)
        with pytest.raises(web.TunnelError) as failure:
            setup.perform("save_account", account_values(revision=0, confirm=True))

    assert failure.value.code == "credential_saved_account_pending"
    assert SECRET not in str(failure.value)
    assert not CloudflareManagementCatalog(setup.root).path.exists()
    assert "mesmos dados" in str(failure.value)
    assert writes == ["add"]
    result = setup.perform("save_account", account_values(revision=0, confirm=True))
    assert result == {"alias": "empresa", "account_id": ACCOUNT_ID, "saved": True, "verified": True}
    assert writes == ["add"]


def test_remote_failure_returns_scoped_ticket_and_confirmed_save_retests(account_setup, monkeypatch, capsys):
    setup, vault, calls = account_setup

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        raise web.TunnelError("cloudflare_rejected", f"O servidor ecoou {SECRET}.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    payload = account_values(revision=0, confirm=True, confirmation_key=CONFIRMATION_KEY)
    monkeypatch.setattr(web, "CloudflareWebSetup", lambda _root: setup)
    monkeypatch.setattr(web.sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(payload).encode("utf-8"))))

    assert web.main(["--home", str(setup.root), "save_account"]) == 2

    output = capsys.readouterr().out
    error = json.loads(output)["error"]
    assert error["code"] == "confirmation_required"
    assert SECRET not in output and CONFIRMATION_KEY not in output
    assert set(error["details"]) == {"confirmation_ticket"}
    vault.save_password_with_username.assert_not_called()
    assert not CloudflareManagementCatalog(setup.root).path.exists()

    result = setup.perform("save_account", {**payload, **error["details"]})

    assert result == {"alias": "empresa", "account_id": ACCOUNT_ID, "saved": True, "verified": False}
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify")] * 2
    vault.save_password_with_username.assert_called_once()


@pytest.mark.parametrize("change", [{"alias": "Outra"}, {"api_token": "new-api-token"},
                                     {"credential_profile": "another"}, {"confirmation_key": "2" * 64}, {"expired": True}])
def test_confirmation_cannot_be_replayed_with_changed_inputs_or_after_expiry(account_setup, monkeypatch, change):
    setup, vault, calls = account_setup
    now = [4000]
    monkeypatch.setattr(web.time, "time", lambda: now[0])

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        raise web.TunnelError("cloudflare_unavailable", "A API não pôde responder.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    payload = account_values(revision=0, confirm=True, confirmation_key=CONFIRMATION_KEY)
    with pytest.raises(web.AccountConfirmationRequired) as confirmation:
        setup.perform("save_account", payload)
    if change.get("expired"):
        now[0] += web.ACCOUNT_CONFIRMATION_TTL + 1
        change = {}
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", {**payload, **change, "confirmation_ticket": confirmation.value.ticket})

    assert failure.value.code == "confirmation_invalid"
    assert len(calls) == 1
    vault.save_password_with_username.assert_not_called()


@pytest.mark.parametrize(("stored_user", "stored_token", "expected_error"), [
    ("different-username", "", "username_conflict"),
    (ACCOUNT_ID, "different-password", "secret_already_exists"),
    ("", SECRET, "secret_already_exists"),
])
def test_keepass_writer_refuses_nonmatching_occupied_entry(tmp_path, monkeypatch, stored_user, stored_token, expected_error):
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr(resolver, "_settings", lambda _name: ({}, {}, {}))
    monkeypatch.setattr(resolver, "_command_settings", lambda *_args: ([], str(tmp_path / "fixture.kdbx"), 5))
    monkeypatch.setattr(resolver, "_master_password", lambda _profile: "mock-master")
    monkeypatch.setattr(resolver, "_entry_exists", lambda *_args: True)

    def read(_vault, _defaults, _entry, field, _password):
        value = {"username": stored_user, "password": stored_token}[field]
        if not value:
            raise CredentialError("secret_not_found", "empty")
        return value

    monkeypatch.setattr(resolver, "_read_secret", read)
    monkeypatch.setattr(resolver, "_run_write_command", lambda *_args, **_kwargs: pytest.fail("A entrada ocupada precisa ser preservada."))

    with pytest.raises(CredentialError) as failure:
        resolver.save_password_with_username("vault", "saved/entry", ACCOUNT_ID, SECRET)

    assert failure.value.code == expected_error


def test_keepass_writer_sets_username_and_token_in_one_command_without_password_in_argv(tmp_path, monkeypatch):
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr(resolver, "_settings", lambda _name: ({}, {}, {}))
    monkeypatch.setattr(resolver, "_command_settings", lambda *_args: ([], str(tmp_path / "fixture.kdbx"), 5))
    monkeypatch.setattr(resolver, "_master_password", lambda _profile: "mock-master")
    monkeypatch.setattr(resolver, "_entry_exists", lambda *_args: False)
    monkeypatch.setattr(resolver, "_ensure_parent_groups", lambda *_args: None)
    writer = Mock()
    monkeypatch.setattr(resolver, "_run_write_command", writer)

    resolver.save_password_with_username("vault", "saved/entry", ACCOUNT_ID, SECRET)

    writer.assert_called_once_with({}, {}, ["add", "-q", "__DATABASE__", "saved/entry", "--username", ACCOUNT_ID, "--password-prompt"],
                                   "mock-master", SECRET + "\n", modified_database=True)


def test_keepass_writer_replace_false_rechecks_password_before_overwrite(tmp_path, monkeypatch):
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr(resolver, "_settings", lambda _name: ({}, {}, {}))
    monkeypatch.setattr(resolver, "_master_password", lambda _profile: "mock-master")
    monkeypatch.setattr(resolver, "_entry_exists", lambda *_args: True)
    monkeypatch.setattr(resolver, "_read_secret", lambda *_args: "previous-password")
    monkeypatch.setattr(resolver, "_edit_field", lambda *_args: pytest.fail("Não pode sobrescrever uma senha preexistente."))

    with pytest.raises(CredentialError) as failure:
        resolver.save_password("vault", "saved/entry", SECRET, replace=False)

    assert failure.value.code == "secret_already_exists"
