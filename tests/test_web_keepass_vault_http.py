"""Exercita listagem e revelação KeePass com o portal e o Gateway reais."""

from __future__ import annotations

from base64 import b32decode
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
import hmac
import json
from pathlib import Path
from time import time
from uuid import UUID

import pytest

from tests.test_web_keepass_access_http import (
    ACCESS, GENERIC_FAILURE, gateway_events, install_test_keepass_gateway, read_chooser, screen_lock, submit,
)
from tests.test_web_keepass_http import (
    ADMIN_SESSION_DIRECTORY, JSON_HEADERS, PASSWORD, ROUTE as SETTINGS,
    SETTINGS_DECOY, SETTINGS_PASSWORD, keepass_panel, post_keepass, read_keepass, unlock_keepass_settings,
)
from tests.web_admin_http import csrf_from, new_browser, open_panel, sign_in


PROFILE = "interno"
OPEN_EVENTS = ["catalog", "provider:read"]
USERNAME = "conta-privada-da-fixture"
ENTRY_PASSWORD = "senha-da-entrada-privada-fixture"
DUPLICATE_PASSWORD = "senha-distinta-do-titulo-duplicado"
HIDDEN_PASSWORD = "senha-privada-fora-da-raiz"
PRIVATE_URL = "https://endereco-privado.invalid"
PRIVATE_NOTES = "anotação privada fora da projeção"
CUSTOM_NAME = "Chave do equipamento"
CUSTOM_VALUE = "segredo personalizado da fixture"
PLAIN_CUSTOM_NAME = "Etiqueta"
PLAIN_CUSTOM_VALUE = "equipamento descartável de validação"
ATTACHMENT_NAME = "anotação.txt"
ATTACHMENT_CONTENT = "texto que pertence apenas ao anexo"
ENTRY_TAG = "tag de validação da fixture"
LEGACY_TOTP_KEY = "TimeOtp-Secret-Base32"
LEGACY_TOTP_SEED = "JBSWY3DPAHPK3PXQ"
TOTP_SEED = "JBSWY3DPEHPK3PXP"
TOTP_PERIOD = 45
TOTP_URI = (
    f"otpauth://totp/Portal:prova?secret={TOTP_SEED}"
    f"&issuer=Portal&algorithm=SHA256&digits=8&period={TOTP_PERIOD}"
)
PRIVATE_VALUES = (
    USERNAME, ENTRY_PASSWORD, DUPLICATE_PASSWORD, HIDDEN_PASSWORD, PRIVATE_URL, PRIVATE_NOTES, TOTP_SEED, TOTP_URI,
    CUSTOM_VALUE, PLAIN_CUSTOM_VALUE, ATTACHMENT_CONTENT, ENTRY_TAG, LEGACY_TOTP_SEED,
)

@dataclass(frozen=True)
class VaultObjects:
    path: Path
    root: str
    parent: str
    allowed: str
    excluded: str
    first: str
    duplicate: str
    hidden: str
    paginated: str


def populate_vault(pykeepass, path: Path) -> VaultObjects:
    database = pykeepass.create_database(str(path), password=PASSWORD)
    parent = database.add_group(database.root_group, "Equipe")
    allowed = database.add_group(parent, "Serviços")
    excluded = database.add_group(parent, "Serviços Privados")
    first = database.add_entry(allowed, "Principal", USERNAME, ENTRY_PASSWORD,
                               url=PRIVATE_URL, notes=PRIVATE_NOTES, otp=TOTP_URI, tags=[ENTRY_TAG])
    first.set_custom_property(CUSTOM_NAME, CUSTOM_VALUE, protect=True)
    first.set_custom_property(PLAIN_CUSTOM_NAME, PLAIN_CUSTOM_VALUE)
    first.set_custom_property(LEGACY_TOTP_KEY, LEGACY_TOTP_SEED, protect=True)
    attachment = database.add_binary(ATTACHMENT_CONTENT.encode("utf-8"))
    first.add_attachment(attachment, ATTACHMENT_NAME)
    duplicate = database.add_entry(allowed, "Principal", "", DUPLICATE_PASSWORD, force_creation=True)
    hidden = database.add_entry(excluded, "Fora do perfil", "", HIDDEN_PASSWORD)
    paginated = database.add_group(allowed, "Paginação")
    for number in range(101):
        database.add_entry(paginated, f"Entrada {number:03d}", "", "", force_creation=True)
    database.save()
    return VaultObjects(path, str(database.root_group.uuid), str(parent.uuid), str(allowed.uuid),
                        str(excluded.uuid), str(first.uuid), str(duplicate.uuid), str(hidden.uuid), str(paginated.uuid))


@pytest.fixture
def vault_panel(keepass_panel):
    pykeepass = pytest.importorskip("pykeepass")
    root, url, server = keepass_panel
    install_test_keepass_gateway(root)

    browser, _ = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=server))
    unlock_keepass_settings(browser, url, csrf)
    revision, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, revision, "create", name=PROFILE, mode="local", executable="native",
                 roots="Equipe/Serviços", password=PASSWORD, password_confirmation=PASSWORD)
    path = root / f"configs/mcp/vaults/{PROFILE}.kdbx"
    return root, url, browser, csrf, populate_vault(pykeepass, path)


def no_entry_secrets(reply, *, allowed: tuple[str, ...] = ()) -> None:
    serialized = json.dumps(reply, ensure_ascii=False)
    leaked = any(value not in allowed and value in serialized for value in PRIVATE_VALUES)
    assert not leaked, "A resposta contém uma credencial além do campo autorizado."


def vault_request(browser, url: str, csrf: str, grant: str, action: str, expected: int = 200, *,
                  route: str = ACCESS, profile: str = PROFILE, **fields) -> dict:
    status, headers, body = open_panel(browser, url, route, {
        "action": f"keepass-vault:{action}", "csrf": csrf, "revision": "", "grant": grant, "profile": profile, **fields,
    }, headers=JSON_HEADERS)
    assert status == expected, f"{route}: {action} retornou HTTP {status}"
    assert headers.get_content_type() == "application/json"
    assert "no-store" in headers.get("Cache-Control", "")
    result = json.loads(body)
    assert result["ok"] is (expected == 200)
    if action in {"catalog", "browse", "search"} or expected != 200:
        no_entry_secrets(result)
    return result


class PreloadedCatalog(HTMLParser):
    def __init__(self, markup: str) -> None:
        super().__init__()
        self.catalog: dict | None = None
        self.feed(markup)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        fields = dict(attributes)
        if fields.get("id") == "keepass-vault" and (catalog := fields.get("data-keepass-vault-initial")):
            assert self.catalog is None
            self.catalog = json.loads(catalog)


def open_real_vault(root: Path, browser, url: str, csrf: str) -> tuple[str, dict]:
    before = gateway_events(root)
    submit(browser, url, csrf, "unlock", password=SETTINGS_PASSWORD)
    chooser = read_chooser(browser, url)
    grant = chooser.require_grant("access").token
    opened = submit(browser, url, csrf, "open", name=PROFILE, revision=chooser.revision, grant=grant)
    assert gateway_events(root) == before + OPEN_EVENTS
    no_entry_secrets(opened)
    catalog = PreloadedCatalog(opened["markup"]).catalog
    assert catalog is not None
    no_entry_secrets(catalog)
    return grant, catalog


def test_vault_browses_only_allowed_metadata_and_reveals_one_field_on_demand(vault_panel) -> None:
    root, url, browser, csrf, vault = vault_panel
    original_database = vault.path.read_bytes()
    grant, catalog = open_real_vault(root, browser, url, csrf)
    scratch = root / "tmp/web-ui"
    before = {path.relative_to(scratch) for path in scratch.rglob("*") if path.is_file()}

    assert catalog["rootId"] == vault.root
    assert {group["id"]: group["parentId"] for group in catalog["groups"]} == {
        vault.root: None, vault.parent: vault.root, vault.allowed: vault.parent, vault.paginated: vault.allowed,
    }
    assert {entry["id"] for entry in catalog["entries"] if entry["groupId"] == vault.allowed} == {
        vault.first, vault.duplicate,
    }
    assert [entry["name"] for entry in catalog["entries"] if entry["groupId"] == vault.paginated] == [
        f"Entrada {number:03d}" for number in range(101)
    ]
    assert len(catalog["entries"]) == 103 and all(entry["id"] != vault.hidden for entry in catalog["entries"])
    assert catalog == vault_request(browser, url, csrf, grant, "catalog")["data"]

    top = vault_request(browser, url, csrf, grant, "browse")["data"]
    assert top == vault_request(browser, url, csrf, grant, "browse", group_id="")["data"]
    assert top["group"]["id"] == vault.root
    assert top["breadcrumbs"] == [] and top["entries"] == []
    assert [(group["id"], group["name"]) for group in top["groups"]] == [(vault.parent, "Equipe")]
    department = vault_request(browser, url, csrf, grant, "browse", group_id=vault.parent)["data"]
    assert [group["id"] for group in department["groups"]] == [vault.allowed]

    allowed = vault_request(browser, url, csrf, grant, "browse", group_id=vault.allowed)["data"]
    assert [item["id"] for item in allowed["breadcrumbs"]] == [vault.root, vault.parent]
    assert [group["id"] for group in allowed["groups"]] == [vault.paginated]
    assert len(allowed["entries"]) == 2
    by_id = {entry["id"]: entry for entry in allowed["entries"]}
    assert by_id.keys() == {vault.first, vault.duplicate}
    assert all(entry["name"] == "Principal" and entry["path"] is None for entry in by_id.values())
    assert {key: by_id[vault.first][key] for key in ("hasUsername", "hasPassword", "hasTotp")} == {
        "hasUsername": True, "hasPassword": True, "hasTotp": True,
    }
    assert {key: by_id[vault.duplicate][key] for key in ("hasUsername", "hasPassword", "hasTotp")} == {
        "hasUsername": False, "hasPassword": True, "hasTotp": False,
    }

    first_page = vault_request(browser, url, csrf, grant, "browse", group_id=vault.paginated)["data"]
    assert len(first_page["entries"]) == 100 and first_page["nextOffset"] == 100
    last_page = vault_request(browser, url, csrf, grant, "browse", group_id=vault.paginated,
                              offset=first_page["nextOffset"])["data"]
    assert [entry["name"] for entry in last_page["entries"]] == ["Entrada 100"]
    assert last_page["nextOffset"] is None

    unknown = str(UUID(int=42))
    excluded = vault_request(browser, url, csrf, grant, "browse", 422, group_id=vault.excluded)
    assert excluded == vault_request(browser, url, csrf, grant, "browse", 422, group_id=unknown)
    inaccessible = vault_request(browser, url, csrf, grant, "reveal", 422, entry_id=vault.hidden, field="password")
    assert inaccessible == vault_request(browser, url, csrf, grant, "reveal", 422, entry_id=unknown, field="password")
    vault_request(browser, url, csrf, grant, "browse", 400, group_id="não é UUID")
    vault_request(browser, url, csrf, grant, "reveal", 400, entry_id=vault.first, field="notes")

    for identifier, field, value in ((vault.first, "username", USERNAME), (vault.first, "password", ENTRY_PASSWORD),
                                      (vault.duplicate, "password", DUPLICATE_PASSWORD)):
        reply = vault_request(browser, url, csrf, grant, "reveal", entry_id=identifier, field=field)
        assert reply["data"]["value"] == value
        assert set(reply["data"]) <= {"value", "expiresAt"}
        no_entry_secrets(reply, allowed=(value,))

    start = time()
    reply = vault_request(browser, url, csrf, grant, "reveal", entry_id=vault.first, field="totp")
    no_entry_secrets(reply)
    clock = reply["serverTimeMs"]
    assert type(clock) is int and clock // 1000 == reply["serverTime"]
    expiration = reply["data"]["expiresAt"]
    assert type(expiration) is int and start < expiration <= time() + TOTP_PERIOD
    assert expiration % TOTP_PERIOD == 0
    counter = expiration // TOTP_PERIOD - 1
    digest = hmac.digest(b32decode(TOTP_SEED), counter.to_bytes(8, "big"), "sha256")
    offset = digest[-1] & 15
    value = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    assert reply["data"]["value"] == f"{value % 10**8:08d}"

    assert vault.path.read_bytes() == original_database
    assert {path.relative_to(scratch) for path in scratch.rglob("*") if path.is_file()} == before
    sessions = list((root / ADMIN_SESSION_DIRECTORY).glob("sess_*"))
    assert sessions
    for path in sessions:
        no_entry_secrets(path.read_text(encoding="utf-8"))


def test_vault_searches_all_allowed_paths_and_details_mask_protected_fields(vault_panel) -> None:
    root, url, browser, csrf, vault = vault_panel
    grant, _ = open_real_vault(root, browser, url, csrf)

    search = vault_request(browser, url, csrf, grant, "search", query="  PRINCIPAL    servicos EqUiPe  ")["data"]
    assert {entry["id"] for entry in search["entries"]} == {vault.first, vault.duplicate}
    assert search["nextOffset"] is None
    for query in ("principal inexistente", "fora do perfil", USERNAME, PRIVATE_NOTES, CUSTOM_VALUE):
        empty = vault_request(browser, url, csrf, grant, "search", query=query)["data"]
        assert empty["entries"] == [] and empty["nextOffset"] is None
    vault_request(browser, url, csrf, grant, "search", 400, query="  ")

    entries = vault_request(browser, url, csrf, grant, "search", query="entrada paginacao")["data"]
    assert len(entries["entries"]) == 100 and entries["nextOffset"] == 100
    final = vault_request(browser, url, csrf, grant, "search", query="paginacao ENTRADA", offset=100)["data"]
    assert [entry["name"] for entry in final["entries"]] == ["Entrada 100"]
    assert final["nextOffset"] is None

    reply = vault_request(browser, url, csrf, grant, "details", entry_id=vault.first)
    no_entry_secrets(reply, allowed=(USERNAME, PRIVATE_URL, PRIVATE_NOTES, ENTRY_TAG, PLAIN_CUSTOM_VALUE))
    details = reply["data"]
    assert details["uuid"] == vault.first and details["name"] == "Principal"
    assert details["path"] is None and details["displayPath"] == "Equipe/Serviços/Principal"
    assert (details["username"], details["url"], details["notes"], details["tags"]) == (
        USERNAME, PRIVATE_URL, PRIVATE_NOTES, [ENTRY_TAG],
    )
    assert details["hasPassword"] is True and details["hasTotp"] is True
    assert datetime.fromisoformat(details["createdAt"]).utcoffset().total_seconds() == 0
    assert details["expiresAt"] is None
    assert details["attachments"] == [{"name": ATTACHMENT_NAME}]
    custom = {field["name"]: field for field in details["customFields"]}
    assert custom == {
        CUSTOM_NAME: {"name": CUSTOM_NAME, "protected": True},
        PLAIN_CUSTOM_NAME: {"name": PLAIN_CUSTOM_NAME, "protected": False, "value": PLAIN_CUSTOM_VALUE},
    }
    protected = vault_request(browser, url, csrf, grant, "reveal", entry_id=vault.first, field="custom", key=CUSTOM_NAME)
    assert protected["data"] == {"value": CUSTOM_VALUE}
    no_entry_secrets(protected, allowed=(CUSTOM_VALUE,))
    for key in (LEGACY_TOTP_KEY, PLAIN_CUSTOM_NAME):
        vault_request(browser, url, csrf, grant, "reveal", 422, entry_id=vault.first, field="custom", key=key)

    absent = str(UUID(int=43))
    forbidden = vault_request(browser, url, csrf, grant, "details", 422, entry_id=vault.hidden)
    assert forbidden == vault_request(browser, url, csrf, grant, "details", 422, entry_id=absent)


def test_vault_endpoints_require_current_real_access_and_a_selected_profile(vault_panel) -> None:
    root, url, browser, csrf, vault = vault_panel
    arbitrary_grant = "f" * 64
    vault_request(browser, url, csrf, arbitrary_grant, "catalog", 403)
    vault_request(browser, url, csrf, arbitrary_grant, "browse", 403)
    vault_request(browser, url, csrf, arbitrary_grant, "reveal", 403, entry_id=vault.first, field="password")

    submit(browser, url, csrf, "unlock", password=SETTINGS_DECOY)
    chooser = read_chooser(browser, url)
    decoy = chooser.require_grant("access")
    failure = submit(browser, url, csrf, "open", 422, name=PROFILE, revision=chooser.revision, grant=decoy.token)
    assert failure["message"]["text"] == GENERIC_FAILURE
    assert "data-keepass-vault-initial" not in failure.get("markup", "")
    vault_request(browser, url, csrf, decoy.token, "catalog", 403)
    vault_request(browser, url, csrf, decoy.token, "browse", 403)
    vault_request(browser, url, csrf, decoy.token, "reveal", 403, entry_id=vault.first, field="password")
    vault_request(browser, url, csrf, decoy.token, "search", 403, query="Principal")
    vault_request(browser, url, csrf, decoy.token, "details", 403, entry_id=vault.first)

    submit(browser, url, csrf, "unlock", password=SETTINGS_PASSWORD)
    chooser = read_chooser(browser, url)
    initial_grant = chooser.require_grant("access")
    stale = submit(browser, url, csrf, "open", 403, name=PROFILE, revision=chooser.revision, grant=decoy.token)
    assert "markup" not in stale
    vault_request(browser, url, csrf, initial_grant.token, "catalog", 403)
    vault_request(browser, url, csrf, initial_grant.token, "browse", 403)
    vault_request(browser, url, csrf, initial_grant.token, "reveal", 403, entry_id=vault.first, field="password")
    vault_request(browser, url, csrf, initial_grant.token, "search", 403, query="Principal")
    vault_request(browser, url, csrf, initial_grant.token, "details", 403, entry_id=vault.first)
    assert gateway_events(root) == []
    submit(browser, url, csrf, "open", name=PROFILE, revision=chooser.revision, grant=initial_grant.token)
    assert gateway_events(root) == OPEN_EVENTS

    vault_request(browser, url, csrf, initial_grant.token, "browse", 403, route=SETTINGS)
    vault_request(browser, url, csrf, initial_grant.token, "reveal", 403, route=SETTINGS,
                  entry_id=vault.first, field="password")
    vault_request(browser, url, csrf, initial_grant.token, "browse", 403, profile="perfil-de-outra-aba")
    vault_request(browser, url, csrf, initial_grant.token, "reveal", 403, profile="perfil-de-outra-aba",
                  entry_id=vault.first, field="password")
    vault_request(browser, url, "csrf-invalido", initial_grant.token, "reveal", 403,
                  entry_id=vault.first, field="password")
    assert gateway_events(root) == OPEN_EVENTS

    screen_lock(browser, url, csrf, initial_grant)
    current_grant, _ = open_real_vault(root, browser, url, csrf)
    assert current_grant != initial_grant.token
    vault_request(browser, url, csrf, initial_grant.token, "catalog", 403)
    vault_request(browser, url, csrf, initial_grant.token, "browse", 403)
    vault_request(browser, url, csrf, initial_grant.token, "reveal", 403, entry_id=vault.first, field="password")
    assert gateway_events(root) == OPEN_EVENTS * 2
    assert vault_request(browser, url, csrf, current_grant, "browse")["data"]["group"]["id"] == vault.root

    revision, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, revision, "update", name=PROFILE, database=str(vault.path),
                 executable="current", roots="Equipe/Serviços Privados")
    before_stale_catalog = gateway_events(root)
    vault_request(browser, url, csrf, current_grant, "reveal", 403, entry_id=vault.first, field="password")
    assert gateway_events(root) == before_stale_catalog + ["reveal"]
    assert read_chooser(browser, url).grant is None
