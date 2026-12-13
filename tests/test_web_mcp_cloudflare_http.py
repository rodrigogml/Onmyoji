"""Valida a configuração MCP Cloudflare no portal autenticado."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys
import tomllib

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]
PAGE = "/?menu=settings&section=mcp-cloudflare"
JSON = {"Accept": "application/json"}
PASSWORD = "senha descartável de teste"
TOKEN = "cloudflare-fixture-000"
REPLACEMENT = "cloudflare-replacement-001"


@pytest.fixture
def cloudflare_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    pykeepass = pytest.importorskip("pykeepass")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    source = tmp_path / "onmyoji-daemon/src"
    shutil.copytree(ROOT / "onmyoji-daemon/src", source, ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        'schema_version = 1\n[shikigami]\nidentity = "Teste"\n[python]\nmode = "global"\n'
        f'executable = {json.dumps(Path(sys.executable).as_posix())}\n', encoding="utf-8",
    )
    directory = tmp_path / "configs/mcp"
    directory.mkdir()
    database = tmp_path / "cloudflare.kdbx"
    pykeepass.create_database(database, password=PASSWORD)
    location = json.dumps(database.as_posix())
    (directory / "credentials.toml").write_text(
        f'schema_version = 1\n[vaults.test.database]\nwindows = {location}\nlinux = {location}\n'
        '[profiles.dns]\nvault = "test"\n', encoding="utf-8",
    )
    resolver = source / "onmyoji_daemon/mcp/credentials/keepass.py"
    with resolver.open("a", encoding="utf-8") as output:
        output.write(
            f"\nKeePassCredentialResolver._master_password = lambda self, profile: {PASSWORD!r}\n"
            "def read_fixture(self, profile_name, entry_path, field):\n"
            "    return self.inspect_managed_field(profile_name, entry_path, field.capitalize())[1]\n"
            "KeePassCredentialResolver.resolve = read_fixture\n"
        )
    service = source / "onmyoji_daemon/mcp/cloudflare/service.py"
    with service.open("a", encoding="utf-8") as output:
        output.write(
            "\nfrom io import BytesIO\n"
            "def open_fixture(request, timeout):\n"
            "    assert request.get_method() == 'GET' and request.full_url.endswith('/zones?per_page=1')\n"
            f"    assert request.get_header('Authorization') in ('Bearer {TOKEN}', 'Bearer {REPLACEMENT}')\n"
            "    return BytesIO(b'{\"success\":true,\"result\":[]}')\n"
            "urlopen = open_fixture\n"
        )
    with panel(php, tmp_path, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        sign_in(browser, base, server=server)
        yield base, browser, cookies, directory / "cloudflare.toml", database


def revision(page):
    return re.search(r'name="revision" value="([a-f0-9]{64})"', page)[1]


def test_cloudflare_profiles_and_token_lifecycle(cloudflare_panel):
    from pykeepass import PyKeePass

    base, browser, _, config, database = cloudflare_panel
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, PAGE, headers=JSON)[0] == 401
    status, _, markup = open_panel(browser, base, PAGE)
    assert status == 200 and "Perfis DNS" in markup and "Adicionar perfil" in markup
    csrf = csrf_from(markup)
    initial = revision(markup)

    def submit(action, version, **fields):
        form = {"action": f"mcp-cloudflare:{action}", "csrf": csrf, "revision": version, **fields}
        code, _, raw = open_panel(browser, base, PAGE, form, headers=JSON)
        assert TOKEN not in raw and REPLACEMENT not in raw
        return code, json.loads(raw)

    draft = {"name": "principal", "description": "DNS público", "zone_id": "zone-test", "credential_profile": "dns"}
    assert submit("create", initial, **draft, csrf="errado", token=TOKEN)[0] == 403
    code, test = submit("create", initial, **draft, intent="test_draft", token=TOKEN)
    assert code == 200 and test["fragments"] == [] and not config.exists(), test
    code, check = submit("create", initial, **draft, intent="check_credential")
    assert code == 200 and check["fragments"] == [] and "ainda não existe" in check["message"]["text"]
    code, created = submit("create", initial, **draft, token=TOKEN, start_disabled="1", api_base="https://ignored.example")
    assert code == 200, created.get("message")
    assert 'id="mcp-cloudflare-profile-principal"' in created["markup"]
    assert "Desabilitado" in created["markup"]
    current = revision(created["markup"])
    assert submit("test", current, name="principal")[0] == 200
    assert submit("enable", initial, name="principal")[0] == 409
    code, enabled = submit("enable", current, name="principal")
    assert code == 200 and "Habilitado" in enabled["markup"]
    current = revision(enabled["markup"])
    assert submit("edit", current, **draft, token=REPLACEMENT)[1]["errorCode"] == "replacement_required"
    code, edited = submit("edit", current, **draft, token=REPLACEMENT, replace_token="1")
    assert code == 200, edited.get("message")
    content = config.read_text(encoding="utf-8")
    assert TOKEN not in content and REPLACEMENT not in content and "ignored.example" not in content
    document = tomllib.loads(content)
    assert document["profiles"]["principal"]["enabled"]
    assert document["profiles"]["principal"]["credential_entry_path"] == "Teste/MCP/Cloudflare:principal:ApiToken"
    assert document["profiles"]["principal"]["zone_id"] == "zone-test"
    current = revision(edited["markup"])
    assert submit("remove", current, name="principal")[1]["errorCode"] == "confirmation_required"
    code, removed = submit("remove", current, name="principal", confirm="1")
    assert code == 200 and 'id="mcp-cloudflare-profile-principal"' not in removed["markup"]
    entry = PyKeePass(database, password=PASSWORD).find_entries(path=["Teste", "MCP", "Cloudflare:principal:ApiToken"], first=True)
    assert entry.password == REPLACEMENT


def test_browser_edits_cloudflare_profiles_on_desktop_and_narrow_screen(cloudflare_panel, tmp_path):
    base, _, cookies, _, _ = cloudflare_panel
    run_browser_check(tmp_path, base, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 1366, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-vintem'});
    const menu = '#settings-drawer nav a[href*="section=mcp-cloudflare"]';
    await waitFor('!!document.querySelector(' + JSON.stringify(menu) + ')', 'A integração Cloudflare não apareceu no menu');
    await evaluate('document.querySelector(' + JSON.stringify(menu) + ').click()');
    const add = '[data-portal-show-dialog="mcp-cloudflare-add"]';
    await waitFor('document.documentElement.dataset.keepassEntryPathReady && !!document.querySelector(' + JSON.stringify(add) + ')',
        'O painel Cloudflare não abriu');
    await evaluate('document.querySelector(' + JSON.stringify(add) + ').click()');
    await waitFor('document.querySelector("#mcp-cloudflare-add").open', 'O diálogo Cloudflare não abriu');
    await evaluate(`{
        const form = document.getElementById('mcp-cloudflare-add-form');
        form.elements.name.value = 'dns-teste';
        form.elements.name.dispatchEvent(new Event('input', {bubbles:true}));
        if (form.elements.credential_entry_path.value !== 'Teste/MCP/Cloudflare:dns-teste:ApiToken')
            throw new Error('Entrada padrão incorreta');
        form.elements.description.value = 'Zona de teste';
        form.elements.credential_profile.value = 'dns';
        form.elements.token.value = 'cloudflare-fixture-000';
        form.closest('dialog').querySelector('[value="test_draft"]').click();
    }`);
    await waitFor('document.querySelector("#mcp-cloudflare-add").innerText.includes("Consulta de zonas confirmada")',
        'O resultado do teste não apareceu no diálogo');
    await evaluate(`{
        const form = document.getElementById('mcp-cloudflare-add-form');
        if (form.elements.token.value !== 'cloudflare-fixture-000') throw new Error('O teste limpou o rascunho do token');
        form.closest('dialog').querySelector('button[type=submit]:not([name])').click();
    }`);
    await waitFor('!!document.getElementById("mcp-cloudflare-profile-dns-teste")', 'O perfil não apareceu na lista');
    await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
    await evaluate('document.querySelector(\'[data-portal-show-dialog="mcp-cloudflare-edit-dns-teste"]\').click()');
    await waitFor('document.querySelector("#mcp-cloudflare-edit-dns-teste").open', 'O diálogo móvel não abriu');
    await evaluate(`{
        const form = document.getElementById('mcp-cloudflare-edit-dns-teste-form');
        const dialog = form.closest('dialog').getBoundingClientRect();
        if (dialog.left < 0 || dialog.right > innerWidth + 1) throw new Error('Diálogo ultrapassa a tela');
        if (form.elements.token.value) throw new Error('O editor expôs o valor do token salvo');
    }`);
    """)
