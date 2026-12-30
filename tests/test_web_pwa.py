"""Exercita os recursos, o registro e o isolamento do cache da PWA do painel."""

from html import escape
import json
from pathlib import Path
import shutil
import ssl
from struct import pack, unpack
import subprocess
import urllib.request
import zlib

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, open_panel, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "/manifest.webmanifest"
WORKER = "/service-worker.js"
SHIKIGAMI = "Shikigami & Companhia"
SKIN_NAME = "Marca & Companhia"
SKIN = f"""schema_version = 1

[brand]
display_name = {json.dumps(SKIN_NAME)}
logo = "logos/logo.png"

[palette]
background = "#101920"
primary = "#85D7FF"

[pwa]
theme_color = "#253647"
background_color = "#203040"
icon_background = "#345678"
icon = "logos/icon.png"
splash = "logos/splash.png"
"""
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


def skin_assets(root, php):
    check = subprocess.run([php, "-r", "exit(function_exists('imagecreatefrompng') ? 0 : 1);"], check=False)
    if check.returncode:
        pytest.skip("GD não disponível no PHP CLI.")

    def chunk(name, body):
        return pack(">I", len(body)) + name + body + pack(">I", zlib.crc32(name + body))

    logos = root / "configs/web-ui/logos"
    logos.mkdir()
    for name, color in {"logo": (205, 49, 35), "icon": (37, 151, 53), "splash": (46, 110, 191)}.items():
        rows = (b"\x00" + bytes(color) * 16) * 16
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0))
        png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
        (logos / f"{name}.png").write_bytes(png)
    return logos.parent / "appearance.toml"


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
        assert headers.get("CDN-Cache-Control") == "no-store"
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
        assert headers.get("CDN-Cache-Control") == "no-store"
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
            assert 'src="/assets/pwa.js?v=' in document and 'data-pwa-worker="/service-worker.js?v=' in document
            assert 'data-pwa-install' in document


def test_skin_revises_public_pwa_resources_without_changing_installation(pwa_panel, tmp_path, monkeypatch):
    appearance = skin_assets(tmp_path, pwa_panel)
    certificate, key = tls_certificate(tmp_path)
    context = start._tls_context(certificate, key)
    client = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=client))
    with panel(pwa_panel, tmp_path, monkeypatch, tls_context=context) as (url, _):
        original = json.loads(open_panel(browser, url, MANIFEST)[2])
        _, default_headers, _ = open_panel(browser, url, "/offline.html")

        appearance.write_text(SKIN, encoding="utf-8")
        status, headers, body = open_panel(browser, url, MANIFEST)
        assert status == 200 and headers.get("Set-Cookie") is None
        manifest = json.loads(body)
        assert manifest["name"] == manifest["short_name"] == SKIN_NAME
        assert manifest["theme_color"] == "#253647"
        assert manifest["background_color"] == "#203040"
        assert all(manifest[field] == original[field] for field in ("id", "start_url", "scope", "display"))
        assert {icon["purpose"] for icon in manifest["icons"]} == {"any", "maskable"}
        for icon in manifest["icons"]:
            size = int(icon["sizes"].split("x")[0])
            assert "?v=skin-1-" in icon["src"]
            with browser.open(url + icon["src"], timeout=5) as response:
                assert response.headers.get_content_type() == "image/png"
                assert unpack(">II", response.read(24)[16:24]) == (size, size)

        status, _, login = open_panel(browser, url)
        assert status == 401
        assert 'name="theme-color" content="#253647"' in login
        assert '/assets/pwa-icon-192.png?v=skin-1-' in login
        assert '/assets/pwa-icon-180.png?v=skin-1-' in login
        assert 'rel="apple-touch-startup-image"' in login
        with browser.open(url + "/assets/pwa-startup.png?device=0&orientation=portrait", timeout=5) as response:
            assert response.headers.get_content_type() == "image/png"
            assert unpack(">II", response.read(24)[16:24]) == (750, 1334)
        assert open_panel(browser, url, "/assets/pwa-startup.png?device[]=0&orientation=portrait")[0] == 404

        status, headers, offline = open_panel(browser, url, "/offline.html")
        assert status == 200 and headers.get("Set-Cookie") is None
        revision = headers["X-Onmyoji-Offline-Revision"]
        assert revision != default_headers["X-Onmyoji-Offline-Revision"]
        assert f"<title>{escape(SKIN_NAME)}</title>" in offline
        assert 'src="data:image/png;base64,' in offline
        assert "background: #101920;" in offline
        assert revision in open_panel(browser, url, WORKER)[2]

        appearance.unlink()
        assert json.loads(open_panel(browser, url, MANIFEST)[2]) == original


PWA_CHECK = r"""
    await command('Page.enable');
    await command('Network.enable');
    await command('Page.navigate', {url: base + '/'});
    await waitFor(`navigator.serviceWorker?.controller?.scriptURL.startsWith('${base}/service-worker.js?v=')`,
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
    await command('Page.reload', {ignoreCache: false});
    await waitFor(`(async () => {
        const stylesheet = document.querySelector('link[href^="assets/app.css?v="]');
        return stylesheet && Boolean(await caches.match(stylesheet.href));
    })()`, 'O CSS versionado ficou fora do cache da PWA.');
    const cached = await evaluate(`(async () => {
        const keys = await caches.keys();
        return (await Promise.all(keys.map(async key => (await caches.open(key)).keys())))
            .flat().map(request => new URL(request.url)).map(url => url.pathname + url.search);
    })()`);
    if (!cached.includes('/offline.html') || cached.some(url => url !== '/offline.html' && !url.startsWith('/assets/'))) {
        throw Error('Cache inesperado: ' + JSON.stringify(cached));
    }

    let expectedOfflineName = shikigami;
    if (__SKIN_FILE__) {
        const fs = await import('node:fs/promises');
        await fs.writeFile(__SKIN_FILE__, __SKIN_TOML__, 'utf8');
        expectedOfflineName = __SKIN_NAME__;
        await command('Page.navigate', {url: base + '/'});
        await waitFor(`(async () => {
            const keys = await caches.keys();
            const page = await caches.match('/offline.html');
            return keys.filter(key => key.startsWith('onmyoji-pwa-offline-')).length === 1
                && (await page?.text())?.includes('background: #101920;');
        })()`, 'O worker manteve a revisão antiga da página offline.');
        await waitFor(`(async () => {
            const css = document.querySelector('link[href^="/assets/brand/"][href$=".css"]');
            const logo = document.querySelector('.brand img[src^="/assets/brand/"]');
            return css && logo && Boolean(await caches.match(css.href)) && Boolean(await caches.match(logo.src));
        })()`, 'O tema ou o logo publicados ficaram fora do cache local.');
        await evaluate(`(async () => {
            const readImage = async (path) => {
                const bitmap = await createImageBitmap(await fetch(path).then(response => response.blob()));
                const context = new OffscreenCanvas(bitmap.width, bitmap.height).getContext('2d');
                context.drawImage(bitmap, 0, 0);
                return [
                    context.getImageData(0, 0, 1, 1).data.join(),
                    context.getImageData(bitmap.width >> 1, bitmap.height >> 1, 1, 1).data.join(),
                ];
            };
            const {icons} = await fetch('/manifest.webmanifest').then(response => response.json());
            const any = await readImage(icons.find(icon => icon.purpose === 'any').src);
            const mask = await readImage(icons.find(icon => icon.purpose === 'maskable').src);
            const startup = await readImage('/assets/pwa-startup.png?device=0&orientation=portrait');
            if (any.join('|') !== '0,0,0,0|37,151,53,255') throw Error('Ícone comum não respeitou arte e transparência.');
            if (mask.join('|') !== '52,86,120,255|37,151,53,255') throw Error('Ícone adaptável não respeitou arte e fundo.');
            if (startup.join('|') !== '32,48,64,255|46,110,191,255') throw Error('Abertura não usou arte e fundo próprios.');
        })()`);
    }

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
    await waitFor(`fetch('/service-worker.js', {cache: 'no-store'}).then(response => response.status === 502)`,
                  'O servidor PHP de teste continuou acessível.');
    const apiError = await evaluate(`fetch('/api/conversations').then(response => response.json())`);
    if (apiError.error?.code !== 'panel_unavailable') throw Error('A página offline substituiu a resposta da API.');
    await command('Page.navigate', {url: offlineUrl});
    await waitFor(`document.querySelector('h1')?.textContent.trim() === 'Painel indisponível'
        && document.title === ${JSON.stringify(expectedOfflineName)}`,
                  'A abertura sem conexão não apresentou a página de indisponibilidade.');
    if (offlineResponse?.status !== 503 || !offlineResponse.fromServiceWorker) {
        throw Error('A página de indisponibilidade não recebeu HTTP 503 do service worker.');
    }
    if (await evaluate(`document.querySelector('main a')?.href`) !== offlineUrl) {
        throw Error('A ação para tentar novamente não preservou a rota.');
    }
"""


@pytest.mark.parametrize("customize", [False, True], ids=["default", "skin-updated"])
def test_pwa_is_installable_and_caches_only_offline_and_versioned_assets(pwa_panel, tmp_path, monkeypatch, customize):
    appearance = str(skin_assets(tmp_path, pwa_panel)) if customize else None
    browser, cookies = new_browser()
    with panel(pwa_panel, tmp_path, monkeypatch, proxied=True) as (url, server):
        sign_in(browser, url, server=server)
        substitutions = {
            "__PHP_SERVER_PID__": str(server.pid), "__SHIKIGAMI_NAME__": json.dumps(SHIKIGAMI),
            "__SKIN_FILE__": json.dumps(appearance), "__SKIN_TOML__": json.dumps(SKIN), "__SKIN_NAME__": json.dumps(SKIN_NAME),
        }
        script = PWA_CHECK
        for marker, value in substitutions.items():
            script = script.replace(marker, value)
        run_browser_check(tmp_path, url, cookies, script)
