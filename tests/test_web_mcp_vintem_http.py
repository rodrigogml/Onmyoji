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


@pytest.fixture
def vintem_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon" / "src", tmp_path / "onmyoji-daemon" / "src", ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8",
    )
    directory = tmp_path / "configs" / "mcp"
    directory.mkdir()
    (directory / "credentials.toml").write_text('[profiles.operacional]\nvault = "interno"\n[profiles.pessoal]\nvault = "pessoal"\n', encoding="utf-8")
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
             "credential_profile": "operacional", "credential_entry_path": "APIs/Vintém/Empresa", "credential_field": "password"}
    initial = get_revision(page)
    assert submit("create", initial, **first, csrf="incorreto")[0] == 403 and not configuration.exists()
    status, saved = submit("create", initial, **first, token="campo que deve ser ignorado")
    assert status == 200 and saved["fragments"] == ["portal-view"], saved.get("message")
    assert 'id="mcp-vintem-profile-empresa"' in saved["markup"] and "Inativo" in saved["markup"]
    assert "campo que deve ser ignorado" not in configuration.read_text(encoding="utf-8")
    second = {"name": "casa", "description": "Conta pessoal", "origin": "https://pessoal.example.test", "mode": "read",
              "credential_profile": "pessoal", "credential_entry_path": "APIs/Vintém/Pessoal", "credential_field": "ApiToken"}
    assert submit("create", initial, **second)[0] == 409
    status, saved = submit("create", get_revision(saved["markup"]), **second)
    assert status == 200 and 'id="mcp-vintem-profile-casa"' in saved["markup"]
    profiles = tomllib.loads(configuration.read_text(encoding="utf-8"))["profiles"]
    assert set(profiles) == {"empresa", "casa"}
    assert profiles["empresa"]["origin"] == "https://empresa.example.test"
    assert profiles["casa"]["credential_profile"] == "pessoal" and profiles["casa"]["credential_field"] == "ApiToken"
    current = get_revision(saved["markup"])
    status, failed = submit("enable", current, name="empresa")
    assert status == 422 and failed["errorCode"] == "credential_unavailable"
    assert not tomllib.loads(configuration.read_text(encoding="utf-8"))["profiles"]["empresa"]["enabled"]
    assert submit("remove", current, name="casa")[1]["errorCode"] == "confirmation_required"
    status, saved = submit("remove", current, name="empresa", confirm="1")
    assert status == 200 and 'id="mcp-vintem-profile-empresa"' not in saved["markup"]
    assert set(tomllib.loads(configuration.read_text(encoding="utf-8"))["profiles"]) == {"casa"}
    assert "profiles.operacional" in (directory / "credentials.toml").read_text(encoding="utf-8")


def test_browser_opens_vintem_from_email_and_edits_a_profile(vintem_panel, tmp_path):
    base, _, cookies, _ = vintem_panel
    run_browser_check(tmp_path, base, cookies, r"""
    async function assertPanelFieldStyles(formId) {
        const mismatches = await evaluate(`{
            const form = document.getElementById(${JSON.stringify(formId)});
            const reference = getComputedStyle(form.elements.origin);
            const sharedProperties = ['backgroundColor', 'borderTopColor', 'borderRadius', 'color', 'minHeight', 'padding'];
            [...form.querySelectorAll('.form-field > :is(input, select, textarea)')].filter((field) => {
                const style = getComputedStyle(field);
                return sharedProperties.some((property) => style[property] !== reference[property]);
            }).map((field) => field.name);
        }`);
        if (mismatches.length) throw new Error('Campos fora do padrão do painel: ' + mismatches.join(', '));
        const accessibleHint = await evaluate(`{
            const field = document.getElementById(${JSON.stringify(formId)}).elements.readable_roots;
            document.getElementById(field.getAttribute('aria-describedby'))?.classList.contains('form-field-hint') === true;
        }`);
        if (!accessibleHint) throw new Error('A orientação do campo CSV deve usar a ajuda padrão do painel.');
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
        form.elements.name.value = 'casa';
        form.elements.description.value = 'Conta pessoal';
        form.elements.credential_profile.value = 'pessoal';
        form.elements.credential_entry_path.value = 'APIs/Vintém/Pessoal';
        form.requestSubmit();
    }`);
    await waitFor(`document.querySelector('#mcp-vintem-profile-casa')`, 'O cadastro não apareceu no catálogo.');
    await evaluate(`document.querySelector('[data-portal-show-dialog="mcp-vintem-edit-casa"]').click()`);
    await waitFor(`document.querySelector('#mcp-vintem-edit-casa[open]')`, 'O diálogo de edição não abriu.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await assertPanelFieldStyles('mcp-vintem-edit-casa-form');
    const fields = await evaluate(`{
        const form = document.querySelector('#mcp-vintem-edit-casa-form');
        [form.elements.description.value, form.elements.mode.value, form.elements.credential_profile.value];
    }`);
    if (JSON.stringify(fields) !== JSON.stringify(['Conta pessoal', 'read', 'pessoal'])) throw new Error('Campos do perfil incorretos.');
    """);
