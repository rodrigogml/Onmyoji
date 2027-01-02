"""Distribuição privada do APK pelo painel, inclusive na navegação parcial."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check
from webui import start


PAGE = "/?section=aplicativos"
DOWNLOAD = "/api/applications/android"
VERSION = "1.0.1"
SETUP_VERSION = "2027.01.01.3"
FILENAME = f"Onmyoji-{VERSION}.apk"


@pytest.fixture
def server(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    with panel(php, tmp_path, monkeypatch, proxied=True) as (url, process):
        yield url, process


def package(root):
    directory = root / "android-app/distribution"
    directory.mkdir(parents=True)
    apk = directory / FILENAME
    with zipfile.ZipFile(apk, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"synthetic")
        archive.writestr("classes.dex", b"test" * 524288)
    info = {"version": VERSION, "setupVersion": SETUP_VERSION, "file": FILENAME,
            "versionCode": 123, "bytes": apk.stat().st_size,
            "sha256": hashlib.sha256(apk.read_bytes()).hexdigest(), "certificateSha256": "a" * 64}
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps(info), encoding="utf-8")
    return apk, manifest, info


def test_private_download_and_portal_navigation(tmp_path, server, monkeypatch):
    url, process = server
    browser, _ = new_browser()
    apk, _, _ = package(tmp_path)
    assert open_panel(browser, url, PAGE)[0] == 401
    assert open_panel(browser, url, DOWNLOAD)[0] == 401
    sign_in(browser, url, server=process)
    status, _, html = open_panel(browser, url, PAGE)
    assert status == 200 and "Android 10 ou superior" in html and "Experimental" in html
    assert f'download="{FILENAME}"' in html and "Baixar APK" in html and DOWNLOAD in html
    assert f"Versão {VERSION}" in html and f"Base {SETUP_VERSION}" in html and "2,0 MiB" in html
    status, _, page = open_panel(browser, url, PAGE, headers={"Accept": "application/json"})
    assert status == 200 and DOWNLOAD in json.loads(page)["markup"]
    with browser.open(url + DOWNLOAD) as response:
        assert response.status == 200 and response.url == url + DOWNLOAD
        assert response.headers["Content-Type"] == "application/vnd.android.package-archive"
        assert response.headers["Content-Disposition"] == f'attachment; filename="{FILENAME}"'
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "no-store" in response.headers["Cache-Control"]
        assert int(response.headers["Content-Length"]) == apk.stat().st_size
        assert apk.read_bytes() == response.read()
    assert open_panel(browser, url, DOWNLOAD, {})[0] == 405
    for path in (DOWNLOAD + "?file=manifest.json", DOWNLOAD + "/" + FILENAME, DOWNLOAD + "?auth=sair",
                 "/android-app/distribution/" + FILENAME, "/api/applications/android.aab"):
        assert open_panel(browser, url, path)[0] == 404
    monkeypatch.setattr(start._ProxyHandler, "_request_headers", lambda self: ({"Host": "app.example"}, True))
    assert open_panel(browser, url, DOWNLOAD)[0] == 404


def test_invalid_stale_or_missing_apk_never_offered(tmp_path, server):
    url, process = server
    browser, _ = new_browser()
    sign_in(browser, url, server=process)

    def unavailable():
        status, _, html = open_panel(browser, url, PAGE)
        assert status == 200 and "APK indisponível" in html and DOWNLOAD not in html
        assert open_panel(browser, url, DOWNLOAD)[0] == 404

    unavailable()
    apk, manifest, info = package(tmp_path)
    source = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    source.parent.mkdir(parents=True)
    source.write_text(f'SETUP_VERSION = "{SETUP_VERSION}"\n', encoding="utf-8")
    assert DOWNLOAD in open_panel(browser, url, PAGE)[2]
    outside = apk.parent.parent / FILENAME
    shutil.copyfile(apk, outside)
    for changes in ({"setupVersion": "2027.01.01.2"}, {"setupVersion": None}, {"version": "1.0.2"},
                    {"file": "../" + FILENAME}, {"file": "..\\" + FILENAME}, {"file": str(outside)},
                    {"file": "Onmyoji.apk"}, {"file": "Onmyoji-1.0.2.apk"}, {"file": None},
                    {"bytes": info["bytes"] + 1}, {"sha256": "0" * 64}, {"certificateSha256": None},
                    {"versionCode": 0}, {"sha256": "x"}, {"version": "<img>"}):
        manifest.write_text(json.dumps(info | changes), encoding="utf-8")
        unavailable()
    for bad in ("01.0.1", "1.00.1", "1.0.01", "1.0", "1.0.1.0", "1.0.1-rc.1", "2027.01.01.3"):
        bad_file = f"Onmyoji-{bad}.apk"
        shutil.copyfile(apk, apk.with_name(bad_file))
        manifest.write_text(json.dumps(info | {"version": bad, "file": bad_file}), encoding="utf-8")
        unavailable()
    manifest.write_text("{", encoding="utf-8")
    unavailable()
    for content in (b"not an apk", b"PK\x03\x04" + b"\0" * 512):
        apk.write_bytes(content)
        manifest.write_text(json.dumps(info | {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}))
        unavailable()
    apk.unlink()
    unavailable()


def test_mobile_pwa_download_and_menu(tmp_path, server):
    url, process = server
    browser, cookies = new_browser()
    package(tmp_path)
    sign_in(browser, url, server=process)
    run_browser_check(tmp_path, url, cookies, r"""
        await command('Page.enable');
        await command('Emulation.setDeviceMetricsOverride', {width:390,height:844,mobile:true,deviceScaleFactor:1});
        await command('Page.navigate', {url: base + '/?section=visao-geral'});
        await waitFor("document.querySelector('[data-settings-toggle]:enabled')", "Menu ausente.");
        await evaluate("window.originalPanel = document.querySelector('[data-settings-shell]')");
        await evaluate("document.querySelector('[data-settings-toggle]').click()");
        await waitFor("document.querySelector('#settings-drawer[role=dialog]')", 'A gaveta não abriu.');
        await evaluate("document.querySelector('a[href=\"?section=aplicativos\"]').click()");
        await waitFor("document.querySelector('[data-portal-view=aplicativos] a[download]')", "Falha ao abrir Aplicativos.");
        if (!await evaluate("window.originalPanel === document.querySelector('[data-settings-shell]')"))
            throw Error("A navegação pelo menu recarregou o painel.");
        await evaluate("navigator.serviceWorker.ready.then(() => true)");
        await waitFor("navigator.serviceWorker.controller", "O service worker não assumiu a página.");
        if (!await evaluate("(async () => { const link = document.querySelector('[data-portal-view] a[download]'); " +
            "const rect = link.getBoundingClientRect(); const response = await fetch(link.href); " +
            "return rect.left >= 0 && rect.right <= innerWidth && rect.height >= 44 && !!link.querySelector('svg') " +
            "&& link.download === 'Onmyoji-1.0.1.apk' && new URL(link.href).pathname === '/api/applications/android' " +
            "&& response.headers.get('Content-Disposition') === 'attachment; filename=\"Onmyoji-1.0.1.apk\"' " +
            "&& response.ok && (await response.blob()).size > 2097152 && !await caches.match(link.href); })()"))
            throw Error("Tamanho, toque ou download privado do APK inválido.");
    """)
