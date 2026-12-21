"""Exercita as telas documentais com PHP e Chromium em uma instância descartável."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys
import time

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration, profile_catalog_revision
from onmyoji_daemon.mcp.document_processing.configuration import profile_defaults
from onmyoji_daemon.mcp.excel.config.configuration import POLICIES, profile_defaults as excel_profile_defaults
from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


HEADERS = {"Accept": "application/json"}
MODULES = ("pdf", "ocr", "excel")


@pytest.fixture
def document_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    checkout = Path(__file__).resolve().parents[1]
    root = tmp_path / "instance"
    workspace = tmp_path / "work"
    workspace.mkdir()
    source = root / "onmyoji-daemon/src"
    shutil.copytree(checkout / "webui", root / "webui")
    logo = Path("etc/ID Visual/logo_small.png")
    (root / logo.parent).mkdir(parents=True)
    shutil.copyfile(checkout / logo, root / logo)
    shutil.copytree(checkout / "onmyoji-daemon/src", source, ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, root)
    (root / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[codex]\nproject_directory = {json.dumps(workspace.as_posix())}\n'
        f'[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n', encoding="utf-8",
    )
    mcp = source / "onmyoji_daemon/mcp"
    with (mcp / "ocr/runtime.py").open("a", encoding="utf-8") as runtime:
        runtime.write("""
def installed_languages(profile=None):
    return ["eng", "por", "idioma_teste"]

def command_path(name):
    return None if name == "verapdf" else name

def install_runtime(root, tier="base", gpu=False, progress=None):
    import time
    assert tier == "base" and not gpu
    (root / "tmp/document-install-called").touch()
    time.sleep(1)
    return {"tier": tier, "installed": True}
""")
    with (mcp / "excel/config/setup.py").open("a", encoding="utf-8") as setup:
        setup.write("""
def prepare_components(root, progress=None):
    (root / "tmp/document-install-called").touch()
""")
    with panel(php, root, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        sign_in(browser, base, server=server)
        yield base, browser, cookies, McpConfiguration(root), workspace


def revision(markup):
    return re.search(r'name="revision" value="([a-f0-9]{64})"', markup)[1]


@pytest.mark.parametrize("module", MODULES)
def test_document_catalog_profiles_limits_and_diagnostics(document_panel, module):
    base, browser, _, config, work = document_panel
    path = f"/?section=mcp-{module}"
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, path, headers=HEADERS)[0] == 401
    load = getattr(config, module)
    original = load()
    if module == "pdf":
        ocr = config.ocr()
        ocr["profiles"]["leitura"] = profile_defaults(config.root, "ocr")
        ocr["profiles"]["desativado"] = dict(ocr["profiles"]["leitura"], enabled=False)
        config.save_ocr(ocr)
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and f'id="mcp-{module}-add-button"' in page
    assert all(f'name="{field}"' in page for field in original["defaults"])
    csrf = csrf_from(page)

    def submit(action, current, **fields):
        tab = "diagnostico" if action in {"diagnose", "install"} else "limites" if action == "limits" else "perfis"
        post = {"action": f"mcp-{module}:{action}", "csrf": csrf, "revision": current, **fields}
        code, _, body = open_panel(browser, base, path + "&tab=" + tab, post, headers=HEADERS)
        return code, json.loads(body)

    initial = revision(page)
    form = {
        "name": "local", "description": "Leitura <arquivos> & relatórios",
        "readable_roots": f"{work / 'fontes'}\n{work / 'outras'}",
        "writable_roots": str(work / "resultados"), "work_directory": str(work / "temporarios"),
    }
    assert submit("create", initial, csrf="inválido", **form)[0] == 403
    if module == "pdf":
        assert 'value="leitura"' in page and 'value="desativado"' not in page
        resource = work / "perfil.icc"
        resource.write_bytes(b"ICC de teste")
        defaults = profile_defaults(config.root, module)
        form.update(ocr_profile="leitura", ghostscript_path=defaults["ghostscript_path"],
                    verapdf_path=defaults["verapdf_path"], icc_profile_path=str(resource))
        assert submit("create", initial, **(form | {"ocr_profile": "desativado"}))[0] == 422
        assert submit("create", initial, **(form | {"ghostscript_path": "outro-programa"}))[0] == 422
    elif module == "ocr":
        form.update(engine="tesseract", languages="por;eng", dpi="350", rotate_pages="1", deskew="1",
                    tesseract_path="tesseract", tessdata_dir="", advanced_model_directory=str(config.root / "state/mcp/ocr/models"))
        assert submit("create", initial, **(form | {"tesseract_path": "outro-programa"}))[0] == 422
        assert submit("create", initial, **(form | {"dpi": "601"}))[0] == 422
    else:
        assert all(f'name="{key}"' in page for key in POLICIES)
        form.update(allow_write="1")
        assert submit("create", initial, **form, allow_macros="1")[0] == 422
    outside = config.root / "privado"
    assert submit("create", initial, **(form | {"writable_roots": str(outside)}))[0] == 422
    assert not outside.exists() and not (work / "fontes").exists()
    assert load() == original
    status, created = submit("create", initial, **form, enabled="1")
    assert status == 200 and created["fragments"] == ["portal-view"], created.get("message")
    assert "&lt;arquivos&gt;" in created["markup"] and "<arquivos>" not in created["markup"]
    profile = load()["profiles"]["local"]
    assert not profile["enabled"]
    assert profile["readable_roots"] == [str(work / "fontes"), str(work / "outras")]
    assert all((work / name).is_dir() for name in ("fontes", "outras", "resultados", "temporarios"))
    if module == "pdf":
        assert profile["ocr_profile"] == "leitura" and profile["icc_profile_path"] == str(resource)
    elif module == "ocr":
        assert profile["dpi"] == 350 and profile["languages"] == ["por", "eng"]
        assert profile["rotate_pages"] and profile["deskew"]
    else:
        assert {key for key in POLICIES if profile[key]} == {"allow_write"}
    current = revision(created["markup"])
    assert submit("enable", initial, name="local")[0] == 409
    status, result = submit("diagnose", current, name="local")
    assert status == 200 and result["fragments"] == [f"mcp-{module}-diagnostics"]
    assert ("OOXML" if module == "excel" else "idioma_teste") in result["markup"]
    if module == "pdf":
        assert any(row["label"] == "Perfil OCR" and row["value"] == "leitura" for row in result["diagnostics"])
    assert load()["profiles"]["local"] == profile
    marker = config.root / "tmp/document-install-called"
    assert submit("install", current, tier="base", runtime_mode="global")[0] == 422 and not marker.exists()
    status, enabled = submit("enable", current, name="local")
    assert status == 200 and load()["profiles"]["local"]["enabled"]
    current = revision(enabled["markup"])
    form["description"] = "Atualizado na WebUI"
    if module == "excel":
        form.update(trusted_content="1", allow_macros="1")
    status, edited = submit("edit", current, **form)
    assert status == 200 and load()["profiles"]["local"]["description"] == form["description"]
    updated = load()["profiles"]["local"]
    assert updated["enabled"]
    if module == "excel":
        assert updated["allow_macros"] and updated["trusted_content"]
    current = revision(edited["markup"])
    limits = {key: str(value) for key, value in original["defaults"].items()}
    assert submit("limits", current, **(limits | {"max_queue": "0"}))[0] == 422
    assert load()["defaults"] == original["defaults"]
    status, changed = submit("limits", current, **(limits | {"retention_hours": "11"}))
    assert status == 200 and load()["defaults"] == original["defaults"] | {"retention_hours": 11}
    assert load()["profiles"]["local"] == updated
    status, disabled = submit("disable", revision(changed["markup"]), name="local")
    assert status == 200 and not load()["profiles"]["local"]["enabled"]
    current = revision(disabled["markup"])
    files = [work / "fontes/origem", work / "resultados/gerado"]
    for item in files:
        item.write_bytes(b"preservar")
    assert submit("remove", current, name="local", confirm="1")[0] == 422
    assert submit("remove", current, name="local", confirm="REMOVER")[0] == 200
    assert not load()["profiles"] and all(item.read_bytes() == b"preservar" for item in files)


def test_pdf_preparation_runs_only_after_confirmation_and_reports_completion(document_panel):
    base, browser, _, config, _ = document_panel
    path = "/?section=mcp-pdf&tab=diagnostico"
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and 'name="runtime_mode" value="global"' in page
    csrf = csrf_from(page)
    marker = config.root / "tmp/document-install-called"
    assert not marker.exists()
    form = {
        "action": "mcp-pdf:install", "csrf": csrf, "revision": revision(page),
        "tier": "base", "runtime_mode": "global", "confirm": "1",
    }
    status, _, raw = open_panel(browser, base, path, form | {"runtime_mode": "isolated"}, headers=HEADERS)
    assert status == 422 and json.loads(raw)["errorCode"] == "runtime_changed" and not marker.exists()
    status, _, raw = open_panel(browser, base, path, form, headers=HEADERS)
    started = json.loads(raw)
    assert status == 200 and started["fragments"] == ["mcp-pdf-diagnostics"], started.get("message")
    assert started["installation"]["status"] == "queued"
    deadline = time.monotonic() + 12
    while True:
        status, _, raw = open_panel(browser, base, path, {
            "action": "mcp-pdf:installation", "csrf": csrf,
        }, headers=HEADERS)
        poll = json.loads(raw)
        assert status == 200 and poll["fragments"] == []
        job = poll["installation"]
        assert job["id"] == started["installation"]["id"]
        if job["status"] not in {"queued", "running"} or time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    assert job["status"] == "success", job
    assert marker.is_file() and not config.pdf()["profiles"]


def test_document_catalog_requires_external_workspace(document_panel):
    base, browser, _, config, _ = document_panel
    (config.root / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n',
        encoding="utf-8",
    )
    for module in MODULES:
        path = f"/?section=mcp-{module}"
        status, _, page = open_panel(browser, base, path)
        assert status == 200 and "workspace" in page.lower()
        assert f'id="mcp-{module}-add-form"' not in page
        status, _, _ = open_panel(browser, base, path, {
            "action": f"mcp-{module}:create", "csrf": csrf_from(page), "name": "local",
            "revision": profile_catalog_revision(getattr(config, module)()),
        }, headers=HEADERS)
        assert status == 422
        assert not (config.root / "configs/mcp" / f"{module}.toml").exists()


def test_browser_follows_shared_preparation_across_tabs(document_panel, tmp_path):
    base, _, cookies, config, _ = document_panel
    run_browser_check(tmp_path, base, cookies, """
    await command('Page.navigate', {url: base + '/?section=mcp-pdf&tab=diagnostico'});
    await waitFor('document.readyState === "complete" && document.getElementById("mcp-pdf-install-button")', 'Abrir PDF');
    await evaluate('document.querySelector("[data-settings-close]:not([hidden])")?.click()');
    await evaluate('document.getElementById("mcp-pdf-install-button").click()');
    await waitFor('document.querySelector("#mcp-pdf-install:modal")', 'Confirmar preparo');
    await evaluate(`(() => {
        const form = document.getElementById('mcp-pdf-install-form');
        form.elements.namedItem('confirm').click();
        form.requestSubmit();
    })()`);
    await waitFor('document.querySelector("[data-document-installation]") && !document.querySelector("dialog[open]")',
        'O pedido deve fechar o diálogo e mostrar o preparo.');
    await evaluate('document.getElementById("mcp-pdf-tab-perfis").click()');
    await waitFor('!document.getElementById("mcp-pdf-panel-perfis").hidden', 'Perfis indisponíveis durante o preparo.');
    await evaluate('document.getElementById("mcp-pdf-tab-diagnostico").click()');
    await waitFor('document.querySelector("[data-document-installation]")?.dataset.documentInstallation === "success"'
        + ' && !document.getElementById("mcp-pdf-install-button").disabled', 'O painel não acompanhou o preparo até o fim.');
    """)
    assert (config.root / "tmp/document-install-called").is_file()


def test_responsive_document_tabs_and_profile_editor(document_panel, tmp_path):
    base, _, cookies, config, _ = document_panel
    for module in ("ocr", "pdf", "excel"):
        document = getattr(config, module)()
        profile = excel_profile_defaults(config.root) if module == "excel" else profile_defaults(config.root, module)
        profile["description"] = "Perfil de teste com uma descrição longa para validar a quebra de linha em telas pequenas."
        if module == "pdf":
            profile["ocr_profile"] = "existente"
        document["profiles"]["existente"] = profile
        getattr(config, "save_" + module)(document)
    run_browser_check(tmp_path, base, cookies, r"""
    const resize = width => command('Emulation.setDeviceMetricsOverride',
        {width, height: 880, deviceScaleFactor: 1, mobile: width <= 768});
    const run = (fn, ...args) => evaluate('(' + fn.toString() + ')(' + args.map(v => JSON.stringify(v)).join(',') + ')');
    const click = id => run(id => document.getElementById(id).click(), id);
    await resize(1440);
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-pdf'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#mcp-pdf-profiles')", 'PDF indisponível.');
    for (const section of ['mcp-ocr', 'mcp-excel', 'mcp-pdf']) {
        await resize(1440);
        await run(section => {
            const link = document.querySelector('a[href="?section=' + section + '"]');
            if (link.closest('.navigation-group').querySelector('p').textContent.trim() !== 'MCP: Ferramentas') {
                throw new Error('Grupo de configurações incorreto para ' + section);
            }
            link.click();
        }, section);
        await waitFor(`document.getElementById('${section}-profile-existente')`, 'Catálogo ausente · ' + section);
        await evaluate(`document.querySelector('[data-settings-close]:not([hidden])')?.click()`);
        await waitFor(`!document.getElementById('main-content').inert`, 'Menu sobre o catálogo.');
        for (const width of [1440, 768, 320]) {
            await resize(width);
            await run((section, width) => {
                const row = document.getElementById(section + '-profile-existente');
                const content = row.querySelector('th').getBoundingClientRect();
                const actions = row.querySelector('.catalog-row-actions').getBoundingClientRect();
                const remove = document.getElementById(section + '-remove-existente').getBoundingClientRect();
                if ((actions.top >= content.bottom) !== (width <= 768) || Math.abs(remove.right - actions.right) > 1
                        || row.getBoundingClientRect().right > innerWidth || document.documentElement.scrollWidth > innerWidth) {
                    throw new Error('Ações fora do layout de ' + section + ' em ' + width + ' px.');
                }
            }, section, width);
        }
        await click(section + '-add-button');
        await waitFor(`document.querySelector('#${section}-add:modal')`, 'Cadastro ausente · ' + section);
        await run(section => {
            const dialog = document.getElementById(section + '-add');
            const form = dialog.querySelector('form');
            const fields = form.elements;
            if (!fields.readable_roots.value || !fields.writable_roots.value || !fields.work_directory.value) {
                throw new Error('Diretórios padrão ausentes.');
            }
            if (section === 'mcp-ocr' && (fields.engine.value !== 'tesseract' || fields.dpi.value !== '300')) {
                throw new Error('Motor ou resolução OCR incorretos.');
            }
            if (section === 'mcp-pdf' && !form.querySelector('select[name=ocr_profile] option[value=existente]')) {
                throw new Error('O perfil OCR ativo deveria estar disponível no PDF.');
            }
            if (section === 'mcp-excel') {
                if (fields.allow_macros.checked || fields.trusted_content.checked) {
                    throw new Error('Conteúdo ativo não pode vir pré-autorizado.');
                }
                fields.allow_macros.click();
                if (fields.trusted_content.checkValidity()) throw new Error('Macros exigem conteúdo confiável.');
                fields.allow_macros.click();
            }
            for (const group of form.querySelectorAll('details')) group.open = true;
            const body = dialog.querySelector('.portal-dialog-body');
            if (dialog.getBoundingClientRect().right > innerWidth || body.scrollWidth > body.clientWidth) {
                throw new Error('Cadastro maior que a tela · ' + section);
            }
            fields.name.value = 'novo';
            fields.description.value = 'Adicionado pelo navegador';
            form.requestSubmit();
        }, section);
        await waitFor(`document.getElementById('${section}-active-novo')?.getAttribute('aria-checked') === 'false'`,
            'O perfil novo precisa ficar inativo · ' + section);
        await click(section + '-tab-limites');
        await waitFor(`!document.getElementById('${section}-panel-limites').hidden`, 'Aba de limites indisponível.');
        const before = await run(section => {
            const form = document.getElementById(section + '-limits-form');
            if (form.scrollWidth > form.clientWidth) throw new Error('Limites maiores que a tela · ' + section);
            const before = form.elements.revision.value;
            form.elements.retention_hours.value = '17';
            form.requestSubmit();
            return before;
        }, section);
        await waitFor(`document.getElementById('${section}-limits-form')?.elements.revision.value !== '${before}'
            && !document.getElementById('${section}-panel-limites').hidden`, 'Limites não atualizados · ' + section);
        await click(section + '-tab-perfis');
        await click(section + '-diagnose-existente');
        await waitFor(`!document.getElementById('${section}-panel-diagnostico').hidden
            && document.querySelector('#${section}-diagnostics [data-document-report]')?.textContent.includes(
                '${section === 'mcp-excel' ? 'OOXML' : 'idioma_teste'}')`, 'Diagnóstico do perfil ausente · ' + section);
        await run(section => {
            const report = document.querySelector('[data-document-report]');
            const selector = document.getElementById(section + '-diagnostics-form').elements.namedItem('name');
            if (selector.value !== 'existente' || report.scrollWidth > report.clientWidth) {
                throw new Error('Diagnóstico incorreto ou maior que a tela · ' + section);
            }
            selector.value = '';
            selector.dispatchEvent(new Event('change', {bubbles: true}));
            if (!report.hidden) throw new Error('Diagnóstico anterior ainda visível.');
        }, section);
        if (section === 'mcp-ocr') {
            await click('mcp-ocr-install-button');
            await waitFor("document.querySelector('#mcp-ocr-install:modal')", 'Preparo do OCR indisponível.');
            await run(() => {
                const form = document.getElementById('mcp-ocr-install-form');
                const {confirm, tier} = form.elements;
                if (form.checkValidity() || tier.value !== 'base') throw new Error('Preparo sem confirmação.');
                confirm.click();
                tier.value = 'cpu';
                tier.dispatchEvent(new Event('change', {bubbles: true}));
                if (confirm.checked || form.checkValidity()) throw new Error('A troca de componentes exige novo aceite.');
                form.closest('dialog').querySelector('[data-portal-close-dialog]').click();
            });
        }
    }
    """)
    for module in MODULES:
        document = getattr(config, module)()
        assert document["profiles"]["existente"]["enabled"]
        assert not document["profiles"]["novo"]["enabled"]
        assert document["defaults"]["retention_hours"] == 17
    assert not (config.root / "tmp/document-install-called").exists()
