"""Exercita os estilos do painel em controles HTML sem classes de aparência."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from tests.web_chromium import run_browser_check


PUBLIC = Path(__file__).resolve().parents[1] / "webui" / "public"
FORM_PAGE = b"""<!doctype html>
<meta charset="utf-8">
<link rel="stylesheet" href="/assets/app.css">
<form>
    <input id="implicit" placeholder="Example">
    <label class="form-field">Text <span><input type="text"></span></label>
    <input type="search">
    <input type="password">
    <input type="email">
    <input type="url">
    <input type="tel">
    <input type="number">
    <input type="date">
    <input type="time">
    <input type="month">
    <input type="week">
    <input type="datetime-local">
    <textarea></textarea>
    <select><option>Example</option></select>
    <input type="password" disabled>
</form>
<section>
    <input type="checkbox">
    <input type="radio">
    <input type="range">
    <input type="color">
    <input type="file">
    <input type="file" hidden>
    <input type="hidden">
</section>
"""


def test_native_form_elements_use_shared_theme_without_classes(tmp_path: Path) -> None:
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=PUBLIC, **kwargs)

        def do_GET(self):
            if self.path != "/":
                return super().do_GET()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(FORM_PAGE)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            run_browser_check(tmp_path, f"http://127.0.0.1:{server.server_port}", [], r"""
    const inBrowser = fn => evaluate('(' + fn + ')()');
    await command('Page.navigate', {url: base + '/'});
    await waitFor("document.readyState === 'complete' && document.querySelector('form')", 'Form fixture did not load.');
    await inBrowser(() => {
        const form = document.querySelector('form');
        form.insertAdjacentHTML('beforeend', '<input id="inserted" type="text">');
    });
    const fieldStyles = () => {
        const probe = document.createElement('div');
        probe.style.cssText = 'background: var(--field); border: 1px solid var(--border-strong); color: var(--text)';
        document.body.append(probe);
        const palette = getComputedStyle(probe);
        const failures = [...document.querySelectorAll('form :is(input, textarea, select):enabled')].flatMap(field => {
            const style = getComputedStyle(field);
            const expected = ['backgroundColor', 'borderTopColor', 'color'].every(key => style[key] === palette[key]);
            return expected && style.borderTopStyle === 'solid' && parseFloat(style.borderTopLeftRadius) > 0
                && parseFloat(style.paddingLeft) > 0 ? [] : [field.id || field.type];
        });
        const disabled = getComputedStyle(document.querySelector('input:disabled'));
        probe.style.color = 'var(--muted)';
        if (disabled.color !== palette.color) failures.push('disabled input');
        probe.remove();
        return failures;
    };
    let failures = await inBrowser(fieldStyles);
    if (failures.length) throw new Error('Missing shared field styles: ' + failures.join(', '));

    await inBrowser(() => {
        const theme = document.documentElement.style;
        theme.setProperty('--field', '#eceff5');
        theme.setProperty('--border-strong', '#a6b1c0');
        theme.setProperty('--text', '#24314a');
        theme.setProperty('--muted', '#5e6b82');
        theme.setProperty('--primary', '#365a95');
        theme.setProperty('--skin-color-scheme', 'light');
    });
    failures = await inBrowser(fieldStyles);
    if (failures.length) throw new Error('Fields did not follow the custom theme: ' + failures.join(', '));

    await command('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9});
    await command('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9});
    if (!await inBrowser(() => {
        const field = document.activeElement;
        const style = getComputedStyle(field);
        return field.id === 'implicit' && field.matches(':focus-visible')
            && style.outlineStyle === 'solid' && style.outlineColor === 'rgb(54, 90, 149)';
    })) throw new Error('Keyboard focus did not use the theme ring.');

    failures = await inBrowser(() => {
        const field = document.querySelector('#implicit');
        const placeholder = getComputedStyle(field, '::placeholder');
        const failures = [];
        if (placeholder.color !== 'rgb(94, 107, 130)') failures.push('placeholder');

        for (const control of document.querySelectorAll('section input')) {
            const style = getComputedStyle(control);
            if (control.hidden || control.type === 'hidden') {
                if (style.display !== 'none') failures.push('hidden ' + control.type);
                continue;
            }
            if (control.type === 'file') {
                const button = getComputedStyle(control, '::file-selector-button');
                if (!(control.files instanceof FileList) || button.backgroundColor !== 'rgb(236, 239, 245)'
                    || button.borderTopStyle !== 'solid' || button.borderTopColor !== 'rgb(166, 177, 192)') {
                    failures.push(control.type);
                }
                continue;
            }
            if (style.appearance === 'none' || control.offsetWidth === 0) failures.push(control.type);
            if (control.type === 'color') {
                if (control.offsetWidth >= field.offsetWidth || style.backgroundColor !== 'rgb(236, 239, 245)') {
                    failures.push('color swatch');
                }
            } else if (style.accentColor !== 'rgb(54, 90, 149)') {
                failures.push(control.type + ' accent');
            }
        }
        return failures;
    });
    if (failures.length) throw new Error('Incorrect styles for specialized controls: ' + failures.join(', '));
""")
        finally:
            server.shutdown()
            worker.join(timeout=5)
