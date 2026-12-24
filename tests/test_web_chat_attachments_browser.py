"""Exercita o rascunho, o reenvio e o download pelo navegador da Web UI."""

from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


BROWSER_CHECK = r"""
    const traceRequests = `(() => {
        const transport = window.fetch.bind(window);
        window.fixtureUploads = [];
        window.fixtureMessages = [];
        window.fetch = async (input, options) => {
            const url = new URL(input, location.href);
            if (options?.method === 'POST' && url.pathname.endsWith('/attachments')) {
                fixtureUploads.push({name:url.searchParams.get('name'), id:url.searchParams.get('upload_id')});
                if (fixtureUploads.length === 1) {
                    await new Promise((_, reject) => options.signal.addEventListener('abort', () => reject(options.signal.reason), {once:true}));
                }
                const response = await transport(input, options);
                if (response.ok && fixtureUploads.length === 2) return new Response('{}', {status:503});
                return response;
            }
            if (options?.method === 'POST' && url.pathname.endsWith('/messages')) {
                fixtureMessages.push(JSON.parse(options.body));
                if (fixtureMessages.length === 1) return new Response('{}', {status:503});
                if (fixtureMessages.length === 3) {
                    const response = await transport(input, options);
                    if (response.ok) return new Response('{}', {status:503});
                    return response;
                }
            }
            return transport(input, options);
        };
    })()`;
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const openFiles = async () => {
        await click('[data-chat-conversation-menu]');
        await click('[data-chat-menu-action="files"]');
    };
    const chips = 'document.querySelectorAll("[data-chat-draft-files] [data-chat-draft-name]")';
    const links = 'document.querySelectorAll("[data-chat-message-files] a")';
    const row = name => `Array.from(document.querySelectorAll('[data-chat-thread]')).find(e => e.querySelector('[data-chat-thread-title]').textContent === ${JSON.stringify(name)})`;
    const select = async name => {
        await click('[data-chat-show="threads"]');
        await evaluate(`${row(name)}.click()`);
        await waitFor(`document.querySelector('[data-chat-title]').textContent === ${JSON.stringify(name)}
            && document.querySelector('[data-chat]').dataset.chatPanel === 'messages' && (${send})
            && !document.querySelector('[data-chat-input]').readOnly`, 'A conversa e o rascunho não abriram no celular.');
    };
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor:1, mobile:false});
    const active = "document.querySelector('[data-chat-title]')?.textContent === 'Com anexos'";
    const send = '!document.querySelector("[data-chat-send]").disabled';
    const historyReady = "document.querySelector('[data-chat-live-history]').textContent.includes('Escreva uma mensagem para começar.')";
    const feedback = 'document.querySelector("#portal-notifications").textContent';
    await resize(320, 568);
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor(active + ' && !document.querySelector("[data-chat-attach]").disabled', 'O compositor real não abriu no celular.');
    await evaluate(traceRequests);
    if (!await evaluate("document.querySelector('[data-chat-picker]').multiple")) throw Error('O seletor não permite vários arquivos.');

    await command('Page.setInterceptFileChooserDialog', {enabled:true});
    await click('[data-chat-attach]');
    const documentNode = (await command('DOM.getDocument')).root;
    const picker = await command('DOM.querySelector', {nodeId:documentNode.nodeId, selector:'[data-chat-picker]'});
    await command('DOM.setFileInputFiles', {nodeId:picker.nodeId, files:nativeFiles.slice(0, 2)});
    await waitFor(`${chips}.length === 2 && (${send})`, 'A seleção nativa não adicionou dois arquivos ao rascunho sem texto.');
    await click('[data-chat-remove-file][aria-label="Remover remover.txt"]');
    await waitFor(`${chips}.length === 1`, 'O anexo removido permaneceu no rascunho.');
    await select('Outra conversa');
    if (!await evaluate(`${chips}.length === 0 && (${send})`)) throw Error('A outra conversa recebeu os anexos ou ocultou a validação do envio vazio.');
    await select('Com anexos');
    if (!await evaluate(`${chips}[0]?.textContent === 'árvore de teste.txt' && fixtureUploads.length === 0`)) throw Error('A alternância perdeu o anexo ou iniciou um upload antes do envio.');

    await resize(1440, 900);
    const didShowDrop = await evaluate(`(() => {
        const timeline = document.querySelector('[data-chat-timeline]');
        const dataTransfer = new DataTransfer();
        dataTransfer.items.add(new File(['Do arraste.'], 'arrastado #.txt', {type:'text/plain'}));
        const ignored = new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer});
        document.querySelector('[data-chat-thread]').dispatchEvent(ignored);
        if (!ignored.defaultPrevented || ${chips}.length !== 1) throw Error('Soltar na lista abriu o arquivo ou anexou à conversa errada.');
        timeline.dispatchEvent(new DragEvent('dragenter', {bubbles:true, cancelable:true, dataTransfer}));
        const shown = !document.querySelector('[data-chat-drop-overlay]').hidden;
        const drop = new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer});
        timeline.dispatchEvent(drop);
        return shown && drop.defaultPrevented && document.querySelector('[data-chat-drop-overlay]').hidden;
    })()`);
    if (!didShowDrop) throw Error('O arraste no histórico não destacou a área de soltura ou não bloqueou a navegação.');
    await waitFor(`${chips}.length === 2 && fixtureUploads.length === 0 && (${send}) && ${historyReady}`, 'O arraste deve entrar no rascunho sem upload, com envio disponível após abrir o histórico.');

    const planning = "document.querySelector('[data-chat-planning-toggle]').getAttribute('aria-pressed')";
    await click('[data-chat-planning-toggle]');
    await click('[data-chat-send]');
    await waitFor(`fixtureUploads.length === 1 && !document.querySelector('[data-chat-cancel-upload]').hidden &&
        document.querySelector('[data-chat-composer-feedback][role=status]').textContent.includes('Enviando arquivo') &&
        !${feedback}.includes('Enviando arquivo')`, 'O preparo deveria aparecer no compositor com o controle de cancelamento.');
    await click('[data-chat-cancel-upload]');
    await waitFor(`${feedback}.includes('Envio cancelado') && (${send}) && ${chips}.length === 2`, 'Cancelar perdeu o rascunho ou deixou o envio bloqueado.');
    await click('[data-chat-send]');
    await waitFor(`fixtureUploads.length === 2 && ${feedback}.includes('indisponível') && (${send}) && !document.querySelector('[data-chat-input]').readOnly`, 'A falha após preparar arquivo não preservou o rascunho.');
    if (!await evaluate(`${chips}.length === 2 && fixtureMessages.length === 0`)) throw Error('O preparo com falha perdeu o rascunho ou enviou uma mensagem parcial.');
    await click('[data-chat-send]');
    await waitFor(`fixtureUploads.length === 4 && fixtureMessages.length === 1 && ${feedback}.includes('indisponível') && (${send}) && !document.querySelector('[data-chat-input]').readOnly`, 'A falha ao admitir mensagem não deixou o envio disponível para nova tentativa.');
    if (!await evaluate(`fixtureMessages[0].planning === true && ${planning} === 'true'`)) throw Error('Uma falha de envio desativou Planejamento no rascunho.');
    if (!await evaluate(`${chips}.length === 2`)) throw Error('A falha ao enviar a mensagem removeu os anexos do rascunho.');
    if (!await evaluate("fixtureUploads.slice(0, 3).every(({id}) => id === fixtureUploads[0].id) && fixtureUploads.every(({name}) => name !== 'remover.txt')")) throw Error('A tentativa alterou o ID de preparação ou enviou arquivo removido.');
    await click('[data-chat-send]');
    await waitFor(`${links}.length === 2 && ${chips}.length === 0`, 'A mensagem só com anexos não chegou ao histórico ou o rascunho não foi limpo.');
    if (!await evaluate(`${planning} === 'false'`)) throw Error('O reenvio aceito deve desligar Planejamento.');
    if (!await evaluate('fixtureUploads.length === 4 && fixtureMessages.length === 2 && fixtureMessages[0].text === "" && JSON.stringify(fixtureMessages[0]) === JSON.stringify(fixtureMessages[1])')) throw Error('O retry mudou a mensagem ou refez uploads já confirmados.');

    await resize(320, 568);
    if (!await evaluate(`document.querySelectorAll('.chat-header-actions [aria-controls="chat-details"]').length === 1
        && document.querySelector('[data-chat-menu] [data-chat-menu-action="files"]') !== null`)) {
        throw Error('Os arquivos da conversa devem ter uma única entrada no menu.');
    }
    await openFiles();
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'files' && document.querySelectorAll('[data-chat-file-download]').length === 2", 'O painel de arquivos não abriu com os anexos enviados no celular.');
    const downloaded = await evaluate(`(async () => {
        const names = {};
        for (const link of document.querySelectorAll('[data-chat-file-download]')) {
            const response = await fetch(link.href);
            if (!response.ok || !response.headers.get('Content-Disposition')?.includes('attachment')) throw Error('O link não baixou um anexo.');
            names[link.download] = await response.text();
        }
        return names;
    })()`);
    if (downloaded['árvore de teste.txt'] !== 'Dados locais.' || downloaded['arrastado #.txt'] !== 'Do arraste.') throw Error('O download alterou conteúdo ou nome.');
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('[data-chat-file-count]').textContent === '2'")) throw Error('O painel móvel excedeu a largura ou exibiu contagem incorreta.');
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'messages' && document.activeElement.matches('[data-chat-conversation-menu]')", 'Escape não devolveu o foco ao botão de menu da conversa.');
    await select('Outra conversa');
    await openFiles();
    await waitFor("document.querySelector('[data-chat-files-status]').textContent.includes('Nenhum arquivo') && !document.querySelector('[data-chat-file-download]')", 'Arquivos da primeira conversa apareceram no catálogo da segunda.');
    await click('[data-chat-close-files]');
    await command('DOM.setFileInputFiles', {nodeId:picker.nodeId, files:[nativeFiles[2]]});
    await evaluate(`(() => {
        const input = document.querySelector('[data-chat-input]');
        input.value = 'Segue um arquivo vazio.';
        input.dispatchEvent(new Event('input', {bubbles:true}));
    })()`);
    await waitFor(`${chips}.length === 1 && (${send}) && ${historyReady}`, 'O rascunho não aceitou texto e arquivo vazio juntos.');
    await click('[data-chat-planning-toggle]');
    await click('[data-chat-send]');
    await waitFor(`fixtureMessages.length === 3 && ${links}.length === 1 && ${chips}.length === 0 && document.querySelector('[data-chat-live-history]').textContent.includes('Segue um arquivo vazio.')`, 'O histórico não reconciliou a mensagem aceita cuja confirmação se perdeu.');
    if (!await evaluate(`fixtureMessages[2].planning === true && ${planning} === 'false'`)) throw Error('A confirmação pelo histórico deve desligar Planejamento.');
    const emptyDownload = await evaluate(`(async () => {
        const response = await fetch(${links}[0].href);
        return response.ok && (await response.arrayBuffer()).byteLength === 0;
    })()`);
    if (!emptyDownload) throw Error('O arquivo vazio não pôde ser baixado.');

    const closeConversation = async () => {
        for (const type of ['keyDown', 'keyUp']) {
            await command('Input.dispatchKeyEvent', {type, key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
        }
        await waitFor(`document.querySelector('[data-chat]').dataset.chatPanel === 'messages'
            && !document.querySelector('[data-chat]').hasAttribute('data-chat-has-conversation')
            && !document.querySelector('[data-chat-timeline]').getClientRects().length
            && document.activeElement.matches('[data-chat-input]')
            && !document.activeElement.readOnly && (${send})`, 'Escape deve fechar a conversa e deixar o compositor disponível.');
    };
    await closeConversation();
    await evaluate(`(() => {
        const transport = window.fetch;
        window.newConversationIds = [];
        window.fetch = async (url, options) => {
            if (options?.method !== 'POST' || url !== '/api/conversations') return transport(url, options);
            newConversationIds.push(JSON.parse(options.body).client_creation_id);
            const response = await transport(url, options);
            return newConversationIds.length === 1 && response.ok ? new Response('{}', {status:503}) : response;
        };
    })()`);
    await command('DOM.setFileInputFiles', {nodeId:picker.nodeId, files:[nativeFiles[0]]});
    await waitFor(`${chips}.length === 1 && newConversationIds.length === 0`, 'Anexar ao compositor vazio criou uma conversa antes do envio.');
    await click('[data-chat-send]');
    await waitFor(`newConversationIds.length === 1 && ${feedback}.includes('confirmar a criação') && ${chips}.length === 1`,
        'Perder o recibo da criação deve preservar o rascunho.');
    await click('[data-chat-send]');
    await waitFor(`${links}[0]?.download === 'árvore de teste.txt' && ${chips}.length === 0`, 'O primeiro envio só com anexo não abriu a conversa.');
    if (!await evaluate('newConversationIds.length === 2 && newConversationIds[0] && newConversationIds[0] === newConversationIds[1]')) {
        throw Error('A nova tentativa de envio criou outra conversa.');
    }
    await closeConversation();
    await evaluate(`(() => {
        const field = document.querySelector('[data-chat-input]');
        field.value = 'Preparar uma nova pauta';
        field.dispatchEvent(new Event('input', {bubbles:true}));
    })()`);
    await click('[data-chat-send]');
    await waitFor("document.querySelector('.chat-message-user [data-chat-message-text]')?.textContent === 'Preparar uma nova pauta'",
        'O primeiro envio de texto precisa criar e abrir uma conversa nova.');
"""


def test_web_chat_attachments_use_one_draft_and_retry_ids_per_conversation(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    files = [tmp_path / "árvore de teste.txt", tmp_path / "remover.txt", tmp_path / "vazio.txt"]
    files[0].write_text("Dados locais.", encoding="utf-8")
    files[1].touch()
    files[2].touch()
    js_files = json.dumps([str(file) for file in files])
    gateway = gateway_for(tmp_path)

    def start_turn(conversation):
        if pending := gateway.store.next_input(conversation, 0):
            gateway.store.reserve(conversation, 0, pending["id"], 30)

    monkeypatch.setattr(gateway, "_wake_worker", start_turn)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: True)
    browser, cookies = new_browser()
    with closing(gateway.database):
        gateway.store.web_create(owner, "Outra conversa")
        initial = gateway.store.web_create(owner, "Com anexos")
        gateway.store.web_update_preferences(owner, initial["id"], revision=initial["revision"], pinned=True)
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, f"    const nativeFiles = {js_files};\n" + BROWSER_CHECK)
