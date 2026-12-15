"""Testa os catálogos MCP da WebUI usando um KDBX descartável e APIs simuladas."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sqlite3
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
def profile_panel(tmp_path, monkeypatch):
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
    with (mcp / "forward_email/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
def fixture_forward_email(request, timeout):
    import io
    assert request.full_url == 'https://api.forwardemail.net/v1/domains?limit=1'
    expected = base64.b64encode(({FIRST_TOKEN!r} + ':').encode()).decode()
    assert request.headers['Authorization'] == 'Basic ' + expected
    return io.BytesIO(b'[]')

urlopen = fixture_forward_email
""")
    with (mcp / "notion/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
def fixture_notion(request, timeout):
    import io
    assert request.full_url == 'https://api.notion.com/v1/users/me'
    assert request.headers['Authorization'] == 'Bearer ' + {FIRST_TOKEN!r}
    return io.BytesIO(b'{{"object":"user","id":"synthetic"}}')

urlopen = fixture_notion
""")
    with (mcp / "omie/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
def fixture_omie(request, timeout):
    import io
    payload = json.loads(request.data)
    assert request.full_url == ENDPOINTS['departments']
    assert payload['call'] == 'ListarDepartamentos'
    assert payload['param'] == [{{'pagina': 1, 'registros_por_pagina': 1}}]
    assert payload['app_key'] in {{{FIRST_TOKEN!r}, {NEW_TOKEN!r}}}
    if payload['app_secret'] == {REFUSED_TOKEN!r}:
        raise HTTPError(request.full_url, 401, 'Acesso recusado', {{}}, io.BytesIO(b'{{}}'))
    assert payload['app_secret'] in {{{FIRST_TOKEN!r}, {NEW_TOKEN!r}}}
    return io.BytesIO(b'{{"pagina":1,"departamentos":[]}}')

urlopen = fixture_omie
""")
    with (mcp / "mysql/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
from types import SimpleNamespace

def fixture_mysql(command, **options):
    assert command[-3:] == ['--local-infile=0', '-e', 'SELECT 1']
    assert '--database=exemplo' in command
    assert '--user={FIRST_TOKEN}' in command
    assert options['env']['MYSQL_PWD'] == {NEW_TOKEN!r}
    return SimpleNamespace(returncode=int('--host=banco.test' not in command), stdout='', stderr='')

subprocess = SimpleNamespace(run=fixture_mysql)
""")
    with (mcp / "aws/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
def fixture_aws_identity(self, config, arguments):
    assert arguments == ['sts', 'get-caller-identity']
    assert config['region'] == 'us-east-1'
    assert self._credential(config, 'access') == {FIRST_TOKEN!r}
    assert self._credential(config, 'secret') == {NEW_TOKEN!r}
    return {{'Account': '123456789012'}}

AwsService._run = fixture_aws_identity
""")
    with (mcp / "configuration.py").open("a", encoding="utf-8") as output:
        output.write("""
_real_save = McpConfiguration._save

def fixture_save(self, path, content):
    if path.name in {'todoist.toml', 'omie.toml'} and 'Simular falha de publicação' in content:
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


def test_todoist_catalog_tests_inactive_profiles_and_preserves_valid_tokens(profile_panel, tmp_path):
    from pykeepass import PyKeePass

    base, browser, _, database = profile_panel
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


def test_todoist_catalog_preserves_legacy_entry_and_unavailable_vault(profile_panel, tmp_path):
    from pykeepass import PyKeePass

    base, browser, _, database = profile_panel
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


def test_todoist_menu_and_responsive_profile_catalog(profile_panel, tmp_path):
    base, _, cookies, _ = profile_panel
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
        form.querySelector('[data-mcp-profile-inspect]').click();
    }`);
    await waitFor(`document.querySelector('#mcp-todoist-add [data-mcp-profile-status]').textContent.includes('ainda não existe')`,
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


@pytest.mark.parametrize(
    "integration, label, entry_title, fields, expected",
    [
        ("forward-email", "Forward Email", "ForwardEmail", {"domain": "exemplo.test"}, {"domain": "exemplo.test"}),
        ("notion", "Notion", "Notion", {"readable_roots": "C:/Dados/Documentos\n\nC:/Dados/Anexos"},
         {"readable_roots": ["C:/Dados/Documentos", "C:/Dados/Anexos"]}),
    ],
)
def test_token_catalogs_preserve_provider_fields_and_credentials(profile_panel, tmp_path, integration, label, entry_title, fields, expected):
    from pykeepass import PyKeePass

    base, browser, _, database = profile_panel
    path = f"/?menu=settings&section=mcp-{integration}"
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and f"Perfis {label}" in page and f'name="{next(iter(fields))}"' in page
    csrf = csrf_from(page)
    form = {**FORM, **fields}
    config = McpConfiguration(tmp_path)
    config_path = config.forward_email_path if integration == "forward-email" else config.notion_path

    def submit(action, current, **values):
        status, _, raw = open_panel(browser, base, path, {"action": f"mcp-{integration}:{action}", "csrf": csrf,
            "revision": current, **values}, headers=HEADERS)
        assert FIRST_TOKEN not in raw
        return status, json.loads(raw)

    initial = revision(page)
    assert submit("create", initial, **form)[1]["errorCode"] == "token_required"
    status, preview = submit("inspect", initial, **form, editor_action="create")
    assert status == 200 and preview["profileEntry"]["state"] == "missing"
    status, saved = submit("create", initial, **form, token=FIRST_TOKEN, credential_ticket=preview["profileEntry"]["ticket"])
    assert status == 200 and saved["fragments"] == ["portal-view"]
    current = revision(saved["markup"])
    profile = tomllib.loads(config_path.read_text(encoding="utf-8"))["profiles"]["pessoal"]
    title = f"{entry_title}:pessoal:Token"
    assert profile["credential_entry_path"] == f"Instância de teste/MCP/{title}"
    assert {field: profile[field] for field in expected} == expected
    assert profile["enabled"] is False
    assert submit("test", current, name="pessoal")[0] == 200
    status, enabled = submit("enable", current, name="pessoal")
    assert status == 200 and tomllib.loads(config_path.read_text(encoding="utf-8"))["profiles"]["pessoal"]["enabled"]
    assert submit("disable", current, name="pessoal")[0] == 409
    current = revision(enabled["markup"])
    status, updated = submit("edit", current, **{**FORM, next(iter(fields)): ""})
    assert status == 200
    profile = tomllib.loads(config_path.read_text(encoding="utf-8"))["profiles"]["pessoal"]
    assert not profile[next(iter(fields))]
    assert submit("remove", revision(updated["markup"]), name="pessoal", confirm="1")[0] == 200
    assert PyKeePass(database, password=PASSWORD).find_entries(title=title, first=True).password == FIRST_TOKEN


def test_omie_updates_two_credentials_together_and_tests_against_the_api(profile_panel, tmp_path):
    from pykeepass import PyKeePass

    base, browser, _, database = profile_panel
    path = "/?menu=settings&section=mcp-omie"
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and 'name="app_key"' in page and 'name="app_secret"' in page
    csrf = csrf_from(page)
    config = McpConfiguration(tmp_path)
    form = {"name": "empresa", "description": "Empresa de teste", "credential_profile": "operacional",
            "app_key_field": "username", "app_secret_field": "password"}

    def submit(action, current, **values):
        status, _, raw = open_panel(browser, base, path, {"action": f"mcp-omie:{action}", "csrf": csrf,
            "revision": current, **values}, headers=HEADERS)
        assert all(token not in raw for token in (FIRST_TOKEN, NEW_TOKEN, REFUSED_TOKEN))
        return status, json.loads(raw)

    def finish_remote_interval():
        with sqlite3.connect(tmp_path / "state/mcp/omie/traffic.sqlite3") as traffic:
            traffic.execute("UPDATE fingerprints SET until = 0")

    initial = revision(page)
    assert submit("create", initial, **form, app_key=FIRST_TOKEN)[1]["errorCode"] == "credentials_required"
    assert not config.omie_path.exists()
    assert submit("create", initial, **{**form, "app_secret_field": "username"}, app_key=FIRST_TOKEN,
                  app_secret=NEW_TOKEN)[1]["errorCode"] == "duplicate_fields"
    status, saved = submit("create", initial, **form, app_key=FIRST_TOKEN, app_secret=NEW_TOKEN)
    assert status == 200
    current = revision(saved["markup"])
    assert submit("test", current, name="empresa")[0] == 200
    status, enabled = submit("enable", current, name="empresa")
    assert status == 200
    current = revision(enabled["markup"])
    assert submit("edit", current, **form, app_key=NEW_TOKEN, app_secret=FIRST_TOKEN)[1]["errorCode"] == "replacement_required"
    status, inspected = submit("inspect", current, **form, editor_action="edit")
    assert status == 200 and inspected["profileEntry"]["present"] == ["username", "password"]
    update = {"credential_ticket": inspected["profileEntry"]["ticket"], "replace_credentials": "1"}
    before = database.read_bytes()
    failed = {**form, "description": "Simular falha de publicação"}
    assert submit("edit", current, **failed, **update, app_key=NEW_TOKEN, app_secret=FIRST_TOKEN)[0] == 422
    assert database.read_bytes() == before
    assert config.omie()["profiles"]["empresa"]["description"] == form["description"]
    finish_remote_interval()
    assert submit("edit", current, **form, **update, app_key=NEW_TOKEN, app_secret=FIRST_TOKEN)[0] == 200
    vault = PyKeePass(database, password=PASSWORD)
    entry = vault.find_entries(title="Omie:empresa:Credenciais", first=True)
    assert (entry.username, entry.password) == (NEW_TOKEN, FIRST_TOKEN)
    _, inspected = submit("inspect", current, **form, editor_action="edit")
    latest = {**update, "credential_ticket": inspected["profileEntry"]["ticket"]}
    finish_remote_interval()
    assert submit("edit", current, **form, **latest, app_secret=REFUSED_TOKEN)[1]["errorCode"] == "omie_http_error"
    vault.reload()
    assert vault.find_entries(title=entry.title, first=True).password == FIRST_TOKEN
    assert config.omie()["profiles"]["empresa"]["enabled"] is True


@pytest.mark.parametrize(
    "integration, label, names, settings, rejected, error",
    [
        ("mysql", "MySQL", ("db_username", "db_password"), {"host": "banco.test", "database": "exemplo",
         "socket": "/run/mysql/mysql.sock", "allow_client_commands": "1", "readable_roots": "/dados/sql"},
         {"host": "outro.test"}, "mysql_error"),
        ("aws", "AWS", ("access_key_id", "secret_access_key"), {"cli_path": "aws", "region": "",
         "expected_account_id": "123456789012", "readable_roots": "/dados/entrada", "writable_roots": "/dados/saida"},
         {"expected_account_id": "000000000000"}, "unexpected_account"),
    ],
)
def test_connection_catalogs_authenticate_and_preserve_active_profiles(
    profile_panel, tmp_path, integration, label, names, settings, rejected, error,
):
    from pykeepass import PyKeePass

    base, browser, _, database = profile_panel
    path = f"/?menu=settings&section=mcp-{integration}"
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and f"Perfis {label}" in page
    csrf = csrf_from(page)
    config = McpConfiguration(tmp_path)
    load_catalog = getattr(config, integration)
    credentials = dict(zip(names, (FIRST_TOKEN, NEW_TOKEN)))
    form = {"name": "pessoal", "description": "Perfil de teste", "credential_profile": "operacional", **settings}

    def submit(action, current, **values):
        status, _, raw = open_panel(browser, base, path, {
            "action": f"mcp-{integration}:{action}", "csrf": csrf, "revision": current, **values,
        }, headers=HEADERS)
        assert all(value not in raw for value in credentials.values())
        return status, json.loads(raw)

    initial = revision(page)
    if integration == "aws":
        status, refused = submit("create", initial, **(form | {"cli_path": "cliente-personalizado"}), **credentials)
        assert status == 422 and refused["errorCode"] == "invalid_cli_path"
    status, saved = submit("create", initial, **form, **credentials)
    assert status == 200
    profile = load_catalog()["profiles"]["pessoal"]
    assert profile["enabled"] is False
    expected = {
        key: value.splitlines() if key.endswith("_roots") else True if key == "allow_client_commands" else value
        for key, value in settings.items()
    }
    assert {key: profile[key] for key in settings} == expected
    assert profile["credential_entry_path"] == f"Instância de teste/MCP/{label}:pessoal:Credentials"
    current = revision(saved["markup"])
    assert submit("test", current, name="pessoal")[0] == 200
    status, enabled = submit("enable", current, name="pessoal")
    assert status == 200 and load_catalog()["profiles"]["pessoal"]["enabled"]
    assert submit("disable", current, name="pessoal")[0] == 409
    current = revision(enabled["markup"])
    status, refused = submit("edit", current, **(form | rejected))
    assert status == 422 and refused["errorCode"] == error
    assert load_catalog()["profiles"]["pessoal"] == profile | {"enabled": True}
    status, disabled = submit("disable", current, name="pessoal")
    assert status == 200
    assert submit("remove", revision(disabled["markup"]), name="pessoal", confirm="1")[0] == 200
    assert not load_catalog()["profiles"]
    stored = PyKeePass(database, password=PASSWORD).find_entries(title=f"{label}:pessoal:Credentials", first=True)
    assert (stored.username, stored.password) == (FIRST_TOKEN, NEW_TOKEN)


def test_integration_menu_opens_each_catalog_with_its_own_fields(profile_panel, tmp_path):
    base, _, cookies, _ = profile_panel
    config = McpConfiguration(tmp_path)
    common = {"enabled": False, "description": "Perfil criado no catálogo local com uma descrição longa.",
              "credential_profile": "operacional", "credential_entry_path": "Integrações/Exemplo"}
    for load, save, settings in (
        (config.forward_email, config.save_forward_email, {"credential_field": "password", "domain": "exemplo.test"}),
        (config.omie, config.save_omie, {"app_key_field": "username", "app_secret_field": "password"}),
        (config.notion, config.save_notion, {"credential_field": "password", "readable_roots": []}),
        (config.mysql, config.save_mysql, {"host": "banco.test", "username_field": "username", "password_field": "password",
         "allow_client_commands": False, "readable_roots": []}),
        (config.aws, config.save_aws, {"cli_path": "aws", "access_key_id_field": "username", "secret_access_key_field": "password",
         "readable_roots": [], "writable_roots": []}),
    ):
        document = load()
        document["profiles"]["exemplo"] = {**common, **settings}
        save(document)
    run_browser_check(tmp_path, base, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 800, deviceScaleFactor: 1, mobile: true});
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-todoist'});
    await waitFor(`document.readyState === 'complete' && document.querySelector('#mcp-todoist-profiles')`, 'Todoist indisponível.');
    for (const [section, fields] of [
        ['mcp-forward-email', ['domain', 'token']], ['mcp-omie', ['app_key_field', 'app_secret_field', 'app_key', 'app_secret']],
        ['mcp-notion', ['readable_roots', 'token']],
        ['mcp-mysql', ['host', 'database', 'socket', 'username_field', 'password_field', 'db_username', 'db_password']],
        ['mcp-aws', ['region', 'expected_account_id', 'cli_path', 'writable_roots', 'access_key_id', 'secret_access_key']],
    ]) {
        await evaluate(`{
            const item = document.querySelector('a[href="?section=${section}"]');
            if (item.closest('.navigation-group').querySelector('p').textContent.trim() !== 'MCP: Integrações') {
                throw new Error('A integração precisa estar no menu correto.');
            }
            item.click();
        }`);
        await waitFor(`document.readyState === 'complete' && document.querySelector('#${section}-add-button')`, 'Catálogo indisponível.');
        await evaluate(`document.querySelector('[data-settings-close]:not([hidden])')?.click()`);
        await waitFor(`!document.querySelector('#main-content').inert`, 'O menu precisa liberar o conteúdo.');
        const layout = `(() => {
            const row = document.querySelector('#${section}-profile-exemplo');
            const detail = row.querySelector('th').getBoundingClientRect();
            const actions = row.querySelector('td').getBoundingClientRect();
            const group = row.querySelector('.catalog-row-actions').getBoundingClientRect();
            const last = row.querySelector('.catalog-row-actions > button:last-child').getBoundingClientRect();
            return {stacked: actions.top >= detail.bottom && actions.width === detail.width,
                aligned: Math.abs(group.right - last.right) < 1, fits: row.getBoundingClientRect().right <= innerWidth};
        })()`;
        for (const [width, stacked] of [[320, true], [768, true], [1440, false]]) {
            await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: width <= 768});
            const actual = await evaluate(layout);
            if (actual.stacked !== stacked || !actual.aligned || !actual.fits) {
                throw new Error('Layout incorreto de ' + section + ' em ' + width + ' px: ' + JSON.stringify(actual));
            }
        }
        await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 800, deviceScaleFactor: 1, mobile: true});
        await evaluate(`document.querySelector('#${section}-add-button').click()`);
        await waitFor(`document.querySelector('#${section}-add:modal')`, 'Diálogo indisponível.');
        await evaluate(`{
            const dialog = document.querySelector('#${section}-add');
            const form = dialog.querySelector('form');
            if (!${JSON.stringify(fields)}.every(field => form.elements.namedItem(field))) {
                throw new Error('O formulário precisa ter os campos da integração.');
            }
            if (dialog.getBoundingClientRect().right > innerWidth) throw new Error('Diálogo largo demais.');
            dialog.querySelector('[data-portal-close-dialog]').click();
        }`);
        await waitFor(`!document.querySelector('#${section}-add[open]')`, 'O diálogo precisa fechar.');
    }
    """)
