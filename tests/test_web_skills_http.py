"""Exercita as rotas autenticadas de Skills com o serviço Python real."""

from contextlib import contextmanager
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tomllib
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

import pytest

from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in
from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def skill_panel(tmp_path):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    root = tmp_path / "instance"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shutil.copytree(ROOT / "webui", root / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon/src", root / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "tmp/web-ui").mkdir(parents=True)
    catalog = root / "configs/shikigami/skills.toml"
    catalog.parent.mkdir(parents=True)
    catalog.write_text(
        "# Estado local\nschema_version = 1\n[skills.guia]\n"
        'source = "fonte"\nmode = "managed_copy"\nenabled = false # preservar\n',
        encoding="utf-8",
    )
    (root / "configs/onmyoji-system.toml").write_text(
        'schema_version = 2\n[shikigami]\nidentity = "Instância de teste"\ninstalled = true\n'
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n'
        f'[codex]\nproject_directory = {json.dumps(str(workspace))}\n',
        encoding="utf-8",
    )
    source = root / "shikigami-skills/fonte"
    source.mkdir(parents=True)
    (source / "setupSkill.py").write_text(
        'from pathlib import Path\nPath(__file__).with_name("executado").touch()\n', encoding="utf-8",
    )
    create_admin(php, root)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = {name: value for name, value in os.environ.items() if name != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    args = [php, "-S", address, "-t", "webui/public", "webui/panel_router.php"]
    with subprocess.Popen(args, cwd=root, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            browser, cookies = new_browser()
            base = "http://" + address
            csrf = csrf_from(sign_in(browser, base, server=server))
            yield root, source, catalog, base, browser, csrf, cookies
        finally:
            server.terminate()


def request(browser, base, action, *, payload=None, csrf=None, **query):
    url = base + "/?" + urlencode({"section": "skills", "api": action, **query})
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers.update({"Content-Type": "application/json", "X-CSRF-Token": csrf or ""})
    data = None if payload is None else json.dumps(payload).encode()
    try:
        response = browser.open(Request(url, data=data, headers=headers), timeout=25)
    except HTTPError as error:
        response = error
    with response:
        reader = json.load if response.headers.get_content_type() == "application/json" else lambda file: file.read()
        return response.code, response.headers, reader(response)


def test_skill_catalog_and_confirmed_document_save(tmp_path):
    with skill_panel(tmp_path) as (_root, source, catalog, base, browser, csrf, _cookies):
        definition = source / "SKILL.md"
        definition.write_bytes(b"# Guia\r\n\r\nPrimeira linha.\r\n")
        anonymous, _cookies = new_browser()
        assert request(anonymous, base, "file", skill="guia", path="SKILL.md")[0] == 401
        status, headers, reply = request(browser, base, "catalog")
        assert status == 200 and "no-store" in headers["Cache-Control"]
        assert reply["data"]["skills"] == [{
            "id": "guia", "source": "fonte", "enabled": False, "sourceAvailable": True,
            "definitionAvailable": True, "setupAvailable": True,
        }]
        toggle = {"skill": "guia", "enabled": True, "revision": reply["data"]["revision"]}
        assert request(browser, base, "publication", payload=toggle, csrf="incorreto")[0] == 403
        status, _, saved = request(browser, base, "publication", payload=toggle, csrf=csrf)
        assert status == 200 and saved["data"]["enabled"] is True
        assert 'enabled = true # preservar' in catalog.read_text(encoding="utf-8")
        assert request(browser, base, "publication", payload=toggle, csrf=csrf)[0] == 409
        assert not (source / "executado").exists()

        _, _, reply = request(browser, base, "file", skill="guia", path="SKILL.md")
        save = {"skill": "guia", "path": "SKILL.md", "revision": reply["data"]["revision"], "content": "# Guia\n\nNova linha.\n"}
        assert request(browser, base, "save", payload=save, csrf=csrf)[0] == 409
        status, _, confirmation = request(browser, base, "prepare-save", payload=save, csrf=csrf)
        assert status == 200 and confirmation["data"]["changed"]
        save["resultHash"] = confirmation["data"]["resultHash"]
        assert request(browser, base, "save", payload={**save, "content": "# Outra versão\n"}, csrf=csrf)[0] == 409
        assert request(browser, base, "save", payload=save, csrf=csrf)[0] == 200
        assert definition.read_bytes() == b"# Guia\r\n\r\nNova linha.\r\n"
        assert request(browser, base, "file", skill="guia", path="ausente.md")[0] == 404

        html = source / "referencia.html"
        html.write_text("<p>Referência</p>", encoding="utf-8")
        _, headers, content = request(browser, base, "asset", skill="guia", path=html.name, download=1)
        assert headers.get_content_type() == "application/octet-stream"
        assert headers["Content-Disposition"].startswith("attachment") and content == html.read_bytes()
        assert request(browser, base, "asset", skill="guia", path=html.name, inline=1)[0] == 415

        definition.unlink()
        toggle.update(enabled=False, revision=saved["data"]["revision"])
        assert request(browser, base, "publication", payload=toggle, csrf=csrf)[0] == 200
        assert tomllib.loads(catalog.read_text(encoding="utf-8"))["skills"]["guia"]["enabled"] is False


def test_skill_review_finalizes_only_the_selected_proposal(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, browser, csrf, _cookies):
        definition = source / "SKILL.md"
        definition.write_text("# Guia\n\nIntrodução anterior.\n\nLimite anterior.\n", encoding="utf-8")
        proposal = source / "SKILL-2026-12-04.proposed.md"
        proposal.write_text("# Guia\n\nIntrodução nova.\n\nLimite novo.\n", encoding="utf-8")
        other = source / "SKILL-2026-12-05.proposed.md"
        other.write_text("# Outra proposta\n", encoding="utf-8")

        pair = {"skill": "guia", "path": definition.name, "proposal": proposal.name}
        status, _, reply = request(browser, base, "review-open", payload=pair, csrf=csrf)
        assert status == 200, reply
        review = reply["data"]
        accepted, rejected = review["chunks"]
        current = {**pair, "reviewId": review["review_id"], "revision": review["revision"]}
        decisions = {accepted["id"]: "accepted", rejected["id"]: "rejected"}
        status, _, reply = request(browser, base, "review-save", payload={**current, "decisions": decisions}, csrf=csrf)
        assert status == 200, reply
        review = reply["data"]
        assert "Introdução anterior" in definition.read_text(encoding="utf-8") and proposal.exists()
        final = {**current, "revision": review["revision"], "resultHash": review["result_hash"], "confirmed": True}
        status, _, reply = request(browser, base, "review-apply", payload=final, csrf=csrf)
        assert status == 200, reply
        assert reply["data"]["receipt"]["proposed_removed"] is True
        assert definition.read_text(encoding="utf-8") == "# Guia\n\nIntrodução nova.\n\nLimite anterior.\n"
        assert not proposal.exists() and other.exists()
        assert request(browser, base, "review-apply", payload=final, csrf=csrf)[0] == 200


def test_skill_file_import_and_download_at_limit(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, browser, csrf, _cookies):
        payload = b"\x00\x10\xff\x20" * (5 * 1024 * 1024 // 4)
        command = {"skill": "guia", "path": "dados.bin", "content": base64.b64encode(payload).decode()}
        status, _, result = request(browser, base, "import", payload=command, csrf=csrf)
        assert status == 200, result
        assert (source / "dados.bin").read_bytes() == payload
        assert request(browser, base, "import", payload=command, csrf=csrf)[0] == 409
        status, _, downloaded = request(browser, base, "asset", skill="guia", path="dados.bin", download=1)
        assert status == 200 and downloaded == payload


SKILLS_COMPACT_HEADER_CHECK = r"""
    const compactSwitch = '(' + (() => {
        const view = document.querySelector('#portal-view');
        const stylesheet = view.querySelector('link[rel=stylesheet][href^="/assets/skills.css?v="]');
        const header = view.querySelector('[data-skills-list] .panel-header');
        const control = header?.querySelector(':scope > input[role=switch]');
        if (!stylesheet?.sheet || !control) return false;
        const heading = header.getBoundingClientRect();
        const toggle = control.getBoundingClientRect();
        const title = header.querySelector('h2');
        const style = getComputedStyle(header);
        const track = getComputedStyle(control, '::before');
        const thumb = getComputedStyle(control, '::after');
        return header.textContent.trim() === 'barinella'
            && title.getBoundingClientRect().height <= parseFloat(getComputedStyle(title).lineHeight) + 1
            && Boolean(control.getAttribute('aria-label'))
            && getComputedStyle(control).backgroundColor === 'rgba(0, 0, 0, 0)'
            && getComputedStyle(control).borderRightWidth === '0px'
            && track.content !== 'none' && parseFloat(track.borderRadius) > 10
            && parseFloat(thumb.width) > 0
            && parseFloat(getComputedStyle(view.querySelector('.skills-card-detail')).paddingInlineStart) > 0
            && getComputedStyle(view.querySelector('[data-skill-status]')).clipPath === 'inset(50%)'
            && Math.abs(heading.right - parseFloat(style.paddingRight) - toggle.right) <= 2
            && Math.abs((heading.top + heading.bottom - toggle.top - toggle.bottom) / 2) <= 2;
    }).toString() + ')()';
    await command('Page.navigate', {url: base + '/?section=visao-geral'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#portal-view[data-portal-view=visao-geral]')",
        'A página inicial do portal não abriu.');
    await evaluate('(' + (() => {
        window.beforeSkillsNavigation = true;
        for (const link of document.head.querySelectorAll('link[href*="/skills"]')) link.remove();
        document.querySelector('a[href="?section=skills"]').click();
    }).toString() + ')()');
    await waitFor("document.querySelector('[data-skill-switch]:enabled')", 'O catálogo não habilitou o switch.');
    await waitFor('window.beforeSkillsNavigation && ' + compactSwitch, 'O cartão navegável não carregou o switch sozinho à direita no cabeçalho.');
    const thumb = "getComputedStyle(document.querySelector('[data-skill-switch]'), '::after').insetInlineEnd";
    const before = await evaluate(thumb);
    await evaluate("document.querySelector('[data-skill-switch]').click()");
    await waitFor("document.querySelector('[data-skill-switch]:checked') && document.querySelector('[data-skill-status]').textContent.includes('Salvo para a próxima sincronização')",
        'O switch compacto não confirmou o salvamento automático.');
    if (await evaluate(thumb) === before) throw new Error('O deslizante não mudou de posição.');
    if (!await evaluate(compactSwitch)) throw new Error('O retorno da gravação inseriu texto no cabeçalho do cartão.');
    await command('Emulation.setDeviceMetricsOverride', {width:320,height:780,deviceScaleFactor:1,mobile:true});
    await waitFor(compactSwitch, 'O switch do cartão perdeu o alinhamento na largura móvel.');
"""


def test_skill_catalog_shows_only_the_compact_switch_in_each_header(tmp_path):
    with skill_panel(tmp_path) as (_root, source, catalog, base, _browser, _csrf, cookies):
        catalog.write_text(catalog.read_text(encoding="utf-8").replace("[skills.guia]", "[skills.barinella]"), encoding="utf-8")
        (source / "SKILL.md").write_text("# Guia\n", encoding="utf-8")
        run_browser_check(tmp_path, base, cookies, SKILLS_COMPACT_HEADER_CHECK)
        assert tomllib.loads(catalog.read_text(encoding="utf-8"))["skills"]["barinella"]["enabled"] is True


SKILLS_BROWSER_CHECK = r"""
    const buttons = 'Array.from(document.querySelectorAll("button:not([disabled])")).filter(b => b.getClientRects().length)';
    const findButton = text => buttons + '.find(b => b.textContent.trim() === ' + JSON.stringify(text) + ')';
    const clickButton = async text => {
        const button = findButton(text);
        await waitFor(button + ' != null', 'Botão indisponível: ' + text);
        await evaluate(button + '.click()');
    };
    const tab = path => 'document.querySelector(' + JSON.stringify('[role=tab][data-file="' + path + '"]') + ')';
    const linkPoint = "() => { const link = document.querySelector('.skills-md-link'); link.scrollIntoView({block:'center'}); const bounds = link.getBoundingClientRect(); return {x:bounds.x + bounds.width / 2,y:bounds.y + bounds.height / 2}; }";
    await command('Page.navigate', {url: base + '/?section=skills'});
    await waitFor("document.querySelector('[data-skill-switch]:enabled')", 'O catálogo não habilitou o switch.');
    await evaluate("window.skillsPageIdentity = 1; document.querySelector('[data-skills-list] a').click()");
    await waitFor(tab('SKILL.md') + '?.getAttribute("aria-selected") === "true" && document.querySelector(".cm-content")?.textContent.includes("Introdução anterior")',
        'Configurar não abriu SKILL.md no editor.');
    if (!await evaluate('window.skillsPageIdentity === 1')) throw new Error('Configurar recarregou o portal.');

    await clickButton('Raw');
    await waitFor("document.querySelector('.cm-content')?.textContent.includes('---')", 'Raw não mostrou a fonte do YAML.');
    await clickButton('MD');
    await evaluate("document.querySelector('[data-tree-path=references] > .skills-tree-line').click()");
    await waitFor("document.querySelector('[data-tree-path=\"references/guia.md\"] > .skills-tree-line')", 'A árvore não abriu a pasta.');
    const desktopLink = await evaluate('(' + linkPoint + ')()');
    await command('Input.dispatchMouseEvent', {type:'mousePressed', ...desktopLink, button:'left', modifiers:2, clickCount:1});
    await command('Input.dispatchMouseEvent', {type:'mouseReleased', ...desktopLink, button:'left', modifiers:2, clickCount:1});
    await clickButton('Abrir para editar');
    await waitFor(tab('references/guia.md') + '?.getAttribute("aria-selected") === "true" && document.querySelector(".cm-content")?.textContent.includes("Referência")',
        'A referência não abriu em uma nova aba.');
    if (!await evaluate(tab('SKILL.md') + ' != null')) throw new Error('A abertura da referência fechou a definição.');
    await clickButton('Raw');
    await evaluate("document.querySelector('.cm-content').focus()");
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Home', code:'Home', windowsVirtualKeyCode:36, modifiers:2});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'Home', code:'Home', windowsVirtualKeyCode:36, modifiers:2});
    await command('Input.insertText', {text:'Linha nova\n\n'});
    await waitFor(tab('references/guia.md') + '?.hasAttribute("data-dirty")', 'A edição não marcou o rascunho.');
    await clickButton('Salvar arquivo');
    await clickButton('Confirmar e salvar');
    await waitFor(tab('references/guia.md') + '?.hasAttribute("data-dirty") === false', 'A gravação não atualizou a aba.');
    await evaluate('history.back()');
    await waitFor(tab('SKILL.md') + '?.getAttribute("aria-selected") === "true"', 'O histórico não voltou à definição.');

    await clickButton('Revisar proposta');
    await waitFor("document.querySelectorAll('.skills-review-change').length === 2", 'O diff não mostrou os dois blocos.');
    await evaluate("document.querySelector('.skills-review-change [data-choice=accepted]').click()");
    await evaluate("document.querySelectorAll('.skills-review-change')[1].querySelector('[data-choice=rejected]').click()");
    await evaluate("document.querySelector('.skills-back a').click()");
    await clickButton('Cancelar');
    await waitFor("document.querySelector('.skills-review-change [data-choice=accepted][aria-pressed=true]')",
        'Cancelar a navegação descartou uma decisão pendente.');
    await clickButton('Conferir e finalizar');
    await clickButton('Finalizar proposta');
    await waitFor("document.querySelector('.skills-review-message')?.textContent.includes('gravado no arquivo original')",
        'A revisão não mostrou o recibo da aplicação.');
    await clickButton('Voltar ao arquivo');
    await waitFor("document.querySelector('.cm-content')?.textContent.includes('Introdução nova')", 'O editor não atualizou o conteúdo após a revisão.');

    await clickButton('Editar metadados');
    await evaluate('document.querySelector("dialog[open] input[name=name]").value = "guia-atualizado"');
    await clickButton('Aplicar ao rascunho');
    await waitFor(tab('SKILL.md') + '?.hasAttribute("data-dirty") && document.querySelector("[data-skills-metadata]").textContent.includes("guia-atualizado")',
        'Nome e descrição não compartilharam o rascunho de SKILL.md.');
    await clickButton('Salvar arquivo');
    await clickButton('Confirmar e salvar');
    await waitFor(tab('SKILL.md') + '?.hasAttribute("data-dirty") === false', 'Os metadados não foram salvos.');

    await command('Emulation.setDeviceMetricsOverride', {width:320,height:780,deviceScaleFactor:1,mobile:true});
    await command('Emulation.setTouchEmulationEnabled', {enabled:true});
    await clickButton('Explorar arquivos');
    await waitFor("document.querySelector('[data-skills-file-layout]')?.hasAttribute('data-tree-open')", 'O explorador móvel não abriu.');
    if (!await evaluate('document.documentElement.scrollWidth <= 321')) throw new Error('A tela de 320 px tem rolagem horizontal.');
    await clickButton('Explorar arquivos');
    const mobileLink = await evaluate('(' + linkPoint + ')()');
    await command('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[mobileLink]});
    await waitFor(findButton('Abrir para editar') + ' != null', 'O toque prolongado não abriu as ações do link.');
    await command('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
    await clickButton('Abrir para editar');
    await waitFor(tab('references/guia.md') + '?.getAttribute("aria-selected") === "true"', 'A ação móvel não abriu a referência.');
"""


def test_skill_editor_and_proposal_in_chromium(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, _browser, _csrf, cookies):
        definition = source / "SKILL.md"
        header = "---\nname: guia # preservar comentário\ndescription: Uma definição\n---\n# Guia\n\n"
        header += "[Abrir referência](references/guia.md)\n\n"
        definition.write_text(header + "Introdução anterior.\n\nLimite anterior.\n", encoding="utf-8")
        proposal = source / "SKILL-2026-12-05.proposed.md"
        proposal.write_text(header + "Introdução nova.\n\nLimite novo.\n", encoding="utf-8")
        references = source / "references"
        references.mkdir()
        reference = references / "guia.md"
        reference.write_text("# Referência\n", encoding="utf-8")
        run_browser_check(tmp_path, base, cookies, SKILLS_BROWSER_CHECK)
        assert reference.read_text(encoding="utf-8") == "Linha nova\n\n# Referência\n"
        assert definition.read_text(encoding="utf-8") == (
            header.replace("name: guia", 'name: "guia-atualizado"') + "Introdução nova.\n\nLimite anterior.\n"
        )
        assert not proposal.exists()
