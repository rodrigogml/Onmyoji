"""Exercita o andamento local do assistente em um navegador Chromium."""
from __future__ import annotations

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs

from tests.web_chromium import run_browser_check


PUBLIC = Path(__file__).resolve().parents[1] / "webui" / "public"
SETUP_PAGE = """<!doctype html>
<meta charset="utf-8">
<link rel="stylesheet" href="/assets/app.css">
<link rel="stylesheet" href="/assets/setup.css">
<script type="module" src="/assets/setup.js"></script>
<main class="setup-main">
    <section class="setup-card">
        %s
        <p role="status" aria-atomic="true" data-setup-progress></p>
    </section>
</main>
<div id="portal-notifications" data-portal-standalone></div>
"""
JOB = """
<section class="setup-job" data-setup-job>
    <p role="status" aria-atomic="true" data-job-message data-setup-working>Iniciando.</p>
    <div data-device hidden><code data-device-code></code><a data-device-link>Autorizar</a></div>
    <p role="status" aria-atomic="true" data-job-poll-error></p>
    <form method="post" action="/setup.php"><button type="submit" name="action" value="job_check">Verificar status</button></form>
</section>
"""
FORM = """
<form method="post" action="/setup.php" data-progress="Validando a configuração.">
    <input required>
    <button type="submit" name="action" value="back" formnovalidate>Voltar</button>
    <button type="submit" name="action" value="complete">Concluir</button>
    <button type="submit" disabled>Indisponível</button>
</form>
"""
BROWSER_CHECK = r"""
    const inBrowser = fn => evaluate('(' + fn + ')()');
    const check = async (fn, detail) => {
        if (!await inBrowser(fn)) throw new Error(detail);
    };
    await command('Page.navigate', {url: base + '/setup.php'});
    await waitFor("document.querySelector('[data-job-poll-error]')?.textContent.includes('Verificar status')",
                  'Falha de sondagem deve aparecer no painel.');
    await check(() => !document.querySelector('.portal-notification'), 'Falha de sondagem abriu uma notificação.');
    await waitFor("document.querySelector('[data-job-message]')?.textContent === 'Aguardando autorização.'",
                  'Andamento deve aparecer no painel.');
    await check(() => !document.querySelector('[data-job-poll-error]').textContent
        && !document.querySelector('[data-device]').hidden
        && document.querySelector('[data-device-code]').textContent === 'TEST-SETUP'
        && document.querySelector('[data-device-link]').href === 'https://auth.openai.com/codex/device'
        && !document.querySelector('[data-job-message]').hasAttribute('data-setup-working')
        && !document.querySelector('.portal-notification'), 'A autorização ou o estado visível do painel ficou incorreto.');
    await waitFor("document.querySelector('[data-portal-notification=success]')?.textContent.includes('Codex autenticado.')",
                  'O resultado terminal deve aparecer após recarregar.');
    await check(() => !document.querySelector('[data-setup-job]'), 'A autorização continuou visível após a conclusão.');

    await command('Page.navigate', {url: base + '/setup.php?form=1'});
    await waitFor("document.readyState === 'complete' && Boolean(document.querySelector('input:invalid'))", 'Formulário ausente.');
    await inBrowser(() => {
        const back = document.querySelector('[value=back]');
        window.acceptedSubmits = 0;
        window.parkSubmit = event => {
            if (!event.defaultPrevented) window.acceptedSubmits++;
            event.preventDefault();
        };
        document.addEventListener('submit', window.parkSubmit);
        back.click();
        back.click();
    });
    await waitFor("document.querySelector('[value=back]')?.disabled", 'Botões devem ser bloqueados durante o POST.');
    await check(() => window.acceptedSubmits === 1
        && document.querySelector('form').getAttribute('aria-busy') === 'true'
        && document.querySelector('[data-setup-progress]').textContent === 'Voltando à etapa anterior.'
        && !document.querySelector('[data-setup-progress]').closest('[aria-busy=true]')
        && !document.querySelector('.portal-notification'), 'Voltar ou o bloqueio de duplicação ficou incorreto.');
    await inBrowser(() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true})));
    await check(() => !document.querySelector('[value=back]').disabled
        && document.querySelector('button:not([name])').disabled
        && !document.querySelector('[data-setup-progress]').textContent
        && !document.querySelector('form').hasAttribute('aria-busy'), 'A restauração da página alterou controles indevidamente.');
    await inBrowser(() => {
        document.removeEventListener('submit', window.parkSubmit);
        document.querySelector('[value=back]').click();
    });
    await waitFor("document.querySelector('#posted-action')?.textContent === 'back'", 'O POST perdeu a ação Voltar.');
"""


def test_setup_keeps_request_and_codex_job_progress_local(tmp_path):
    class Handler(SimpleHTTPRequestHandler):
        polls = 0

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=PUBLIC, **kwargs)

        def reply(self, body, content_type="text/html", status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def do_GET(self):
            if self.path == "/setup.php?job=1":
                Handler.polls += 1
                if Handler.polls == 1:
                    self.reply('{"ok":false}', "application/json", 503)
                    return
                job = {
                    "status": "awaiting_authorization",
                    "message": "Aguardando autorização.",
                    "code": "TEST-SETUP",
                    "url": "https://auth.openai.com/codex/device",
                } if Handler.polls == 2 else {"status": "succeeded"}
                self.reply(json.dumps({"ok": True, "job": job}), "application/json")
            elif self.path == "/setup.php?form=1":
                self.reply(SETUP_PAGE % FORM)
            elif self.path == "/setup.php":
                result = '<div data-portal-message="success">Codex autenticado.</div>'
                self.reply(SETUP_PAGE % (result if Handler.polls >= 3 else JOB))
            else:
                super().do_GET()

        def do_POST(self):
            posted = self.rfile.read(int(self.headers["Content-Length"])).decode("ascii")
            action = parse_qs(posted).get("action")
            self.reply('<p id="posted-action">back</p>' if action == ["back"] else "Ação inválida.")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            run_browser_check(tmp_path, f"http://127.0.0.1:{server.server_port}", (), BROWSER_CHECK)
        finally:
            server.shutdown()
            thread.join()
