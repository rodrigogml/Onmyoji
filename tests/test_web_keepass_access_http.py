"""Verifica a autorização de acesso ao KeePass pelo portal PHP e pelo backend real."""
from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
from time import perf_counter, time

import pytest

from tests.test_web_keepass_http import (
    ADMIN_SESSION_DIRECTORY, JSON_HEADERS, PASSWORD, ROUTE as SETTINGS,
    SETTINGS_DECOY as DECOY, SETTINGS_PASSWORD as REAL,
    assert_private, configured_passwords, keepass_panel, post_keepass, read_keepass, unlock_keepass_settings,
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

# A leitura do Credential Manager é substituída só no clone de teste. A criação
# do perfil e todo o protocolo do Gateway continuam sendo os de produção.
GATEWAY_ENTRYPOINT = """
from hashlib import sha256
import os
from pathlib import Path
import sys

from onmyoji_daemon.gateway import keepass_real
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver

fixture = Path(sys.argv[2]) / 'tmp' / 'keepass-fixture'


def record(event):
    with (fixture / 'vault-gateway.trace').open('a', encoding='utf-8') as trace:
        trace.write(event + '\\n')


def read_windows_password(target):
    try:
        return (fixture / sha256(target.encode()).hexdigest()).read_text(encoding='utf-8')
    except FileNotFoundError as error:
        raise CredentialError('auth_unavailable', 'Credencial de teste ausente.') from error


read_provider = KeePassCredentialResolver._master_password


def trace_provider(self, profile, **kwargs):
    record('provider:read')
    return read_provider(self, profile, **kwargs)


if os.name == 'nt':
    KeePassCredentialResolver._windows_credential = staticmethod(read_windows_password)

KeePassCredentialResolver._master_password = trace_provider
record(sys.argv[-1])
raise SystemExit(keepass_real.main())
"""


def install_test_keepass_gateway(root: Path) -> None:
    """Instrumenta somente o clone local do Gateway, mantendo seu processamento real."""
    gateway = root / "onmyoji-daemon/src/onmyoji_daemon/gateway/keepass.py"
    gateway.rename(gateway.with_name("keepass_real.py"))
    gateway.write_text(GATEWAY_ENTRYPOINT, encoding="utf-8")


def gateway_events(root: Path) -> list[str]:
    trace = root / "tmp/keepass-fixture/vault-gateway.trace"
    return trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []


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


@dataclass(frozen=True)
class ScreenGrant:
    scope: str
    token: str
    expires_at: int

    @property
    def route(self) -> str:
        return SETTINGS if self.scope == "settings" else ACCESS


class KeepassPage(HTMLParser):
    """Lê o seletor e a autorização da tela que o portal renderizou."""

    def __init__(self, body: str) -> None:
        super().__init__()
        self.panel = False
        self.in_select = False
        self.option_value = ""
        self.label = ""
        self.options: list[tuple[str, str]] = []
        self.revisions: set[str] = set()
        self.grant: ScreenGrant | None = None
        self.feed(body)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        fields = dict(attributes)
        if fields.get("id") == "keepass-access-panel":
            self.panel = True
        if fields.get("id") == "portal-view" and (scope := fields.get("data-keepass-scope")):
            token = fields.get("data-keepass-grant") or ""
            expiration = fields.get("data-keepass-expires") or ""
            assert scope in {"access", "settings"} and re.fullmatch(r"[a-f0-9]{64}", token)
            assert expiration.isdecimal()
            self.grant = ScreenGrant(scope, token, int(expiration))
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

    def require_grant(self, scope: str) -> ScreenGrant:
        assert self.grant is not None and self.grant.scope == scope
        return self.grant


def verify_secret_absence(body: str) -> None:
    assert_private(body)
    assert all(value not in body for value in (MINIMUM_REAL, REPLACEMENT, REPLACEMENT_DECOY))


def read_chooser(browser, url: str) -> KeepassPage:
    status, _, page = open_panel(browser, url, ACCESS)
    assert status == 200
    verify_secret_absence(page)
    assert 'value="keepass-access:lock"' not in page
    chooser = KeepassPage(page)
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


def screen_lock(browser, url: str, csrf: str, grant: ScreenGrant, expected: int = 204) -> None:
    status, _, body = open_panel(browser, url, grant.route, {
        "action": "keepass-screen:lock", "csrf": csrf, "revision": "", "grant": grant.token,
    })
    assert status == expected, body
    if expected == 204:
        assert body == ""


def screen_activity(browser, url: str, csrf: str, grant: ScreenGrant, expected: int = 200) -> dict:
    status, headers, body = open_panel(browser, url, grant.route, {
        "action": "keepass-screen:activity", "csrf": csrf, "revision": "", "grant": grant.token,
    }, headers=JSON_HEADERS)
    assert status == expected, body
    assert headers.get_content_type() == "application/json"
    result = json.loads(body)
    assert result["ok"] is (expected == 200)
    if expected == 200:
        assert type(result["expiresAt"]) is int and type(result["serverTime"]) is int
    return result


def navigate_from(browser, url: str, route: str, grant: ScreenGrant) -> str:
    status, _, fragment = open_panel(browser, url, route, headers={
        **JSON_HEADERS, "X-Onmyoji-KeePass-Leaving": f"{grant.scope}:{grant.token}",
    })
    assert status == 200, fragment
    return json.loads(fragment)["markup"]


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
    pykeepass = pytest.importorskip("pykeepass")
    root, url, server = access_panel
    install_test_keepass_gateway(root)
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
    pykeepass.create_database(str(root / "configs/mcp/vaults/acessivel.kdbx"), password=PASSWORD)
    (root / "configs/mcp/vaults/inacessivel.kdbx").write_bytes(b"cofre que o CLI deve recusar")
    catalog_revision, listing = read_keepass(administrator, url)
    assert 'value="keepass-access:diagnose"' not in listing
    assert 'value="keepass-settings:lock"' not in listing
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
    decoy_failure = submit(decoy, url, decoy_csrf, "open", 422, name="acessivel", revision=decoy_chooser.revision,
                           grant=decoy_chooser.require_grant("access").token)
    decoy_seconds = perf_counter() - start
    decoy_events = read_events(root)[before_decoy:]
    assert "bridge:access_profiles" in decoy_events
    assert all(not event.startswith(("cli:", "provider:")) for event in decoy_events)
    assert "bridge:access_open" not in decoy_events
    assert gateway_events(root) == []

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
    post_keepass(decoy, url, decoy_csrf, "", "save-idle", 403, namespace="keepass-settings", idle_minutes="1")
    assert catalog.read_bytes() == original_catalog
    assert read_events(root) == before_fake_settings
    assert gateway_events(root) == []
    screen_lock(decoy, url, decoy_csrf, KeepassPage(fake_pages[1]).require_grant("settings"))
    assert read_chooser(decoy, url).options == decoy_chooser.options

    screen_lock(administrator, url, csrf, KeepassPage(listing).require_grant("settings"))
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
    real_failure = submit(administrator, url, csrf, "open", 422, name="inacessivel", revision=real_chooser.revision,
                          grant=real_chooser.require_grant("access").token)
    real_seconds = perf_counter() - start
    assert min(decoy_seconds, real_seconds) >= 5.9
    assert real_failure == decoy_failure
    assert real_failure["message"]["text"] == GENERIC_FAILURE
    failure_events = read_events(root)[before_real:]
    assert all(not event.startswith(("cli:", "provider:")) for event in failure_events)
    assert gateway_events(root) == ["catalog", "provider:read"]

    submit(administrator, url, csrf, "open", name="acessivel", revision=real_chooser.revision,
           grant=real_chooser.require_grant("access").token)
    assert gateway_events(root) == ["catalog", "provider:read", "catalog", "provider:read"]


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
    access_grant = retained_chooser.require_grant("access")
    screen_lock(other, url, "csrf-invalido", access_grant, 403)
    assert read_chooser(other, url).values == ["interno"]
    screen_lock(other, url, other_csrf, access_grant)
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
    submit(other, url, other_csrf, "open", 403, name="interno", revision=retained_chooser.revision,
           grant=retained_chooser.require_grant("access").token)
    submit(other, url, other_csrf, "unlock", 422, password=REAL)
    submit(other, url, other_csrf, "unlock", 422, password=REPLACEMENT[:-1] + "x")
    assert read_chooser(other, url).values == []
    submit(other, url, other_csrf, "unlock", password=REPLACEMENT)
    assert read_chooser(other, url).values == ["interno"]
    post_keepass(other, url, other_csrf, "", "unlock", namespace="keepass-settings", password=REPLACEMENT)
    assert read_keepass(other, url)[0] == catalog_revision
    credentials = root / "configs/web-ui/keepass-unlock.json"
    verify_secret_absence(credentials.read_text(encoding="utf-8"))
    sessions = list((root / ADMIN_SESSION_DIRECTORY).glob("sess_*"))
    assert sessions
    for session in sessions:
        verify_secret_absence(session.read_text(encoding="utf-8"))


def test_navigation_revokes_only_the_departed_screen_and_ignores_stale_requests(keepass_panel) -> None:
    _, url, server = keepass_panel
    browser, _ = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=server))
    unlock_keepass_settings(browser, url, csrf)
    add_profile(browser, url, csrf, "interno")
    revision, listing = read_keepass(browser, url)
    initial_settings = KeepassPage(listing).require_grant("settings")
    submit(browser, url, csrf, "unlock", password=REAL)
    access = read_chooser(browser, url).require_grant("access")

    editor = navigate_from(browser, url, SETTINGS + "&profile=interno", initial_settings)
    assert 'id="keepass-editor"' in editor
    editor_grant = KeepassPage(editor).require_grant("settings")
    assert editor_grant.token == initial_settings.token
    listing = navigate_from(browser, url, SETTINGS, editor_grant)
    assert 'id="keepass-row-interno"' in listing
    assert KeepassPage(listing).require_grant("settings").token == initial_settings.token

    assert KeepassPage(navigate_from(browser, url, ACCESS, initial_settings)).require_grant("access").token == access.token
    assert 'value="keepass-settings:unlock"' in read_protected_settings(browser, url)
    post_keepass(browser, url, csrf, revision, "test", 403, name="interno")

    post_keepass(browser, url, csrf, "", "unlock", namespace="keepass-settings", password=REAL)
    _, listing = read_keepass(browser, url)
    current_settings = KeepassPage(listing).require_grant("settings")
    assert current_settings.token != initial_settings.token
    navigate_from(browser, url, ACCESS, initial_settings)
    screen_lock(browser, url, csrf, initial_settings)
    screen_activity(browser, url, csrf, initial_settings, 403)
    _, listing = read_keepass(browser, url)
    assert KeepassPage(listing).require_grant("settings").token == current_settings.token
    assert read_chooser(browser, url).require_grant("access").token == access.token

    navigate_from(browser, url, SETTINGS, access)
    assert read_chooser(browser, url).grant is None
    _, listing = read_keepass(browser, url)
    assert KeepassPage(listing).require_grant("settings").token == current_settings.token


def expire_access_for_one_minute_policy(root: Path, cookies) -> None:
    """Move o último uso no tempo usando o próprio serializador da sessão PHP."""
    php = shutil.which("php")
    assert php is not None
    session_id = next(cookie.value for cookie in cookies if cookie.name.startswith("ONMYOJI_ADMIN_SESSION_"))
    code = """
session_id($argv[1]);
if (!session_start(['use_cookies' => false]) || !isset($_SESSION['keepassUnlock'])) {
    exit(1);
}
$now = time();
$_SESSION['keepassUnlock']['started'] = $now - 120;
$_SESSION['keepassUnlock']['touched'] = $now - 61;
session_write_close();
"""
    subprocess.run([php, "-d", f"session.save_path={root / ADMIN_SESSION_DIRECTORY}", "-r", code, session_id],
                   check=True, capture_output=True)


def test_idle_policy_requires_real_settings_and_expired_access_cannot_renew(keepass_panel) -> None:
    root, url, server = keepass_panel
    browser, cookies = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=server))
    submit(browser, url, csrf, "configure", **configured_passwords())
    submit(browser, url, csrf, "unlock", password=REAL)
    initial_access = read_chooser(browser, url).require_grant("access")
    assert time() < initial_access.expires_at <= time() + 300
    post_keepass(browser, url, csrf, "", "save-idle", 403, namespace="keepass-settings", idle_minutes="1")

    post_keepass(browser, url, csrf, "", "unlock", namespace="keepass-settings", password=REAL)
    _, listing = read_keepass(browser, url)
    initial_settings = KeepassPage(listing).require_grant("settings")
    for grant in (initial_access, initial_settings):
        activity = screen_activity(browser, url, csrf, grant)
        assert abs(activity["expiresAt"] - activity["serverTime"] - 300) <= 1

    record = root / "configs/web-ui/keepass-unlock.json"
    original = json.loads(record.read_text(encoding="utf-8"))
    for invalid_minutes in ("0", "31", "1.5"):
        post_keepass(browser, url, csrf, "", "save-idle", 422, namespace="keepass-settings", idle_minutes=invalid_minutes)
    assert json.loads(record.read_text(encoding="utf-8")) == original
    for minutes in (30, 1):
        post_keepass(browser, url, csrf, "", "save-idle", namespace="keepass-settings", idle_minutes=str(minutes))
        assert json.loads(record.read_text(encoding="utf-8")) == original | {"idleMinutes": minutes}

    for grant in (initial_access, initial_settings):
        activity = screen_activity(browser, url, csrf, grant)
        assert abs(activity["expiresAt"] - activity["serverTime"] - 60) <= 1
    expire_access_for_one_minute_policy(root, cookies)
    screen_activity(browser, url, csrf, initial_access, 403)
    assert read_chooser(browser, url).grant is None
    _, listing = read_keepass(browser, url)
    assert KeepassPage(listing).require_grant("settings").token == initial_settings.token
