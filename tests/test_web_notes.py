"""Valida a biblioteca autenticada de Notas pela interface real do portal."""

import json
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

import pytest

from onmyoji_daemon.mcp.notes import NotesToolRegistry
from tests.test_web_skills_http import skill_panel
from tests.web_admin_http import new_browser, open_panel
from tests.web_chromium import run_browser_check


def call(browser, base, action, *, payload=None, csrf="", origin=None, **query):
    url = base + "/?" + urlencode({"section": "notas", "api": action, **query})
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers.update({"Content-Type": "application/json", "X-CSRF-Token": csrf})
    if origin is not None:
        headers["Origin"] = origin
    body = json.dumps(payload).encode() if payload is not None else None
    try:
        response = browser.open(Request(url, data=body, headers=headers), timeout=25)
    except HTTPError as error:
        response = error
    with response:
        return response.code, json.load(response)


def test_web_notes_session_origin_and_conflicts(tmp_path):
    with skill_panel(tmp_path) as (_root, _source, _catalog, base, browser, csrf, _cookies):
        anonymous, _ = new_browser()
        assert call(anonymous, base, "tree")[0] == 401
        assert call(browser, base, "create")[0] == 405
        assert call(browser, base, "create", payload={"title": "Reunião"})[0] == 403
        assert call(browser, base, "create", payload={"title": "Reunião"}, csrf=csrf, origin="https://example.org")[0] == 403
        status, reply = call(browser, base, "create", payload={"title": "Reunião"}, csrf=csrf, origin=base)
        assert status == 201, reply
        page = reply["data"]
        status, headers, fragment = open_panel(browser, base, f"/?section=notas&nota={page['id']}", headers={"Accept": "application/json"})
        assert status == 200 and headers.get_content_type() == 'application/json', fragment[:2000]
        assert fragment.startswith('{'), repr(fragment[:600])
        assert f'data-note="{page["id"]}"' in json.loads(fragment)["markup"]
        record = {"id": page["id"], "revision": page["revision"], "body": "Revisão da pauta"}
        assert call(browser, base, "save", payload=record, csrf=csrf)[0] == 200
        status, reply = call(browser, base, "save", payload={**record, "body": "Outra aba"}, csrf=csrf)
        assert status == 409 and reply["error"]["code"] == "conflict"
        status, found = call(browser, base, "search", query="revisao")
        assert status == 200 and found["data"]["results"][0]["path"] == ["Reunião"]


def test_notes_flow_at_desktop_and_mobile_widths(tmp_path):
    with skill_panel(tmp_path) as (_root, _source, _catalog, base, _browser, _csrf, cookies):
        run_browser_check(tmp_path, base, cookies, r"""
            await command('Page.navigate', {url: base + '/?section=notas'});
            const byText = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(el => el.textContent.trim() === ${JSON.stringify(text)})`;
            const click = async (selector, text) => {
                const target = byText(selector, text);
                await waitFor(target, `O controle ${text} não está disponível.`);
                await evaluate(target + '.click()');
            };
            const form = "document.querySelector('dialog[open] form')";
            const heading = 'document.querySelector("[data-notes-document] h2")?.textContent';
            await waitFor("document.querySelector('[data-notes-tree]')?.textContent.includes('biblioteca está vazia')", 'A biblioteca não abriu.');
            await click('[data-notes-create]', 'Nova nota');
            await waitFor(`(() => {
                const modal = document.querySelector('dialog[open]');
                const cancel = modal?.querySelector('.skills-dialog-footer .skills-tool-button');
                const confirm = modal?.querySelector('button[type=submit]');
                return cancel && getComputedStyle(modal.querySelector('.skills-dialog-footer')).display === 'flex'
                    && Math.abs(cancel.offsetHeight - confirm.offsetHeight) <= 1;
            })()`, 'O diálogo de Notas não carregou os estilos compartilhados.');
            await waitFor(form, 'A criação de nota não abriu o formulário.');
            await evaluate(`${form}.elements.title.value = 'Pesquisa'; ${form}.requestSubmit()`);
            try {
                await waitFor(heading + " === 'Pesquisa'", 'A nota não foi criada.');
            } catch (error) {
                const state = await evaluate(`({url: location.search, note: document.querySelector('[data-notes-workspace]')?.dataset.note,
                    tree: document.querySelector('[data-notes-tree]')?.textContent, status: document.querySelector('[data-notes-status]')?.textContent,
                    alert: document.querySelector('dialog[open] [role=alert]')?.textContent, notices: document.querySelector('[data-portal-notifications]')?.textContent})`);
                throw new Error(error.message + ' ' + JSON.stringify(state));
            }
            const source = await evaluate('location.href');
            await click('[data-notes-document] button', 'Editar');
            const content = '# Reunião\n\n<details>\n<summary>Resumo</summary>\n\nDecisões da equipe.\n\n</details>\n\n```python\ndef pauta():\n    return 1\n```\n\n> [!TIP]\n> Abra as referências.\n\n';
            await command('Input.insertText', {text: content});
            await waitFor("document.querySelector('.cm-content')?.textContent.includes('Reunião')", 'O editor não recebeu o Markdown.');
            await waitFor("document.querySelector('.skills-md-details [aria-expanded=true]')", 'O editor não apresentou o bloco recolhível.');
            await evaluate("document.querySelector('.skills-md-details [aria-expanded=true]').click()");
            await waitFor("document.querySelector('.skills-md-details [aria-expanded=false]')", 'O editor não recolheu o bloco.');
            await evaluate("document.querySelector('.skills-md-details [aria-expanded=false]').click()");
            await evaluate("document.querySelector('[aria-label=\"Inserir link\"]').click()");
            await waitFor(form, 'O formulário do link não abriu.');
            await evaluate(`${form}.elements.address.value = 'Referências'; ${form}.requestSubmit()`);
            const save = byText('[data-notes-document] button:enabled', 'Salvar');
            await waitFor(save, 'As alterações não foram marcadas.');
            await evaluate(save + '.click()');
            await waitFor("document.querySelector('[data-notes-status]').textContent === 'Nota salva.'", 'O salvamento falhou.');
            await click('[data-notes-document] button', 'Voltar à leitura');
            const details = "document.querySelector('.notes-reading details')";
            await waitFor(details + "?.querySelector('summary').textContent === 'Resumo'", 'A leitura perdeu o bloco recolhível.');
            await waitFor("document.querySelector('.notes-reading code .tok-keyword')", 'O código com linguagem não recebeu destaque.');
            await waitFor("document.querySelector('.notes-alert-tip strong')?.textContent === 'Dica'", 'O alerta não foi renderizado.');
            await click('.notes-reading button', 'Referências');
            await waitFor(heading + " === 'Referências'", 'O link de título não criou e abriu a filha.');
            const child = await evaluate('location.href');
            await click('[data-notes-document] button', 'Renomear ou mover');
            await waitFor(form, 'O formulário de organização não abriu.');
            await evaluate(`${form}.elements.title.value = 'Fontes'; ${form}.elements.parent.value = ''; ${form}.requestSubmit()`);
            await waitFor(heading + " === 'Fontes'", 'O destino não foi renomeado e movido.');
            await evaluate('history.back()');
            await waitFor(heading + " === 'Pesquisa'", 'Voltar não restaurou a nota anterior.');
            await click('.notes-reading button', 'Referências');
            await waitFor(heading + " === 'Fontes'", 'O link perdeu o destino depois do movimento.');
            if (await evaluate('location.href') !== child) throw new Error('O ID da página mudou.');
            await click('[data-notes-document] button', 'Editar');
            await command('Input.insertText', {text:'Rascunho'});
            await click('.notes-tree a[aria-current=page]', 'Fontes');
            if (!await evaluate("document.querySelector('.cm-content')?.textContent.includes('Rascunho')")) throw new Error('Abrir a nota atual perdeu o rascunho.');
            await evaluate('history.back()');
            await waitFor(`${form}?.textContent.includes('Alterações sem salvar')`, 'Voltar não protegeu o rascunho.');
            await click('dialog[open] button', 'Cancelar');
            await waitFor(`${JSON.stringify(child)} === location.href && document.querySelector('.cm-content')?.textContent.includes('Rascunho')`, 'Cancelar perdeu a URL ou o rascunho.');
            await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 780, deviceScaleFactor: 1, mobile: true});
            const mobile = byText('a.notes-mobile-back', 'Voltar à biblioteca');
            await waitFor(`${mobile}.getClientRects().length`, 'A navegação móvel não apareceu.');
            await evaluate(mobile + '.click()');
            await click('dialog[open] button', 'Descartar');
            await waitFor("document.querySelector('.notes-sidebar')?.getClientRects().length && !location.search.includes('nota=')", 'A biblioteca móvel não apareceu.');
            await evaluate("document.querySelector('#notes-query').value = 'decisoes'; document.querySelector('[data-notes-search]').requestSubmit()");
            await waitFor("document.querySelector('.notes-results')?.textContent.includes('Decisões da equipe')", 'A busca não encontrou o conteúdo recolhido.');
            await click('.notes-results a', 'Pesquisa');
            await waitFor(heading + " === 'Pesquisa'", 'A busca não abriu a nota.');
            if (await evaluate('location.href') !== source) throw new Error('A busca não preservou a URL canônica.');
            await click('[data-notes-document] button', 'Mover para a lixeira');
            await click('dialog[open] button[type=submit]', 'Mover para a lixeira');
            await waitFor(heading + " === 'Lixeira'", 'A lixeira não abriu.');
            await click('.notes-trash-item button', 'Restaurar');
            await waitFor(heading + " === 'Pesquisa'", 'A lixeira não restaurou a nota.');
        """)


def test_notes_image_and_history_in_browser(tmp_path):
    runtime = subprocess.run([sys.executable, "-B", "-I", "-c", "from PIL import Image"], capture_output=True, check=False)
    if runtime.returncode:
        pytest.skip("Pillow indisponível no Python isolado usado pelo portal.")
    with skill_panel(tmp_path) as (_root, _source, _catalog, base, browser, csrf, cookies):
        _, created = call(browser, base, "create", payload={"title": "Imagem"}, csrf=csrf)
        identifier = created["data"]["id"]
        run_browser_check(tmp_path, base, cookies, f"const noteId = {json.dumps(identifier)};\n" + r"""
            await command('Page.navigate', {url: base + '/?section=notas&nota=' + noteId});
            const button = (text, selector = '[data-notes-document] button') => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(el => el.textContent.trim() === ${JSON.stringify(text)} && !el.disabled)`;
            const click = async (text, selector) => {
                const target = button(text, selector);
                await waitFor(target, `O controle ${text} não está disponível.`);
                await evaluate(target + '.click()');
            };
            const saved = "document.querySelector('[data-notes-status]')?.textContent === 'Nota salva.'";
            const modal = "document.querySelector('dialog[open] form')";
            await click('Editar');
            await evaluate("document.querySelector('button[aria-label=\"Inserir imagem\"]').click()");
            await waitFor(modal, 'A inserção de imagem não abriu.');
            await evaluate(`(async () => {
                const form = ${modal};
                const canvas = document.createElement('canvas');
                canvas.width = canvas.height = 10;
                const image = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
                const files = new DataTransfer();
                files.items.add(new File([image], 'imagem.png', {type:'image/png'}));
                form.elements.image.files = files.files;
                form.elements.label.value = 'Descrição da imagem';
                form.requestSubmit();
            })()`);
            await waitFor("!document.querySelector('dialog[open]') || document.querySelector('dialog[open] [role=alert]:not([hidden])')", 'O upload da imagem não terminou.');
            const failure = await evaluate("document.querySelector('dialog[open] [role=alert]:not([hidden])')?.textContent");
            if (failure) throw new Error(failure);
            await click('Salvar');
            await waitFor(saved, 'A imagem não foi confirmada ao salvar.');
            await click('Voltar à leitura');
            await waitFor("document.querySelector('.notes-reading img')?.naturalWidth === 10", 'A imagem gravada não foi exibida.');
            await click('Editar');
            await evaluate(`(async () => {
                const {EditorView} = await import('/assets/skills-code-editor.js');
                const view = EditorView.findFromDOM(document.querySelector('.cm-editor'));
                view.dispatch({changes: {from: 0, to: view.state.doc.length, insert: 'Sem imagem.'}});
            })()`);
            await click('Salvar');
            await waitFor(saved, 'A segunda versão não foi gravada.');
            await click('Voltar à leitura');
            await click('Histórico');
            await waitFor("document.querySelector('dialog[open] img')?.naturalWidth === 10", 'A imagem da versão anterior não foi conservada.');
            await click('Restaurar versão', 'dialog[open] button[type=submit]');
            await waitFor("document.querySelector('.notes-reading img')?.naturalWidth === 10 && !document.querySelector('dialog[open]')",
                'A restauração pelo histórico não voltou a exibir a imagem.');
        """)


def test_review_notes_in_browser_preserves_choices_after_another_save(tmp_path):
    with skill_panel(tmp_path) as (root, _source, _catalog, base, browser, csrf, cookies):
        _, created = call(browser, base, "create", payload={"title": "Pesquisa"}, csrf=csrf)
        identifier = created["data"]["id"]
        _, seeded = call(browser, base, "save", payload={
            "id": identifier, "revision": 1, "body": "Base A\n\nMeio\n\nBase B\n",
        }, csrf=csrf)
        page = seeded["data"]
        assert call(browser, base, "configure-mcp", payload={"mode": "review", "revision": 1}, csrf=csrf)[0] == 200
        assert call(browser, base, "note-policy", payload={
            "id": identifier, "revision": page["revision"], "access": "edit", "review_required": True,
        }, csrf=csrf)[0] == 200
        mcp = NotesToolRegistry(root)
        pending = mcp.call("notes.edit", {"id": identifier, "base_version": page["version"],
                                         "body": "Agente A\n\nMeio\n\nAgente B\n", "request_id": "browser-review"})
        assert pending["status"] == "pending"
        _, latest = call(browser, base, "page", id=identifier)
        assert call(browser, base, "save", payload={
            "id": identifier, "revision": latest["data"]["revision"], "body": "Humano A\n\nMeio\n\nBase B\n",
        }, csrf=csrf)[0] == 200

        run_browser_check(tmp_path, base, cookies, f"const noteId = {json.dumps(identifier)};\n" + r"""
            await command('Page.navigate', {url: base + '/?section=notas&nota=' + noteId});
            const lookup = (text, scope = '[data-notes-workspace] button') =>
                `Array.from(document.querySelectorAll(${JSON.stringify(scope)})).find(el => el.textContent.trim() === ${JSON.stringify(text)} && !el.disabled)`;
            const click = async (text, scope) => {
                const control = lookup(text, scope);
                await waitFor(control, 'Controle indisponível: ' + text);
                await evaluate(control + '.click()');
            };
            const modal = 'dialog[open] button';
            await waitFor("document.querySelector('[data-notes-pending-total]')?.textContent === '1 proposta pendente'", 'O contador da biblioteca não mostra a proposta.');
            await click('Propostas pendentes (1)');
            await click('Revisar', modal);
            await waitFor("document.querySelector('dialog[open] .notes-review-conflict')", 'O trecho sobreposto não aparece como conflito.');
            await waitFor("document.querySelector('dialog[open] .notes-review-base pre')?.textContent.includes('Base A')", 'A versão-base não apareceu.');
            await click('Próximo trecho', modal);
            await click('Aceitar proposta', modal);
            const note = await evaluate(`(async () => {
                const reply = await fetch('/?section=notas&api=page&id=' + ${JSON.stringify(noteId)}).then(r => r.json());
                return reply.data;
            })()`);
            await evaluate(`(async () => {
                const response = await fetch('/?section=notas&api=save', {
                    method:'POST',
                    headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('[data-notes-workspace]').dataset.csrf},
                    body: JSON.stringify({id:${JSON.stringify(noteId)},revision:${note.revision},body:'Humano A\\n\\nMeio atualizado\\n\\nBase B\\n'})
                });
                if (!response.ok) throw new Error('A edição concorrente não foi salva.');
            })()`);
            await click('Aplicar decisões', modal);
            await waitFor("document.querySelector('dialog[open] [role=alert]:not([hidden])')?.textContent.includes('As escolhas dos trechos iguais foram mantidas')", 'A revisão não se atualizou.');
            await waitFor(`${lookup('Aceitar proposta', modal)}?.getAttribute('aria-pressed') === 'true'`, 'A decisão do trecho independente foi perdida.');
            await click('Aplicar decisões', modal);
            await waitFor("document.querySelector('.notes-reading')?.textContent.includes('Agente B')", 'A aprovação parcial não foi salva.');
            await click('Propostas pendentes (1)');
            await click('Revisar', modal);
            await click('Editar resultado', modal);
            await evaluate(`(() => {
                const editor = document.querySelector('dialog[open] textarea');
                editor.value = 'Texto combinado A';
                editor.dispatchEvent(new Event('input', {bubbles:true}));
            })()`);
            await click('Aplicar decisões', modal);
            await waitFor("document.querySelector('.notes-reading')?.textContent.includes('Texto combinado A')", 'A resolução não foi gravada.');
            await waitFor("document.querySelector('.notes-reading')?.textContent.includes('Meio atualizado')", 'A revisão perdeu a edição fora do conflito.');
            await click('Acesso do agente');
            await waitFor("document.querySelector('dialog[open] select[name=access]')?.value === 'edit'", 'A política da nota não apareceu.');
            await evaluate("document.querySelector('dialog[open] select[name=access]').value = 'read'");
            await click('Salvar', modal);
            await waitFor("!document.querySelector('dialog[open]')", 'A permissão da nota não foi salva.');
            await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 780, deviceScaleFactor: 1, mobile: true});
            await click('Voltar à biblioteca', 'a.notes-mobile-back');
            await waitFor("document.querySelector('[data-notes-mcp]')?.getClientRects().length", 'As configurações não apareceram na biblioteca móvel.');
            await click('MCP de Notas');
            await waitFor("document.querySelector('dialog[open] select[name=mode]')?.value === 'review'", 'O modo da instância não apareceu.');
            await evaluate("document.querySelector('dialog[open] select[name=mode]').value = 'off'");
            await click('Salvar', modal);
            await waitFor("document.querySelector('[data-notes-status]')?.textContent === 'Configuração do MCP salva.'", 'A configuração do MCP não foi salva.');
        """)
        assert mcp.definitions() == []
        assert call(browser, base, "page", id=identifier)[1]["data"]["access"] == "read"


def test_visual_skill_protects_frontmatter_and_raw_can_display_it(tmp_path):
    with skill_panel(tmp_path) as (_root, source, _catalog, base, _browser, _csrf, cookies):
        definition = source / "SKILL.md"
        header = b"---\r\nname: guia\ndescription: descricao preservada\r\n---\r\n"
        definition.write_bytes(header + b"\r\n# Corpo\r\n")
        run_browser_check(tmp_path, base, cookies, r"""
            await command('Page.navigate', {url: base + '/?section=skills&skill=guia&file=SKILL.md'});
            const content = "document.querySelector('.cm-content')";
            await waitFor(`${content}?.textContent.includes('Corpo')`, 'A definição não abriu no editor.');
            if (await evaluate(`${content}.textContent.includes('descricao preservada')`)) throw new Error('O YAML apareceu no modo MD.');
            const mode = (mode) => `Array.from(document.querySelectorAll('.skills-editor-modes button')).find(el => el.textContent.trim() === '${mode}')`;
            await evaluate(mode('Raw') + '.click()');
            await waitFor(`${content}.textContent.includes('descricao preservada')`, 'O modo Raw não mostrou o YAML.');
            await evaluate(mode('MD') + '.click()');
            await evaluate(`(async () => {
                const {EditorView} = await import('/assets/skills-code-editor.js');
                const view = EditorView.findFromDOM(document.querySelector('.cm-editor'));
                view.dispatch({changes: {from: 0, to: 3, insert: '***'}});
                if (!view.state.doc.toString().startsWith('---')) throw new Error('MD alterou o YAML.');
                view.dispatch({changes: {from: view.state.doc.length, insert: '\\nTexto adicional.'}});
            })()`);
            const save = "document.querySelector('[aria-label=\"Salvar arquivo\"]:enabled')";
            await waitFor(save, 'O corpo atualizado não habilitou o salvamento.');
            await evaluate(save + '.click()');
            const confirm = "document.querySelector('dialog[open] button[type=submit]:enabled')";
            await waitFor(confirm, 'A confirmação de Skills não abriu.');
            await evaluate(confirm + '.click()');
            await waitFor("fetch('/?section=skills&api=file&skill=guia&path=SKILL.md').then(r => r.json()).then(r => r.data?.content.includes('Texto adicional.'))", 'A definição não foi salva.');
        """)
        assert definition.read_bytes().startswith(header)
        assert b"Texto adicional." in definition.read_bytes()
