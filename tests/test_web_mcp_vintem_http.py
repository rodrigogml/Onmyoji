"""Valida o cadastro de perfis Vintém na seção MCP do portal autenticado."""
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
VINTEM = "/?menu=settings&section=mcp-vintem"
HEADERS = {"Accept": "application/json"}
VAULT_PASSWORD = "senha descartável do teste"
FIRST_TOKEN = "vintem_" + "a" * 32 + "_" + "b" * 64
SECOND_TOKEN = "vintem_" + "c" * 32 + "_" + "d" * 64


@pytest.fixture
def vintem_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    pykeepass = pytest.importorskip("pykeepass")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon" / "src", tmp_path / "onmyoji-daemon" / "src", ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n', encoding="utf-8",
    )
    directory = tmp_path / "configs" / "mcp"
    directory.mkdir()
    database = tmp_path / "vintem-fixture.kdbx"
    pykeepass.create_database(database, password=VAULT_PASSWORD)
    location = json.dumps(database.as_posix())
    (directory / "credentials.toml").write_text(
        f'schema_version = 1\n[vaults.test.database]\nwindows = {location}\nlinux = {location}\n'
        '[vaults.test]\ncli_command = ["keepassxc-cli-vintem-fixture"]\n'
        '[profiles.operacional]\nvault = "test"\n[profiles.pessoal]\nvault = "test"\n', encoding="utf-8",
    )
    # O subprocesso do portal usa um KDBX real com um provedor de senha descartável.
    copied_resolver = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/mcp/credentials/keepass.py"
    with copied_resolver.open("a", encoding="utf-8") as output:
        output.write(f"\nKeePassCredentialResolver._master_password = lambda self, profile: {VAULT_PASSWORD!r}\n")
    with panel(php, tmp_path, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        sign_in(browser, base, server=server)
        yield base, browser, cookies, directory


def get_revision(markup):
    return re.search(r'name="revision" value="([a-f0-9]{64})"', markup)[1]


def test_portal_persists_multiple_vintem_profiles_and_rejects_stale_mutations(vintem_panel):
    base, browser, _, directory = vintem_panel
    configuration = directory / "vintem.toml"
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, VINTEM, headers=HEADERS)[0] == 401
    status, _, page = open_panel(browser, base, VINTEM)
    assert status == 200 and "mcp-email" in page and "Adicionar perfil" in page
    csrf = csrf_from(page)

    def submit(action, current_revision, **fields):
        form = {"action": f"mcp-vintem:{action}", "csrf": csrf, "revision": current_revision, **fields}
        status, _, payload = open_panel(browser, base, VINTEM, form, headers=HEADERS)
        return status, json.loads(payload)

    first = {"name": "empresa", "description": "Conta da empresa", "origin": "https://empresa.example.test/", "mode": "write",
             "credential_profile": "operacional"}
    initial = get_revision(page)
    assert submit("create", initial, **first, csrf="incorreto")[0] == 403 and not configuration.exists()
    status, saved = submit("create", initial, **first, token="campo que deve ser ignorado", credential_field="ApiToken",
                           readable_roots="C:/qualquer-diretorio", credential_entry_path="APIs/Vintém/EntradaForjada")
    assert status == 200 and saved["fragments"] == ["portal-view"], saved.get("message")
    assert 'id="mcp-vintem-profile-empresa"' in saved["markup"] and "Inativo" in saved["markup"]
    config_content = configuration.read_text(encoding="utf-8")
    assert all(value not in config_content for value in ("campo que deve ser ignorado", "ApiToken", "C:/qualquer-diretorio"))
    second = {"name": "casa", "description": "Conta pessoal", "origin": "https://pessoal.example.test", "mode": "read",
              "credential_profile": "pessoal", "credential_entry_path": "APIs/Vintém/Pessoal",
              "customize_credential_entry_path": "1"}
    assert submit("create", initial, **second)[0] == 409
    status, saved = submit("create", get_revision(saved["markup"]), **second)
    assert status == 200 and 'id="mcp-vintem-profile-casa"' in saved["markup"]
    profiles = tomllib.loads(configuration.read_text(encoding="utf-8"))["profiles"]
    assert set(profiles) == {"empresa", "casa"}
    assert profiles["empresa"]["origin"] == "https://empresa.example.test"
    assert profiles["empresa"]["credential_entry_path"] == "APIs/Vintém/empresa"
    assert profiles["casa"]["credential_profile"] == "pessoal"
    assert profiles["casa"]["credential_entry_path"] == "APIs/Vintém/Pessoal"
    current = get_revision(saved["markup"])
    status, failed = submit("enable", current, name="empresa")
    assert status == 422 and failed["errorCode"] == "credential_unavailable"
    assert not tomllib.loads(configuration.read_text(encoding="utf-8"))["profiles"]["empresa"]["enabled"]
    assert submit("remove", current, name="casa")[1]["errorCode"] == "confirmation_required"
    status, saved = submit("remove", current, name="empresa", confirm="1")
    assert status == 200 and 'id="mcp-vintem-profile-empresa"' not in saved["markup"]
    assert set(tomllib.loads(configuration.read_text(encoding="utf-8"))["profiles"]) == {"casa"}
    assert "profiles.operacional" in (directory / "credentials.toml").read_text(encoding="utf-8")


def test_portal_verifies_creates_and_replaces_token_without_exposing_it(vintem_panel, tmp_path):
    from pykeepass import PyKeePass

    base, browser, _, directory = vintem_panel
    status, _, page = open_panel(browser, base, VINTEM)
    assert status == 200
    csrf = csrf_from(page)

    def submit(action, profile_revision, **fields):
        status, _, raw = open_panel(browser, base, VINTEM, {
            "action": f"mcp-vintem:{action}", "csrf": csrf, "revision": profile_revision, "name": "casa", **fields,
        }, headers=HEADERS)
        assert FIRST_TOKEN not in raw and SECOND_TOKEN not in raw
        return status, json.loads(raw)

    def ticket(result):
        return re.search(r'name="token_ticket" value="([a-f0-9]{64})"', result["markup"])[1]

    status, created = submit("create", get_revision(page), description="Conta pessoal", origin="https://pessoal.example.test", mode="read",
                             credential_profile="pessoal")
    assert status == 200 and 'data-vintem-token-state="missing_entry"' in created["markup"], re.findall(
        r'data-vintem-token-state="[^<]+', created.get("markup", ""))
    profile_revision = get_revision(created["markup"])
    assert submit("token_save", profile_revision, token="inválido", token_ticket=ticket(created))[1]["errorCode"] == "invalid_token_format"
    assert submit("token_save", profile_revision, token=FIRST_TOKEN, token_ticket=ticket(created))[0] == 200

    database = tmp_path / "vintem-fixture.kdbx"
    keeper = PyKeePass(database, password=VAULT_PASSWORD)
    entry = keeper.find_entries(path=["APIs", "Vintém", "casa"], first=True)
    assert entry.password == FIRST_TOKEN
    status, checked = submit("token_check", profile_revision)
    assert status == 200 and 'data-vintem-token-state="saved_token"' in checked["markup"]
    assert "Manter token atual" in checked["markup"]
    assert submit("token_save", profile_revision, token=SECOND_TOKEN, token_ticket=ticket(checked))[1]["errorCode"] == "confirmation_required"
    entry.notes = "Anotação a preservar"
    keeper.save()
    assert submit("token_save", profile_revision, token=SECOND_TOKEN, token_ticket=ticket(checked), replace_token="1")[1]["errorCode"] == "credential_changed"
    status, checked = submit("token_check", profile_revision)
    assert status == 200
    assert submit("token_save", profile_revision, token=SECOND_TOKEN, token_ticket=ticket(checked), replace_token="1")[0] == 200
    entry = PyKeePass(database, password=VAULT_PASSWORD).find_entries(path=["APIs", "Vintém", "casa"], first=True)
    assert entry.password == SECOND_TOKEN and entry.notes == "Anotação a preservar"
    config_content = (directory / "vintem.toml").read_text(encoding="utf-8")
    assert FIRST_TOKEN not in config_content and SECOND_TOKEN not in config_content


def test_browser_opens_vintem_from_email_and_edits_a_profile(vintem_panel, tmp_path):
    base, _, cookies, _ = vintem_panel
    run_browser_check(tmp_path, base, cookies, r"""
    async function assertPanelFieldStyles(formId) {
        const mismatches = await evaluate(`{
            const form = document.getElementById(${JSON.stringify(formId)});
            const reference = getComputedStyle(form.elements.origin);
            const sharedProperties = ['backgroundColor', 'borderTopColor', 'borderRadius', 'color', 'minHeight', 'padding'];
            [...form.querySelectorAll('.form-field > :is(input, select, textarea):enabled')].filter((field) => {
                const style = getComputedStyle(field);
                return sharedProperties.some((property) => style[property] !== reference[property]);
            }).map((field) => field.name);
        }`);
        if (mismatches.length) throw new Error('Campos fora do padrão do painel: ' + mismatches.join(', '));
        const removedFields = await evaluate(`{
            const form = document.getElementById(${JSON.stringify(formId)});
            Boolean(form.elements.readable_roots || form.elements.credential_field);
        }`);
        if (removedFields) throw new Error('O formulário ainda oferece opções de campo KeePass ou diretório CSV.');
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-email'});
    await waitFor(`{
        const group = (section) => document.querySelector('a[href="?section=' + section + '"]')
            ?.closest('.navigation-group')?.querySelector('p')?.textContent.trim();
        group('mcp-vintem') === 'MCP: Integrações' && group('mcp-email') === 'MCP: Ferramentas';
    }`, 'Os links de E-mail e Vintém devem aparecer em seus grupos de MCP.');
    await evaluate(`document.querySelector('a[href*="section=mcp-vintem"]').click()`);
    await waitFor(`document.readyState === 'complete' && document.querySelector('#mcp-vintem-add-button')`, 'A seção Vintém não abriu.');
    const sameIcon = await evaluate(`{
        const icons = ['a[aria-current="page"][href="?section=mcp-vintem"]', '#portal-view > .workspace-header',
            '#mcp-vintem-profiles > .panel-header'].map((selector) => document.querySelector(selector + ' > svg > path'));
        const shape = icons[0]?.getAttribute('d');
        Boolean(shape) && icons.every((path) => path?.getAttribute('d') === shape && path.getAttribute('fill') === 'currentColor'
            && getComputedStyle(path).fill === getComputedStyle(path).color && getComputedStyle(path).stroke === 'none');
    }`);
    if (!sameIcon) throw new Error('O menu e os cabeçalhos do Vintém devem usar o mesmo ícone e herdar a cor do tema.');
    await evaluate(`document.querySelector('#mcp-vintem-add-button').click()`);
    await waitFor(`document.querySelector('#mcp-vintem-add[open]')`, 'O diálogo de cadastro não abriu.');
    await assertPanelFieldStyles('mcp-vintem-add-form');
    await evaluate(`{
        const form = document.querySelector('#mcp-vintem-add-form');
        const name = form.elements.name;
        const entry = form.elements.credential_entry_path;
        const customize = form.elements.customize_credential_entry_path;
        if (customize.checked || !entry.disabled || entry.value !== 'APIs/Vintém/') throw new Error('O caminho padrão não está ativo.');
        if (getComputedStyle(entry).backgroundColor === getComputedStyle(name).backgroundColor || getComputedStyle(entry).cursor !== 'not-allowed') {
            throw new Error('O campo desabilitado deve se distinguir dos campos editáveis.');
        }
        const typeName = (value) => { name.value = value; name.dispatchEvent(new Event('input', {bubbles:true})); };
        typeName('ca');
        if (entry.value !== 'APIs/Vintém/ca') throw new Error('O caminho não acompanha o nome interno.');
        customize.click();
        if (entry.disabled || getComputedStyle(entry).backgroundColor !== getComputedStyle(name).backgroundColor) {
            throw new Error('A entrada personalizada deve aceitar edição.');
        }
        entry.value = 'Integrações/Minha conta';
        typeName('casa');
        if (entry.value !== 'Integrações/Minha conta') throw new Error('O caminho personalizado foi sobrescrito.');
        customize.click();
        if (!entry.disabled || entry.value !== 'APIs/Vintém/casa' || new FormData(form).has('credential_entry_path')) {
            throw new Error('O caminho padrão não foi restaurado.');
        }
        form.elements.description.value = 'Conta pessoal';
        form.elements.credential_profile.value = 'pessoal';
        form.requestSubmit();
    }`);
    await waitFor(`document.querySelector('#mcp-vintem-token[open] [data-vintem-token-state="missing_entry"]')`, 'O cadastro deve abrir a criação do token.');
    await evaluate(`{
        const form = document.getElementById('mcp-vintem-token-form');
        form.elements.token.value = 'vintem_' + 'a'.repeat(32) + '_' + 'b'.repeat(64);
        form.requestSubmit();
    }`);
    await waitFor(`document.querySelector('#mcp-vintem-profile-casa') && !document.querySelector('#mcp-vintem-token')`, 'O token não foi salvo.');
    await evaluate(`document.getElementById('mcp-vintem-token-button-casa').click()`);
    await waitFor(`document.querySelector('#mcp-vintem-token[open] [data-vintem-token-state="saved_token"]')`, 'A tela deve reconhecer o token existente.');
    await evaluate(`document.querySelector('#mcp-vintem-token [data-portal-close-dialog]').click()`);
    await evaluate(`document.querySelector('[data-portal-show-dialog="mcp-vintem-edit-casa"]').click()`);
    await waitFor(`document.querySelector('#mcp-vintem-edit-casa[open]')`, 'O diálogo de edição não abriu.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await assertPanelFieldStyles('mcp-vintem-edit-casa-form');
    const fields = await evaluate(`{
        const form = document.querySelector('#mcp-vintem-edit-casa-form');
        [form.elements.description.value, form.elements.mode.value, form.elements.credential_profile.value, form.elements.credential_entry_path.value];
    }`);
    if (JSON.stringify(fields) !== JSON.stringify(['Conta pessoal', 'read', 'pessoal', 'APIs/Vintém/casa'])) throw new Error('Campos do perfil incorretos.');
    """);
