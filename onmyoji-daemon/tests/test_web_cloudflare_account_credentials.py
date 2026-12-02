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
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver, KeePassLogin


SECRET = "private-fixture-api-token-from-form"
ACCOUNT_ID = "a" * 32
CONFIRMATION_KEY = "1" * 64


@pytest.fixture
def account_setup(tmp_path, monkeypatch):
    root = tmp_path / "Shikigami-Akuma"
    root.mkdir()
    setup = web.CloudflareWebSetup(root)
    vault = Mock()
    vault.read_login.return_value = KeePassLogin(root / "fixture.kdbx", False)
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
            "api_token": SECRET, "credential_entry_path": "submitted/unused", "revision": 0,
            "confirmation_key": CONFIRMATION_KEY, **additional}


def validate_keepass(setup, payload):
    return setup.perform("validate_account_keepass", {key: payload[key] for key in (*web.ACCOUNT_REFERENCE_FIELDS,
                         "revision", "confirmation_key") if key in payload})


def validated_account(setup, **additional):
    payload = account_values(**additional)
    return {**payload, "keepass_ticket": validate_keepass(setup, payload)["keepass_ticket"]}


def test_read_only_test_validates_account_access_using_saved_credential(account_setup):
    setup, vault, calls = account_setup
    vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, ACCOUNT_ID.upper(), SECRET)
    payload = validated_account(setup, credential_mode="existing", account_id="", api_token="", credential_path_mode="custom",
                                credential_entry_path=r"Instância\API\Cloudflare")

    result = setup.perform("test_account_credentials", payload)

    assert result == {"alias": "empresa", "authenticated": True, "token_status": "active"}
    assert vault.read_login.call_count == 2
    vault.read_login.assert_called_with("vault", "Instância/API/Cloudflare")
    vault.resolve.assert_not_called()
    vault.save_password_with_username.assert_not_called()
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify")]
    assert not CloudflareManagementCatalog(setup.root).path.exists()


def test_test_and_save_provided_token_use_server_path_without_daemon_or_secret_echo(account_setup, monkeypatch):
    setup, vault, calls = account_setup
    monkeypatch.setattr(setup, "_call", lambda *_args, **_kwargs: pytest.fail("O cadastro não depende do Daemon."))
    catalog = CloudflareManagementCatalog(setup.root)

    payload = validated_account(setup)
    tested = setup.perform("test_account_credentials", payload)
    assert tested["authenticated"] and not catalog.path.exists()
    vault.save_password_with_username.assert_not_called()

    saved = setup.perform("save_account", {**payload, "confirm": True})

    entry = "Akuma/Serviço/Cloudflare:Conta:empresa"
    vault.save_password_with_username.assert_called_once_with("vault", entry, ACCOUNT_ID, SECRET,
                                                             expected=vault.read_login.return_value, replace=False)
    assert saved == {"alias": "empresa", "saved": True, "verified": True}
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
    setup.perform("save_account", validated_account(setup, confirm=True))

    assert status["account_entry_path_template"] == "Ambiente Akuma/Serviço/Cloudflare:Conta:{alias}"
    account = CloudflareManagementCatalog(setup.root).read()["accounts"]["empresa"]
    assert account["credential_entry_path"] == status["account_entry_path_template"].replace("{alias}", "empresa")


def test_keepass_validation_normalizes_alias_and_only_reports_credential_presence(account_setup):
    setup, vault, calls = account_setup
    vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, ACCOUNT_ID, SECRET)

    info = validate_keepass(setup, account_values(alias=" Órgão_Interno — São Paulo ", credential_entry_path=""))

    assert info["alias"] == "orgao-interno-sao-paulo"
    assert info["credential_entry_path"] == "Akuma/Serviço/Cloudflare:Conta:orgao-interno-sao-paulo"
    assert info["has_values"] and info["can_reuse"]
    assert ACCOUNT_ID not in json.dumps(info) and SECRET not in json.dumps(info)
    assert calls == []
    vault.save_password_with_username.assert_not_called()


@pytest.mark.parametrize("invalid_alias", ["", "   ", "---", "a" * 65])
def test_keepass_validation_rejects_missing_or_invalid_alias(account_setup, invalid_alias):
    setup, vault, _calls = account_setup
    with pytest.raises(web.TunnelError):
        validate_keepass(setup, account_values(alias=invalid_alias))
    vault.read_login.assert_not_called()


def test_keepass_validation_rejects_alias_equivalent_to_legacy_key(account_setup):
    setup, vault, _calls = account_setup
    catalog = CloudflareManagementCatalog(setup.root)
    catalog.save("account", {"alias": "empresa_sao", "account_id": ACCOUNT_ID, "credential_profile": "vault",
                             "credential_entry_path": "existing/path", "confirm": True})

    with pytest.raises(web.TunnelError) as failure:
        validate_keepass(setup, account_values(alias="Êmpresa São", revision=1))

    assert failure.value.code == "duplicate_account_alias"
    assert list(catalog.read()["accounts"]) == ["empresa_sao"]
    vault.read_login.assert_not_called()


def test_unverified_metadata_cannot_create_account_but_can_edit_existing_without_account_id(account_setup):
    setup, vault, _calls = account_setup
    catalog = CloudflareManagementCatalog(setup.root)
    payload = {"alias": "empresa", "credential_profile": "vault", "credential_entry_path": "existing/path", "confirm": True}

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", {**payload, "revision": 0, "account_id": ACCOUNT_ID})
    assert failure.value.code == "keepass_validation_required"

    catalog.save("account", {**payload, "account_id": ACCOUNT_ID})
    result = setup.perform("save_account", {**payload, "revision": 1, "credential_entry_path": "existing/updated"})

    assert result == {"alias": "empresa", "saved": True}
    assert catalog.read()["accounts"]["empresa"]["account_id"] == ACCOUNT_ID
    assert catalog.read()["accounts"]["empresa"]["credential_entry_path"] == "existing/updated"
    vault.read_login.assert_not_called()


def test_keepass_read_reports_unusable_partial_login(account_setup):
    setup, vault, _calls = account_setup
    vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, ACCOUNT_ID, "")

    info = validate_keepass(setup, account_values())

    assert info["has_values"] and not info["can_reuse"]
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("test_account_credentials", account_values(credential_mode="existing", account_id="", api_token="",
                                                                  keepass_ticket=info["keepass_ticket"]))
    assert failure.value.code == "keepass_credentials_incomplete"


def test_explicit_replacement_checks_submitted_values_and_saves_expected_destination(account_setup):
    setup, vault, calls = account_setup
    previous = KeePassLogin(setup.root / "fixture.kdbx", True, "b" * 32, "previous-password")
    vault.read_login.return_value = previous
    payload = validated_account(setup, credential_mode="replace")

    assert setup.perform("test_account_credentials", payload)["authenticated"]
    vault.save_password_with_username.assert_not_called()
    assert setup.perform("save_account", {**payload, "confirm": True})["saved"]
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify")] * 2
    vault.save_password_with_username.assert_called_once_with("vault", "Akuma/Serviço/Cloudflare:Conta:empresa",
                                                             ACCOUNT_ID, SECRET, expected=previous, replace=True)


def test_replacement_refuses_entry_used_by_another_account(account_setup):
    setup, vault, calls = account_setup
    catalog = CloudflareManagementCatalog(setup.root)
    entry_path = "Vault/Cloudflare/Conta existente"
    catalog.save("account", {"alias": "outra", "account_id": "b" * 32, "credential_profile": "vault",
                             "credential_entry_path": entry_path.replace("/", "\\"), "confirm": True})
    vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, "b" * 32, "previous-password")
    payload = validated_account(setup, credential_mode="replace", credential_path_mode="custom", credential_entry_path=entry_path, revision=1)

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", {**payload, "confirm": True})

    assert failure.value.code == "keepass_entry_in_use"
    assert calls == []
    vault.save_password_with_username.assert_not_called()


@pytest.mark.parametrize("action", ["test_account_credentials", "save_account"])
def test_changed_login_cannot_be_used_with_previous_validation(account_setup, action):
    setup, vault, calls = account_setup
    payload = validated_account(setup)
    vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, ACCOUNT_ID, "changed-secret")
    if action == "save_account":
        payload["confirm"] = True

    with pytest.raises(web.TunnelError) as failure:
        setup.perform(action, payload)

    assert failure.value.code == "keepass_entry_changed"
    assert calls == []
    vault.save_password_with_username.assert_not_called()


def test_vault_pair_changed_after_testing_access_cannot_be_saved(account_setup, monkeypatch):
    setup, vault, _calls = account_setup
    vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, ACCOUNT_ID, SECRET)
    payload = validated_account(setup, credential_mode="existing", account_id="", api_token="", confirm=True)

    def change_during_verification(*_):
        vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True, ACCOUNT_ID, "changed-password")
        return "active"

    monkeypatch.setattr(web.CloudflareWebSetup, "_verify_account", staticmethod(change_during_verification))

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", payload)

    assert failure.value.code == "keepass_entry_changed"
    assert not CloudflareManagementCatalog(setup.root).read()["accounts"]
    vault.save_password_with_username.assert_not_called()


def test_keepass_ticket_expiration_is_checked_before_vault_read(account_setup, monkeypatch):
    setup, vault, calls = account_setup
    now = [4000]
    monkeypatch.setattr(web.time, "time", lambda: now[0])
    payload = validated_account(setup)
    vault.read_login.reset_mock()
    now[0] += web.ACCOUNT_KEEPASS_TTL + 1

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("test_account_credentials", payload)

    assert failure.value.code == "keepass_validation_invalid"
    assert calls == []
    vault.read_login.assert_not_called()


def test_read_permission_can_confirm_access_when_verify_endpoint_is_unavailable(account_setup, monkeypatch):
    setup, _vault, calls = account_setup

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        if endpoint.endswith("/tokens/verify"):
            raise CloudflareHTTPError(403, method, endpoint, {})
        return {"id": ACCOUNT_ID}

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)

    result = setup.perform("test_account_credentials", validated_account(setup))

    assert result["authenticated"] and result["token_status"] == "unverified"
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify"), ("GET", f"/accounts/{ACCOUNT_ID}")]


@pytest.mark.parametrize(("condition", "code"), [
    ("duplicate", "duplicate_account_alias"),
    ("stale", "stale_config"),
    ("existing-password", "keepass_replacement_required"),
    ("existing-username", "keepass_replacement_required"),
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
    elif condition in {"existing-password", "existing-username"}:
        vault.read_login.return_value = KeePassLogin(setup.root / "fixture.kdbx", True,
                                                     ACCOUNT_ID if condition == "existing-username" else "",
                                                     SECRET if condition == "existing-password" else "")

    with pytest.raises(web.TunnelError) as failure:
        payload = validated_account(setup, revision=revision, confirm=True)
        setup.perform("save_account", payload)

    assert failure.value.code == code
    assert calls == []
    assert not isinstance(failure.value, web.AccountConfirmationRequired)
    vault.save_password_with_username.assert_not_called()


def test_cloudflare_error_cannot_echo_exact_token_or_commit_account(account_setup, monkeypatch):
    setup, vault, _calls = account_setup

    def cloudflare(_client, _method, _endpoint):
        raise web.TunnelError("cloudflare_rejected", f"O servidor ecoou {SECRET} e {ACCOUNT_ID}.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    with pytest.raises(web.AccountConfirmationRequired) as failure:
        setup.perform("save_account", validated_account(setup, confirm=True))

    assert "redigido" in str(failure.value) and SECRET not in str(failure.value) and ACCOUNT_ID not in str(failure.value)
    assert not CloudflareManagementCatalog(setup.root).path.exists()
    vault.save_password_with_username.assert_not_called()


@pytest.mark.parametrize("code", ["profile_not_found", "vault_not_found", "secret_not_found", "auth_unavailable", "cli_not_found", "timeout"])
def test_validating_keepass_preserves_known_sanitized_vault_cause(account_setup, code):
    setup, vault, calls = account_setup
    vault.read_login.side_effect = CredentialError(code, f"raw provider detail: {SECRET}")

    with pytest.raises(web.TunnelError) as failure:
        validate_keepass(setup, account_values())

    assert failure.value.code == code
    assert SECRET not in str(failure.value)
    assert calls == []


def test_catalog_persistence_failure_can_reuse_written_vault_pair_without_overwriting(account_setup, monkeypatch):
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
            setup.perform("save_account", validated_account(setup, confirm=True))

    assert failure.value.code == "credential_saved_account_pending"
    assert SECRET not in str(failure.value)
    assert not CloudflareManagementCatalog(setup.root).path.exists()
    assert "usar os valores salvos" in str(failure.value)
    assert writes == ["add"]
    result = setup.perform("save_account", validated_account(setup, credential_mode="existing", account_id="", api_token="", confirm=True))
    assert result == {"alias": "empresa", "saved": True, "verified": True}
    assert writes == ["add"]


def test_remote_failure_returns_scoped_ticket_and_confirmed_save_retests(account_setup, monkeypatch, capsys):
    setup, vault, calls = account_setup

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        raise web.TunnelError("cloudflare_rejected", f"O servidor ecoou {SECRET}.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    payload = validated_account(setup, confirm=True)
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

    assert result == {"alias": "empresa", "saved": True, "verified": False}
    assert calls == [("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify")] * 2
    vault.save_password_with_username.assert_called_once()


@pytest.mark.parametrize(("change", "code"), [({"alias": "Outra"}, "keepass_validation_invalid"),
    ({"api_token": "new-api-token"}, "confirmation_invalid"), ({"credential_profile": "another"}, "keepass_validation_invalid"),
    ({"confirmation_key": "2" * 64}, "keepass_validation_invalid"), ({"expired": True}, "confirmation_invalid")])
def test_confirmation_cannot_be_replayed_with_changed_inputs_or_after_expiry(account_setup, monkeypatch, change, code):
    setup, vault, calls = account_setup
    now = [4000]
    monkeypatch.setattr(web.time, "time", lambda: now[0])

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        raise web.TunnelError("cloudflare_unavailable", "A API não pôde responder.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    payload = validated_account(setup, confirm=True)
    with pytest.raises(web.AccountConfirmationRequired) as confirmation:
        setup.perform("save_account", payload)
    if change.get("expired"):
        now[0] += web.ACCOUNT_CONFIRMATION_TTL + 1
        change = {}
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", {**payload, **change, "confirmation_ticket": confirmation.value.ticket})

    assert failure.value.code == code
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


@pytest.mark.parametrize("credential_changed", [False, True])
def test_keepass_explicit_replacement_compares_destination_before_edit(tmp_path, monkeypatch, credential_changed):
    resolver = KeePassCredentialResolver(tmp_path)
    database = tmp_path / "fixture.kdbx"
    monkeypatch.setattr(resolver, "_settings", lambda _name: ({}, {}, {}))
    monkeypatch.setattr(resolver, "_command_settings", lambda *_args: ([], str(database), 5))
    monkeypatch.setattr(resolver, "_master_password", lambda _profile: "mock-master")
    monkeypatch.setattr(resolver, "_entry_exists", lambda *_args: True)
    monkeypatch.setattr(resolver, "_read_secret", lambda *_args: "b" * 32 if _args[3] == "username" else "last-password")
    writer = Mock()
    monkeypatch.setattr(resolver, "_run_write_command", writer)
    expected = KeePassLogin(database, True, "b" * 32, "earlier-password" if credential_changed else "last-password")

    if credential_changed:
        with pytest.raises(CredentialError) as failure:
            resolver.save_password_with_username("vault", "saved/entry", ACCOUNT_ID, SECRET, expected=expected, replace=True)
        assert failure.value.code == "entry_changed"
        writer.assert_not_called()
    else:
        resolver.save_password_with_username("vault", "saved/entry", ACCOUNT_ID, SECRET, expected=expected, replace=True)
        writer.assert_called_once_with({}, {}, ["edit", "-q", "__DATABASE__", "saved/entry", "--username", ACCOUNT_ID, "--password-prompt"],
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
