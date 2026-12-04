"""Preferências de largura do menu e da lista de conversas no Chromium."""

from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


CHECK = r"""
    const menu = '[data-settings-drawer]';
    const catalogue = '[data-chat-region=threads]';
    const select = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const handle = panel => `${select(panel)}.querySelector('[role=separator]')`;
    const width = panel => `Math.round(${select(panel)}.getBoundingClientRect().width)`;
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
    const click = selector => evaluate(`${select(selector)}.click()`);
    const key = async (key, virtualKeyCode) => {
        for (const type of ['keyDown', 'keyUp']) {
            await command('Input.dispatchKeyEvent', {type, key, code: key, windowsVirtualKeyCode: virtualKeyCode});
        }
    };

    await resize(1680, 850);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`${select('[data-settings-toggle]:enabled')} && ${select(catalogue)}`, 'Conversas não ficou disponível.');
    if (await evaluate(`${select(menu)}.inert`)) await click('[data-settings-toggle]');
    await waitFor(`${handle(menu)}?.offsetWidth > 0 && ${handle(catalogue)}?.offsetWidth > 0`, 'As alças desktop não apareceram.');

    const original = await evaluate(width(menu));
    const [x, y] = await evaluate(`(() => { const rect = ${handle(menu)}.getBoundingClientRect();
        return [rect.x + rect.width / 2, rect.y + rect.height / 2]; })()`);
    await command('Input.dispatchMouseEvent', {type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1});
    await command('Input.dispatchMouseEvent', {type: 'mouseMoved', x: x + 64, y, button: 'left', buttons: 1});
    await command('Input.dispatchMouseEvent', {type: 'mouseReleased', x: x + 64, y, button: 'left', clickCount: 1});
    const menuWidth = original + 64;
    await waitFor(`${width(menu)} === ${menuWidth}`, 'O arraste não ajustou a largura do menu.');
    await click('[data-settings-next]');
    await waitFor(`${select(menu)}.dataset.settingsView === 'settings' && ${width(menu)} === ${menuWidth}`, 'Configurações não manteve a largura do menu.');

    const baseWidth = await evaluate(`Number(${handle(catalogue)}.getAttribute('aria-valuemin'))`);
    const maxWidth = await evaluate(`Number(${handle(catalogue)}.getAttribute('aria-valuemax'))`);
    if (!(maxWidth > baseWidth && maxWidth <= 2 * baseWidth)) throw Error('O limite do catálogo deve ser de até duas vezes a largura base.');
    await evaluate(`${handle(catalogue)}.focus()`);
    await key('End', 35);
    await waitFor(`${width(catalogue)} === ${maxWidth}`, 'Fim não aplicou a largura máxima do catálogo.');
    await key('ArrowLeft', 37);
    const catalogueWidth = maxWidth - 16;
    await waitFor(`${width(catalogue)} === ${catalogueWidth}`, 'A seta não ajustou a largura pelo teclado.');

    await command('Page.enable');
    const loaded = new Promise(resolve => {
        const onMessage = ({data}) => {
            if (JSON.parse(data).method !== 'Page.loadEventFired') return;
            socket.removeEventListener('message', onMessage);
            resolve();
        };
        socket.addEventListener('message', onMessage);
    });
    await command('Page.reload');
    await loaded;
    await waitFor(`${width(menu)} === ${menuWidth} && ${width(catalogue)} === ${catalogueWidth}`, 'A recarga não restaurou as duas larguras.');

    await resize(360, 740);
    await waitFor(`innerWidth === 360 && ${select(menu)}.inert`, 'A troca para mobile não recolheu o menu desktop.');
    await click('[data-settings-toggle]');
    await waitFor(`${select(menu)}.getAttribute('aria-modal') === 'true' && !${handle(menu)}.offsetWidth
        && !${handle(catalogue)}.offsetWidth`, 'O menu móvel precisa abrir sem alças.');
    await click('[data-settings-drawer] a[href="?section=conversas"]');
    await waitFor(`${select(menu)}.inert && ${select('[data-chat]')}.dataset.chatPanel === 'threads'`, 'O catálogo móvel não abriu.');
    const mobileWidth = await evaluate(width(catalogue));
    if (!mobileWidth || !await evaluate(`${width(catalogue)} === ${width('[data-chat]')} && !${handle(catalogue)}.offsetWidth`)) {
        throw Error('O catálogo móvel precisa ocupar a largura do chat sem alça. Largura medida ' + mobileWidth);
    }
"""


def test_panel_widths_support_pointer_keyboard_and_remember_separate_preferences(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, CHECK)
