"""Verifica a autorização de acesso ao KeePass pelo portal PHP e pelo backend real."""
from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
from time import perf_counter

import pytest

from tests.test_web_keepass_http import (
    JSON_HEADERS, PASSWORD, ROUTE as SETTINGS, SETTINGS_DECOY as DECOY, SETTINGS_PASSWORD as REAL,
    assert_private, configured_passwords, keepass_panel, post_keepass, read_keepass,
)
from tests.web_admin_http import csrf_from, new_browser, open_panel, sign_in


ACCESS = "/?section=keepass-access"
MINIMUM_REAL = "abçdêf"
MINIMUM_DECOY = "4837"
REPLACEMENT = "nova-chave-real-do-painel-ç-" * 20 + "fim"
REPLACEMENT_DECOY = "nova-chave-alternativa-do-painel-ç"
GENERIC_FAILURE = "Falha ao acessar o KeePass. Verifique a versão da ferramenta."
SETTINGS_TOOL_NOT_FOUND = "Não foi possível localizar a ferramenta KeePassXC. Verifique a instalação."

BRIDGE_TRACE = """
def record(event):
    with (fixture / 'access.trace').open('a', encoding='utf-8') as trace:
        trace.write(event + '\\n')


read_provider = KeePassCredentialResolver._master_password


def trace_provider(self, profile, **kwargs):
    record('provider:read')
    return read_provider(self, profile, **kwargs)


KeePassCredentialResolver._master_password = trace_provider
record('bridge:' + sys.argv[3])
"""

CLI_TRACE = """
from pathlib import Path
import sys

with Path(__file__).with_name('access.trace').open('a', encoding='utf-8') as trace:
    trace.write('cli:' + sys.argv[1] + '\\n')
"""


@pytest.fixture
def access_panel(keepass_panel):
    root, url, server = keepass_panel
    bridge = root / "onmyoji-daemon/src/onmyoji_daemon/mcp/credentials/web.py"
    contents = bridge.read_text(encoding="utf-8")
    invoke = "raise SystemExit(web_real.main())"
    assert contents.count(invoke) == 1
    bridge.write_text(contents.replace(invoke, BRIDGE_TRACE + invoke), encoding="utf-8")

    cli = root / "tmp/keepass-fixture/cli.py"
    cli.write_text(CLI_TRACE + cli.read_text(encoding="utf-8"), encoding="utf-8")
    return root, url, server


class Chooser(HTMLParser):
    """Lê o formulário do seletor que o portal apresenta após desbloquear."""

    def __init__(self, body: str) -> None:
        super().__init__()
        self.panel = False
        self.in_select = False
        self.option_value = ""
        self.label = ""
        self.options: list[tuple[str, str]] = []
        self.revisions: set[str] = set()
        self.feed(body)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        fields = dict(attributes)
        if fields.get("id") == "keepass-access-panel":
            self.panel = True
        if tag == "select" and fields.get("name") == "name":
            self.in_select = True
        if tag == "option" and self.in_select:
            self.option_value = fields.get("value") or ""
            self.label = ""
        if tag == "input" and fields.get("name") == "revision" and (revision := fields.get("value")):
            self.revisions.add(revision)

    def handle_data(self, data: str) -> None:
        if self.option_value:
            self.label += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "option" and self.option_value:
            self.options.append((self.option_value, self.label.strip()))
            self.option_value = ""
        if tag == "select":
            self.in_select = False

    @property
    def values(self) -> list[str]:
        return [value for value, _ in self.options]

    @property
    def revision(self) -> str:
        assert len(self.revisions) == 1
        return next(iter(self.revisions))


def verify_secret_absence(body: str) -> None:
    assert_private(body)
    assert all(value not in body for value in (MINIMUM_REAL, REPLACEMENT, REPLACEMENT_DECOY))


def read_chooser(browser, url: str) -> Chooser:
    status, _, page = open_panel(browser, url, ACCESS)
    assert status == 200
    verify_secret_absence(page)
    chooser = Chooser(page)
    assert chooser.panel
    return chooser


def submit(browser, url: str, csrf: str, action: str, expected: int = 200, *, revision: str = "", **fields) -> dict:
    route = SETTINGS if action == "configure" else ACCESS
    status, headers, body = open_panel(browser, url, route, {
        "action": "keepass-access:" + action, "csrf": csrf, "revision": revision, **fields,
    }, headers=JSON_HEADERS)
    assert status == expected, body
    assert headers.get_content_type() == "application/json"
    verify_secret_absence(body)
    result = json.loads(body)
    assert result["ok"] is (expected == 200)
    return result


def read_protected_settings(browser, url: str, route: str = SETTINGS, *, fragment: bool = False) -> str:
    status, _, page = open_panel(browser, url, route, headers=JSON_HEADERS if fragment else None)
    assert status == 200
    verify_secret_absence(page)
    if fragment:
        page = json.loads(page)["markup"]
    assert all(marker not in page for marker in ('id="keepass-row-', 'id="keepass-editor"', 'value="keepass:'))
    return page


def add_profile(browser, url: str, csrf: str, name: str) -> None:
    revision, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, revision, "create", name=name, mode="local", executable="native",
                 roots="", password=PASSWORD, password_confirmation=PASSWORD)


def read_events(root: Path) -> list[str]:
    trace = root / "tmp/keepass-fixture/access.trace"
    return trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []


def test_tool_decoy_keeps_its_chooser_and_settings_decoy_never_loads_profiles(access_panel) -> None:
    root, url, server = access_panel
    administrator, _ = new_browser()
    csrf = csrf_from(sign_in(administrator, url, server=server))
    assert 'value="keepass-access:configure"' in read_protected_settings(administrator, url)
    post_keepass(administrator, url, csrf, "0" * 64, "test", 403, name="acessivel")
    assert read_events(root) == []
    submit(administrator, url, csrf, "configure", 422, **configured_passwords(real="áêîôç"))
    submit(administrator, url, csrf, "configure", 422, **configured_passwords(decoy="é4ç"))
    credentials = root / "configs/web-ui/keepass-unlock.json"
    assert not credentials.exists()
    submit(administrator, url, csrf, "configure", **configured_passwords(MINIMUM_REAL, MINIMUM_DECOY))
    record = json.loads(credentials.read_text(encoding="utf-8"))
    assert MINIMUM_DECOY not in record.values()
    assert 'value="keepass-settings:unlock"' in read_protected_settings(administrator, url)
    post_keepass(administrator, url, "csrf-invalido", "", "unlock", 403, namespace="keepass-settings", password=MINIMUM_REAL)
    assert read_events(root) == []
    real_settings = post_keepass(administrator, url, csrf, "", "unlock", namespace="keepass-settings", password=MINIMUM_REAL)
    assert read_chooser(administrator, url).values == []
    add_profile(administrator, url, csrf, "acessivel")
    add_profile(administrator, url, csrf, "inacessivel")
    (root / "configs/mcp/vaults/inacessivel.kdbx").write_bytes(b"cofre que o CLI deve recusar")
    catalog_revision, listing = read_keepass(administrator, url)
    assert 'value="keepass-access:diagnose"' not in listing
    catalog = root / "configs/mcp/credentials.toml"
    original_catalog = catalog.read_bytes()

    decoy, _ = new_browser()
    decoy_csrf = csrf_from(sign_in(decoy, url))
    assert read_chooser(decoy, url).values == []
    before_decoy = len(read_events(root))
    unlocked = submit(decoy, url, decoy_csrf, "unlock", password=MINIMUM_DECOY)
    assert f'value="{MINIMUM_DECOY}"' not in unlocked["markup"]
    decoy_chooser = read_chooser(decoy, url)
    start = perf_counter()
    decoy_failure = submit(decoy, url, decoy_csrf, "open", 422, name="acessivel", revision=decoy_chooser.revision)
    decoy_seconds = perf_counter() - start
    decoy_events = read_events(root)[before_decoy:]
    assert "bridge:access_profiles" in decoy_events
    assert all(not event.startswith(("cli:", "provider:")) for event in decoy_events)
    assert "bridge:access_open" not in decoy_events

    before_fake_settings = read_events(root)
    assert 'value="keepass-settings:unlock"' in read_protected_settings(decoy, url)
    fake_settings = post_keepass(decoy, url, decoy_csrf, "", "unlock", namespace="keepass-settings", password=MINIMUM_DECOY)
    assert fake_settings["message"] == real_settings["message"]
    editor = SETTINGS + "&profile=acessivel"
    fake_pages = (fake_settings["markup"], read_protected_settings(decoy, url),
                  read_protected_settings(decoy, url, editor, fragment=True))
    for page in fake_pages:
        assert SETTINGS_TOOL_NOT_FOUND in page
        assert "acessivel" not in page and ".kdbx" not in page
        assert 'value="keepass-access:configure"' not in page
    post_keepass(decoy, url, decoy_csrf, catalog_revision, "test", 403, name="acessivel")
    post_keepass(decoy, url, decoy_csrf, catalog_revision, "update", 403, name="acessivel", route=editor,
                 database=str(root / "configs/mcp/vaults/acessivel.kdbx"), executable="current", roots="Privado")
    post_keepass(decoy, url, decoy_csrf, catalog_revision, "remove", 403, name="acessivel", confirm="REMOVER")
    submit(decoy, url, decoy_csrf, "configure", 403, current_password=MINIMUM_REAL, **configured_passwords())
    assert catalog.read_bytes() == original_catalog
    assert read_events(root) == before_fake_settings
    post_keepass(decoy, url, decoy_csrf, "", "lock", namespace="keepass-settings")
    assert read_chooser(decoy, url).options == decoy_chooser.options

    post_keepass(administrator, url, csrf, "", "lock", namespace="keepass-settings")
    before_real = len(read_events(root))
    submit(administrator, url, csrf, "unlock", password=MINIMUM_REAL)
    real_chooser = read_chooser(administrator, url)
    assert real_chooser.options == decoy_chooser.options == [("acessivel", "acessivel"), ("inacessivel", "inacessivel")]
    assert real_chooser.revision == decoy_chooser.revision
    before_tool_only_settings = read_events(root)
    assert 'value="keepass-settings:unlock"' in read_protected_settings(administrator, url, editor)
    post_keepass(administrator, url, csrf, catalog_revision, "test", 403, name="acessivel")
    assert read_events(root) == before_tool_only_settings
    start = perf_counter()
    real_failure = submit(administrator, url, csrf, "open", 422, name="inacessivel", revision=real_chooser.revision)
    real_seconds = perf_counter() - start
    assert min(decoy_seconds, real_seconds) >= 5.9
    assert real_failure == decoy_failure
    assert real_failure["message"]["text"] == GENERIC_FAILURE
    failure_events = read_events(root)[before_real:]
    assert all(event in failure_events for event in ("bridge:access_open", "provider:read", "cli:ls"))

    submit(administrator, url, csrf, "open", name="acessivel", revision=real_chooser.revision)


def test_rotation_requires_the_current_real_password_and_revokes_other_sessions(access_panel) -> None:
    root, url, server = access_panel
    administrator, _ = new_browser()
    csrf = csrf_from(sign_in(administrator, url, server=server))
    submit(administrator, url, "csrf-invalido", "configure", 403, **configured_passwords())
    submit(administrator, url, csrf, "configure", **configured_passwords())
    post_keepass(administrator, url, csrf, "", "unlock", namespace="keepass-settings", password=REAL)
    add_profile(administrator, url, csrf, "interno")
    submit(administrator, url, "csrf-invalido", "unlock", 403, password=REAL)
    assert read_chooser(administrator, url).values == []
    submit(administrator, url, csrf, "unlock", password=REAL)
    assert read_chooser(administrator, url).values == ["interno"]

    other, _ = new_browser()
    other_csrf = csrf_from(sign_in(other, url))
    submit(other, url, other_csrf, "unlock", password=DECOY)
    assert read_chooser(other, url).values == ["interno"]
    submit(other, url, other_csrf, "unlock", password=REAL)
    retained_chooser = read_chooser(other, url)
    assert retained_chooser.values == ["interno"]
    replacement = configured_passwords(REPLACEMENT, REPLACEMENT_DECOY)
    submit(other, url, other_csrf, "configure", 403, current_password=REAL, **replacement)
    post_keepass(other, url, other_csrf, "", "unlock", namespace="keepass-settings", password=REAL)
    catalog_revision, _ = read_keepass(other, url)
    submit(other, url, "csrf-invalido", "lock", 403)
    assert read_chooser(other, url).values == ["interno"]
    submit(other, url, other_csrf, "lock")
    assert read_chooser(other, url).values == []
    assert read_keepass(other, url)[0] == catalog_revision

    submit(other, url, other_csrf, "unlock", password=REAL)
    status, _, _ = open_panel(other, url, "/?auth=sair", {"csrf": other_csrf})
    assert status == 401
    other_csrf = csrf_from(sign_in(other, url))
    assert read_chooser(other, url).values == []
    assert 'value="keepass-settings:unlock"' in read_protected_settings(other, url)
    submit(other, url, other_csrf, "unlock", password=REAL)
    post_keepass(other, url, other_csrf, "", "unlock", namespace="keepass-settings", password=REAL)

    submit(administrator, url, csrf, "configure", 422, **replacement)
    submit(administrator, url, csrf, "configure", 422, current_password=DECOY, **replacement)
    assert read_chooser(other, url).values == ["interno"]
    assert read_keepass(other, url)[0] == catalog_revision
    submit(administrator, url, csrf, "configure", current_password=REAL, **replacement)
    assert read_chooser(administrator, url).values == []
    assert read_chooser(other, url).values == []
    assert 'value="keepass-settings:unlock"' in read_protected_settings(administrator, url)
    assert 'value="keepass-settings:unlock"' in read_protected_settings(other, url)
    post_keepass(other, url, other_csrf, catalog_revision, "test", 403, name="interno")
    submit(other, url, other_csrf, "open", 403, name="interno", revision=retained_chooser.revision)
    submit(other, url, other_csrf, "unlock", 422, password=REAL)
    submit(other, url, other_csrf, "unlock", 422, password=REPLACEMENT[:-1] + "x")
    assert read_chooser(other, url).values == []
    submit(other, url, other_csrf, "unlock", password=REPLACEMENT)
    assert read_chooser(other, url).values == ["interno"]
    post_keepass(other, url, other_csrf, "", "unlock", namespace="keepass-settings", password=REPLACEMENT)
    assert read_keepass(other, url)[0] == catalog_revision
    credentials = root / "configs/web-ui/keepass-unlock.json"
    verify_secret_absence(credentials.read_text(encoding="utf-8"))
    for session in (root / "tmp/php-sessions").iterdir():
        verify_secret_absence(session.read_text(encoding="utf-8"))
