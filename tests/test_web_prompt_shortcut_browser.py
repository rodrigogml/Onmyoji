"""Exercita o atalho de foco do compositor compartilhado no Chromium."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from tests.web_chromium import run_browser_check


def test_prompt_focus_shortcut(tmp_path):
    root = Path(__file__).resolve().parents[1]
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(root)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        run_browser_check(tmp_path, f"http://127.0.0.1:{server.server_port}", [], r"""
            await command('Page.navigate', {url: base + '/webui/public/assets/chat-composer.js'});
            await waitFor("document.readyState === 'complete'", 'A página de teste não carregou.');
            await evaluate(`(async () => {
                document.body.innerHTML = '<input id="search"><div id="view"><textarea data-chat-input></textarea></div><dialog><input id="dialog-input"></dialog>';
                await import('/webui/public/assets/chat-composer.js');
            })()`);
            const focusSearch = () => evaluate("document.querySelector('#search').focus()");
            const press = (key = '?', code = 'Slash', extra = {}) => evaluate(`(() => {
                const event = new KeyboardEvent('keydown', {key: ${JSON.stringify(key)}, code: ${JSON.stringify(code)},
                    altKey: true, shiftKey: true, bubbles: true, cancelable: true, ...${JSON.stringify(extra)}});
                document.activeElement.dispatchEvent(event);
                return event.defaultPrevented;
            })()`);
            await evaluate("document.querySelector('[data-chat-input]').value = 'Rascunho preservado'");
            for (const [key, code] of [['?', 'Slash'], ['/', 'IntlRo'], ['?', 'IntlRo']]) {
                await focusSearch();
                if (!await press(key, code)) throw Error('O atalho não consumiu a tecla.');
                await waitFor("document.activeElement.matches('[data-chat-input]')", 'O foco não chegou ao prompt.');
            }
            await command('Input.insertText', {text: ' texto'});
            if (!await evaluate("document.querySelector('[data-chat-input]').value.includes('Rascunho preservado') && document.querySelector('[data-chat-input]').value.includes(' texto')")) {
                throw Error('O prompt perdeu o rascunho ou não ficou pronto para digitar.');
            }
            for (const extra of [{altKey:false}, {shiftKey:false}, {ctrlKey:true}, {metaKey:true}, {isComposing:true}]) {
                await focusSearch();
                if (await press('?', 'Slash', extra)) throw Error('Uma combinação diferente foi consumida.');
                if (!await evaluate("document.activeElement.id === 'search'")) throw Error('Uma combinação diferente roubou o foco.');
            }
            for (const attribute of ['hidden', 'inert']) {
                await evaluate(`document.querySelector('#view').setAttribute('${attribute}', '')`);
                await focusSearch();
                if (await press()) throw Error('O atalho consumiu a tecla com o prompt oculto/inativo.');
                await evaluate(`document.querySelector('#view').removeAttribute('${attribute}')`);
            }
            for (const attribute of ['disabled', 'readonly']) {
                await evaluate(`document.querySelector('[data-chat-input]').setAttribute('${attribute}', '')`);
                await focusSearch();
                if (await press()) throw Error('O atalho usou um prompt bloqueado.');
                await evaluate(`document.querySelector('[data-chat-input]').removeAttribute('${attribute}')`);
            }
            await evaluate("document.querySelector('#view').style.visibility = 'hidden'");
            await focusSearch();
            if (await press()) throw Error('O atalho usou um prompt invisível.');
            await evaluate("document.querySelector('#view').style.visibility = ''");
            await evaluate("document.querySelector('dialog').showModal()");
            if (await press()) throw Error('O atalho atravessou um diálogo modal.');
            await evaluate("document.querySelector('dialog').close(); document.querySelector('#view').innerHTML = '<textarea data-chat-input></textarea>'");
            await focusSearch();
            if (!await press()) throw Error('O atalho não acompanhou a substituição do chat.');
            await waitFor("document.activeElement.matches('[data-chat-input]')", 'O novo prompt não recebeu foco.');
            await evaluate("document.querySelector('#view').remove()");
            await focusSearch();
            if (await press()) throw Error('O atalho consumiu a tecla sem prompt.');
        """)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
