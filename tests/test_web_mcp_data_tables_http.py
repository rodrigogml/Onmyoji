"""Exercita a configuração de tabelas no portal com uma skill e um banco descartáveis."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.data_tables import SchemaCatalog
from onmyoji_daemon.mcp.data_tables.tools import DataTablesToolRegistry
from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


PAGE = "/?section=mcp-data-tables"
HEADERS = {"Accept": "application/json"}
SCHEMA = "crm_leads"
PRIVATE_RECORD = "Contato restrito da instância"


def seed_schema(root: Path) -> Path:
    source = root / "shikigami-skills/crm/schemas" / SCHEMA
    migrations = source / "migrations"
    migrations.mkdir(parents=True)
    (source / "schema.toml").write_text("""schema_format = 1
id = "crm_leads"
title = "CRM <comercial> & parcerias"
description = "Contatos comerciais e oportunidades de parceria para acompanhamento pela equipe de atendimento."
""", encoding="utf-8")
    (migrations / "0001-inicial.toml").write_text("""schema_id = "crm_leads"
migration_version = 1
[[operations]]
type = "create_table"
table = "leads"
operations = ["create", "get", "list"]
[[operations.columns]]
name = "id"
type = "text"
primary_key = true
generated = "uuid"
[[operations.columns]]
name = "name"
type = "text"
required = true
""", encoding="utf-8")
    return migrations


@pytest.fixture
def tables_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    checkout = Path(__file__).resolve().parents[1]
    root = tmp_path / "instance"
    shutil.copytree(checkout / "webui", root / "webui")
    logo = Path("etc/ID Visual/logo_small.png")
    (root / logo.parent).mkdir(parents=True)
    shutil.copyfile(checkout / logo, root / logo)
    shutil.copytree(checkout / "onmyoji-daemon/src", root / "onmyoji-daemon/src",
                    ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, root)
    (root / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n',
        encoding="utf-8",
    )
    with panel(php, root, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        sign_in(browser, base, server=server)
        yield base, browser, cookies, McpConfiguration(root)


def submit(tables_panel, markup, action, *, expected=200, **fields):
    base, browser, _, _ = tables_panel
    tab = "autoria" if action == "authoring" else "schemas"
    post = {
        "action": f"mcp-data-tables:{action}", "csrf": csrf_from(markup),
        "revision": re.search(r'name="revision" value="([a-f0-9]{64})"', markup)[1],
    }
    if action != "authoring":
        form = next(form for form in re.findall(r"<form\b.*?</form>", markup, re.S)
                    if f'name="schema" value="{SCHEMA}"' in form)
        post["schema"] = SCHEMA
        post["plan_revision"] = re.search(r'name="plan_revision" value="([a-f0-9]{64})"', form)[1]
    status, _, raw = open_panel(browser, base, PAGE + "&tab=" + tab, post | fields, headers=HEADERS)
    response = json.loads(raw)
    assert PRIVATE_RECORD not in json.dumps(response, ensure_ascii=False)
    assert status == expected, response.get("message")
    assert response["ok"] is (status == 200)
    if status == 409:
        assert response["errorCode"] == "stale_revision"
    if status in {200, 409}:
        assert response["fragments"] == ["portal-view"]
        return response["markup"]


def test_apply_reviewed_migrations_and_preserve_records_and_permissions(tables_panel):
    base, browser, _, config = tables_panel
    migrations = seed_schema(config.root)
    catalog = SchemaCatalog(config.root)
    database = catalog.database(SCHEMA)
    tools = DataTablesToolRegistry(config)
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, PAGE, headers=HEADERS)[0] == 401
    status, _, initial = open_panel(browser, base, PAGE)
    assert status == 200 and "CRM &lt;comercial&gt;" in initial and "<comercial>" not in initial
    assert 'id="mcp-data-tables-review-crm_leads-form"' in initial
    submit(tables_panel, initial, "apply", expected=403, csrf="inválido", confirm="APLICAR")
    submit(tables_panel, initial, "apply", expected=422, confirm="1")
    submit(tables_panel, initial, "enable", expected=422)
    submit(tables_panel, initial, "validate")
    assert not database.exists() and not config.data_tables_path.exists()

    installed = submit(tables_panel, initial, "apply", confirm="APLICAR", enabled="1")
    assert catalog.plan(catalog.get(SCHEMA))["installed"] == [1]
    assert not config.data_tables_tool_available() and not tools.definitions()
    enabled = submit(tables_panel, installed, "enable")
    assert config.data_tables()["schemas"][SCHEMA]["enabled"]
    record = tools.call("data_tables.create_record", {
        "schema": SCHEMA, "table": "leads", "data": {"name": PRIVATE_RECORD},
    })["record"]
    submit(tables_panel, installed, "authoring", expected=409, enabled="1")
    submit(tables_panel, enabled, "authoring", expected=422, enabled="2")
    assert not config.data_tables_schema_authoring_available()
    submit(tables_panel, enabled, "authoring", enabled="1")
    assert config.data_tables_schema_authoring_available()

    second = migrations / "0002-adicionar-email.toml"
    second.write_text("""schema_id = "crm_leads"
migration_version = 2
[[operations]]
type = "add_column"
table = "leads"
column = { name = "email", type = "text" }
""", encoding="utf-8")
    status, _, pending = open_panel(browser, base, PAGE)
    assert status == 200 and "0002" in pending and PRIVATE_RECORD not in pending
    assert "Uso suspenso até atualizar o schema." in pending
    review = pending.split('id="mcp-data-tables-review-crm_leads"', 1)[1].split("</dialog>", 1)[0]
    assert "0002-adicionar-email.toml" in review and "0001-inicial.toml" not in review
    assert not tools.definitions()
    with second.open("a", encoding="utf-8") as file:
        file.write("\n# A fonte mudou depois da revisão.\n")
    reviewed = submit(tables_panel, pending, "apply", expected=409, confirm="APLICAR")
    assert catalog.plan(catalog.get(SCHEMA))["pending"] == [2]
    updated = submit(tables_panel, reviewed, "apply", confirm="APLICAR")
    assert catalog.plan(catalog.get(SCHEMA))["installed"] == [1, 2]
    assert config.data_tables_schema_authoring_available()
    assert tools.call("data_tables.get_record", {
        "schema": SCHEMA, "table": "leads", "id": record["id"],
    })["record"] == record | {"email": None}
    submit(tables_panel, updated, "validate")
    snapshot = database.read_bytes()
    disabled = submit(tables_panel, updated, "disable")
    assert not tools.definitions() and config.data_tables_schema_authoring_available()
    submit(tables_panel, disabled, "authoring", enabled="0")
    assert not config.data_tables_schema_authoring_available()
    assert database.read_bytes() == snapshot
    assert not list((config.root / "configs").rglob("*.sqlite3"))


def test_changed_migration_blocks_reapplication_but_allows_disabling(tables_panel):
    base, browser, _, config = tables_panel
    migrations = seed_schema(config.root)
    catalog = SchemaCatalog(config.root)
    catalog.apply(SCHEMA)
    config.save_data_tables({"schema_version": 1, "schemas": {SCHEMA: {"enabled": True}}})
    database = catalog.database(SCHEMA)
    snapshot = database.read_bytes()
    with (migrations / "0001-inicial.toml").open("a", encoding="utf-8") as file:
        file.write("\n# A migration aplicada foi alterada.\n")
    status, _, page = open_panel(browser, base, PAGE)
    assert status == 200 and "alterada" in page
    assert "Uso suspenso até corrigir o problema." in page
    assert 'id="mcp-data-tables-apply-crm_leads"' not in page
    submit(tables_panel, page, "validate", expected=422)
    submit(tables_panel, page, "apply", expected=422, confirm="APLICAR")
    submit(tables_panel, page, "disable")
    assert not config.data_tables()["schemas"][SCHEMA]["enabled"]
    assert database.read_bytes() == snapshot


def test_authoring_without_schemas_does_not_install_or_publish_tables(tables_panel):
    base, browser, _, config = tables_panel
    status, _, page = open_panel(browser, base, PAGE + "&tab=autoria")
    assert status == 200 and 'id="mcp-data-tables-authoring-form"' in page
    submit(tables_panel, page, "authoring", enabled="1")
    assert config.data_tables_schema_authoring_available()
    assert not config.data_tables()["schemas"] and not DataTablesToolRegistry(config).definitions()
    assert not SchemaCatalog(config.root).database(SCHEMA).exists()


def test_invalid_source_does_not_hide_valid_schema_or_disclose_descriptor(tables_panel):
    base, browser, _, config = tables_panel
    seed_schema(config.root)
    broken = config.root / "shikigami-skills/agenda/schemas/agenda"
    broken.mkdir(parents=True)
    (broken / "schema.toml").write_text('title = "rascunho confidencial', encoding="utf-8")
    status, _, page = open_panel(browser, base, PAGE)
    assert status == 200 and 'id="mcp-data-tables-schema-agenda"' in page
    assert 'id="mcp-data-tables-apply-agenda"' not in page and "rascunho confidencial" not in page
    submit(tables_panel, page, "apply", confirm="APLICAR")
    catalog = SchemaCatalog(config.root)
    assert catalog.database(SCHEMA).is_file() and not catalog.database("agenda").exists()


def test_responsive_schema_review_activation_and_authoring(tables_panel, tmp_path):
    base, _, cookies, config = tables_panel
    seed_schema(config.root)
    run_browser_check(tmp_path, base, cookies, r"""
    const resize = width => command('Emulation.setDeviceMetricsOverride',
        {width, height: 880, deviceScaleFactor: 1, mobile: width <= 768});
    const click = id => evaluate(`document.getElementById('mcp-data-tables-${id}').click()`);
    await resize(1440);
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-data-tables'});
    await waitFor("document.readyState === 'complete' && document.getElementById('mcp-data-tables-schemas')",
        'O catálogo não abriu.');
    await evaluate(`{
        const link = document.querySelector('a[href="?section=mcp-data-tables"]');
        if (link.textContent.trim() !== 'Tabelas de dados'
            || link.closest('.navigation-group').querySelector('p').textContent.trim() !== 'MCP: Ferramentas') {
            throw new Error('Item de configuração ausente em MCP: Ferramentas.');
        }
        document.querySelector('[data-settings-close]:not([hidden])')?.click();
    }`);
    await waitFor("!document.getElementById('main-content').inert", 'Menu sobre o catálogo.');
    for (const width of [1440, 768, 320]) {
        await resize(width);
        await evaluate(`{
            const row = document.getElementById('mcp-data-tables-schema-crm_leads');
            const content = row.querySelector('th').getBoundingClientRect();
            const actions = row.querySelector('.catalog-row-actions').getBoundingClientRect();
            const last = document.getElementById('mcp-data-tables-active-crm_leads');
            if ((actions.top >= content.bottom) !== ${width <= 768}
                || Math.abs(last.getBoundingClientRect().right - actions.right) > 1
                || row.getBoundingClientRect().right > innerWidth || document.documentElement.scrollWidth > innerWidth) {
                throw new Error('Ações fora do layout de ${width} px.');
            }
            if (!last.disabled) throw new Error('A ativação deve aguardar a instalação.');
        }`);
    }
    await click('details-crm_leads');
    await waitFor("document.querySelector('#mcp-data-tables-info-crm_leads:modal')", 'Detalhes ausentes.');
    await evaluate(`{
        const info = document.getElementById('mcp-data-tables-info-crm_leads');
        if (!info.textContent.includes('0001') || info.scrollWidth > info.clientWidth) {
            throw new Error('Detalhes da migração indisponíveis ou maiores que a tela.');
        }
        info.querySelector('[data-portal-close-dialog]').click();
    }`);
    await click('apply-crm_leads');
    await waitFor("document.querySelector('#mcp-data-tables-review-crm_leads:modal')", 'Revisão ausente.');
    const formId = 'mcp-data-tables-review-crm_leads-form';
    const plan = await evaluate(`document.getElementById('${formId}').elements.plan_revision.value`);
    const {appendFile} = await import('node:fs/promises');
    await appendFile('instance/shikigami-skills/crm/schemas/crm_leads/migrations/0001-inicial.toml', '\n# Nova revisão\n');
    await evaluate(`{
        const form = document.getElementById('${formId}');
        const dialog = form.closest('dialog');
        const body = dialog.querySelector('.portal-dialog-body');
        if (!dialog.textContent.includes('0001') || body.scrollWidth > body.clientWidth) {
            throw new Error('Plano incompleto ou maior que a tela.');
        }
        form.elements.namedItem('confirm').value = 'SIM';
        if (form.checkValidity()) throw new Error('O formulário precisa exigir APLICAR.');
        form.elements.namedItem('confirm').value = 'APLICAR';
        form.elements.namedItem('confirm').dispatchEvent(new Event('input', {bubbles: true}));
        form.requestSubmit();
    }`);
    await waitFor(`!document.querySelector('dialog[open]') && document.getElementById('${formId}')
        && document.getElementById('${formId}').elements.plan_revision.value !== '${plan}'`,
        'A alteração da fonte deve fechar o diálogo e atualizar o plano.');
    await click('apply-crm_leads');
    await waitFor("document.querySelector('#mcp-data-tables-review-crm_leads:modal')", 'Nova revisão ausente.');
    await evaluate(`{
        const form = document.getElementById('${formId}');
        if (form.elements.namedItem('confirm').value) throw new Error('A confirmação anterior foi reutilizada.');
        form.elements.namedItem('confirm').value = 'APLICAR';
        form.requestSubmit();
    }`);
    await waitFor(`!document.querySelector('dialog[open]') && !document.getElementById('mcp-data-tables-apply-crm_leads')
        && document.querySelector('#mcp-data-tables-active-crm_leads:enabled[aria-checked="false"]')`,
        'O schema deve permanecer inativo depois da instalação.');
    await click('active-crm_leads');
    await waitFor(`document.querySelector('#mcp-data-tables-active-crm_leads[aria-checked="true"]')`,
        'O schema não foi ativado.');
    await click('tab-autoria');
    await waitFor("!document.getElementById('mcp-data-tables-panel-autoria').hidden", 'Aba Autoria indisponível.');
    await click('authoring');
    await waitFor(`!document.getElementById('mcp-data-tables-panel-autoria').hidden
        && document.querySelector('#mcp-data-tables-authoring[aria-checked="true"]')
        && document.documentElement.scrollWidth <= innerWidth`, 'Autoria não atualizada no celular.');
    """)
    assert config.data_tables_schema_authoring_available()
    assert config.data_tables()["schemas"][SCHEMA]["enabled"]
    assert DataTablesToolRegistry(config).definitions()
