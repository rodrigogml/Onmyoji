"""Mantém cabeçalhos e compositor dentro do viewport reduzido pelo teclado."""
from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.test_web_execution_controls import execution_panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


def test_composer_wraps_only_when_visible_button_groups_no_longer_fit(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch, chat=True) as (_, url, _, cookies, _):
        run_browser_check(tmp_path, url, cookies, r"""
            await command('Page.navigate', {url:base + '/?section=conversas'});
            await waitFor("document.querySelector('[data-chat-new]')?.matches(':enabled')", 'Chat indisponível.');
            await evaluate("document.querySelector('[data-chat-new]').click()");
            await waitFor("document.querySelector('[data-chat-input]')?.matches(':enabled')", 'Campo indisponível.');
            for (const width of [320, 375, 435, 600]) {
                await command('Emulation.setDeviceMetricsOverride', {width, height:680, deviceScaleFactor:1, mobile:false});
                await evaluate(`(() => {
                    const row = document.querySelector('[data-chat-live] .chat-compose-row');
                    const bounds = row.getBoundingClientRect();
                    const [tools, actions] = row.children;
                    // Simule as combinações de atalhos habilitados antes da próxima atualização do chat.
                    for (const button of row.querySelectorAll('button')) button.hidden = false;
                    for (const [specialist, stop] of [[true, true], [true, false], [false, false]]) {
                        row.querySelector('[data-specialist-open]').hidden = !specialist;
                        row.querySelector('[data-chat-stop]').hidden = !stop;
                        const left = tools.getBoundingClientRect(), right = actions.getBoundingClientRect();
                        const fits = left.width + right.width + parseFloat(getComputedStyle(row).columnGap) <= bounds.width;
                        const sameLine = Math.abs(left.y + left.height / 2 - right.y - right.height / 2) < 1;
                        if (sameLine !== fits || Math.abs(left.left - bounds.left) > 1 || Math.abs(right.right - bounds.right) > 1
                            || (sameLine ? left.right > right.left : left.bottom > right.top)
                            || row.scrollWidth > row.clientWidth || left.height > 45 || right.height > 45) {
                            throw Error('Grupos mal posicionados. ' + JSON.stringify({innerWidth, specialist, stop, left, right}));
                        }
                        if (specialist && !stop && sameLine !== (innerWidth >= 375))
                            throw Error('Quebra incorreta com nove botões em ' + innerWidth + ' px.');
                    }
                })()`);
            }
        """)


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
        gateway.store.web_submit(owner, target, 'viewport-message', "Mensagem do histórico\n" * 100)
        destination = "web:" + target
        inbox = gateway.store.next_input(destination, 0)["id"]
        execution = gateway.store.reserve(destination, 0, inbox, 30)
        gateway.store.save_terminal_output(execution, "completed", "Histórico carregado.", "viewport-reply", "text", False)
        gateway.store.web_submit(owner, target, "viewport-running", "Mensagem em execução")
        inbox = gateway.store.next_input(destination, 0)["id"]
        gateway.store.reserve(destination, 0, inbox, 30)
        gateway.store.web_submit(owner, target, "viewport-queued-message", "Mensagem na fila")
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
            await waitFor("document.querySelector('[data-chat-timeline]').scrollHeight > 2000", 'Faltou o histórico longo.');
            await waitFor("document.querySelector('[data-chat-composer-status]:not([hidden])') && document.querySelector('[data-chat-queued]:not([hidden])')",
                'O teste precisa manter o status e a fila visíveis enquanto o teclado reduz a área.');
            await evaluate(`document.querySelector('[data-chat-input]').focus()`);
            const fits = `(() => {
                const vv = window.visualViewport;
                const selectors = ['.topbar', '.chat-conversation-header', '.chat-composer-state', '.chat-composer', '[data-chat-send]'];
                return selectors.every(selector => {
                    const box = document.querySelector(selector).getBoundingClientRect();
                    return box.height > 0 && box.top >= vv.offsetTop - 1 && box.bottom <= vv.offsetTop + vv.height + 1;
                });
            })()`;
            const atEnd = `(() => {
                const timeline = document.querySelector('[data-chat-timeline]');
                return timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop <= 2;
            })()`;
            for (const [height, offsetTop, event] of [[390,0,'resize'], [390,95,'scroll'], [300,40,'resize'], [844,0,'resize']]) {
                await evaluate("document.querySelector('[data-chat-timeline]').scrollTop = document.querySelector('[data-chat-timeline]').scrollHeight");
                await evaluate(`Object.assign(visualViewport, {height:${height}, offsetTop:${offsetTop}}); visualViewport.dispatchEvent(new Event('${event}'))`);
                await waitFor(`Math.abs(document.querySelector('.chat-shell').getBoundingClientRect().height - ${height}) < 1`, 'A altura do viewport não foi aplicada.');
                try { await waitFor(fits, 'O teclado escondeu o cabeçalho ou o prompt completo.'); }
                catch (error) {
                    throw Error(error.message + await evaluate(`JSON.stringify([...document.querySelectorAll('.chat-shell, .topbar, .chat-app, .chat-conversation-header, .chat-composer, [data-chat-send]')].map(el => [el.className, el.getBoundingClientRect().toJSON(), getComputedStyle(el).minHeight, el.style.cssText]))`));
                }
                await waitFor(atEnd, 'O redimensionamento perdeu o fim do histórico.');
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
                try { await waitFor(fits, 'Os anexos empurraram o envio para fora da tela.'); }
                catch (error) {
                    const boxes = await evaluate(`[...document.querySelectorAll('.chat-shell, .chat-conversation, .chat-conversation-header, .chat-composer-area, .chat-composer-state, .chat-composer, .chat-draft-files, [data-chat-input], [data-chat-send]')].map(element => {
                        const { top, bottom, height } = element.getBoundingClientRect();
                        const style = getComputedStyle(element);
                        return [element.className, top, bottom, height, style.minHeight, style.maxHeight, style.flexShrink, style.gridTemplateRows];
                    })`);
                    throw Error(error.message + ' ' + JSON.stringify({height, offsetTop, boxes}));
                }
                await evaluate("document.querySelector('[data-chat-draft-files]').hidden = true");
            }
            // Ler mensagens antigas não deve provocar um salto ao fim.
            await evaluate(`(() => { const input = document.querySelector('[data-chat-input]'); input.value = ''; input.dispatchEvent(new Event('input', {bubbles:true})); input.blur(); })()`);
            await evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))");
            await evaluate("document.querySelector('[data-chat-timeline]').scrollTop = 200");
            for (const height of [390, 844]) {
                await evaluate(`visualViewport.height = ${height}; visualViewport.dispatchEvent(new Event('resize'))`);
                await evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))");
                if (!await evaluate("Math.abs(document.querySelector('[data-chat-timeline]').scrollTop - 200) < 2")) throw Error('O resize deslocou a leitura do histórico: ' + await evaluate("document.querySelector('[data-chat-timeline]').scrollTop"));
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
