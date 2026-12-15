"""Testa o catálogo Todoist da WebUI usando um KDBX e uma API descartáveis."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys
import tomllib

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]
PAGE = "/?menu=settings&section=mcp-todoist"
HEADERS = {"Accept": "application/json"}
PASSWORD = "senha descartável do teste"
FIRST_TOKEN = "token-fixture-original"
NEW_TOKEN = "token-fixture-substituto"
REFUSED_TOKEN = "token-fixture-recusado"
FORM = {"name": "pessoal", "description": "Planejamento pessoal", "credential_profile": "operacional", "credential_field": "password"}


@pytest.fixture
def todoist_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    pykeepass = pytest.importorskip("pykeepass")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    source = tmp_path / "onmyoji-daemon/src"
    shutil.copytree(ROOT / "onmyoji-daemon/src", source, ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n'
        '[shikigami]\nidentity = "Instância de teste"\n', encoding="utf-8",
    )
    directory = tmp_path / "configs/mcp"
    directory.mkdir()
    database = tmp_path / "todoist-fixture.kdbx"
    pykeepass.create_database(database, password=PASSWORD)
    location = json.dumps(database.as_posix())
    (directory / "credentials.toml").write_text(
        f'schema_version = 1\n[vaults.test.database]\nwindows = {location}\nlinux = {location}\n'
        '[vaults.test]\ncli_command = ["keepassxc-cli-fixture"]\n[profiles.operacional]\nvault = "test"\n', encoding="utf-8",
    )
    mcp = source / "onmyoji_daemon/mcp"
    with (mcp / "credentials/keepass.py").open("a", encoding="utf-8") as output:
        output.write(f"\nKeePassCredentialResolver._master_password = lambda self, profile: {PASSWORD!r}\n")
    with (mcp / "todoist/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
def fixture_request(self, path, token, defaults):
    assert path == '/user'
    if token == {REFUSED_TOKEN!r}:
        raise TodoistError('todoist_http_error', 'Todoist retornou HTTP 401.', status=401)
    assert token in {{{FIRST_TOKEN!r}, {NEW_TOKEN!r}}}
    return {{'id': '123', 'email': 'conta-reservada@example.test'}}

TodoistService._request_json = fixture_request
""")
    with (mcp / "configuration.py").open("a", encoding="utf-8") as output:
        output.write("""
_real_save = McpConfiguration._save

def fixture_save(self, path, content):
    if path.name == 'todoist.toml' and 'Simular falha de publicação' in content:
        raise OSError('Falha do teste na publicação do TOML.')
    _real_save(self, path, content)

McpConfiguration._save = fixture_save
""")
    with panel(php, tmp_path, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        sign_in(browser, base, server=server)
        yield base, browser, cookies, database


def revision(markup):
    return re.search(r'name="revision" value="([a-f0-9]{64})"', markup)[1]


def test_todoist_catalog_tests_inactive_profiles_and_preserves_valid_tokens(todoist_panel, tmp_path):
    from pykeepass import PyKeePass

    base, browser, _, database = todoist_panel
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, PAGE, headers=HEADERS)[0] == 401
    status, _, page = open_panel(browser, base, PAGE)
    assert status == 200 and "Perfis Todoist" in page and "Salvar como inativo" in page
    csrf = csrf_from(page)
    config = McpConfiguration(tmp_path)
    entry_title = "Todoist:pessoal:Token"

    def submit(action, current, **values):
        body = {"action": f"mcp-todoist:{action}", "csrf": csrf, "revision": current, **values}
        status, _, raw = open_panel(browser, base, PAGE, body, headers=HEADERS)
        assert all(value not in raw for value in (FIRST_TOKEN, NEW_TOKEN, REFUSED_TOKEN, "conta-reservada@example.test"))
        return status, json.loads(raw)

    initial = revision(page)
    assert submit("create", initial, **FORM, token=FIRST_TOKEN, csrf="inválido")[0] == 403
    status, entry = submit("inspect", initial, **FORM, editor_action="create")
    assert status == 200 and entry["todoistEntry"]["state"] == "missing"
    status, saved = submit("create", initial, **FORM, token=FIRST_TOKEN, token_ticket=entry["todoistEntry"]["ticket"])
    assert status == 200 and saved["fragments"] == ["portal-view"]
    assert re.search(r'aria-checked="false"\s+aria-label="Ativação do perfil pessoal"', saved["markup"])
    assert config.todoist()["profiles"]["pessoal"]["credential_entry_path"] == f"Instância de teste/MCP/{entry_title}"
    assert FIRST_TOKEN not in config.todoist_path.read_text(encoding="utf-8")
    assert not config.enabled_todoist_profiles()
    current = revision(saved["markup"])
    status, tested = submit("test", current, name="pessoal")
    assert status == 200 and not tested["fragments"] and not config.enabled_todoist_profiles()
    assert submit("enable", initial, name="pessoal")[0] == 409
    status, active = submit("enable", current, name="pessoal")
    assert status == 200 and [profile["name"] for profile in config.enabled_todoist_profiles()] == ["pessoal"]
    current = revision(active["markup"])
    assert submit("edit", current, **FORM, token=NEW_TOKEN)[1]["errorCode"] == "replacement_required"
    status, inspected = submit("inspect", current, **FORM, editor_action="edit")
    assert status == 200 and inspected["todoistEntry"]["state"] == "saved"
    ticket = inspected["todoistEntry"]["ticket"]
    assert submit("edit", current, **FORM, token=NEW_TOKEN, token_ticket="b" * 64, replace_token="1")[0] == 409
    update = {"token_ticket": ticket, "replace_token": "1"}
    assert submit("edit", current, **FORM, **update, token=REFUSED_TOKEN)[1]["errorCode"] == "token_refused"
    before = database.read_bytes()
    failed = {**FORM, "description": "Simular falha de publicação"}
    assert submit("edit", current, **failed, **update, token=NEW_TOKEN)[0] == 422
    assert database.read_bytes() == before
    assert config.todoist()["profiles"]["pessoal"]["description"] == FORM["description"]
    assert submit("edit", current, **FORM, **update, token=NEW_TOKEN)[0] == 200
    vault = PyKeePass(database, password=PASSWORD)
    assert vault.find_entries(title=entry_title, first=True).password == NEW_TOKEN
    status, inactive = submit("disable", current, name="pessoal")
    assert status == 200 and not config.enabled_todoist_profiles()
    current = revision(inactive["markup"])
    assert submit("remove", current, name="pessoal")[1]["errorCode"] == "confirmation_required"
    assert submit("remove", current, name="pessoal", confirm="1")[0] == 200
    assert not config.todoist()["profiles"]
    vault.reload()
    assert vault.find_entries(title=entry_title, first=True).password == NEW_TOKEN


def test_todoist_catalog_preserves_legacy_entry_and_unavailable_vault(todoist_panel, tmp_path):
    from pykeepass import PyKeePass

    base, browser, _, database = todoist_panel
    config = McpConfiguration(tmp_path)
    document = config.todoist()
    entry = "Todoist legado"
    legacy = {"enabled": False, "description": "Criado pelo terminal", "credential_profile": "operacional",
              "credential_entry_path": entry, "credential_field": "notes"}
    document["profiles"] = {"legado": legacy, "indisponivel": {**legacy, "credential_profile": "cofre-antigo"}}
    document["defaults"]["max_retries"] = 1
    config.save_todoist(document)
    vault = PyKeePass(database, password=PASSWORD)
    vault.add_entry(vault.root_group, entry, "", "", notes=FIRST_TOKEN)
    vault.save()
    _, _, page = open_panel(browser, base, PAGE)
    assert entry in page and FIRST_TOKEN not in page and "Perfil KeePass indisponível" in page
    csrf = csrf_from(page)
    current = revision(page)
    status, _, raw = open_panel(browser, base, PAGE, {"action": "mcp-todoist:test", "csrf": csrf,
        "revision": current, "name": "legado"}, headers=HEADERS)
    assert status == 200 and FIRST_TOKEN not in raw
    status, _, raw = open_panel(browser, base, PAGE, {"action": "mcp-todoist:remove", "csrf": csrf,
        "revision": current, "name": "indisponivel", "confirm": "1"}, headers=HEADERS)
    assert status == 200 and "cofre-antigo" not in json.loads(raw)["markup"]
    saved = tomllib.loads(config.todoist_path.read_text(encoding="utf-8"))
    assert saved["profiles"] == {"legado": legacy} and saved["defaults"]["max_retries"] == 1


def test_todoist_menu_and_responsive_profile_catalog(todoist_panel, tmp_path):
    base, _, cookies, _ = todoist_panel
    run_browser_check(tmp_path, base, cookies, f"const token = {json.dumps(FIRST_TOKEN)};\n" + r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 800, deviceScaleFactor: 1, mobile: true});
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-vintem'});
    await waitFor(`document.readyState === 'complete' && document.querySelector('a[href="?section=mcp-todoist"]')?.closest('.navigation-group')
        ?.querySelector('p')?.textContent.trim() === 'MCP: Integrações'`, 'Todoist deve aparecer em MCP: Integrações.');
    await evaluate(`document.querySelector('a[href="?section=mcp-todoist"]').click()`);
    await waitFor(`document.readyState === 'complete' && document.querySelector('#mcp-todoist-add-button')`, 'Catálogo Todoist indisponível.');
    await evaluate(`document.querySelector('[data-settings-close]:not([hidden])')?.click()`);
    await waitFor(`!document.querySelector('#main-content').inert`, 'O menu precisa liberar o conteúdo.');
    await evaluate(`document.querySelector('#mcp-todoist-add-button').click()`);
    await waitFor(`document.querySelector('#mcp-todoist-add:modal')`, 'Diálogo de cadastro indisponível.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 420, deviceScaleFactor: 1, mobile: true});
    await evaluate(`document.querySelector('#mcp-todoist-add-form input[type="password"]').focus()`);
    await waitFor(`(() => {
        const dialog = document.querySelector('#mcp-todoist-add');
        const body = dialog.querySelector('.portal-dialog-body');
        const footer = dialog.querySelector('.form-footer').getBoundingClientRect();
        return body.scrollHeight > body.clientHeight && footer.bottom <= visualViewport.height;
    })()`, 'O rodapé do cadastro precisa ficar acessível quando a área visível diminui.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 800, deviceScaleFactor: 1, mobile: true});
    await evaluate(`{
        const form = document.querySelector('#mcp-todoist-add-form');
        if (form.elements.name.value !== 'default') throw new Error('O nome padrão deve acompanhar o setup.');
        form.elements.name.value = 'perfil-teste';
        form.elements.name.dispatchEvent(new Event('input', {bubbles: true}));
        if (form.elements.credential_entry_path.value !== 'Instância de teste/MCP/Todoist:perfil-teste:Token') {
            throw new Error('O caminho KeePass não acompanhou o nome.');
        }
        form.elements.description.value = 'Planejamento de tarefas para testar a quebra de linha no celular.';
        form.elements.credential_profile.value = 'operacional';
        form.querySelector('[data-mcp-todoist-inspect]').click();
    }`);
    await waitFor(`document.querySelector('#mcp-todoist-add [data-mcp-todoist-status]').textContent.includes('ainda não existe')`,
        'O formulário precisa exibir o estado da entrada KeePass.');
    await evaluate(`{
        const form = document.querySelector('#mcp-todoist-add-form');
        form.elements.token.value = ${JSON.stringify(token)};
        form.requestSubmit();
    }`);
    await waitFor(`document.querySelector('#mcp-todoist-active-perfil-teste')?.getAttribute('aria-checked') === 'false'`,
        'O perfil recém-criado deve aparecer inativo.');
    const layout = `(() => {
        const row = document.querySelector('#mcp-todoist-profile-perfil-teste');
        const content = row.querySelector('th').getBoundingClientRect();
        const actions = row.querySelector('td').getBoundingClientRect();
        const group = row.querySelector('.catalog-row-actions').getBoundingClientRect();
        const last = row.querySelector('td > div > button:last-child').getBoundingClientRect();
        return {stacked: actions.top >= content.bottom && actions.width === content.width,
            aligned: Math.abs(last.right - group.right) < 1,
            fits: row.closest('table').getBoundingClientRect().right <= innerWidth};
    })()`;
    for (const [width, stacked] of [[320, true], [390, true], [768, true], [1440, false]]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: width <= 768});
        const result = await evaluate(layout);
        if (result.stacked !== stacked || !result.aligned || !result.fits) {
            throw new Error('Tabela fora do layout em ' + width + ' px: ' + JSON.stringify(result));
        }
    }
    await evaluate(`document.querySelector('#mcp-todoist-active-perfil-teste').click()`);
    await waitFor(`document.querySelector('#mcp-todoist-active-perfil-teste')?.getAttribute('aria-checked') === 'true'`,
        'A verificação deve ativar o perfil válido.');
    await evaluate(`document.querySelector('#mcp-todoist-remove-perfil-teste').click()`);
    await waitFor(`document.querySelector('#mcp-todoist-delete-perfil-teste:modal')`, 'A remoção precisa solicitar confirmação.');
    await evaluate(`document.querySelector('#mcp-todoist-delete-perfil-teste button[type="submit"]').click()`);
    await waitFor(`!document.querySelector('#mcp-todoist-profile-perfil-teste')
        && document.activeElement.id === 'mcp-todoist-add-button'`, 'O foco deve voltar ao catálogo após a remoção.');
    """)
