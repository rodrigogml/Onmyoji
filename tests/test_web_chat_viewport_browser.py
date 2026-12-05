"""Mantém cabeçalhos e compositor dentro do viewport reduzido pelo teclado."""
from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


@pytest.mark.parametrize("width", [390, 1024])
def test_chat_fits_visual_viewport_with_keyboard(tmp_path, monkeypatch, width):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    with closing(gateway.database):
        target = gateway.store.web_create(owner, "Teclado mobile")["id"]
        browser, cookies = new_browser()
        script = f"const width = {width}; const target = {json.dumps(target)};\n" + r"""
            await command('Emulation.setDeviceMetricsOverride', {width, height:844, deviceScaleFactor:1, mobile:false});
            // Modelo do Safari: layout inalterado, viewport visual menor e deslocado.
            await command('Page.enable');
            await command('Page.addScriptToEvaluateOnNewDocument', {source: `
                const viewport = new EventTarget();
                Object.assign(viewport, {height:844, offsetTop:0, scale:1});
                Object.defineProperty(window, 'visualViewport', {value:viewport});
            `});
            await command('Page.navigate', {url: base + '/?section=conversas'});
            await waitFor(`document.querySelector('[data-chat-thread="${target}"]')`, 'Faltou a conversa.');
            await evaluate(`document.querySelector('[data-chat-thread="${target}"]').click()`);
            await waitFor("!document.querySelector('[data-chat-input]').disabled", 'Prompt indisponível.');
            await evaluate(`document.querySelector('[data-chat-input]').focus()`);
            const fits = `(() => {
                const vv = window.visualViewport;
                const selectors = ['.topbar', '.chat-conversation-header', '.chat-composer', '[data-chat-send]'];
                return selectors.every(selector => {
                    const box = document.querySelector(selector).getBoundingClientRect();
                    return box.height > 0 && box.top >= vv.offsetTop - 1 && box.bottom <= vv.offsetTop + vv.height + 1;
                });
            })()`;
            for (const [height, offsetTop, event] of [[390,0,'resize'], [390,95,'scroll'], [300,40,'resize'], [844,0,'resize']]) {
                await evaluate(`Object.assign(visualViewport, {height:${height}, offsetTop:${offsetTop}}); visualViewport.dispatchEvent(new Event('${event}'))`);
                try { await waitFor(fits, 'O teclado escondeu o cabeçalho ou o prompt completo.'); }
                catch (error) {
                    throw Error(error.message + await evaluate(`JSON.stringify([...document.querySelectorAll('.chat-shell, .topbar, .chat-app, .chat-conversation-header, .chat-composer, [data-chat-send]')].map(el => [el.className, el.getBoundingClientRect().toJSON(), getComputedStyle(el).minHeight, el.style.cssText]))`));
                }
                await evaluate(`(() => { const input = document.querySelector('[data-chat-input]'); input.value = 'linha\\n'.repeat(40); input.dispatchEvent(new Event('input', {bubbles:true})); })()`);
                try { await waitFor(fits, 'Um texto longo escondeu os controles do prompt.'); }
                catch (error) {
                    throw Error(error.message + await evaluate(`JSON.stringify([...document.querySelectorAll('.chat-shell, .chat-app, .chat-composer-area, .chat-composer, [data-chat-input], .chat-compose-row, [data-chat-send]')].map(el => [el.className, el.getBoundingClientRect().toJSON(), getComputedStyle(el).minHeight, getComputedStyle(el).maxHeight, el.style.cssText]))`));
                }
                if (!await evaluate("document.activeElement.matches('[data-chat-input]')")) throw Error('O resize perdeu o foco.');
                await evaluate(`(() => {
                    const drafts = document.querySelector('[data-chat-draft-files]');
                    drafts.hidden = false;
                    drafts.innerHTML = '<span class="chat-draft-file">Anexo.pdf</span>'.repeat(20);
                })()`);
                await waitFor(fits, 'Os anexos empurraram o envio para fora da tela.');
                await evaluate("document.querySelector('[data-chat-draft-files]').hidden = true");
            }
            const before = await evaluate("document.querySelector('.chat-shell').getBoundingClientRect().height");
            await evaluate("Object.assign(visualViewport, {height:422, scale:2}); visualViewport.dispatchEvent(new Event('resize'))");
            await evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))");
            if (await evaluate("document.querySelector('.chat-shell').getBoundingClientRect().height") !== before) throw Error('Pinch-zoom alterou o layout.');
            await evaluate("Object.assign(visualViewport, {height:844, scale:1}); visualViewport.dispatchEvent(new Event('resize'))");
            // Outro modelo: o próprio layout é redimensionado pelo navegador.
            await command('Emulation.setDeviceMetricsOverride', {width, height:360, deviceScaleFactor:1, mobile:false});
            await evaluate("Object.assign(visualViewport, {height:360, offsetTop:0}); visualViewport.dispatchEvent(new Event('resize'))");
            await waitFor(fits, 'O chat não acompanhou o resize do layout.');
            // O menu principal continua acessível com o teclado aberto.
            await evaluate("document.querySelector('[data-settings-toggle]').click()");
            await waitFor("document.querySelector('[data-settings-shell]').hasAttribute('data-settings-open')", 'Menu principal inacessível.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)
