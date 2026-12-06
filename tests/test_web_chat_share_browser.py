"""Compartilhamentos recebidos pelo service worker e enviados pelo compositor real."""
from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import ADMIN, PASSWORD, create_admin, new_browser, wait_for_panel
from tests.web_chromium import run_browser_check


BROWSER_CHECK = r"""
    if (mobile) {
        await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
    }
    await command('Page.navigate', {url: base + '/'});
    await waitFor("!!navigator.serviceWorker?.controller", 'O service worker não controlou a página inicial.');
    const {errors} = await command('Page.getAppManifest');
    if (errors.length) throw Error(JSON.stringify(errors));
    const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
    const share = async ({files = [], text = '', url = ''}) => {
        await evaluate(`(() => {
            const form = document.createElement('form');
            form.action = '/share-target';
            form.method = 'post';
            form.enctype = 'multipart/form-data';
            const picker = document.createElement('input');
            picker.type = 'file';
            picker.name = 'files';
            picker.multiple = true;
            const transfer = new DataTransfer();
            for (const {name, type, body} of ${JSON.stringify(files)}) {
                transfer.items.add(new File([body], name, {type}));
            }
            if (transfer.files.length) {
                picker.files = transfer.files;
                form.append(picker);
            }
            for (const [name, value] of Object.entries(${JSON.stringify({text, url})})) {
                if (value) {
                    const field = document.createElement('input');
                    field.type = 'hidden';
                    field.name = name;
                    field.value = value;
                    form.append(field);
                }
            }
            document.body.append(form);
            setTimeout(() => form.submit(), 0);
        })()`);
    };
    const first = {name: 'relatório.pdf', type: 'application/pdf', body: '%PDF-1.7'};
    const second = {name: 'pacote.zip', type: 'application/zip', body: 'PK-zip'};
    const unknown = {name: 'sem-extensão', type: 'application/x-onmyoji-fixture', body: ''};
    await share({files: [first]});
    await waitFor("location.search.startsWith('?share=') && document.querySelector('#admin-username')",
        'O compartilhamento não chegou à tela de login.');
    await evaluate(`(() => {
        const username = document.querySelector('#admin-username');
        username.value = ${JSON.stringify(credentials.username)};
        document.querySelector('#admin-password').value = ${JSON.stringify(credentials.password)};
        setTimeout(() => username.form.requestSubmit(), 0);
    })()`);
    const incoming = name => `document.querySelector('[data-chat-share]:not([hidden]) [data-chat-share-files]')?.textContent.includes(${JSON.stringify(name)})`;
    await waitFor(incoming(first.name), 'O arquivo recebido não sobreviveu ao login.');
    const chooseNew = '[data-chat-share-new]:not([hidden])';
    const chooseProject = async () => {
        await chooseProjectReady();
        if (!projectId) return;
        await evaluate(`(() => {
            const select = document.querySelector('[data-chat-share-project]');
            select.value = ${JSON.stringify(projectId)};
            if (!select.value) throw Error('Projeto ausente no seletor de destino.');
            select.dispatchEvent(new Event('change'));
        })()`);
    };
    await chooseProject();
    await click(chooseNew);
    const chips = () => evaluate('[...document.querySelectorAll("[data-chat-draft-name]")].map(e => e.textContent)');
    await waitFor("document.querySelector('[data-chat-draft-name]')?.textContent === 'relatório.pdf' && !location.search",
        'O PDF não chegou ao rascunho novo.');
    const instruction = 'Compare os três arquivos.';
    await evaluate(`(() => {
        const input = document.querySelector('[data-chat-input]');
        input.value = ${JSON.stringify(instruction)};
        input.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await waitFor("!document.querySelector('[data-chat-draft-files]').hasAttribute('aria-busy')",
        'O texto do rascunho ficou pendente.');
    const home = base + '/' + (projectId ? '?project=' + projectId : '');
    await command('Page.navigate', {url: home});
    await waitFor("document.querySelector('[data-chat-new-label]')?.textContent === 'Retomar rascunho'",
        'O rascunho não ficou acessível após reabrir o painel.');
    await share({files: [second, unknown]});
    await waitFor(incoming(unknown.name), 'Os novos arquivos não chegaram.');
    await chooseProject();
    await waitFor("document.querySelector('[data-chat-share-new]').textContent === 'Adicionar ao rascunho de nova conversa'",
        'O compartilhamento seguinte não encontrou o mesmo rascunho.');
    await click(chooseNew);
    const composed = `document.querySelector('[data-chat-input]')?.value === ${JSON.stringify(instruction)}
        && document.querySelectorAll('[data-chat-draft-files] [data-chat-draft-name]').length === 3`;
    await waitFor(composed, 'O compartilhamento seguinte sobrescreveu parte do rascunho.');
    if (JSON.stringify(await chips()) !== JSON.stringify([first.name, second.name, unknown.name])) {
        throw Error('O rascunho perdeu nomes, ordem ou tipos de arquivo.');
    }
    if (await evaluate("document.querySelectorAll('[data-chat-thread]').length") !== 1) {
        throw Error('O compartilhamento criou uma conversa antes do envio.');
    }
    await share({files: Array.from({length: 8}, (_, index) => ({ ...unknown, name: `lote-${index}` }))});
    await waitFor(incoming('lote-7'), 'O lote de teste não chegou.');
    await chooseProject();
    await click(chooseNew);
    await waitFor("document.querySelector('[data-chat-share-feedback]')?.textContent.includes('10 anexos')",
        'Os arquivos anteriores e os recebidos precisam respeitar o limite em conjunto.');
    await click('[data-chat-share-dismiss]');
    await waitFor("document.querySelector('[data-chat-share]').hidden", 'O lote descartado continuou aberto.');
    if (projectId) {
        await command('Page.navigate', {url: home});
        await waitFor("document.querySelector('[data-chat-new-label]')?.textContent === 'Retomar rascunho'",
            'O rascunho do projeto ficou inacessível depois de recusar o lote.');
    }
    await click('[data-chat-new]');
    await waitFor(composed, 'A tentativa acima do limite modificou o rascunho.');
    await click('[data-chat-send]');
    const existing = '[data-chat-thread] [data-chat-thread-title]';
    await waitFor(`document.querySelector('.chat-message-user [data-chat-message-text]')?.textContent === ${JSON.stringify(instruction)}`,
        'O envio conjunto não apareceu no histórico.');
    await share({text: 'Ponto central', url: 'https://maps.example/?q=-15.8,-47.9'});
    await waitFor("document.querySelector('[data-chat-share]:not([hidden]) [data-chat-share-text]')?.textContent.includes('Ponto central')",
        'O compartilhamento de localização não chegou.');
    const destination = `[...document.querySelectorAll(${JSON.stringify(existing)})].find(e => e.textContent === 'Conversa existente')`;
    await chooseProjectReady();
    await waitFor(`Boolean(${destination})`, 'A conversa de destino não apareceu na lista.');
    await evaluate(`${destination}.closest('button').click()`);
    const locationText = ['Ponto central', 'https://maps.example/?q=-15.8,-47.9'].join(String.fromCharCode(10));
    await waitFor(`document.querySelector('[data-chat-input]')?.value === ${JSON.stringify(locationText)}`,
        'A localização não foi incorporada à conversa existente.');

    async function chooseProjectReady() {
        await waitFor("document.querySelector('[data-chat-share]:not([hidden]):not([aria-busy])')",
            'O seletor de destino não ficou pronto.');
    }
"""


@pytest.mark.parametrize(("mobile", "in_project"), [(False, False), (True, False), (False, True)],
                         ids=["desktop", "celular", "projeto"])
def test_share_target_combines_separate_shares_in_one_new_draft(tmp_path, monkeypatch, mobile, in_project):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)

    def start_turn(conversation):
        if pending := gateway.store.next_input(conversation, 0):
            gateway.store.reserve(conversation, 0, pending["id"], 30)

    monkeypatch.setattr(gateway, "_wake_worker", start_turn)
    browser, cookies = new_browser()
    credentials = json.dumps({"username": ADMIN, "password": PASSWORD})
    with closing(gateway.database):
        project_id = gateway.store.projects.create(owner, "Pesquisa")["id"] if in_project else None
        gateway.store.web_create(owner, "Conversa existente")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            wait_for_panel(browser, url, process)
            settings = f"const credentials = {credentials}, mobile = {json.dumps(mobile)}, projectId = {json.dumps(project_id)};"
            run_browser_check(tmp_path, url, cookies, settings + "\n" + BROWSER_CHECK)
        messages = gateway.database.execute(
            """SELECT m.id, c.project_id FROM web_messages m JOIN web_conversations c ON c.id=m.conversation_id
               WHERE m.role='user' AND m.text=?""", ("Compare os três arquivos.",),
        ).fetchall()
        assert len(messages) == 1
        assert messages[0][1] == project_id
        assert gateway.database.execute(
            "SELECT name, size FROM web_attachments WHERE message_id=? ORDER BY position", (messages[0][0],),
        ).fetchall() == [("relatório.pdf", 8), ("pacote.zip", 6), ("sem-extensão", 0)]
