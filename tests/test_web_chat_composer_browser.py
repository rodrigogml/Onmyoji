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
    const chips = 'document.querySelector("[data-chat-draft-files]")';
    const pasteButton = `${chips}.querySelector('[data-chat-paste-file]:not([hidden])')`;
    const setText = text => evaluate(`${input}.value = ${JSON.stringify(text)};
        ${input}.dispatchEvent(new InputEvent('input', {bubbles:true}));`);
    const navigate = () => command('Page.navigate', {url:base + '/?section=conversas&conversation=' + threadId});
    const ready = () => waitFor(`${input}?.isContentEditable && !${input}.readOnly && !${input}.disabled
        && document.querySelector('[data-chat-title]').textContent === 'Teste do compositor'`, 'O rascunho não abriu.');
    const copyText = text => evaluate(`navigator.clipboard.writeText(${JSON.stringify(text)})`);
    const press = async (key, code, windowsVirtualKeyCode, modifiers = 0) => {
        for (const type of ['keyDown', 'keyUp']) await command('Input.dispatchKeyEvent', {type, key, code, windowsVirtualKeyCode, modifiers});
    };
    const paste = async (plain = false) => {
        await evaluate(`${input}.focus()`);
        await press(plain ? 'V' : 'v', 'KeyV', 86, plain ? 10 : 2);
    };
    await command('Emulation.setFocusEmulationEnabled', {enabled:true});
    await command('Browser.grantPermissions', {origin:base, permissions:['clipboardReadWrite', 'clipboardSanitizedWrite']});
    await navigate();
    await ready();

    await evaluate(`${input}.focus()`);
    const visibleCaret = `document.activeElement === ${input}
        && getComputedStyle(${input}).caretColor === getComputedStyle(${input}).color`;
    await waitFor(`${visibleCaret} && ${input}.selectionStart === 0`, 'O cursor do prompt vazio deve usar a cor do texto.');
    const type = text => command('Input.insertText', {text});
    await type('# Plano');
    await waitFor(`${input}.querySelector('.skills-md-line-heading-1')?.textContent === 'Plano'
        && ${visibleCaret} && ${input}.selectionStart === '# Plano'.length`, 'O título formatado deve manter o cursor visível no fim.');
    await type('\n\n**forte');
    await waitFor(`${input}.value.endsWith('**forte') && !${input}.querySelector('.skills-md-strong')`, 'A marcação incompleta deve continuar editável.');
    await type('**');
    await waitFor(`${input}.querySelector('.skills-md-strong')?.textContent === 'forte'
        && getComputedStyle(${input}.querySelector('.skills-md-strong')).fontWeight === '700'`, 'O negrito não apareceu ao fechar a marcação.');
    const rest = ' e <u>sublinhado</u> com \x60código\x60\n\n1. Primeiro\n2. Segundo\n\n- [x] Feito'
        + '\n\n> Citação\n\n\x60\x60\x60js\n**literal**\n\x60\x60\x60\n\n~~rasura~~ e [link](https://example.com)'
        + '\n\n<img src="/nao-carregar" onerror="window.composerHtmlRan = true">';
    await type(rest);
    await waitFor(`${input}.querySelector('.skills-md-underline')?.textContent === 'sublinhado'
        && ${input}.querySelectorAll('.skills-md-line-orderedlist').length === 2
        && ${input}.querySelector('.skills-md-line-bulletlist')?.textContent.includes('• ☑ Feito')
        && ${input}.querySelector('.skills-md-line-blockquote')?.textContent.trim() === 'Citação'
        && [...${input}.querySelectorAll('.skills-md-line-fencedcode')].some(line => line.textContent === '**literal**')
        && ${input}.querySelector('.skills-md-strike') && ${input}.querySelector('.skills-md-link') && !${input}.querySelector('img[src]')
        && !window.composerHtmlRan && ${input}.value === ${JSON.stringify('# Plano\n\n**forte**' + rest)}`,
        'O editor não formatou o Markdown dentro do campo ou perdeu a fonte original.');
    await setText('');
    await type('- um');
    await press('Enter', 'Enter', 13);
    await type('dois');
    await waitFor(`${input}.value === ${JSON.stringify('- um\n- dois')} && ${input}.querySelectorAll('.skills-md-line-bulletlist').length === 2`,
        'Enter não continuou a lista na linha seguinte.');
    await evaluate(`${input}.select()`);
    await type('Texto simples');
    await waitFor(`${input}.value === 'Texto simples' && !${input}.querySelector('.skills-md-line-bulletlist')`,
        'Substituir uma seleção de várias linhas deixou parte da lista no rascunho.');
    await setText('');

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
    await type('**Imagens coladas**');
    await waitFor(`${input}.querySelector('.skills-md-strong')?.textContent === 'Imagens coladas'`, 'A formatação sumiu após colar a imagem.');
    await press('Enter', 'Enter', 13, 2);
    await waitFor(`document.querySelectorAll('.chat-message-user [data-chat-image-open]').length === 2 && ${chips}.hidden`,
        'O gateway não recebeu os dois arquivos como imagens da mensagem.');
    await waitFor(`document.querySelector('.chat-message-user [data-chat-message-text] strong')?.textContent === 'Imagens coladas'`,
        'O envio não preservou o Markdown original.');
"""


ANDROID_CHECK = r"""
    const input = 'document.querySelector("[data-chat-input]")';
    const preview = 'document.querySelector(".chat-markdown-preview")';
    await command('Emulation.setUserAgentOverride', {
        userAgent: 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36',
    });
    await command('Emulation.setDeviceMetricsOverride', {width:412, height:915, deviceScaleFactor:2, mobile:true});
    await command('Emulation.setFocusEmulationEnabled', {enabled:true});
    const navigate = () => command('Page.navigate', {url:base + '/?section=conversas&conversation=' + threadId});
    await navigate();
    await waitFor(`${input} instanceof HTMLTextAreaElement && ${preview}
        && document.querySelector('[data-chat-title]').textContent === 'Teste do compositor'`, 'O Android deve usar o campo nativo.');
    await evaluate(`${input}.focus()`);
    await command('Input.insertText', {text: '**Voltei** '});
    await evaluate(`${input}.blur(); ${input}.focus();`);
    await command('Input.imeSetComposition', {text:'acao', selectionStart:4, selectionEnd:4});
    await command('Input.insertText', {text:'ação'});
    await waitFor(`${input}.value === '**Voltei** ação' && document.activeElement === ${input}
        && !${preview}.hidden && ${preview}.querySelector('strong')?.textContent === 'Voltei'`,
        'A composição precisa confirmar o texto no rascunho e na prévia.');
    await navigate();
    await waitFor(`${input}.value === '**Voltei** ação' && ${preview}.querySelector('strong')`,
        'O texto composto precisa continuar no rascunho ao reabrir a conversa.');
    await evaluate(`document.querySelector('[data-chat-send]').click()`);
    await waitFor(`document.querySelector('.chat-message-user [data-chat-message-text]')?.textContent.includes('Voltei ação')`,
        'O envio precisa preservar os caracteres compostos.');
"""


@pytest.mark.parametrize("scenario", [BROWSER_CHECK, ANDROID_CHECK], ids=["desktop", "android"])
def test_composer_formats_markdown_while_typing_and_handles_clipboard(tmp_path, monkeypatch, scenario):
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
            run_browser_check(tmp_path, url, cookies, f"const threadId = {json.dumps(thread['id'])};\n" + scenario)
