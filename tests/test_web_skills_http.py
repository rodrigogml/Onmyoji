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


def test_skill_creation_is_authenticated_and_updates_catalogue(tmp_path):
    with skill_panel(tmp_path) as (_root, source, catalog, base, browser, csrf, _cookies):
        values = {"id": "analise-diaria", "name": "Análise diária"}
        anonymous, _ = new_browser()
        assert request(anonymous, base, "create-skill", payload=values)[0] == 401
        assert request(browser, base, "create-skill", payload=values, csrf="inválido")[0] == 403
        assert request(browser, base, "create-skill")[0] == 405
        invalid = request(browser, base, "create-skill", payload={**values, "id": "Analise_diaria"}, csrf=csrf)
        assert invalid[0] == 400 and invalid[2]["error"]["details"] == {"field": "id"}
        assert not (source.parent / values["id"]).exists()

        status, _, created = request(browser, base, "create-skill", payload=values, csrf=csrf)
        assert status == 200, created
        assert created["data"]["enabled"] is False
        assert request(browser, base, "create-skill", payload=values, csrf=csrf)[0] == 409
        _, _, current = request(browser, base, "catalog")
        skill = next(skill for skill in current["data"]["skills"] if skill["id"] == values["id"])
        assert skill["definitionAvailable"] and not skill["enabled"]
        assert "enabled = false # preservar" in catalog.read_text(encoding="utf-8")


def test_create_skill_from_catalogue_in_chromium(tmp_path):
    with skill_panel(tmp_path) as (root, _source, catalog, base, _browser, _csrf, cookies):
        run_browser_check(tmp_path, base, cookies, r"""
            await command('Emulation.setDeviceMetricsOverride', {width:390,height:780,deviceScaleFactor:1,mobile:true});
            await command('Page.navigate', {url: base + '/?section=skills'});
            const opener = "document.querySelector('[data-skills-create]:enabled')";
            await waitFor(opener, 'Nova skill não apareceu no catálogo.');
            await evaluate('window.skillCreationPage = true; ' + opener + '.click()');
            const modal = "document.querySelector('dialog[open].skills-editor-dialog')";
            await waitFor(modal + "?.querySelector('input[name=id]')", 'O formulário não foi exibido.');
            await evaluate(`(() => {
                const form = (${modal}).querySelector('form');
                form.elements.id.value = 'ID_Invalido';
                form.elements.name.value = 'Rotina do dia';
                form.requestSubmit();
            })()`);
            await waitFor(modal + ".querySelector('input[name=id]').validity.patternMismatch", 'O formulário aceitou um ID fora de kebab-case.');
            await evaluate(`(() => {
                const form = (${modal}).querySelector('form');
                form.elements.id.value = 'guia';
                form.requestSubmit();
            })()`);
            await waitFor(modal + "?.querySelector('[role=alert]:not([hidden])')?.textContent.includes('já está em uso')", 'A colisão não apareceu no formulário.');
            await evaluate(`(() => {
                const form = (${modal}).querySelector('form');
                if (form.elements.name.value !== 'Rotina do dia') throw new Error('O formulário perdeu o nome após a colisão.');
                form.elements.id.value = 'rotina-do-dia';
                form.requestSubmit();
            })()`);
            const card = "document.querySelector('[data-skill-publication=rotina-do-dia]')";
            await waitFor(card + "?.querySelector('[data-skills-metadata]')?.textContent.includes('Rotina do dia')", 'A skill não apareceu com os metadados.');
            if (!await evaluate(`window.skillCreationPage && !(${modal}) && !(${card}).querySelector('[data-skill-switch]').checked`)) {
                throw new Error('O catálogo não foi atualizado na sessão ou publicou automaticamente.');
            }
            await evaluate(card + ".querySelector('.skills-card-actions a').click()");
            await waitFor("document.querySelector('[data-skills-editor][data-skill=rotina-do-dia] [data-tree-path=\"SKILL.md\"]')", 'O editor não disponibilizou o arquivo criado.');
        """)
        assert (root / "shikigami-skills/rotina-do-dia/SKILL.md").is_file()
        assert tomllib.loads(catalog.read_text(encoding="utf-8"))["skills"]["rotina-do-dia"]["enabled"] is False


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


def test_skill_catalog_metadata_returns_only_the_header_for_each_registered_skill(tmp_path):
    with skill_panel(tmp_path) as (root, source, catalog, base, browser, _csrf, _cookies):
        header = "---\nname: guia # manter comentário\ndescription: Guia de teste\n---\n"
        (source / "SKILL.md").write_bytes((header + "\nConteúdo do corpo.\n").replace("\n", "\r\n").encode())
        legacy = root / "shikigami-skills" / "legada"
        legacy.mkdir()
        (legacy / "SKILL.md").write_text("# Guia sem cabeçalho\n", encoding="utf-8")
        with catalog.open("a", encoding="utf-8") as records:
            records.write('\n[skills.legada]\nmode = "managed_copy"\nenabled = false\n')
            records.write('\n[skills.ausente]\nmode = "managed_copy"\nenabled = false\n')
        anonymous, _ = new_browser()
        assert request(anonymous, base, "metadata")[0] == 401

        status, headers, reply = request(browser, base, "metadata")
        assert status == 200 and "no-store" in headers["Cache-Control"]
        skills = {skill["id"]: skill for skill in reply["data"]["skills"]}
        assert skills["guia"]["header"].rstrip("\n") == header.rstrip("\n")
        assert skills["guia"]["editable"] is True
        assert skills["legada"] == {"id": "legada", "header": "", "editable": True}
        assert skills["ausente"] == {"id": "ausente", "header": None, "editable": False}
        assert not (source / "executado").exists()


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
    const compactCard = '(' + (() => {
        const card = document.querySelector('[data-skills-list] [data-skill-publication]');
        const body = card?.querySelector('.skills-card-detail');
        const source = body?.querySelector('.skills-card-source');
        const metadata = body?.querySelector('[data-skills-metadata]');
        const actions = card?.querySelector('.skills-card-actions');
        const edit = actions?.querySelector('button[data-skills-edit-metadata]');
        const configure = actions?.querySelector('a');
        if (!source || !metadata || !edit || !configure) return false;
        const visible = child => (
            child.checkVisibility() && getComputedStyle(child).clipPath !== 'inset(50%)'
        );
        const sourceWords = [...source.children].filter(visible).map(child => child.textContent.trim()).join(' ');
        const editBounds = edit.getBoundingClientRect();
        const configureBounds = configure.getBoundingClientRect();
        return sourceWords === 'Fonte shikigami-skills/fonte'
            && [...body.children].filter(visible).every(child => child === source || child === metadata)
            && !source.contains(metadata) && !metadata.closest('details')
            && metadata.getBoundingClientRect().top >= source.getBoundingClientRect().bottom
            && [...metadata.querySelectorAll('dt')].map(term => term.textContent.trim()).join('/') === 'Nome/Descrição'
            && metadata.textContent.includes('guia-do-cartao') && metadata.textContent.includes('Descrição do cartão')
            && visible(edit) && visible(configure)
            && edit.textContent.trim() === 'Editar metadados' && configure.textContent.trim() === 'Arquivos'
            && Boolean(edit.compareDocumentPosition(configure) & Node.DOCUMENT_POSITION_FOLLOWING)
            && Math.abs(editBounds.top + editBounds.bottom - configureBounds.top - configureBounds.bottom) <= 4
            && configureBounds.left >= editBounds.right
            && document.documentElement.scrollWidth <= 321;
    }).toString() + ')()';
    const dialogButton = (text) => `[...document.querySelectorAll('dialog[open] button:enabled')].find(button => button.textContent.trim() === ${JSON.stringify(text)})`;
    await command('Page.navigate', {url: base + '/?section=visao-geral'});
    await waitFor("document.readyState === 'complete' && document.querySelector('[data-settings-ready] #portal-view[data-portal-view=visao-geral]')",
        'A página inicial do portal não abriu.');
    await evaluate('(' + (() => {
        window.beforeSkillsNavigation = true;
        for (const link of document.head.querySelectorAll('link[href*="/skills"]')) link.remove();
        const drawer = document.querySelector('#settings-drawer');
        if (drawer.inert) document.querySelector('[data-settings-toggle]').click();
        drawer.querySelector('[data-settings-next]').click();
        drawer.querySelector('nav[data-drawer-view=settings]:not([hidden]) a[href="?section=skills"]').click();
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
    await waitFor(compactCard, 'O cartão não manteve fonte, metadados e ações na disposição esperada em 320 px.');
    await evaluate("document.querySelector('[data-skills-edit-metadata]').click()");
    await waitFor(`document.querySelector('dialog[open] [name=name]')?.value === 'guia-do-cartao'
        && document.querySelector('dialog[open] [name=description]')?.value === 'Descrição do cartão'`,
        'O modal não abriu com os metadados atuais.');
    await evaluate(`document.querySelector('dialog[open] [name=name]').value = 'guia-atualizado';
        document.querySelector('dialog[open] [name=description]').value = 'Descrição atualizada.';`);
    await evaluate(dialogButton('Conferir alterações') + '.click()');
    await waitFor(dialogButton('Confirmar e salvar') + ' != null', 'A edição do cartão não abriu a conferência de alterações.');
    const savedDefinition = `(async () => {
        const response = await fetch('?section=skills&api=file&skill=barinella&path=SKILL.md', {cache: 'no-store'});
        return (await response.json()).data.content;
    })()`;
    const beforeConfirmation = await evaluate(savedDefinition);
    if (!beforeConfirmation.includes('name: guia-do-cartao # preservar comentário') || beforeConfirmation.includes('guia-atualizado')) {
        throw new Error('Conferir alterações gravou a definição antes da confirmação.');
    }
    await evaluate(dialogButton('Confirmar e salvar') + '.click()');
    try {
        await waitFor(`!document.querySelector('dialog[open]') && document.querySelector('[data-skills-metadata]').textContent.includes('guia-atualizado')
            && document.querySelector('[data-skills-metadata]').textContent.includes('Descrição atualizada.')`,
            'O cartão não refletiu os metadados gravados.');
    } catch (error) {
        const evidence = await evaluate(`({
            summary: document.querySelector('[data-skills-metadata]')?.innerText,
            dialog: document.querySelector('dialog[open]')?.innerText,
            notices: [...document.querySelectorAll('[data-portal-notification]')].map(notice => notice.innerText)
        })`);
        evidence.saved = await evaluate(savedDefinition);
        throw new Error(`${error.message} ${JSON.stringify(evidence)}`);
    }
    await evaluate('location.reload()');
    await waitFor(`document.querySelector('[data-skills-metadata]')?.textContent.includes('guia-atualizado') && ` + compactSwitch,
        'Recarregar a lista perdeu os metadados ou alterou o identificador do cartão.');
"""


def test_skill_catalog_compact_layout_and_metadata_editing_in_chromium(tmp_path):
    with skill_panel(tmp_path) as (_root, source, catalog, base, _browser, _csrf, cookies):
        catalog.write_text(catalog.read_text(encoding="utf-8").replace("[skills.guia]", "[skills.barinella]"), encoding="utf-8")
        definition = source / "SKILL.md"
        definition.write_text(
            "---\nname: guia-do-cartao # preservar comentário\ndescription: Descrição do cartão\n---\n\n# Guia\n",
            encoding="utf-8",
        )
        run_browser_check(tmp_path, base, cookies, SKILLS_COMPACT_HEADER_CHECK)
        assert tomllib.loads(catalog.read_text(encoding="utf-8"))["skills"]["barinella"]["enabled"] is True
        assert definition.read_text(encoding="utf-8") == (
            '---\nname: "guia-atualizado" # preservar comentário\ndescription: "Descrição atualizada."\n---\n\n# Guia\n'
        )


SKILLS_METADATA_KEYBOARD_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:320,height:780,deviceScaleFactor:1,mobile:true});
    await command('Page.enable');
    // Mantém o layout em 780 px e altera somente a área visível, como no Safari com teclado.
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `
        const viewport = new EventTarget();
        Object.assign(viewport, {width:320,height:780,offsetTop:0,offsetLeft:0,scale:1});
        Object.defineProperty(window, 'visualViewport', {value:viewport});
    `});
    await command('Page.navigate', {url: base + '/?section=skills'});
    await waitFor("document.querySelector('[data-skills-edit-metadata]:enabled')", 'Editar metadados não ficou disponível.');
    const layoutHeight = await evaluate('window.innerHeight');
    if (layoutHeight !== 780) throw new Error('A simulação não começou com o viewport de layout de 780 px.');

    const viewport = async (height, offsetTop, event = 'resize') => {
        await evaluate(`Object.assign(visualViewport, {height:${height},offsetTop:${offsetTop}});
            visualViewport.dispatchEvent(new Event('${event}'));
            new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));`);
    };
    const fits = (action, focused) => `(${((action, focused, layoutHeight) => {
        const dialog = document.querySelector('dialog[open]');
        const visibleArea = window.visualViewport;
        if (!dialog || window.innerHeight !== layoutHeight) return false;
        const top = visibleArea.offsetTop;
        const bottom = top + visibleArea.height;
        const dialogBox = dialog.getBoundingClientRect();
        if (dialogBox.top < top - 1 || dialogBox.bottom > bottom + 1) return false;
        if (!action) return true;
        const buttons = [...dialog.querySelectorAll('.skills-dialog-footer button:enabled')];
        const controls = [buttons.find(button => button.textContent.trim() === 'Cancelar'),
            buttons.find(button => button.textContent.trim() === action)];
        if (focused) {
            const field = dialog.querySelector('[name=' + focused + ']');
            if (document.activeElement !== field) return false;
            controls.push(field);
        }
        return controls.every(control => {
            if (!control) return false;
            const box = control.getBoundingClientRect();
            const hit = document.elementFromPoint((box.left + box.right) / 2, (box.top + box.bottom) / 2);
            return box.height > 0 && box.top >= top - 1 && box.bottom <= bottom + 1 && control.contains(hit);
        });
    }).toString()})(${JSON.stringify(action)}, ${JSON.stringify(focused)}, ${layoutHeight})`;
    const clickAction = async text => {
        const point = await evaluate(`(() => {
            const button = [...document.querySelectorAll('dialog[open] .skills-dialog-footer button:enabled')]
                .find(button => button.textContent.trim() === ${JSON.stringify(text)});
            const rect = button.getBoundingClientRect();
            return {x:(rect.left + rect.right) / 2,y:(rect.top + rect.bottom) / 2};
        })()`);
        await command('Input.dispatchMouseEvent', {type:'mousePressed', ...point, button:'left', clickCount:1});
        await command('Input.dispatchMouseEvent', {type:'mouseReleased', ...point, button:'left', clickCount:1});
    };

    await evaluate("(() => { const edit = document.querySelector('[data-skills-edit-metadata]'); edit.focus(); edit.click(); })()");
    await waitFor("document.querySelector('dialog[open] [name=description]')", 'O formulário de metadados não abriu.');
    await evaluate("document.querySelector('dialog[open] [name=description]').focus()");
    const editFits = fits('Conferir alterações', 'description');
    await waitFor(editFits, 'O formulário não ficou acessível antes do teclado.');
    const initialDialogHeight = await evaluate("document.querySelector('dialog[open]').getBoundingClientRect().height");
    await viewport(300, 0);
    await waitFor(editFits, 'O teclado encobriu o campo em foco ou o rodapé do formulário.');
    await viewport(300, 116, 'scroll');
    await waitFor(editFits, 'O deslocamento da área visível encobriu o campo ou as ações do formulário.');
    await viewport(780, 0);
    await waitFor(editFits + ` && document.querySelector('dialog[open]').getBoundingClientRect().height >= ${initialDialogHeight - 1}`,
        'Ao fechar o teclado, o formulário não restaurou a altura e o foco.');

    await viewport(290, 68);
    await waitFor(editFits, 'O formulário não se ajustou à segunda abertura do teclado.');
    await command('Input.insertText', {text:' atualizada'});
    await clickAction('Conferir alterações');
    const previewFits = fits('Confirmar e salvar', null);
    await waitFor(previewFits, 'A conferência aberta sobre a área reduzida encobriu os botões.');
    await viewport(290, 153, 'scroll');
    await waitFor(previewFits, 'A conferência não acompanhou o deslocamento da área visível.');
    await viewport(150, 165);
    await waitFor(fits(null, null), 'A conferência ficou maior que a área disponível com o teclado.');
    await evaluate("(() => { const dialog = document.querySelector('dialog[open]'); dialog.scrollTop = dialog.scrollHeight; })()");
    await waitFor(previewFits, 'Com a área muito baixa, rolar a conferência não revelou as ações.');
    await viewport(780, 0);
    await waitFor(previewFits, 'As ações da conferência ficaram inacessíveis após fechar o teclado.');
    await clickAction('Cancelar');
    await waitFor("!document.querySelector('dialog[open]')", 'O botão Cancelar não fechou a conferência.');
    await waitFor("document.activeElement.matches('[data-skills-edit-metadata]')",
        'Cancelar a conferência não devolveu o foco ao cartão.');
"""


def test_skill_metadata_dialogs_follow_the_keyboard_in_chromium(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, _browser, _csrf, cookies):
        definition = source / "SKILL.md"
        original = "---\nname: guia\ndescription: Descrição do teste\n---\n\n# Guia\n"
        definition.write_text(original, encoding="utf-8")
        run_browser_check(tmp_path, base, cookies, SKILLS_METADATA_KEYBOARD_CHECK)
        assert definition.read_text(encoding="utf-8") == original


SKILLS_BROWSER_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:1280,height:900,deviceScaleFactor:1,mobile:false});
    const buttons = 'Array.from(document.querySelectorAll("button:not([disabled])")).filter(b => b.getClientRects().length)';
    const findButton = text => buttons + '.find(b => b.textContent.trim() === ' + JSON.stringify(text) + ')';
    const clickButton = async text => {
        const button = findButton(text);
        await waitFor(button + ' != null', 'Botão indisponível: ' + text);
        await evaluate(button + '.click()');
    };
    const treeLine = path => 'document.querySelector(' + JSON.stringify('[data-tree-path="' + path + '"] > .skills-tree-line') + ')';
    const active = path => `new URLSearchParams(location.search).get('file') === ${JSON.stringify(path)}
        && document.querySelector('.skills-document-path')?.textContent.trim() === ${JSON.stringify(path)}
        && document.querySelectorAll('[data-skills-file-panel] .cm-editor').length === 1
        && !document.querySelector('[data-skills-tabs], [role=tab][data-file], .skills-file-tab')`;
    const content = text => `document.querySelector('.cm-content')?.textContent.includes(${JSON.stringify(text)})`;
    const dirty = "document.querySelector('[data-skills-document][data-dirty]')";
    const noDialog = "!document.querySelector('[data-skills-file-panel] dialog.skills-editor-dialog')";
    const pathless = "document.querySelector('[data-skills-file-layout]:not([data-skills-file-open])')"
        + " && !new URLSearchParams(location.search).has('file') && !document.querySelector('[data-skills-file-panel] .cm-editor')";
    const leave = "document.querySelector('.skills-back a').click()";
    const openFile = async path => {
        await waitFor(treeLine(path), 'Arquivo ausente na árvore: ' + path);
        await evaluate(treeLine(path) + '.click()');
    };
    const insertDraft = async (text, atStart = false) => {
        await clickButton('Raw');
        await evaluate("document.querySelector('.cm-content').focus()");
        const key = atStart ? 'Home' : 'End';
        const windowsVirtualKeyCode = atStart ? 36 : 35;
        await command('Input.dispatchKeyEvent', {type:'keyDown', key, code:key, windowsVirtualKeyCode, modifiers:2});
        await command('Input.dispatchKeyEvent', {type:'keyUp', key, code:key, windowsVirtualKeyCode, modifiers:2});
        await command('Input.insertText', {text});
        await waitFor(dirty, 'A edição não marcou o arquivo com alterações pendentes.');
    };
    const linkPoint = "() => { const link = document.querySelector('.skills-md-link'); link.scrollIntoView({block:'center',behavior:'instant'}); const bounds = link.getBoundingClientRect(); return {x:bounds.x + bounds.width / 2,y:bounds.y + bounds.height / 2}; }";
    await command('Page.navigate', {url: base + '/?section=skills'});
    await waitFor("document.querySelector('[data-skill-switch]:enabled')", 'O catálogo não habilitou o switch.');
    await evaluate("window.skillsPageIdentity = 1; document.querySelector('[data-skills-list] .skills-card-actions a').click()");
    await waitFor(pathless + ' && ' + treeLine('SKILL.md'), 'Arquivos não abriu a árvore sem selecionar um arquivo.');
    if (!await evaluate(`window.skillsPageIdentity === 1
        && document.querySelector('[data-skills-file-panel] h2')?.textContent.trim() === 'Arquivos'
        && !document.querySelector('#portal-view :is([data-skills-config], [data-skills-metadata], [data-skill-switch])')`)) {
        throw new Error('Arquivos deve abrir a árvore sem recarregar a página ou repetir os controles do catálogo.');
    }
    await openFile('SKILL.md');
    await waitFor(active('SKILL.md') + ' && ' + content('Introdução anterior'), 'A árvore não abriu SKILL.md no editor único.');
    if (!await evaluate(`(() => {
        const tree = document.querySelector('[data-skills-tree]').getBoundingClientRect();
        const editor = document.querySelector('[data-skills-workspace]').getBoundingClientRect();
        return tree.width > 0 && editor.width > 0 && tree.right <= editor.left
            && Math.abs(editor.bottom - innerHeight) < 24 && Math.abs(tree.bottom - editor.bottom) < 2;
    })()`)) throw new Error('O desktop não manteve a árvore à esquerda do editor.');
    await command('Emulation.setDeviceMetricsOverride', {width:1280,height:655,deviceScaleFactor:1,mobile:false});
    await waitFor('Math.abs(document.querySelector("[data-skills-workspace]").getBoundingClientRect().bottom - innerHeight) < 24',
        'O painel de arquivos não acompanhou a altura do desktop.');
    await command('Emulation.setDeviceMetricsOverride', {width:1280,height:900,deviceScaleFactor:1,mobile:false});

    await clickButton('Raw');
    await waitFor("document.querySelector('.cm-content')?.textContent.includes('---')", 'Raw não mostrou a fonte do YAML.');
    await clickButton('MD');
    await evaluate("document.querySelector('[data-skills-block-style]').click()");
    if (!await evaluate(`(() => {
        const menu = document.querySelector('[data-skills-block-style-options]');
        return menu.matches(':popover-open') && menu.querySelectorAll('[role=menuitemradio]').length === 7
            && Number.parseFloat(getComputedStyle(menu.querySelector('[data-block-level="1"]')).fontSize)
                > Number.parseFloat(getComputedStyle(menu.querySelector('[data-block-level="0"]')).fontSize);
    })()`)) throw new Error('O popover não apresentou estilos de bloco formatados.');
    await command('Input.dispatchKeyEvent', {type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await waitFor("document.querySelector('[data-skills-block-style][aria-expanded=false]')", 'Escape não fechou o popover.');
    if (!await evaluate("['Baixar','Salvar arquivo','Buscar no arquivo','Negrito'].every(label => document.querySelector('[aria-label=\"' + label + '\"] svg'))")) {
        throw new Error('As ferramentas do editor não apresentaram ícones com nomes acessíveis.');
    }
    await evaluate("document.querySelector('[data-tree-path=references] > .skills-tree-line').click()");
    await waitFor("document.querySelector('[data-tree-path=\"references/guia.md\"] > .skills-tree-line')", 'A árvore não abriu a pasta.');
    const referenceRow = treeLine('references/guia.md');
    await evaluate(referenceRow + '.querySelector(".skills-tree-more-button").click()');
    await waitFor("document.querySelector('.skills-tree-menu:popover-open [role=menuitem]')", 'As reticências não abriram o menu de ações.');
    if (!await evaluate(`(() => {
        const menu = document.querySelector('.skills-tree-menu:popover-open');
        const remove = [...menu.children].find(button => button.textContent === 'Excluir');
        const palette = document.createElement('span');
        palette.style.color = 'var(--danger-text)';
        menu.append(palette);
        const matches = remove && getComputedStyle(remove).color === getComputedStyle(palette).color;
        palette.remove();
        return matches;
    })()`)) throw new Error('Excluir não usou o vermelho padrão.');
    if (!await evaluate(active('SKILL.md'))) throw new Error('O menu trocou o arquivo no editor.');
    await clickButton('Renomear ou mover');
    await waitFor("document.querySelector('dialog input[name=path]')?.value === 'references/guia.md'", 'O menu não usou o caminho da própria linha.');
    await clickButton('Cancelar');
    await evaluate(referenceRow + '.dispatchEvent(new MouseEvent("contextmenu",{bubbles:true,cancelable:true,clientX:230,clientY:220}))');
    await waitFor("document.querySelector('.skills-tree-menu:popover-open [role=menuitem]')", 'O clique direito não abriu o menu.');
    await command('Input.dispatchKeyEvent', {type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await waitFor("!document.querySelector('.skills-tree-menu:popover-open')", 'Escape não fechou o menu de contexto.');
    const desktopLink = await evaluate('(' + linkPoint + ')()');
    await command('Input.dispatchMouseEvent', {type:'mousePressed', ...desktopLink, button:'left', modifiers:2, clickCount:1});
    await command('Input.dispatchMouseEvent', {type:'mouseReleased', ...desktopLink, button:'left', modifiers:2, clickCount:1});
    await clickButton('Abrir para editar');
    await waitFor(active('references/guia.md') + ' && ' + content('Referência'), 'A referência não substituiu o arquivo anterior no editor único.');
    await insertDraft('Linha nova\n\n', true);
    const dirtyReference = active('references/guia.md') + ' && ' + dirty + ' && ' + content('Linha nova');

    await openFile('SKILL.md');
    await clickButton('Cancelar');
    await waitFor(dirtyReference + ' && ' + noDialog, 'Cancelar a troca de arquivo perdeu o rascunho.');
    await openFile('SKILL.md');
    await clickButton('Salvar');
    await waitFor(findButton('Confirmar e salvar') + ' != null', 'Salvar não abriu a conferência do Markdown.');
    await clickButton('Cancelar');
    await waitFor(dirtyReference + ' && ' + noDialog, 'Cancelar a conferência de salvamento trocou o arquivo.');

    await evaluate(`(() => {
        const send = window.fetch;
        window.fetch = (input, options) => {
            if (new URL(input, location.href).searchParams.get('api') !== 'save') return send(input, options);
            window.fetch = send;
            return Promise.resolve(new Response(JSON.stringify({ok:false,error:{code:'storage_failed',message:'Falha de gravação simulada.'}}),
                {status:503,headers:{'Content-Type':'application/json'}}));
        };
    })()`);
    await openFile('SKILL.md');
    await clickButton('Salvar');
    await clickButton('Confirmar e salvar');
    await waitFor("document.querySelector('.skills-editor-notice')?.textContent.includes('Falha de gravação simulada.') && " + dirtyReference,
        'Uma falha de gravação trocou o arquivo ou perdeu o rascunho.');
    await openFile('SKILL.md');
    await clickButton('Salvar');
    await clickButton('Confirmar e salvar');
    await waitFor(active('SKILL.md') + ' && ' + content('Introdução anterior'), 'Salvar com sucesso não abriu o arquivo escolhido.');

    await clickButton('Revisar proposta');
    await waitFor("document.querySelector('.file-diff-current')?.textContent.includes('Alteração 1 de 2')", 'O diff não mostrou a primeira alteração.');
    if (!await evaluate(`document.querySelector('.file-diff-line-removed')?.textContent.includes('Introdução anterior')
        && document.querySelector('.file-diff-line-added')?.textContent.includes('Introdução nova')
        && [...document.querySelectorAll('.file-diff-row-context')].some(row => row.textContent.includes('Abrir referência'))`)) {
        throw new Error('O diff perdeu as inclusões, exclusões ou linhas de contexto.');
    }
    await clickButton('Arquivos completos');
    await waitFor("document.querySelector('.file-diff-rows')?.textContent.includes('Uma definição')", 'A comparação completa não mostrou o início do original.');
    await clickButton('Alterações');
    await evaluate("document.querySelector('[data-hunk=\"0\"] [data-choice=accepted]').click()");
    await evaluate("document.querySelector('[aria-label=\"Próxima alteração\"]').click()");
    await waitFor("document.querySelector('.file-diff-current')?.textContent.includes('Alteração 2 de 2')", 'O diff não navegou até a próxima alteração.');
    await evaluate("document.querySelector('.skills-back a').click()");
    await clickButton('Cancelar');
    await evaluate("document.querySelector('[aria-label=\"Alteração anterior\"]').click()");
    await waitFor("document.querySelector('.file-diff-choices [data-choice=accepted][aria-pressed=true]')",
        'Cancelar a navegação descartou uma decisão pendente.');
    await clickButton('Salvar alterações');
    await clickButton('Confirmar e salvar alterações');
    await waitFor("document.querySelector('.skills-review-draft-status')?.textContent.includes('proposta mantida')",
        'Salvar alterações não preservou a proposta para continuar.' );
    await clickButton('Voltar ao arquivo');
    await waitFor(active('SKILL.md') + ' && ' + content('Introdução nova') + ' && ' + findButton('Revisar proposta') + ' != null',
        'O arquivo salvo e a proposta não permaneceram acessíveis após salvar.' );
    await clickButton('Revisar proposta');
    await waitFor("document.querySelector('.file-diff-choices [data-choice=accepted][aria-pressed=true]')", 'A escolha salva não foi retomada.');
    await evaluate("document.querySelector('[aria-label=\"Próxima alteração\"]').click()");
    await evaluate("document.querySelector('[data-hunk=\"1\"] [data-choice=rejected]').click()");
    await clickButton('Resultado');
    await evaluate(`(() => {
        const input = document.querySelector('.skills-review-result-input');
        input.value += '\\nNota manual.\\n';
        input.dispatchEvent(new Event('input',{bubbles:true}));
    })()`);
    await clickButton('Concluir proposta');
    await waitFor("[...document.querySelectorAll('dialog[open] .file-diff-line-added')].some(line => line.textContent.includes('Nota manual'))",
        'A conferência não comparou com o arquivo gravado.');
    await evaluate("[...document.querySelectorAll('dialog[open] button')].find(button => button.textContent.trim() === 'Concluir proposta').click()");
    await waitFor("document.querySelector('.skills-review-message')?.textContent.includes('gravado no arquivo original')",
        'A revisão não mostrou o recibo da aplicação.');
    await clickButton('Voltar ao arquivo');
    await waitFor("document.querySelector('.cm-content')?.textContent.includes('Introdução nova')", 'O editor não atualizou o conteúdo após a revisão.');

    await insertDraft('\nTrecho em rascunho.\n');
    await evaluate("document.querySelector('[data-skills-return-to-files]').click()");
    await clickButton('Descartar');
    await waitFor(pathless + ' && ' + treeLine('SKILL.md'), 'Fechar o arquivo e descartar não voltou à árvore.');

    await openFile('SKILL.md');
    await waitFor(active('SKILL.md') + ' && !(' + content('Trecho em rascunho.') + ')', 'O editor retomou um rascunho descartado.');
    await insertDraft('\nManter ao cancelar.\n');
    await evaluate('history.back()');
    await clickButton('Cancelar');
    const dirtyDefinition = active('SKILL.md') + ' && ' + dirty + ' && ' + content('Manter ao cancelar.');
    await waitFor(dirtyDefinition + ' && ' + noDialog, 'Cancelar Voltar perdeu o conteúdo ou a URL do arquivo.');
    await evaluate('history.back()');
    await clickButton('Descartar');
    await waitFor(pathless + ' && ' + treeLine('SKILL.md'), 'Descartar ao repetir Voltar não retomou a árvore no histórico.');
    await openFile('SKILL.md');
    await waitFor(active('SKILL.md') + ' && !(' + content('Manter ao cancelar.') + ')', 'Voltar restaurou o rascunho descartado.');
    await insertDraft('\nManter ao cancelar.\n');
    await evaluate(leave);
    await clickButton('Cancelar');
    await waitFor(dirtyDefinition + ' && ' + noDialog, 'Cancelar a saída para o catálogo perdeu o arquivo aberto.');
    await evaluate(leave);
    await clickButton('Descartar');
    await waitFor("document.querySelector('[data-skills-list]')", 'Descartar as alterações não voltou ao catálogo.');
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
        assert definition.read_text(encoding="utf-8") == header + "Introdução nova.\n\nLimite anterior.\n\nNota manual.\n"
        assert not proposal.exists()


SKILLS_SAVE_DIFF_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:3840,height:1800,deviceScaleFactor:1,mobile:false});
    await command('Page.navigate', {url: base + '/?section=skills&skill=guia&file=SKILL.md&mode=raw'});
    const editor = "document.querySelector('.cm-content')";
    await waitFor(editor + "?.textContent.includes('Relatório v12')", 'O editor não abriu a versão gravada.');
    await evaluate(editor + '.focus()');
    await command('Input.dispatchKeyEvent', {type:'keyDown',key:'a',code:'KeyA',windowsVirtualKeyCode:65,modifiers:2});
    await command('Input.dispatchKeyEvent', {type:'keyUp',key:'a',code:'KeyA',windowsVirtualKeyCode:65,modifiers:2});
    await command('Input.insertText', {text: EDITED_TEXT});
    await waitFor("document.querySelector('[data-skills-document][data-dirty]')", 'O arquivo não recebeu as edições.');
    await evaluate(`(() => {
        for (const node of document.querySelectorAll('link[href*="skills-diff.css"]')) node.remove();
        document.querySelector('button[aria-label="Salvar arquivo"]').click();
    })()`);
    const modal = "document.querySelector('.skills-diff-dialog[open]')";
    await waitFor(modal + "?.querySelector('.file-diff-inline-removed')", 'Salvar não abriu um diff com destaque intralinha.');
    const geometry = `(() => {
        const dialog = ${modal};
        const bounds = dialog.getBoundingClientRect();
        const grid = dialog.querySelector('.file-diff-grid');
        const viewport = grid.getBoundingClientRect();
        const footer = dialog.querySelector('.skills-dialog-footer').getBoundingClientRect();
        const [left,,right] = dialog.querySelector('.file-diff-row-change').children;
        return bounds.width >= innerWidth * .91 && bounds.height >= innerHeight * .9
            && viewport.width >= bounds.width * .95 && footer.bottom <= bounds.bottom + 1
            && left.offsetHeight === right.offsetHeight && left.getBoundingClientRect().right <= right.getBoundingClientRect().left
            && dialog.querySelector('.file-diff-inline-removed')?.textContent === '2'
            && dialog.querySelector('.file-diff-inline-added')?.textContent === '3'
            && !dialog.querySelector('pre');
    })()`;
    if (!await evaluate(geometry)) throw new Error('O diff não ocupou a tela nem destacou apenas o caractere alterado.');
    const folded = `(() => {
        const dialog = ${modal};
        const fold = dialog.querySelector('.file-diff-fold[aria-expanded=false]');
        return fold?.textContent.includes('linhas sem alterações') && dialog.querySelectorAll('[data-hunk]').length === 2
            && !dialog.querySelector('.file-diff-rows').textContent.includes('Linha de contexto 80.');
    })()`;
    if (!await evaluate(folded)) throw new Error('Os blocos não apareceram juntos com contexto recolhido.');
    await evaluate(modal + ".querySelector('.file-diff-fold').click()");
    await waitFor(modal + "?.querySelector('.file-diff-rows')?.textContent.includes('Linha de contexto 80.')", 'Expandir o contexto não revelou as linhas sem alterações.');
    await evaluate(modal + ".querySelector('.file-diff-fold[aria-expanded=true]').click()");
    await waitFor(folded, 'Recolher o contexto não retomou a visão compacta.');
    const press = async label => {
        await evaluate(`(() => {
            const dialog = ${modal};
            [...dialog.querySelectorAll('button')].find(button => button.textContent.trim() === ${JSON.stringify(label)}).click();
        })()`);
    };
    await evaluate(modal + ".querySelector('[aria-label=\"Próxima alteração\"]').click()");
    await waitFor(modal + "?.querySelector('[data-hunk=\"1\"].file-diff-current-marker')", 'A navegação não destacou a segunda alteração.');
    await waitFor(modal + "?.querySelector('[data-chunk=\"1\"] .file-diff-right.file-diff-empty')", 'Faltou a lacuna do outro lado da remoção.');
    await press('Arquivos completos');
    await waitFor(`(() => {
        const grid = (${modal}).querySelector('.file-diff-grid');
        return grid.scrollTop > 0 && grid.scrollHeight > grid.clientHeight;
    })()`, 'A visão completa não navegou até a alteração.');
    const sharedScroll = await evaluate(`(() => {
        const grid = (${modal}).querySelector('.file-diff-grid');
        grid.scrollTop = 0;
        const [left,,right] = grid.querySelector('.file-diff-row').children;
        const top = left.getBoundingClientRect().top;
        grid.scrollTop = 100;
        return left.getBoundingClientRect().top === right.getBoundingClientRect().top
            && Math.abs(top - left.getBoundingClientRect().top - 100) <= 1;
    })()`);
    if (!sharedScroll) throw new Error('Os dois lados não rolaram juntos.');
    await press('Cancelar');
    await waitFor('!(' + modal + ') && document.querySelector("[data-skills-document][data-dirty]")',
        'Cancelar perdeu o rascunho a partir do diff.');
    await evaluate("document.querySelector('button[aria-label=\"Salvar arquivo\"]').click()");
    const keepFirst = modal + "?.querySelector('[data-hunk=\"0\"] [data-choice=rejected]')";
    await waitFor(keepFirst, 'A seta para usar a versão gravada não apareceu sobre o bloco.');
    await evaluate(keepFirst + '.click()');
    await waitFor(keepFirst + ".getAttribute('aria-pressed') === 'true' && " + modal + ".querySelector('[data-hunk=\"1\"] [data-choice=accepted]').getAttribute('aria-pressed') === 'true'",
        'Escolher a versão gravada em um bloco alterou outro bloco.');
    await evaluate(`(async () => {
        const {EditorView} = await import('/assets/skills-code-editor.js');
        window.readSkillDocument = () => {
            const editor = document.querySelector('.cm-editor');
            return editor && EditorView.findFromDOM(editor)?.state.doc.toString();
        };
    })()`);
    await press('Confirmar e salvar');
    await waitFor(`(() => {
        if (${modal} || document.querySelector('[data-skills-document][data-dirty]')) return false;
        const content = window.readSkillDocument();
        return content?.includes('Relatório v12') && !content.includes('Remover esta linha.');
    })()`, 'O editor não incorporou o resultado da gravação parcial.');
"""


def test_skill_markdown_save_shows_a_full_size_aligned_diff_in_chromium(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, _browser, _csrf, cookies):
        definition = source / "SKILL.md"
        context = "".join(f"Linha de contexto {index}.\n" for index in range(1, 201))
        saved = "# Guia\n\nRelatório v12.\n" + context + "Remover esta linha.\nFechamento.\n"
        draft = "# Guia\n\nRelatório v13.\n" + context + "Fechamento.\n"
        definition.write_text(saved, encoding="utf-8")
        run_browser_check(tmp_path, base, cookies, SKILLS_SAVE_DIFF_CHECK.replace("EDITED_TEXT", json.dumps(draft)))
        assert definition.read_text(encoding="utf-8") == saved.replace("Remover esta linha.\n", "")


SKILLS_MOBILE_EDITOR_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:320,height:780,deviceScaleFactor:1,mobile:true});
    await command('Emulation.setTouchEmulationEnabled', {enabled:true});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `
        const viewport = new EventTarget();
        Object.assign(viewport, {width:320,height:780,offsetTop:0,offsetLeft:0,scale:1});
        Object.defineProperty(window, 'visualViewport', {value:viewport});
    `});
    const clickButton = async label => {
        const button = `[...document.querySelectorAll('button:enabled')].find(button => button.checkVisibility()
            && button.textContent.trim() === ${JSON.stringify(label)})`;
        await waitFor(button + ' != null', 'Botão indisponível: ' + label);
        await evaluate(button + '.click()');
    };
    const viewport = async (height, offsetTop, event = 'resize') => {
        await evaluate(`Object.assign(visualViewport, {height:${height},offsetTop:${offsetTop}});
            visualViewport.dispatchEvent(new Event('${event}'));
            new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));`);
    };
    const treeOnly = `document.querySelector('[data-skills-tree]')?.checkVisibility()
        && document.querySelector('[data-tree-path="SKILL.md"] > .skills-tree-line')?.checkVisibility()
        && !document.querySelector('[data-skills-file-layout][data-skills-file-open]')
        && !document.querySelector('[data-skills-file-panel] .cm-editor')
        && !new URLSearchParams(location.search).has('file')`;
    const editorOnly = path => `document.querySelector('[data-skills-file-layout][data-skills-file-open]')
        && !document.querySelector('[data-skills-tree]').checkVisibility()
        && document.querySelector('[data-skills-return-to-files]')?.checkVisibility()
        && document.querySelector('.skills-document-path')?.textContent.trim() === ${JSON.stringify(path)}
        && new URLSearchParams(location.search).get('file') === ${JSON.stringify(path)}
        && document.querySelectorAll('[data-skills-file-panel] .cm-editor').length === 1`;
    await command('Page.navigate', {url: base + '/?section=skills'});
    const filesLink = "document.querySelector('[data-skills-list] .skills-card-actions a')";
    await waitFor(filesLink + "?.textContent.trim() === 'Arquivos'", 'A lista não ofereceu acesso direto aos Arquivos.');
    await evaluate(filesLink + '.click()');
    await waitFor(treeOnly, 'A navegação móvel não iniciou só com a árvore.');
    if (!await evaluate('document.documentElement.scrollWidth <= 321')) throw new Error('A árvore de 320 px tem rolagem horizontal.');

    const explorerActions = ['Novo arquivo', 'Nova pasta', 'Importar arquivo', 'Atualizar árvore'];
    if (!await evaluate(`(() => {
        const toolbar = document.querySelector('.skills-tree-tools');
        const buttons = [...toolbar.children];
        const names = ${JSON.stringify(explorerActions)};
        return buttons.length === names.length
            && Math.abs(buttons.at(-1).getBoundingClientRect().right - toolbar.getBoundingClientRect().right) < 1
            && buttons.every((button, index) => {
            const label = button.querySelector('.skills-editor-action-label');
            const bounds = button.getBoundingClientRect();
            return button.getAttribute('aria-label') === names[index] && button.querySelector('svg path')
                && getComputedStyle(label).clipPath === 'inset(50%)' && bounds.width >= 44 && bounds.height >= 44;
        });
    })()`)) throw new Error('A barra móvel deve alinhar à direita os ícones, com nomes acessíveis e alvos de toque.');
    for (const name of explorerActions.slice(0, 2)) {
        const selector = JSON.stringify('.skills-tree-tools [aria-label="' + name + '"]');
        await evaluate('document.querySelector(' + selector + ').click()');
        await waitFor("document.querySelector('dialog[open] h3')?.textContent === " + JSON.stringify(name), 'O ícone não abriu o diálogo de ' + name + '.');
        await clickButton('Cancelar');
    }

    await evaluate("document.querySelector('[data-tree-path=references] > .skills-tree-line').click()");
    const row = "document.querySelector('[data-tree-path=\"references/guia.md\"] > .skills-tree-line')";
    await waitFor(row, 'A árvore móvel não abriu a pasta de referências.');
    const rowPoint = await evaluate(`(() => {
        const bounds = (${row}).getBoundingClientRect();
        return {x: bounds.left + 60, y: bounds.top + bounds.height / 2};
    })()`);
    await command('Input.dispatchTouchEvent', {type:'touchStart',touchPoints:[rowPoint]});
    const treeMenu = "document.querySelector('.skills-tree-menu:popover-open [role=menuitem]')";
    await waitFor(treeMenu, 'O toque prolongado na árvore não abriu as ações do arquivo.');
    await command('Input.dispatchTouchEvent', {type:'touchEnd',touchPoints:[]});
    await waitFor(treeMenu + ' && ' + treeOnly, 'Soltar o toque prolongado abriu o arquivo ou escolheu uma ação.');
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await waitFor('!(' + treeMenu + ')', 'O menu da árvore móvel não fechou.');

    await evaluate("document.querySelector('[data-tree-path=\"SKILL.md\"] > .skills-tree-line').click()");
    await waitFor(editorOnly('SKILL.md'), 'Abrir SKILL.md não substituiu a árvore pelo editor móvel.');
    await waitFor("Boolean(document.querySelector('.skills-md-link'))", 'O Markdown não apresentou o link interno.');
    await evaluate("document.querySelector('.skills-md-link').scrollIntoView({block:'center',behavior:'instant'})");
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    const point = await evaluate(`(() => {
        const [rect] = document.querySelector('.skills-md-link').getClientRects();
        const x = rect.x + rect.width / 2;
        const y = rect.y + rect.height / 2;
        if (!document.elementFromPoint(x, y)?.closest('.skills-md-link')) throw new Error('O link não ficou acessível ao toque.');
        return {x,y};
    })()`);
    await command('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[point]});
    const linkAction = "[...document.querySelectorAll('dialog[open] button:enabled')].some(button => button.checkVisibility() && button.textContent.trim() === 'Abrir para editar')";
    await waitFor(linkAction, 'O toque prolongado não ofereceu abrir a referência.');
    await command('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
    await waitFor(linkAction, 'Soltar o toque longo fechou as ações antes da escolha do usuário.');
    const openAction = await evaluate(`(() => {
        const button = [...document.querySelectorAll('dialog[open] button')].find(button => button.textContent.trim() === 'Abrir para editar');
        const box = button.getBoundingClientRect();
        return {x:(box.left + box.right) / 2, y:(box.top + box.bottom) / 2};
    })()`);
    await command('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[openAction]});
    await command('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
    await waitFor(editorOnly('references/guia.md'), 'Abrir pelo toque não substituiu o arquivo no editor único.');

    await clickButton('Raw');
    await evaluate("document.querySelector('.cm-content').focus()");
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'End', code:'End', windowsVirtualKeyCode:35, modifiers:2});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'End', code:'End', windowsVirtualKeyCode:35, modifiers:2});
    await command('Input.insertText', {text:' Teste de teclado'});
    await waitFor("Boolean(document.querySelector('[data-skills-document][data-dirty]'))", 'A edição móvel não marcou o arquivo alterado.');
    const keyboardFits = `(() => {
        const {height, width, offsetTop, offsetLeft} = visualViewport;
        const below = offsetTop + height;
        const header = document.querySelector('[data-settings-shell] .topbar')?.getBoundingClientRect();
        const scroller = document.querySelector('.cm-scroller')?.getBoundingClientRect();
        const caret = window.getSelection()?.rangeCount ? window.getSelection().getRangeAt(0).getBoundingClientRect() : null;
        const save = [...document.querySelectorAll('.skills-document-actions button:enabled')]
            .find(button => button.textContent.trim() === 'Salvar arquivo' || button.getAttribute('aria-label') === 'Salvar arquivo');
        const saveBox = save?.getBoundingClientRect();
        const viewportShell = document.querySelector('[data-skills-file-viewport]');
        const text = document.querySelector('.cm-content');
        return window.innerHeight === 780 && viewportShell && document.activeElement === text
            && header?.height > 0 && header.top >= offsetTop - 1 && header.bottom <= below + 1
            && saveBox?.width > 0 && saveBox.left >= offsetLeft - 1 && saveBox.right <= offsetLeft + width + 1
            && saveBox.top >= offsetTop - 1 && saveBox.bottom <= below + 1
            && scroller?.height > 0 && scroller.top >= header.bottom - 1 && scroller.bottom <= below + 1
            && caret?.height > 0 && caret.top >= scroller.top - 1 && caret.bottom <= scroller.bottom + 1;
    })()`;
    await viewport(350, 0);
    await waitFor(keyboardFits, 'O teclado encobriu o cabeçalho, a ação de salvar, o editor ou o cursor.');
    await viewport(350, 94, 'scroll');
    await waitFor(keyboardFits, 'O editor não acompanhou o deslocamento da área visível.');
    await command('Input.insertText', {text:' ainda visível'});
    await waitFor(keyboardFits + " && document.querySelector('.cm-content')?.textContent.includes('ainda visível')",
        'Digitar com o teclado aberto perdeu o cursor ou o texto.');
    await viewport(780, 0);
    await waitFor(keyboardFits, 'Fechar o teclado não restaurou a área editável.');
    await evaluate("document.querySelector('[data-skills-return-to-files]').click()");
    await clickButton('Descartar');
    await waitFor(treeOnly, 'Descartar as alterações móveis não restaurou a árvore.');

    await evaluate("document.querySelector('[data-tree-path=\"SKILL.md\"] > .skills-tree-line').click()");
    await clickButton('Revisar proposta');
    await waitFor(`(() => {
        const [original, proposal] = [...document.querySelectorAll('.file-diff-row-change:has(.file-diff-line-removed):has(.file-diff-line-added) .file-diff-cell')].map(cell => cell.getBoundingClientRect());
        return original?.width > 0 && proposal?.top >= original.bottom - 1 && !document.querySelector('.cm-editor');
    })()`, 'A revisão móvel não empilhou os dois lados em uma tela separada.');
    await clickButton('Resultado');
    await evaluate("document.querySelector('.skills-review-result-input').focus()");
    await viewport(350, 40);
    await waitFor(`(() => {
        const {top, bottom} = document.querySelector('.skills-review-result-input').getBoundingClientRect();
        const bar = document.querySelector('.topbar').getBoundingClientRect();
        return top >= bar.bottom - 1 && bottom <= visualViewport.offsetTop + visualViewport.height + 1;
    })()`, 'O teclado encobriu o resultado editável da revisão.');
    await command('Input.insertText', {text:'Ajuste de revisão descartado. '});
    await viewport(780, 0);
    await clickButton('Voltar ao arquivo');
    await clickButton('Sair da revisão');
    await waitFor(editorOnly('SKILL.md'), 'Sair da revisão não restaurou o editor do original.');
"""


def test_skill_mobile_tree_single_editor_and_keyboard_in_chromium(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, _browser, _csrf, cookies):
        (source / "SKILL.md").write_text("# Guia\n\n[Abrir referência](references/guia.md)\n", encoding="utf-8")
        (source / "SKILL-2026-12-05.proposed.md").write_text("# Guia atualizado\n", encoding="utf-8")
        references = source / "references"
        references.mkdir()
        reference = references / "guia.md"
        original = "# Referência\n\n" + "\n".join(f"Linha de referência {number}" for number in range(1, 40))
        reference.write_text(original, encoding="utf-8")
        run_browser_check(tmp_path, base, cookies, SKILLS_MOBILE_EDITOR_CHECK)
        assert reference.read_text(encoding="utf-8") == original
