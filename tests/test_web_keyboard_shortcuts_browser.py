"""Exercita a ajuda de atalhos pela topbar e pelo teclado no Chromium."""

from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


def test_keyboard_shortcuts_dialog(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, r"""
            const trigger = 'document.querySelector(".topbar-shortcuts-button")';
            const dialog = 'document.querySelector("#keyboard-shortcuts")';
            const composer = 'document.querySelector("[data-chat-input]")';
            const press = async (key, code, windowsVirtualKeyCode, modifiers = 0) => {
                for (const type of ['keyDown', 'keyUp']) {
                    await command('Input.dispatchKeyEvent', {type, key, code, windowsVirtualKeyCode, modifiers});
                }
            };

            await command('Page.navigate', {url: base + '/?section=conversas'});
            await waitFor(`${trigger}?.hasAttribute('aria-keyshortcuts') && ${composer}`, 'A topbar ou o chat não carregou.');
            if (!await evaluate(`${trigger}.parentElement.firstElementChild === ${trigger}
                && ${trigger}.nextElementSibling.matches('[data-topbar-codex-usage]')
                && ${trigger}.querySelector('svg rect[rx="2.5"]')
                && ${trigger}.parentElement.lastElementChild.matches('#portal-update')`)) {
                throw Error('O ícone de teclado não aparece antes dos controles de uso e atualização.');
            }

            await evaluate(`${trigger}.focus(); ${trigger}.click()`);
            await waitFor(`${dialog}.matches(':modal') && document.activeElement.textContent === 'Fechar'`,
                'O botão não abriu o diálogo e focou a ação de fechar.');
            if (!await evaluate(`${dialog}.querySelector('h3').textContent === 'Geral'
                && ${dialog}.querySelector('dt').textContent === 'Abrir a ajuda de atalhos'
                && Array.from(${dialog}.querySelectorAll('kbd'), key => key.textContent).join(' ') === 'Ctrl / Ctrl ?'`)) {
                throw Error('A seção Geral não lista as duas combinações na mesma ação.');
            }
            await evaluate('document.activeElement.click()');
            await waitFor(`!${dialog}.open && document.activeElement === ${trigger}`, 'Fechar não devolveu o foco à topbar.');

            await evaluate(`${composer}.focus()`);
            for (const [key, code, virtualKeyCode, modifiers] of [['/', 'Slash', 191, 2], ['?', 'IntlRo', 193, 10]]) {
                await press(key, code, virtualKeyCode, modifiers);
                await waitFor(`${dialog}.matches(':modal')`, `Ctrl+${key} não abriu a ajuda.`);
                await press('Escape', 'Escape', 27);
                await waitFor(`!${dialog}.open && document.activeElement === ${composer}`, 'Esc não devolveu o foco ao compositor.');
            }

            const checkIgnored = extra => evaluate(`(() => {
                document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {
                    key: '/', ctrlKey: true, bubbles: true, cancelable: true, ...${JSON.stringify(extra)}
                }));
                return !${dialog}.open;
            })()`);
            for (const extra of [{ctrlKey: false}, {altKey: true}, {metaKey: true}, {isComposing: true}, {repeat: true}]) {
                if (!await checkIgnored(extra)) throw Error('Uma tecla fora do atalho abriu a ajuda.');
            }
            await evaluate("document.getElementById('portal-discard-changes').showModal()");
            if (!await checkIgnored({})) throw Error('O atalho abriu a ajuda por cima de outro diálogo.');
        """)
