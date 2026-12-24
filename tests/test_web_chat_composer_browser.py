"""Exercita a formatação do prompt e a colagem na conversa Web."""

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
    const input = 'document.querySelector("[data-chat-input]")';
    const preview = 'document.querySelector("[data-chat-markdown-preview]")';
    const content = 'document.querySelector("[data-chat-markdown-content]")';
    const chips = 'document.querySelector("[data-chat-draft-files]")';
    const pasteButton = `${chips}.querySelector('[data-chat-paste-file]:not([hidden])')`;
    const setText = text => evaluate(`${input}.value = ${JSON.stringify(text)};
        ${input}.dispatchEvent(new InputEvent('input', {bubbles:true}));`);
    const navigate = () => command('Page.navigate', {url:base + '/?section=conversas&conversation=' + threadId});
    const ready = () => waitFor(`${input} && !${input}.readOnly && !${input}.disabled
        && document.querySelector('[data-chat-title]').textContent === 'Teste do compositor'`, 'O rascunho não abriu.');
    const copyText = text => evaluate(`navigator.clipboard.writeText(${JSON.stringify(text)})`);
    const paste = async (plain = false) => {
        const key = {key:plain ? 'V' : 'v', code:'KeyV', windowsVirtualKeyCode:86, modifiers:plain ? 10 : 2};
        await evaluate(`${input}.focus()`);
        await command('Input.dispatchKeyEvent', {type:'keyDown', ...key});
        await command('Input.dispatchKeyEvent', {type:'keyUp', ...key});
    };
    await command('Emulation.setFocusEmulationEnabled', {enabled:true});
    await command('Browser.grantPermissions', {origin:base, permissions:['clipboardReadWrite', 'clipboardSanitizedWrite']});
    await navigate();
    await ready();

    const markdown = '# Plano\n\n**forte** e <u>sublinhado</u> com `código`\n\n1. Primeiro\n2. Segundo\n\n- [x] Feito'
        + '\n\n> Citação\n\n```js\n**literal**\n```\n\n~~rasura~~ e [link](https://example.com)'
        + '\n\n<img src="/nao-carregar" onerror="window.composerHtmlRan = true">';
    await setText(markdown);
    await waitFor(`!${preview}.hidden && ${content}.querySelector('h1').textContent === 'Plano'
        && ${content}.querySelector('strong').textContent === 'forte' && ${content}.querySelector('u').textContent === 'sublinhado'
        && ${content}.querySelectorAll('ol li').length === 2 && ${content}.querySelector('ul li').textContent.includes('☑')
        && ${content}.querySelector('blockquote').textContent.includes('Citação')
        && ${content}.querySelector('pre code').textContent.trim() === '**literal**'
        && ${content}.querySelector('del') && ${content}.querySelector('a') && !${content}.querySelector('img')
        && !window.composerHtmlRan && ${input}.value === ${JSON.stringify(markdown)}`, 'A prévia não refletiu o Markdown original.');
    await evaluate(`${preview}.querySelector('summary').click()`);
    if (await evaluate(`${preview}.open`)) throw Error('O painel de prévia precisa poder ser recolhido.');
    await setText('');
    await waitFor(`${preview}.hidden`, 'A prévia ficou visível sem formatação.');

    const boundary = '📝'.repeat(3000);
    await copyText(boundary);
    await paste();
    await waitFor(`${input}.value === ${JSON.stringify(boundary)} && ${chips}.hidden`, '3.000 caracteres devem entrar no prompt.');
    const longText = 'á\n' + '📝'.repeat(2999);
    await setText('antes/depois');
    await copyText(longText);
    await paste();
    await waitFor(`${pasteButton}?.textContent === 'Colar texto' && ${input}.value === 'antes/depois'
        && !${chips}.hasAttribute('aria-busy')`, 'Texto longo não virou um anexo persistente.');
    await navigate();
    await ready();
    await waitFor(`${pasteButton} && ${input}.value === 'antes/depois'`, 'A ação de colar o anexo sumiu após reabrir a conversa.');
    await evaluate(`${input}.setSelectionRange(5, 6); ${pasteButton}.click();`);
    await waitFor(`${input}.value === ${JSON.stringify('antes' + longText + 'depois')} && ${chips}.hidden
        && ${input}.selectionStart === ${5 + longText.length} && document.activeElement === ${input}`,
        'Colar texto deve substituir a seleção e remover apenas o anexo convertido.');
    await navigate();
    await ready();
    await waitFor(`${input}.value === ${JSON.stringify('antes' + longText + 'depois')} && ${chips}.hidden`,
        'A conversão deve gravar o texto e remover o anexo no mesmo rascunho.');
    await setText('');
    await copyText(longText);
    await paste(true);
    await waitFor(`${input}.value === ${JSON.stringify(longText)} && ${chips}.hidden`, 'Ctrl+Shift+V deve inserir texto longo diretamente.');

    await setText('');
    await evaluate(`(() => {
        const bytes = Uint8Array.from([
            66,77,58,0,0,0,0,0,0,0,54,0,0,0,40,0,0,0,1,0,0,0,1,0,0,0,1,0,24,0,
            0,0,0,0,4,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,255,0,
        ]);
        const data = new DataTransfer();
        data.items.add(new File([bytes], 'captura.bmp', {type:'image/bmp'}));
        ${input}.dispatchEvent(new ClipboardEvent('paste', {clipboardData:data, bubbles:true, cancelable:true}));
    })()`);
    await waitFor(`${chips}.querySelector('[data-chat-draft-name]')?.textContent === 'captura.png'
        && ${chips}.querySelector('img')?.naturalWidth === 1 && !${pasteButton}`, 'O bitmap não apareceu como imagem no rascunho.');
    await evaluate(`(async () => {
        const canvas = document.createElement('canvas');
        canvas.width = 2;
        canvas.height = 2;
        const png = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
        await navigator.clipboard.write([new ClipboardItem({'image/png': png})]);
    })()`);
    await paste();
    await waitFor(`${chips}.querySelectorAll('img').length === 2 && [...${chips}.querySelectorAll('img')].some(image => image.naturalWidth === 2)
        && !document.querySelector('[data-chat-send]').disabled`, 'A colagem do navegador não anexou o PNG.');
    await evaluate(`document.querySelector('[data-chat-send]').click()`);
    await waitFor(`document.querySelectorAll('.chat-message-user [data-chat-image-open]').length === 2 && ${chips}.hidden`,
        'O gateway não recebeu os dois arquivos como imagens da mensagem.');
"""


def test_composer_previews_markdown_and_handles_pasted_text_and_bitmap(tmp_path, monkeypatch):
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
    with closing(gateway.database):
        thread = gateway.store.web_create(owner, "Teste do compositor")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, f"const threadId = {json.dumps(thread['id'])};\n" + BROWSER_CHECK)
