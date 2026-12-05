from __future__ import annotations

from base64 import b32encode
from datetime import datetime, timezone
import json
from uuid import uuid4

from lxml.etree import SubElement
import pytest
from pykeepass import PyKeePass, create_database

from onmyoji_daemon.gateway.keepass import _execute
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


def test_catalog_opens_vault_once_and_returns_all_allowed_metadata(prepared_vault, monkeypatch):
    browser, revision, database, authorized, allowed, owner, second, single, denied, archived = prepared_vault
    beta = database.add_group(allowed, "Beta")
    alpha = database.add_group(allowed, "alfa")
    added = [database.add_entry(alpha, f"Item {number:03d}", "usuario-extra", "senha-extra") for number in reversed(range(105))]
    database.save()
    opened = []

    def open_database(filename, **options):
        opened.append(filename)
        return PyKeePass(filename, **options)

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.vault_browser.PyKeePass", open_database)
    catalog = _execute(browser, "catalog", {"profile": "restricted", "revision": revision})

    assert opened == [database.filename]
    assert catalog["rootId"] == str(database.root_group.uuid)
    assert [(node["id"], node["parentId"]) for node in catalog["groups"]] == [
        (str(database.root_group.uuid), None), (str(authorized.uuid), str(database.root_group.uuid)),
        (str(allowed.uuid), str(authorized.uuid)), (str(alpha.uuid), str(allowed.uuid)), (str(beta.uuid), str(allowed.uuid)),
    ]
    entries = catalog["entries"]
    assert len(entries) == 108
    assert entries[0]["id"] == str(single.uuid) and entries[0]["groupId"] == str(authorized.uuid)
    assert {entry["id"] for entry in entries[1:3]} == {str(owner.uuid), str(second.uuid)}
    assert all(entry["path"] is None and entry["groupId"] == str(allowed.uuid) for entry in entries[1:3])
    assert [entry["id"] for entry in entries[3:]] == [str(entry.uuid) for entry in reversed(added)]
    assert all(entry["groupId"] == str(alpha.uuid) for entry in entries[3:])
    serialized = json.dumps(catalog, ensure_ascii=False)
    assert all(value not in serialized for value in (str(denied.uuid), str(archived.uuid), "usuario-", "senha-", "GEZDGNBV"))


def test_search_matches_tokens_across_paths_without_exposing_fields(prepared_vault):
    browser, revision, _, _, _, owner, second, single, *_ = prepared_vault
    permission = {"profile": "restricted", "revision": revision}
    both = _execute(browser, "search", permission | {"query": "pORtaL VISIVEL   équiP"})
    assert {entry["id"] for entry in both["entries"]} == {str(owner.uuid), str(second.uuid)}
    assert both["nextOffset"] is None
    assert all("username" not in item and "password" not in item and "notes" not in item for item in both["entries"])

    unique = browser.search("restricted", revision=revision, query="Unico\tvisível")
    assert [entry["id"] for entry in unique["entries"]] == [str(single.uuid)]
    for excluded in ("privado", "excluído", "usuario-teste", "senha-teste", "segmento", "inexistente portal"):
        assert browser.search("restricted", revision=revision, query=excluded) == {"entries": [], "nextOffset": None}

    first = browser.search("restricted", revision=revision, query="portal", limit=1)
    second_page = browser.search("restricted", revision=revision, query="portal", limit=1, offset=first["nextOffset"])
    assert first["nextOffset"] == 1 and second_page["nextOffset"] is None
    assert first["entries"] + second_page["entries"] == both["entries"]
    with pytest.raises(CredentialError) as empty:
        browser.search("restricted", revision=revision, query="  \n\t")
    assert empty.value.code == "invalid_query"


def test_details_and_protected_custom_reveal_only_return_current_allowed_data(prepared_vault):
    browser, revision, database, _, _, owner, _, _, denied, archived = prepared_vault
    owner.password = "credencial-do-historico"
    owner.save_history()
    owner.password = "credencial-atual"
    owner.url = "https://example.test/portal"
    owner.notes = "Linha um\nLinha dois"
    owner.tags = ["Equipe", "Onmyōji"]
    owner.expiry_time = datetime(2030, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    owner.expires = True
    owner.set_custom_property("Informação", "visível")
    owner.set_custom_property("Protegido", "valor-protegido", protect=True)
    owner.set_custom_property("TOTP Seed", "seed-legada", protect=True)
    owner.set_custom_property("TimeOtp-Secret-Base32", "seed-nativa", protect=True)
    owner.set_custom_property("Chave auxiliar", "otpauth://totp/Outra?secret=seed-auxiliar")
    attachment = database.add_binary(b"conteudo-privado-de-anexo")
    owner.add_attachment(attachment, "prova.txt")

    # A biblioteca interpola nomes em XPath no setter. Um KDBX padrão aceita a chave literal.
    for name, value in [('Chave "exata"', "literal-protegido"), ('Duplicado', "primeiro"), ('Duplicado', "segundo")]:
        element = SubElement(owner._element, "String")
        SubElement(element, "Key").text = name
        SubElement(element, "Value", Protected="True").text = value
    database.save()

    permission = {"profile": "restricted", "revision": revision, "entry_id": str(owner.uuid)}
    details = _execute(browser, "details", permission)
    assert details["uuid"] == str(owner.uuid) and details["path"] is None
    assert details["displayPath"] == "Visível/Equipe/Portal"
    assert details["username"] == "usuario-teste" and details["hasPassword"] is True and details["hasTotp"] is True
    assert details["url"] == "https://example.test/portal" and details["notes"] == "Linha um\nLinha dois"
    assert details["tags"] == ["Equipe", "Onmyōji"]
    assert details["expiresAt"] == "2030-02-03T04:05:06Z"
    assert all(details[field].endswith("Z") for field in ("createdAt", "modifiedAt", "accessedAt"))
    assert details["attachments"] == [{"name": "prova.txt"}]
    assert details["customFields"] == [
        {"name": "Informação", "protected": False, "value": "visível"},
        {"name": "Protegido", "protected": True},
        {"name": 'Chave "exata"', "protected": True},
    ]
    serialized = json.dumps(details, ensure_ascii=False)
    assert all(secret not in serialized for secret in ("credencial-", "conteudo-privado", "valor-protegido", "literal-protegido", "seed-", "GEZDGNBV"))

    custom = permission | {"field": "custom"}
    assert _execute(browser, "reveal", custom | {"key": "Protegido"}) == {"value": "valor-protegido"}
    assert _execute(browser, "reveal", custom | {"key": 'Chave "exata"'}) == {"value": "literal-protegido"}
    for reserved in ("Password", "otp", "TOTP Seed", "TimeOtp-Secret-Base32"):
        with pytest.raises(CredentialError) as forbidden:
            _execute(browser, "reveal", custom | {"key": reserved})
        assert forbidden.value.code == "invalid_field"
    for unavailable in ("Informação", "Duplicado", "Chave auxiliar", "Ausente"):
        with pytest.raises(CredentialError) as missing:
            _execute(browser, "reveal", custom | {"key": unavailable})
        assert missing.value.code == "secret_not_found"
    for unavailable in (denied.uuid, archived.uuid, uuid4()):
        with pytest.raises(CredentialError) as no_entry:
            _execute(browser, "details", permission | {"entry_id": str(unavailable)})
        assert no_entry.value.code == "entry_not_found"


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
