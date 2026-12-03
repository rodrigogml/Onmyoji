"""Exercita teste e exclusão de contas Cloudflare pela ponte Web."""
from pathlib import Path
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel import web
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver, KeePassEntryRemoval


ACCOUNT_ID = "a" * 32
API_TOKEN = "private-fixture-account-token"
ENTRY = "Cloudflare/Conta de teste"


def save_account(catalog, name="conta", account_id=ACCOUNT_ID, profile="vault", path=ENTRY):
    catalog.save("account", {"alias": name, "account_id": account_id, "credential_profile": profile,
                             "credential_entry_path": path, "confirm": True})


@pytest.fixture
def saved_account(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    catalog = CloudflareManagementCatalog(tmp_path)
    save_account(catalog)
    removal = KeePassEntryRemoval(tmp_path / "fixture.kdbx", "/" + ENTRY, b"test-fingerprint")
    vault = Mock(spec=KeePassCredentialResolver)
    vault.resolve.return_value = API_TOKEN
    vault.prepare_entry_removal.return_value = removal
    vault.remove_entry.return_value = True
    vault.database_path.return_value = removal.database
    monkeypatch.setattr(setup.configuration, "credentials", vault)
    return setup, catalog, vault


@pytest.mark.parametrize("edited", [False, True])
def test_saved_account_read_only_verification_uses_saved_id_and_selected_vault_reference(saved_account, monkeypatch, edited):
    setup, catalog, vault = saved_account
    calls = []

    def verify(client, account_id):
        assert account_id == ACCOUNT_ID and client.token == API_TOKEN
        calls.append(account_id)
        return "active"

    monkeypatch.setattr(web.ManagementCloudflareClient, "verify_account_access", verify)
    payload = {"alias": "conta", "revision": 1}
    if edited:
        payload.update(credential_profile="outro-vault", credential_entry_path="Outro/Cloudflare")

    result = setup.perform("test_saved_account", payload)

    assert calls == [ACCOUNT_ID]
    assert result == {"alias": "conta", "authenticated": True, "token_status": "active"}
    vault.resolve.assert_called_once_with("outro-vault" if edited else "vault", "Outro/Cloudflare" if edited else ENTRY, "password")
    assert catalog.read()["accounts"]["conta"]["credential_entry_path"] == ENTRY
    assert catalog.read()["revision"] == 1


@pytest.mark.parametrize(("action", "params", "code"), [
    ("delete_account", {"revision": 0, "confirm": True}, "stale_config"),
    ("delete_account", {"revision": 1, "delete_keepass": True}, "confirmation_required"),
    ("delete_account", {"revision": 1, "confirm": True, "delete_keepass": "true"}, "invalid_arguments"),
    ("test_saved_account", {"revision": 0}, "stale_config"),
    ("test_saved_account", {"revision": 1, "credential_profile": "vault"}, "invalid_arguments"),
])
def test_invalid_saved_account_actions_preserve_catalog_and_vault(saved_account, action, params, code):
    setup, catalog, vault = saved_account

    with pytest.raises(web.TunnelError) as failure:
        setup.perform(action, {"alias": "conta", **params})

    assert failure.value.code == code
    assert catalog.read()["revision"] == 1
    assert vault.mock_calls == []


@pytest.mark.parametrize(("dependency", "message"), [("zone", "zonas"), ("tunnel", "túneis"), ("miniapps", "publicação integrada")])
def test_account_exclusion_preserves_dependent_resources(saved_account, dependency, message):
    setup, catalog, vault = saved_account
    if dependency == "tunnel":
        catalog.save("tunnel", {"alias": "externo", "account": "conta", "name": "externo", "confirm": True})
    else:
        catalog.save("zone", {"alias": "zona", "account": "conta", "zone_id": "b" * 32, "domain": "example.com",
                              "credential_profile": "vault", "credential_entry_path": "Cloudflare/DNS", "confirm": True})
    if dependency == "miniapps":
        path = setup.configuration.path
        path.parent.mkdir(parents=True)
        path.write_text('schema_version = 1\ncatalog_zone_alias = "zona"\n', encoding="utf-8")

    assert catalog.status()["accounts"][0]["can_delete"] is False
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("delete_account", {"alias": "conta", "revision": 2, "confirm": True, "delete_keepass": True})

    assert failure.value.code == "account_in_use" and message in str(failure.value)
    assert "conta" in catalog.read()["accounts"]
    assert vault.mock_calls == []


@pytest.mark.parametrize("delete_keepass", [False, True])
def test_account_exclusion_persists_catalog_before_optional_vault_deletion(saved_account, delete_keepass):
    setup, catalog, vault = saved_account
    assert catalog.status()["accounts"][0]["can_delete"] is True

    def remove(profile, snapshot):
        assert profile == "vault" and snapshot is vault.prepare_entry_removal.return_value
        assert not catalog.read()["accounts"]
        return True

    vault.remove_entry.side_effect = remove

    result = setup.perform("delete_account", {"alias": "conta", "revision": 1, "confirm": True, "delete_keepass": delete_keepass})

    assert result == {"alias": "conta", "deleted": True, "keepass_deleted": delete_keepass}
    assert catalog.read()["revision"] == 2 and not catalog.read()["accounts"]
    if delete_keepass:
        vault.prepare_entry_removal.assert_called_once_with("vault", ENTRY)
        vault.remove_entry.assert_called_once()
    else:
        assert vault.mock_calls == []


def test_vault_is_not_deleted_if_catalog_persistence_fails(saved_account, monkeypatch):
    setup, catalog, vault = saved_account
    write = Mock(side_effect=PermissionError("catalog not persisted"))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.management.catalog.write_local_json", write)

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("delete_account", {"alias": "conta", "revision": 1, "confirm": True, "delete_keepass": True})

    assert failure.value.code == "catalog_write_failed"
    assert "conta" in catalog.read()["accounts"]
    vault.remove_entry.assert_not_called()


@pytest.mark.parametrize(("code", "removed"), [("vault_write_failed", False), ("vault_permissions", True)])
def test_vault_error_reports_partial_delete_without_returning_secret(saved_account, code, removed):
    setup, catalog, vault = saved_account
    vault.remove_entry.side_effect = CredentialError(code, f"Internal error: {API_TOKEN}")

    result = setup.perform("delete_account", {"alias": "conta", "revision": 1, "confirm": True, "delete_keepass": True})

    assert result["deleted"] and result["keepass_deleted"] is removed
    assert result["keepass_error"]["code"] == code
    assert API_TOKEN not in result["keepass_error"]["message"]
    assert not catalog.read()["accounts"]


@pytest.mark.parametrize("source", ["account", "zone", "gateway", "legacy-gateway", "mcp-cloudflare"])
def test_optional_exclusion_protects_shared_entry_across_profiles(saved_account, source):
    setup, catalog, vault = saved_account
    if source in {"account", "zone"}:
        save_account(catalog, name="outra", account_id="b" * 32, profile="alternativo", path=ENTRY if source == "account" else "Outra/Conta")
    if source == "zone":
        catalog.save("zone", {"alias": "zona", "account": "outra", "zone_id": "c" * 32, "domain": "example.com",
                              "credential_profile": "alternativo", "credential_entry_path": ENTRY, "confirm": True})
    if source in {"gateway", "legacy-gateway"}:
        active = setup.configuration.path
        path = active if source == "gateway" else active.parent.parent / "mini-apps" / "tunnel.toml"
        path.parent.mkdir(parents=True)
        path.write_text(f'schema_version = 1\ndns_credential_profile = "alternativo"\ndns_credential_entry_path = "{ENTRY}"\n', encoding="utf-8")
    if source == "mcp-cloudflare":
        path = McpConfiguration(setup.root).cloudflare_path
        path.parent.mkdir(parents=True)
        path.write_text('[profiles.padrao]\ncredential_profile = "alternativo"\ncredential_entry_path = "Conta de teste"\n', encoding="utf-8")

    revision = catalog.read()["revision"]
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("delete_account", {"alias": "conta", "revision": revision, "confirm": True, "delete_keepass": True})

    assert failure.value.code == "keepass_entry_in_use"
    assert "conta" in catalog.read()["accounts"]
    vault.database_path.assert_called_once_with("alternativo")
    vault.remove_entry.assert_not_called()


def test_optional_exclusion_distinguishes_paths_with_same_title(saved_account):
    setup, catalog, vault = saved_account
    save_account(catalog, name="outra", account_id="b" * 32, path="Outro grupo/Conta de teste")

    result = setup.perform("delete_account", {"alias": "conta", "revision": 2, "confirm": True, "delete_keepass": True})

    assert result["keepass_deleted"] and "outra" in catalog.read()["accounts"]
    vault.remove_entry.assert_called_once()


@pytest.fixture
def keeper(tmp_path: Path, monkeypatch):
    resolver = KeePassCredentialResolver(tmp_path)
    database = tmp_path / "fixture.kdbx"
    database.write_bytes(b"test snapshot")
    monkeypatch.setattr(resolver, "_settings", lambda _: ({}, {}, {}))
    monkeypatch.setattr(resolver, "_command_settings", lambda *_: ([], str(database), 5))
    monkeypatch.setattr(resolver, "_master_password", lambda _: "mock-master")
    cli = Mock()
    monkeypatch.setattr(KeePassCredentialResolver, "_run_write_command", staticmethod(cli))
    return resolver, database, cli


def test_keepass_removal_resolves_single_title_and_passes_exact_path_to_cli(keeper):
    resolver, _database, cli = keeper
    cli.return_value = "Cloudflare/\nCloudflare/Conta de teste\n"

    snapshot = resolver.prepare_entry_removal("vault", "Conta de teste")
    assert snapshot.entry_path == "/Cloudflare/Conta de teste"
    assert resolver.remove_entry("vault", snapshot)

    cli.assert_called_with({}, {}, ["rm", "-q", "--", "__DATABASE__", "/Cloudflare/Conta de teste"],
                           "mock-master", modified_database=True)


def test_keepass_removal_rejects_ambiguous_titles_and_changed_contents(keeper):
    resolver, database, cli = keeper
    cli.return_value = "Cloudflare/Conta de teste\nBackup/Conta de teste\n"
    with pytest.raises(CredentialError) as failure:
        resolver.prepare_entry_removal("vault", "Conta de teste")
    assert failure.value.code == "entry_not_unique"

    snapshot = resolver.prepare_entry_removal("vault", ENTRY)
    database.write_bytes(b"changed after preflight")

    with pytest.raises(CredentialError) as failure:
        resolver.remove_entry("vault", snapshot)
    assert failure.value.code == "entry_changed"
    assert all(call.args[2][0] == "ls" for call in cli.call_args_list)


def test_keepass_removal_never_translates_literal_backslash_into_group_separator(keeper, monkeypatch):
    resolver, _database, cli = keeper
    cli.return_value = "Cloudflare/Conta de teste\n"
    literal = r"Cloudflare\Conta de teste"

    snapshot = resolver.prepare_entry_removal("vault", literal)
    assert not snapshot.entry_path
    assert not resolver.remove_entry("vault", snapshot)

    cli.return_value = f"Cloudflare/Conta de teste\n{literal}\n"
    snapshot = resolver.prepare_entry_removal("vault", literal)
    assert snapshot.entry_path == "/" + literal
    monkeypatch.setattr(resolver, "_settings", lambda _: ({}, {"allowed_entry_roots": ["Cloudflare"]}, {}))

    with pytest.raises(CredentialError) as failure:
        resolver.remove_entry("vault", snapshot)

    assert failure.value.code == "entry_denied"
    assert all(call.args[2][0] == "ls" for call in cli.call_args_list)
