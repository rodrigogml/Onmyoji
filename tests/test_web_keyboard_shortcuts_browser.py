"""Exercita a ajuda de atalhos pela topbar e pelo teclado no Chromium."""

from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.web_conversations.usage import WebCodexUsage
from tests.test_web_conversations_http import gateway_for, install_model_catalog, panel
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
                && Array.from(${dialog}.querySelectorAll('[data-shortcut-action="open-help"] kbd'), key => key.textContent).join(' ') === 'Ctrl / Ctrl ?'
                && ${dialog}.querySelectorAll('h3')[1].textContent === 'Conversas'`)) {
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


def test_chat_shortcuts_work_in_conversation_and_draft(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    install_model_catalog(gateway, monkeypatch)
    monkeypatch.setattr(WebCodexUsage, "public", lambda *_args, **_kwargs: {"status": "unavailable"})
    store = gateway.store
    with closing(gateway.database):
        first = store.web_create(owner, "Primeira na fila")
        store.web.set_read_state(owner, first["id"])
        second = store.web_create(owner, "Segunda na fila")
        store.web.set_read_state(owner, second["id"])
        current = store.web_create(owner, "Conversa para arquivar")
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, r"""
                const select = selector => `document.querySelector(${JSON.stringify(selector)})`;
                const prompt = select('[data-chat-input]');
                const timeline = select('[data-chat-timeline]');
                const title = select('[data-chat-title]');
                const model = select('[data-chat-model-dialog]');
                const archive = select('[data-chat-lifecycle-dialog]');
                const press = async (key, code, windowsVirtualKeyCode, modifiers = 0) => {
                    for (const type of ['keyDown', 'keyUp']) {
                        await command('Input.dispatchKeyEvent', {type, key, code, windowsVirtualKeyCode, modifiers});
                    }
                };
                const openModel = async () => {
                    await press('M', 'KeyM', 77, 9);
                    await waitFor(`${model}.matches(':modal')`, 'O atalho não abriu o modelo.');
                    await waitFor(`${select('[data-chat-model-select] option[value="fixture"]')}`, 'O catálogo do modelo não abriu.');
                    await evaluate(`${select('[data-chat-model-cancel]')}.click()`);
                    await waitFor(`!${model}.open`, 'O diálogo de modelo não fechou.');
                };
                await command('Emulation.setFocusEmulationEnabled', {enabled: true});
                await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
                await command('Page.navigate', {url: base + '/?section=conversas&conversation=__CONVERSATION__'});
                await waitFor(`${title}?.textContent === 'Conversa para arquivar' && !${prompt}.disabled`, 'A conversa não abriu.');
                await openModel();

                await evaluate(`${prompt}.value = 'abc'; ${prompt}.dispatchEvent(new InputEvent('input', {bubbles:true}));
                    ${prompt}.focus(); ${prompt}.setSelectionRange(1, 1); ${timeline}.focus()`);
                await press('7', 'Digit7', 55);
                await waitFor(`document.activeElement === ${prompt} && ${prompt}.value === 'a7bc' && ${prompt}.selectionStart === 2`,
                    'A digitação não chegou à posição anterior do cursor.');
                await evaluate(`${prompt}.setSelectionRange(2, 3); ${timeline}.focus()`);
                await press('%', 'Digit5', 53, 8);
                await waitFor(`${prompt}.value === 'a7%c' && ${prompt}.selectionStart === 3`, 'O símbolo não substituiu a seleção.');
                await evaluate(`${timeline}.focus()`);
                await press('Dead', 'Quote', 222);
                await waitFor(`document.activeElement === ${prompt} && ${prompt}.value === 'a7%c'`,
                    'Uma tecla de acento não preparou o prompt para compor a letra.');
                await evaluate(`(() => {
                    const field = document.createElement('input'); field.id = 'external-editor';
                    document.getElementById('main-content').prepend(field); field.focus();
                })()`);
                await press('X', 'KeyX', 88, 8);
                if (!await evaluate(`document.activeElement.id === 'external-editor' && ${prompt}.value === 'a7%c'`)) {
                    throw Error('A digitação em outro campo roubou o foco.');
                }

                await press('A', 'KeyA', 65, 10);
                await waitFor(`${archive}.matches(':modal') && ${select('[data-chat-lifecycle-title]')}.textContent === 'Arquivar conversa?'`,
                    'O atalho não abriu a confirmação de arquivamento.');
                await evaluate(`${select('[data-chat-lifecycle-confirm]')}.click()`);
                await waitFor(`!${archive}.open && ${title}.textContent === 'Conversas' && !${prompt}.disabled`, 'O arquivamento não abriu o rascunho.');
                await openModel();
                await evaluate(`${select('[data-chat-search-open]')}.focus()`);
                await press('z', 'KeyZ', 90);
                await waitFor(`document.activeElement === ${prompt} && ${prompt}.value.includes('z')`, 'A digitação não focou o novo prompt.');
                await press('L', 'KeyL', 76, 9);
                await waitFor(`${title}.textContent === 'Primeira na fila'`, 'A conversa marcada há mais tempo não abriu.');
                await waitFor(`!${select('[data-chat-thread][aria-current="true"] .chat-thread-unread')}`, 'A conversa aberta continuou não lida.');
                await press('L', 'KeyL', 76, 9);
                await waitFor(`${title}.textContent === 'Segunda na fila'`, 'O atalho não avançou para a próxima não lida.');
            """.replace("__CONVERSATION__", current["id"]))
