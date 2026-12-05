from __future__ import annotations

from base64 import b32encode
import json
from uuid import uuid4

import pytest
from pykeepass import create_database

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.credentials import CredentialError
from onmyoji_daemon.mcp.credentials.profile_lock import vault_catalog_revision
from onmyoji_daemon.mcp.credentials.vault_browser import VaultBrowser, _totp_parameters


@pytest.fixture
def prepared_vault(tmp_path, monkeypatch):
    browser = VaultBrowser(tmp_path)
    password = "senha-mestra-de-teste"
    monkeypatch.setattr(browser.resolver, "_master_password", lambda _profile, **_kw: password)
    filename = tmp_path / "fixture.kdbx"
    database = create_database(filename, password=password)
    authorized = database.add_group(database.root_group, "Visível")
    private = database.add_group(database.root_group, "Privado")
    allowed = database.add_group(authorized, "Equipe")
    denied = database.add_entry(private, "Outra entrada", "usuario-privado", "senha-privada")
    archived = database.add_entry(allowed, "Excluído", "usuario-lixeira", "senha-lixeira")
    database.trash_entry(archived)
    owner = database.add_entry(allowed, "Portal", "usuario-teste", " senha-teste ",
                               otp="otpauth://totp/Portal?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&digits=8")
    second = database.add_entry(allowed, "Portal", "usuario-alternativo", "outra-senha", force_creation=True)
    single = database.add_entry(authorized, "Único", "usuario-unico", "senha-unica")
    database.add_entry(authorized, "Sem acesso", "usuario-vedado", "senha-vedada")
    database.add_entry(allowed, "Segmento/com barra", "usuario-ambíguo", "senha-ambígua")
    database.save()

    config = McpConfiguration(tmp_path)
    settings = config.credentials()
    settings["vaults"]["example"] = {"cli_command": ["keepassxc-cli"], "database": {"linux": str(filename), "windows": str(filename)}}
    auth = {"linux": {"mode": "command", "command": ["fixture"]}, "windows": {"mode": "windows_credential_manager", "target": "fixture"}}
    settings["profiles"]["restricted"] = {"vault": "example", "allowed_entry_roots": ["Visível/Equipe", "Visível/Único"], "auth": auth}
    settings["profiles"]["unrestricted"] = {"vault": "example", "allowed_entry_roots": [], "auth": auth}
    config.save_credentials(settings)
    return browser, vault_catalog_revision(tmp_path), database, authorized, allowed, owner, second, single, denied, archived


def test_group_listing_filters_roots_and_paginates_metadata(prepared_vault):
    browser, revision, database, authorized, allowed, owner, second, single, _, _ = prepared_vault
    root = browser.list_group("restricted", revision=revision)
    assert root["group"]["id"] == str(database.root_group.uuid)
    assert [node["id"] for node in root["groups"]] == [str(authorized.uuid)]
    assert root["entries"] == []

    first_page = browser.list_group("restricted", revision=revision, group_id=str(authorized.uuid), limit=1)
    assert first_page["groups"][0]["path"] == "Visível/Equipe"
    assert first_page["entries"] == []
    assert first_page["nextOffset"] == 1
    next_page = browser.list_group("restricted", revision=revision, group_id=str(authorized.uuid), offset=1, limit=1)
    assert next_page["groups"] == []
    assert next_page["entries"][0]["id"] == str(single.uuid)
    assert next_page["entries"][0]["path"] == "Visível/Único"
    assert next_page["nextOffset"] is None

    listing = browser.list_group("restricted", revision=revision, group_id=str(allowed.uuid))
    assert [node["id"] for node in listing["breadcrumbs"]] == [str(database.root_group.uuid), str(authorized.uuid)]
    assert {node["id"] for node in listing["entries"]} == {str(owner.uuid), str(second.uuid)}
    assert {node["path"] for node in listing["entries"]} == {None}
    assert {node["displayPath"] for node in listing["entries"]} == {"Visível/Equipe/Portal"}
    assert {node["id"] for node in listing["entries"] if node["hasTotp"]} == {str(owner.uuid)}
    serialized = json.dumps(listing, ensure_ascii=False)
    assert all(secret not in serialized for secret in ("usuario-", "senha-", "GEZDGNBV", "otp://", "Segmento/"))


def test_vault_reveals_only_the_selected_field_of_an_authorized_uuid(prepared_vault, monkeypatch):
    browser, revision, database, _, _, owner, second, _, denied, archived = prepared_vault
    original = database.filename.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.vault_browser.time.time", lambda: 59)

    assert browser.reveal("restricted", revision=revision, entry_id=str(owner.uuid), field="username") == {"value": "usuario-teste"}
    assert browser.reveal("restricted", revision=revision, entry_id=str(owner.uuid), field="password") == {"value": " senha-teste "}
    assert browser.reveal("restricted", revision=revision, entry_id=str(second.uuid), field="password") == {"value": "outra-senha"}
    assert browser.reveal("restricted", revision=revision, entry_id=str(owner.uuid), field="totp") == {"value": "94287082", "expiresAt": 60}

    for entry_id in (str(denied.uuid), str(uuid4())):
        with pytest.raises(CredentialError) as unavailable:
            browser.reveal("restricted", revision=revision, entry_id=entry_id, field="password")
        assert unavailable.value.code == "entry_not_found"
    with pytest.raises(CredentialError) as trashed:
        browser.reveal("unrestricted", revision=revision, entry_id=str(archived.uuid), field="password")
    assert trashed.value.code == "entry_not_found"
    with pytest.raises(CredentialError) as trash_group:
        browser.list_group("unrestricted", revision=revision, group_id=str(database.recyclebin_group.uuid))
    assert trash_group.value.code == "group_not_found"
    assert database.filename.read_bytes() == original


def test_vault_rejects_duplicate_ids_and_stale_profile_revision(prepared_vault, monkeypatch):
    browser, revision, database, _, allowed, owner, second, *_ = prepared_vault
    duplicate_id = owner.uuid
    second.uuid = duplicate_id
    database.save()

    listing = browser.list_group("restricted", revision=revision, group_id=str(allowed.uuid))
    assert all(entry["id"] != str(duplicate_id) for entry in listing["entries"])
    with pytest.raises(CredentialError) as duplicated:
        browser.reveal("restricted", revision=revision, entry_id=str(duplicate_id), field="password")
    assert duplicated.value.code == "entry_not_found"

    monkeypatch.setattr(browser.resolver, "_master_password", lambda *_args, **_kw: pytest.fail("A revisão anterior não autoriza acesso."))
    with pytest.raises(CredentialError) as stale:
        browser.list_group("restricted", revision="a" * 64)
    assert stale.value.code == "stale_revision"


def test_listed_references_distinguish_root_entries_and_literal_slashes(prepared_vault):
    browser, revision, database, _, allowed, *_ = prepared_vault
    root_entry = database.add_entry(database.root_group, "Portal", "usuario-na-raiz", "senha-na-raiz")
    nested = database.add_group(allowed, "Segmento")
    database.add_entry(nested, "com barra", "usuario-nativo", "senha-nativa")
    database.save()

    root = browser.list_group("unrestricted", revision=revision)
    assert [(entry["id"], entry["path"]) for entry in root["entries"]] == [(str(root_entry.uuid), "/Portal")]
    listing = browser.list_group("restricted", revision=revision, group_id=str(nested.uuid))
    assert listing["entries"][0]["path"] is None
    assert listing["entries"][0]["displayPath"] == "Visível/Equipe/Segmento/com barra"


def test_existing_totp_formats_only_reveal_codes_and_expiry(prepared_vault, monkeypatch):
    browser, revision, database, _, allowed, *_ = prepared_vault
    seed = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    legacy = database.add_entry(allowed, "KeePassXC legado", "", "")
    legacy.set_custom_property("TOTP Seed", seed, protect=True)
    legacy.set_custom_property("TOTP Settings", "30;8")
    native = database.add_entry(allowed, "KeePass2", "", "")
    native.set_custom_property("TimeOtp-Secret-Base32", seed, protect=True)
    native.set_custom_property("TimeOtp-Length", "8")
    native.set_custom_property("TimeOtp-Algorithm", "HMAC-SHA-1")
    plugin = database.add_entry(allowed, "KeeOtp", "", "", otp=f"key={seed}&size=8&step=30")
    steam = database.add_entry(allowed, "Steam", "", "", otp=f"otpauth://totp/Steam?secret={seed}&encoder=steam&digits=5")
    database.save()
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.vault_browser.time.time", lambda: 59)

    listing = browser.list_group("restricted", revision=revision, group_id=str(allowed.uuid))
    assert all(entry["hasTotp"] for entry in listing["entries"] if entry["id"] in {str(item.uuid) for item in (legacy, native, plugin, steam)})
    for item in (legacy, native, plugin):
        assert browser.reveal("restricted", revision=revision, entry_id=str(item.uuid), field="totp") == {"value": "94287082", "expiresAt": 60}
    assert browser.reveal("restricted", revision=revision, entry_id=str(steam.uuid), field="totp") == {"value": "PV9M4", "expiresAt": 60}
    assert seed not in json.dumps(listing)


@pytest.mark.parametrize(("algorithm", "length", "expected"), [("SHA1", 20, "94287082"), ("SHA256", 32, "46119246"), ("SHA512", 64, "90693936")])
def test_totp_uses_rfc6238_vectors_and_configured_period(monkeypatch, algorithm, length, expected):
    secret = b32encode((b"1234567890" * 7)[:length]).decode("ascii").rstrip("=")
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.vault_browser.time.time", lambda: 89)
    parameters = _totp_parameters(f"otpauth://totp/Portal?secret={secret}&algorithm={algorithm}&digits=8&period=45")
    assert parameters is not None
    assert parameters.current() == {"value": expected, "expiresAt": 90}


@pytest.mark.parametrize("query", ["secret=018", "secret=MY&period=0", "secret=MY&digits=20", "secret=MY&algorithm=MD5", "secret=MY&secret=MY"])
def test_totp_rejects_invalid_parameters(query):
    assert _totp_parameters(f"otpauth://totp/Portal?{query}") is None
