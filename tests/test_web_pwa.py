"""Exercita os recursos, o registro e o isolamento do cache da PWA do painel."""

from html import escape
import json
from pathlib import Path
import shutil
import ssl
from struct import unpack
import urllib.request

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, open_panel, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "/manifest.webmanifest"
WORKER = "/service-worker.js"
SHIKIGAMI = "Shikigami & Companhia"
ICONS = {
    "/assets/pwa-icon-180.png": 180,
    "/assets/pwa-icon-192.png?v=3": 192,
    "/assets/pwa-icon-512.png?v=3": 512,
    "/assets/pwa-icon-maskable-512.png?v=2": 512,
}


@pytest.fixture
def pwa_panel(tmp_path):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f"schema_version = 2\n[shikigami]\nidentity = {json.dumps(SHIKIGAMI, ensure_ascii=False)}\ninstalled = true\n",
        encoding="utf-8",
    )
    return php


@pytest.mark.parametrize("https", [False, True], ids=["loopback", "https"])
def test_pwa_resources_are_served_before_login(pwa_panel, tmp_path, monkeypatch, https):
    server_context = None
    if https:
        certificate, private_key = tls_certificate(tmp_path)
        server_context = start._tls_context(certificate, private_key)
        client_context = ssl.create_default_context(cafile=str(certificate))
        browser, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    else:
        browser, _ = new_browser()

    with panel(pwa_panel, tmp_path, monkeypatch, tls_context=server_context) as (url, _):
        status, headers, body = open_panel(browser, url, MANIFEST)
        assert status == 200
        assert headers.get_content_type() == "application/manifest+json"
        assert headers.get("Set-Cookie") is None
        manifest = json.loads(body)
        assert manifest["name"] == manifest["short_name"] == SHIKIGAMI
        assert manifest["lang"] == "pt-BR"
        assert manifest["id"] == manifest["start_url"] == manifest["scope"] == "/"
        assert manifest["display"] == "standalone"
        assert manifest["background_color"] == manifest["theme_color"] == "#0b101c"
        assert {icon["src"]: (icon["sizes"], icon.get("purpose", "any"), icon["type"]) for icon in manifest["icons"]} == {
            "/assets/pwa-icon-192.png?v=3": ("192x192", "any", "image/png"),
            "/assets/pwa-icon-512.png?v=3": ("512x512", "any", "image/png"),
            "/assets/pwa-icon-maskable-512.png?v=2": ("512x512", "maskable", "image/png"),
        }

        status, headers, _ = open_panel(browser, url, WORKER)
        assert status == 200
        assert headers.get_content_type() in {"application/javascript", "text/javascript"}
        assert headers.get("Cache-Control") in {"no-cache", "no-store"}
        assert headers.get("Set-Cookie") is None
        assert open_panel(browser, url, WORKER, {})[0] == 405
        status, headers, offline = open_panel(browser, url, "/offline.html")
        assert status == 200 and headers.get_content_type() == "text/html"
        assert "Painel indisponível" in offline
        for path, size in ICONS.items():
            with browser.open(url + path, timeout=5) as response:
                png = response.read(24)
                assert response.status == 200 and response.headers.get_content_type() == "image/png"
                assert png[:8] == b"\x89PNG\r\n\x1a\n" and unpack(">II", png[16:24]) == (size, size)

        status, headers, login = open_panel(browser, url)
        assert status == 401
        authenticated = sign_in(browser, url)
        assert {"manifest-src 'self'", "worker-src 'self'"} <= set(
            directive.strip() for directive in headers["Content-Security-Policy"].split(";")
        )
        for document in (login, authenticated, offline):
            assert f"<title>{escape(SHIKIGAMI)}</title>" in document
        for document in (login, authenticated):
            assert '<meta name="color-scheme" content="dark">' in document
            assert '<meta name="theme-color" content="#0b101c">' in document
            assert 'rel="manifest" href="/manifest.webmanifest"' in document
            assert 'rel="icon" type="image/png" sizes="192x192" href="/assets/pwa-icon-192.png?v=3"' in document
            assert 'rel="apple-touch-icon"' in document and 'href="/assets/pwa-icon-180.png"' in document
            assert 'src="/assets/pwa.js"' in document
            assert 'data-pwa-install' in document


PWA_CHECK = r"""
    await command('Page.enable');
    await command('Network.enable');
    await command('Page.navigate', {url: base + '/'});
    await waitFor(`navigator.serviceWorker?.controller?.scriptURL === '${base}/service-worker.js'`,
                  'O service worker do painel não assumiu a página.');
    const expectedScope = await evaluate('navigator.serviceWorker.ready.then(registration => registration.scope)');
    if (expectedScope !== base + '/') throw Error('O service worker não cobre a raiz do painel.');
    const {url, errors} = await command('Page.getAppManifest');
    if (url !== base + '/manifest.webmanifest' || errors.length) throw Error(JSON.stringify({url, errors}));
    const installability = await command('Page.getInstallabilityErrors');
    if (installability.installabilityErrors.length) throw Error(JSON.stringify(installability));

    await evaluate(`(async () => {
        const manifest = await fetch('/manifest.webmanifest').then(response => response.json());
        for (const {src, purpose} of manifest.icons) {
            const bitmap = await createImageBitmap(await fetch(src).then(response => response.blob()));
            const {width, height} = bitmap;
            const canvas = new OffscreenCanvas(width, height).getContext('2d');
            canvas.drawImage(bitmap, 0, 0);
            for (const x of [0, width - 1]) {
                for (const y of [0, height - 1]) {
                    const rgba = canvas.getImageData(x, y, 1, 1).data;
                    const valid = purpose === 'maskable' ? rgba.join() === '11,16,28,255' : rgba[3] === 0;
                    if (!valid) throw Error('Fundo do ícone fora do padrão: ' + src);
                }
            }
        }
    })()`);

    const promptUsed = await evaluate(`(async () => {
        let prompted = false;
        const event = new Event('beforeinstallprompt', {cancelable: true});
        event.userChoice = Promise.resolve({outcome: 'accepted'});
        event.prompt = () => {
            prompted = true;
            return event.userChoice;
        };
        window.dispatchEvent(event);
        const button = document.querySelector('[data-pwa-install]');
        if (!event.defaultPrevented || button.hidden) return false;
        button.click();
        await event.userChoice;
        window.dispatchEvent(new Event('appinstalled'));
        return prompted && button.hidden;
    })()`);
    if (!promptUsed) throw Error('O botão não acionou o prompt de instalação.');

    const shikigami = __SHIKIGAMI_NAME__;
    await evaluate(`document.querySelector('.section-link[href="?section=conversas"]').click()`);
    await waitFor(`location.search === '?section=conversas' && Boolean(document.querySelector('.admin-logout'))
        && document.title === ${JSON.stringify(shikigami)}`, 'A navegação perdeu a sessão ou alterou o título.');
    await evaluate('fetch("/api/conversations").then(response => response.arrayBuffer())');
    const cached = await evaluate(`(async () => {
        const keys = await caches.keys();
        return (await Promise.all(keys.map(async key => (await caches.open(key)).keys())))
            .flat().map(request => new URL(request.url).pathname);
    })()`);
    if (JSON.stringify(cached) !== '["/offline.html"]') throw Error('Cache inesperado: ' + JSON.stringify(cached));

    const offlineUrl = base + '/?section=visao-geral';
    let offlineResponse;
    socket.addEventListener('message', ({data}) => {
        const {method, params} = JSON.parse(data);
        if (method === 'Network.responseReceived' && params.type === 'Document' && params.response.url === offlineUrl) {
            offlineResponse = params.response;
        }
    });
    // A emulação de rede da aba não encerra conexões abertas pelo service worker.
    process.kill(__PHP_SERVER_PID__);
    await waitFor(`fetch('/.onmyoji-panel-ready', {cache: 'no-store'}).then(() => false, () => true)`,
                  'O servidor PHP de teste continuou acessível.');
    await command('Page.navigate', {url: offlineUrl});
    await waitFor(`document.querySelector('h1')?.textContent.trim() === 'Painel indisponível'
        && document.title === ${JSON.stringify(shikigami)}`,
                  'A abertura sem conexão não apresentou a página de indisponibilidade.');
    if (offlineResponse?.status !== 503 || !offlineResponse.fromServiceWorker) {
        throw Error('A página de indisponibilidade não recebeu HTTP 503 do service worker.');
    }
    if (await evaluate(`document.querySelector('main a')?.href`) !== offlineUrl) {
        throw Error('A ação para tentar novamente não preservou a rota.');
    }
    const apiRejected = await evaluate(`fetch('/api/conversations').then(() => false, () => true)`);
    if (!apiRejected) throw Error('Uma requisição da API recebeu resposta sem conexão.');
"""


def test_pwa_is_installable_and_only_caches_the_offline_page(pwa_panel, tmp_path, monkeypatch):
    browser, cookies = new_browser()
    with panel(pwa_panel, tmp_path, monkeypatch) as (url, server):
        sign_in(browser, url, server=server)
        script = PWA_CHECK.replace("__PHP_SERVER_PID__", str(server.pid)).replace("__SHIKIGAMI_NAME__", json.dumps(SHIKIGAMI))
        run_browser_check(tmp_path, url, cookies, script)
