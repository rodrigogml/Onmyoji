"""Validação da conta Cloudflare pelo portal, com API e KeePass simulados."""
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel import web
from onmyoji_daemon.cloudflare_tunnel.client import CloudflareHTTPError
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver


SECRET = "private-fixture-api-token-from-form"
ACCOUNT_ID = "a" * 32


@pytest.fixture
def account_setup(tmp_path, monkeypatch):
    root = tmp_path / "Shikigami-Akuma"
    root.mkdir()
    setup = web.CloudflareWebSetup(root)
    vault = Mock()
    vault.resolve.return_value = SECRET
    vault.entry_exists.return_value = False
    monkeypatch.setattr(setup.configuration, "credentials", vault)
    calls = []

    def cloudflare(client, method, endpoint):
        assert client.token == SECRET
        calls.append((method, endpoint))
        return {"status": "active"} if endpoint == "/user/tokens/verify" else []

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    return setup, vault, calls


def account_values(**additional):
    return {"alias": "Empresa", "account_id": ACCOUNT_ID.upper(), "credential_profile": "vault",
            "credential_path_mode": "standard", "credential_mode": "provided",
            "api_token": SECRET, "credential_entry_path": "submitted/unused", **additional}


def test_read_only_test_validates_tunnel_access_using_saved_credential(account_setup):
    setup, vault, calls = account_setup
    payload = account_values(credential_mode="existing", api_token="", credential_path_mode="custom",
                             credential_entry_path=r"Instância\API\Cloudflare")

    result = setup.perform("test_account_credentials", payload)

    assert result == {"alias": "empresa", "account_id": ACCOUNT_ID, "authenticated": True, "token_status": "active"}
    vault.resolve.assert_called_once_with("vault", "Instância/API/Cloudflare", "password")
    vault.save_password.assert_not_called()
    assert calls == [("GET", "/user/tokens/verify"), ("GET", f"/accounts/{ACCOUNT_ID}/cfd_tunnel?per_page=1")]
    assert not CloudflareManagementCatalog(setup.root).path.exists()


def test_test_and_save_provided_token_use_server_path_without_daemon_or_secret_echo(account_setup, monkeypatch):
    setup, vault, calls = account_setup
    monkeypatch.setattr(setup, "_call", lambda *_args, **_kwargs: pytest.fail("O cadastro não depende do Daemon."))
    catalog = CloudflareManagementCatalog(setup.root)

    tested = setup.perform("test_account_credentials", account_values())
    assert tested["authenticated"] and not catalog.path.exists()
    vault.save_password.assert_not_called()

    saved = setup.perform("save_account", account_values(revision=0, confirm=True))

    entry = "Akuma/Serviço/Cloudflare:Conta:empresa:TunnelApiToken"
    vault.save_password.assert_called_once_with("vault", entry, SECRET, replace=False)
    assert saved == {"alias": "empresa", "account_id": ACCOUNT_ID, "saved": True}
    state = catalog.read()
    assert state["accounts"] == {"empresa": {"alias": "empresa", "account_id": ACCOUNT_ID, "credential_profile": "vault",
                                               "credential_entry_path": entry}}
    assert state["revision"] == 1
    assert calls.count(("GET", f"/accounts/{ACCOUNT_ID}/cfd_tunnel?per_page=1")) == 2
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

    assert status["account_entry_path_template"] == "Ambiente Akuma/Serviço/Cloudflare:Conta:{alias}:TunnelApiToken"
    account = CloudflareManagementCatalog(setup.root).read()["accounts"]["empresa"]
    assert account["credential_entry_path"] == status["account_entry_path_template"].replace("{alias}", "empresa")


def test_read_permission_can_confirm_access_when_verify_endpoint_is_unavailable(account_setup, monkeypatch):
    setup, _vault, calls = account_setup

    def cloudflare(_client, method, endpoint):
        calls.append((method, endpoint))
        if endpoint.endswith("/tokens/verify"):
            raise CloudflareHTTPError(403, method, endpoint, {})
        return []

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)

    result = setup.perform("test_account_credentials", account_values())

    assert result["authenticated"] and result["token_status"] == "unverified"
    assert calls == [("GET", "/user/tokens/verify"), ("GET", f"/accounts/{ACCOUNT_ID}/tokens/verify"),
                     ("GET", f"/accounts/{ACCOUNT_ID}/cfd_tunnel?per_page=1")]


@pytest.mark.parametrize(("condition", "code"), [
    ("duplicate", "duplicate_account_alias"),
    ("stale", "stale_config"),
    ("existing-password", "credential_already_exists"),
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
        vault.entry_exists.return_value = True
        vault.password_exists.return_value = True

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", account_values(revision=revision, confirm=True))

    assert failure.value.code == code
    assert calls == []
    vault.save_password.assert_not_called()


def test_cloudflare_error_cannot_echo_exact_token_or_commit_account(account_setup, monkeypatch):
    setup, vault, _calls = account_setup

    def cloudflare(_client, _method, endpoint):
        if endpoint == "/user/tokens/verify":
            return {"status": "active"}
        raise web.TunnelError("cloudflare_rejected", f"O servidor ecoou {SECRET}.")

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", cloudflare)
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("save_account", account_values(revision=0, confirm=True))

    assert "redigido" in str(failure.value) and SECRET not in str(failure.value)
    assert not CloudflareManagementCatalog(setup.root).path.exists()
    vault.save_password.assert_not_called()


@pytest.mark.parametrize("code", ["profile_not_found", "vault_not_found", "secret_not_found", "auth_unavailable", "cli_not_found", "timeout"])
def test_test_account_preserves_known_sanitized_vault_cause(account_setup, code):
    setup, vault, calls = account_setup
    vault.resolve.side_effect = CredentialError(code, f"raw provider detail: {SECRET}")

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("test_account_credentials", account_values(credential_mode="existing", api_token=""))

    assert failure.value.code == code
    assert SECRET not in str(failure.value)
    assert calls == []


def test_catalog_persistence_failure_preserves_existing_usable_vault_reference(account_setup, monkeypatch):
    setup, vault, _calls = account_setup

    def cannot_write(*_args):
        raise PermissionError("catalog")

    with monkeypatch.context() as patch:
        patch.setattr("onmyoji_daemon.cloudflare_tunnel.management.catalog.write_local_json", cannot_write)
        with pytest.raises(web.TunnelError) as failure:
            setup.perform("save_account", account_values(revision=0, confirm=True))

    assert failure.value.code == "credential_saved_account_pending"
    assert SECRET not in str(failure.value)
    assert not CloudflareManagementCatalog(setup.root).path.exists()
    vault.save_password.assert_called_once()
    result = setup.perform("save_account", account_values(credential_mode="existing", api_token="", revision=0, confirm=True))
    assert result == {"alias": "empresa", "account_id": ACCOUNT_ID, "saved": True}
    vault.save_password.assert_called_once()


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
