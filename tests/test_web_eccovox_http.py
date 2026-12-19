"""Exercita as três abas EccoVox com PHP, Chromium e um runtime local simulado."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sys
from threading import Thread

import pytest

from onmyoji_daemon.execution_gateway.media_policy import read_policy
from onmyoji_daemon.mcp.configuration import McpConfiguration
from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


class VoiceRuntime(BaseHTTPRequestHandler):
    def do_GET(self):
        payloads = {
            "/v1/health": {"status": "ok", "version": "1.2.3"},
            "/v1/capabilities": {"capabilities": {
                "stt": {"status": "ready"},
                "tts": {"status": "ready", "voices": [{"id": "audio-1", "label": "Voz de teste"}],
                        "languages": [{"id": "pt-BR", "label": "Português"}]},
            }},
        }
        if self.path not in payloads:
            self.send_error(404)
            return
        body = json.dumps(payloads[self.path]).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture
def voice_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    checkout = Path(__file__).resolve().parents[1]
    root = tmp_path / "instance"
    work = tmp_path / "work"
    work.mkdir()
    shutil.copytree(checkout / "webui", root / "webui")
    shutil.copytree(checkout / "onmyoji-daemon/src", root / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, root)
    (root / "configs/daemon").mkdir(exist_ok=True)
    (root / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    (root / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[codex]\nproject_directory = {json.dumps(work.as_posix())}\n'
        f'[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n', encoding="utf-8",
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), VoiceRuntime) as runtime:
        worker = Thread(target=runtime.serve_forever, daemon=True)
        worker.start()
        try:
            config = McpConfiguration(root)
            data = config.eccovox()
            directory = work / "media"
            directory.mkdir()
            data["profiles"]["voz"] = {
                "enabled": False, "description": "Perfil para transcrição e síntese de áudio",
                "base_url": f"http://127.0.0.1:{runtime.server_port}",
                "readable_roots": [str(directory)], "writable_roots": [str(directory)],
            }
            config.save_eccovox(data)
            with panel(php, root, monkeypatch) as (base, server):
                browser, cookies = new_browser()
                sign_in(browser, base, server=server)
                status, _, body = open_panel(browser, base, "/?menu=settings&section=eccovox")
                assert status == 200 and 'id="eccovox-limits"' in body, body.split('data-portal-view="eccovox"')[-1][:6500]
                status, _, reply = open_panel(browser, base, "/?section=eccovox&tab=mcp", {
                    "action": "eccovox:capabilities", "csrf": csrf_from(body), "revision": "",
                    "base_url": data["profiles"]["voz"]["base_url"],
                }, headers={"Accept": "application/json"})
                assert status == 200 and json.loads(reply)["eccovoxCapabilities"]["voices"][0]["value"] == "audio-1", reply
                yield base, cookies, config, work
        finally:
            runtime.shutdown()
            worker.join()


def test_eccovox_tabs_link_channels_and_keep_responsive_actions(voice_panel, tmp_path):
    base, cookies, config, work = voice_panel
    run_browser_check(tmp_path, base, cookies, r"""
    const run = (fn, ...args) => evaluate('(' + fn.toString() + ')(' + args.map(value => JSON.stringify(value)).join(', ') + ')');
    await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 980, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?menu=settings&section=eccovox'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#eccovox-limits')", 'Integração indisponível.');
    const before = await evaluate("document.querySelector('#eccovox-limits input[name=revision]').value");
    await run(() => {
        const form = document.querySelector('#eccovox-limits form');
        form.elements.request_timeout_seconds.value = '45';
        form.requestSubmit();
    });
    await waitFor("document.querySelector('#eccovox-limits input[name=revision]')?.value !== " + JSON.stringify(before),
        'Os limites compartilhados precisam ser salvos.');
    await run(() => {
        const menu = document.querySelector('a[href="?section=eccovox"]');
        if (menu.closest('.navigation-group').querySelector('p').textContent !== 'MCP: Integrações') {
            throw new Error('O EccoVox precisa estar no menu de integrações.');
        }
        const integration = document.querySelector('#eccovox-tab-integracao');
        integration.focus();
        integration.dispatchEvent(new KeyboardEvent('keydown', {key: 'End', bubbles: true}));
        if (document.activeElement.id !== 'eccovox-tab-mcp') throw new Error('A navegação por teclado precisa alcançar a aba MCP.');
        document.activeElement.click();
    });
    await waitFor("!document.querySelector('#eccovox-panel-mcp').hidden", 'A aba MCP não abriu.');
    for (const [width, stacked] of [[320, true], [768, true], [1440, false]]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 980, deviceScaleFactor: 1, mobile: width <= 768});
        await run((width, stacked) => {
            const row = document.querySelector('#eccovox-profile-voz');
            const content = row.querySelector('th').getBoundingClientRect();
            const actions = row.querySelector('td').getBoundingClientRect();
            const group = row.querySelector('.catalog-row-actions').getBoundingClientRect();
            const last = row.querySelector('.catalog-row-actions > button:last-child').getBoundingClientRect();
            if ((actions.top >= content.bottom) !== stacked || Math.abs(group.right - last.right) > 1
                || row.getBoundingClientRect().right > innerWidth) {
                throw new Error('Ações desalinhadas em ' + width + ' px.');
            }
        }, width, stacked);
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 860, deviceScaleFactor: 1, mobile: true});
    await run(() => document.querySelector('#eccovox-profile-voz [data-portal-show-dialog]').click());
    await waitFor("document.querySelector('#eccovox-editor-voz:modal')", 'Editor de perfil indisponível.');
    await run(() => {
        const dialog = document.querySelector('#eccovox-editor-voz');
        if (dialog.getBoundingClientRect().right > innerWidth) throw new Error('Editor maior que a tela.');
        dialog.querySelector('[data-eccovox-capabilities]').click();
    });
    await waitFor("document.querySelector('#eccovox-editor-voz [data-eccovox-capability-status]').textContent.length > 0", 'A consulta precisa informar o estado.');
    await waitFor("!document.querySelector('#eccovox-editor-voz [data-eccovox-capabilities]').disabled", 'A consulta ao runtime precisa terminar.');
    await run(() => {
        const dialog = document.querySelector('#eccovox-editor-voz');
        if (!dialog.querySelector('option[value="audio-1"]')) {
            throw new Error(dialog.querySelector('[data-eccovox-capability-status]').textContent);
        }
    });
    await run(() => {
        const form = document.querySelector('#eccovox-editor-voz form');
        form.elements.voice.value = 'audio-1';
        form.elements.language.value = 'pt-BR';
        form.requestSubmit();
    });
    await waitFor("!document.querySelector('#eccovox-editor-voz:modal') && document.querySelector('#eccovox-editor-voz select[name=voice]').value === 'audio-1'", 'A voz padrão precisa ser salva.');
    await run(() => document.querySelector('#eccovox-active-voz').click());
    await waitFor("document.querySelector('#eccovox-active-voz')?.getAttribute('aria-checked') === 'true'", 'O teste precisa ativar o perfil.');
    await run(() => document.querySelector('#eccovox-tab-gateway').click());
    await run(() => {
        const form = document.querySelector('#eccovox-channel form');
        const profile = form.elements.namedItem('fields[voice_profile]');
        profile.value = 'voz';
        profile.dispatchEvent(new Event('input', {bubbles: true}));
        const confirm = form.elements.confirm_staging;
        if (!confirm.required || confirm.closest('label').hidden || !confirm.closest('label').textContent.includes('leitura')) {
            throw new Error('A seleção precisa mostrar a autorização do staging.');
        }
        confirm.checked = true;
        form.requestSubmit();
    });
    await waitFor("document.querySelector('#eccovox-channel form').elements.namedItem('fields[voice_profile]').value === 'voz' && document.querySelector('#eccovox-channel form').elements.confirm_staging.disabled", 'Vínculo Web não foi publicado.');
    await run(() => document.querySelector('.eccovox-channels a[href$="channel=telegram"]').click());
    await waitFor("document.querySelector('#eccovox-channel-title')?.textContent.includes('Telegram')", 'Canal Telegram indisponível.');
    await run(() => history.back());
    await waitFor("document.querySelector('#eccovox-channel-title')?.textContent.includes('Web')", 'O botão Voltar precisa restaurar o canal Web.');
    """)
    profile = config.eccovox()["profiles"]["voz"]
    assert config.eccovox()["defaults"]["request_timeout_seconds"] == 45
    assert profile["voice"] == "audio-1" and profile["language"] == "pt-BR"
    assert profile["readable_roots"] == [str(work / "media"), str(work / ".onmyoji/web/staging")]
    assert profile["writable_roots"] == [str(work / "media")]
    assert read_policy(config.root)["web_audio"]["voice_profile"] == "voz"
    assert "telegram_audio" not in read_policy(config.root)
