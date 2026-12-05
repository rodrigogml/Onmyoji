"""Verifica a miniatura e o diálogo de imagem com o servidor real do chat."""

from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


IMAGE_CHECK = r"""
    const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
    const history = '[data-chat-message-files] [data-chat-image-open]';
    const panelImage = '[data-chat-files-list] [data-chat-image-open]';
    const dialog = '[data-chat-image-dialog]';
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Imagens' && !document.querySelector('[data-chat-attach]').disabled", 'O chat não abriu.');
    await evaluate(`(async () => {
        const canvas = document.createElement('canvas');
        canvas.width = 900;
        canvas.height = 450;
        const brush = canvas.getContext('2d');
        brush.fillStyle = 'gold';
        brush.fillRect(0, 0, 900, 450);
        const dataTransfer = new DataTransfer();
        const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
        dataTransfer.items.add(new File([blob], 'Registro ☀.bin', {type:'application/octet-stream'}));
        dataTransfer.items.add(new File(['<svg xmlns="http://www.w3.org/2000/svg"></svg>'], 'desenho.png', {type:'image/png'}));
        const target = document.querySelector('[data-chat-timeline]');
        target.dispatchEvent(new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer}));
    })()`);
    await waitFor("document.querySelector('[data-chat-live-history]').textContent.includes('Escreva uma mensagem para começar.') && document.querySelectorAll('[data-chat-draft-files] [data-chat-draft-name]').length === 2", 'O histórico ou o rascunho de imagens não carregou.');
    await click('[data-chat-send]');
    const realThumbnail = selector => `(() => {
        const img = document.querySelector(${JSON.stringify(selector + ' img')});
        return img && img.naturalWidth > 0 && img.naturalWidth <= 320 && img.naturalHeight > 0
            && img.src.endsWith('?view=thumbnail');
    })()`;
    await waitFor(realThumbnail(history), 'O histórico não exibiu a miniatura redimensionada e autenticada.');
    if (!await evaluate(`document.querySelectorAll('${history}').length === 1
            && document.querySelector('[data-chat-message-files] a[download]').download === 'desenho.png'
            && !performance.getEntriesByType('resource').some(r => r.name.endsWith('?view=image'))`)) {
        throw Error('A escolha de prévia ignorou o conteúdo do arquivo ou antecipou o download do original.');
    }
    await click(history);
    await waitFor(`document.querySelector('${dialog}').open && document.querySelector('${dialog} img')?.naturalWidth === 900
        && !document.querySelector('${dialog} img').hidden`, 'A imagem original não abriu dentro do diálogo.');
    const validDialog = await evaluate(`(() => {
        const box = document.querySelector('${dialog}').getBoundingClientRect();
        const download = document.querySelector('[data-chat-image-download]');
        return box.left >= 0 && box.right <= innerWidth && box.height <= innerHeight
            && document.querySelector('[data-chat-image-title]').textContent === 'Registro ☀.bin'
            && download.download === 'Registro ☀.bin' && !new URL(download.href).search
            && document.querySelector('${dialog} img').getBoundingClientRect().right <= innerWidth;
    })()`);
    if (!validDialog) throw Error('A prévia ultrapassou a janela móvel ou perdeu o nome e o link do original.');
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await waitFor(`!document.querySelector('${dialog}').open && document.activeElement.matches('${history}')`, 'Escape não devolveu o foco à miniatura.');
    const vertical = await evaluate(`(() => {
        const dots = [...document.querySelectorAll('[data-chat-conversation-menu] svg circle')];
        return dots.length === 3 && new Set(dots.map(dot => dot.getAttribute('cx'))).size === 1
            && new Set(dots.map(dot => dot.getAttribute('cy'))).size === 3;
    })()`);
    if (!vertical) throw Error('O menu da conversa deve ter três pontos na vertical.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="files"]');
    await waitFor(realThumbnail(panelImage), 'O painel de arquivos não mostrou a miniatura.');
    await click(panelImage);
    await waitFor(`document.querySelector('${dialog} img')?.naturalWidth === 900`, 'A imagem não abriu pelo painel.');
    await click('[data-chat-image-close]');
    await waitFor(`!document.querySelector('${dialog}').open && document.activeElement.matches('${panelImage}')`, 'Fechar não devolveu o foco ao painel de arquivos.');
    await evaluate(`document.querySelector('${panelImage}').dataset.chatImageOpen = '/api/conversations/missing-image'`);
    await click(panelImage);
    await waitFor(`document.querySelector('${dialog} [data-portal-notification=error] p')?.textContent.includes('exibir a imagem')
        && document.querySelector('[data-chat-image-status]').hidden`, 'Uma falha da prévia deve aparecer em uma notificação do diálogo.');
    await click(dialog + ' [data-portal-notification=error] p');
    await waitFor(`document.querySelector('${dialog}').open && !document.querySelector('${dialog} [data-portal-notification]')`, 'Dispensar a falha de imagem deve preservar o diálogo.');
"""


def test_chat_previews_images_in_history_and_directory(tmp_path, monkeypatch):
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
        gateway.store.web_create(owner, "Imagens")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, IMAGE_CHECK)
