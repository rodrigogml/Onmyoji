"""Exercita a edição da aparência com sessões independentes e PHP real."""

from html import unescape
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import random
import re
import shutil
import ssl
import subprocess
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, Request
from uuid import uuid4

from PIL import Image
import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


ROOT = Path(__file__).resolve().parents[1]
SKIN = "/?section=skin"
LOGO = "/?asset=logo"
MENU_LOGO = "/?asset=menu-logo"
STYLES = "/?asset=skin-css"


@pytest.fixture
def skin_panel(tmp_path):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    logo = tmp_path / "etc/ID Visual/logo_small.png"
    logo.parent.mkdir(parents=True)
    Image.new("RGB", (16, 16), (240, 200, 90)).save(logo)
    return php, tmp_path / "configs/web-ui/appearance.toml", logo.read_bytes()


def skin_field(page, name):
    field = re.search(rf'<input type="hidden" name="{re.escape(name)}" value="([^"]*)"', page)
    assert field is not None
    return field.group(1)


def get_bytes(browser, url, path):
    try:
        response = browser.open(url + path, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.headers, response.read()


def submit_skin(browser, url, fields, files):
    boundary = uuid4().hex
    body = bytearray()
    for key, value in fields.items():
        body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    for key, contents in files.items():
        body.extend(
            (f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="amostra.png"\r\n'
             'Content-Type: image/png\r\n\r\n').encode()
        )
        body.extend(contents)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    request = Request(url + SKIN, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        response = browser.open(request, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.read().decode("utf-8")


def test_preview_upload_save_and_restore_use_distinct_revisions_and_sessions(skin_panel, tmp_path, monkeypatch):
    php, config, default_logo = skin_panel
    if subprocess.run([php, "-r", "exit(extension_loaded('gd') ? 0 : 1);"], check=False).returncode:
        pytest.skip("GD não disponível no PHP CLI.")
    certificate, key = tls_certificate(tmp_path)
    trust = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(HTTPSHandler(context=trust))
    other_browser, _ = new_browser(HTTPSHandler(context=trust))
    guest, _ = new_browser(HTTPSHandler(context=trust))

    # O corpo com cinco imagens passa pelo limite específico da Skin no proxy HTTPS.
    size = (512, 512)
    upload = BytesIO()
    Image.frombytes("RGB", size, random.Random(2606).randbytes(size[0] * size[1] * 3)).save(upload, format="PNG")
    image = upload.getvalue()
    assert 512 * 1024 < len(image) < 1024 * 1024
    assets = dict.fromkeys(("logo", "menuLogo", "background", "icon", "splash"), image)

    with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        other_csrf = csrf_from(sign_in(other_browser, url))
        status, _, page = open_panel(browser, url, SKIN)
        assert status == 200 and 'data-portal-view="skin"' in page and 'aria-label="Configurações"' in page
        original_revision = skin_field(page, "revision")

        changes = {
            "csrf": csrf,
            "revision": original_revision,
            "brand[display_name]": "Minha marca & Companhia",
            "palette[primary]": "#80DFFF",
            "palette[border]": "#536476",
            "background[pattern]": "image",
        }
        status, preview = submit_skin(browser, url, changes | {"action": "skin:preview"}, assets)
        assert status == 200 and "<h2 id=\"skin-preview-title\">Prévia da Skin</h2>" in preview
        assert '.skin-preview {' in preview and "--primary: #80dfff;" in preview
        assert "Minha marca &amp; Companhia" in preview
        assert not config.exists()
        assert b"--primary: #f5cf74;" in get_bytes(browser, url, STYLES)[2]
        assert get_bytes(guest, url, LOGO)[2] == default_logo

        preview_id = skin_field(preview, "preview_id")
        assert preview_id
        preview_logo = f"/?skin-preview={preview_id}&image=logo"
        status, headers, logo = get_bytes(browser, url, preview_logo)
        assert status == 200 and headers.get_content_type() == "image/png"
        with Image.open(BytesIO(logo)) as normalized:
            assert normalized.size == size and normalized.format == "PNG"
        assert get_bytes(other_browser, url, preview_logo)[0] == 404
        assert get_bytes(guest, url, preview_logo)[0] == 401

        status, _, saved = open_panel(browser, url, SKIN, changes | {"action": "skin:save", "preview_id": preview_id})
        assert status == 200 and "Skin salva." in saved
        assert "<title>Minha marca &amp; Companhia</title>" in saved
        assert skin_field(saved, "revision") != original_revision
        assert get_bytes(guest, url, LOGO)[2] == logo
        assert get_bytes(browser, url, preview_logo)[0] == 404
        styles = get_bytes(guest, url, STYLES)[2]
        assert b"--primary: #80dfff;" in styles and b"--border: #536476;" in styles
        assert b"asset=skin-background" in styles
        assert get_bytes(guest, url, "/?asset=skin-background")[1].get_content_type() == "image/png"

        contents = config.read_bytes()
        stale = {"csrf": other_csrf, "action": "skin:save", "revision": original_revision, "palette[primary]": "#ffb7c5"}
        status, _, stale_page = open_panel(other_browser, url, SKIN, stale)
        assert status in (409, 422) and "A Skin foi alterada em outro acesso." in stale_page
        assert config.read_bytes() == contents

        revision = skin_field(saved, "revision")
        status, _, restored = open_panel(browser, url, SKIN, {"csrf": csrf, "revision": revision, "action": "skin:restore"})
        assert status == 200 and 'name="reset_all" value="1"' in restored
        assert config.read_bytes() == contents
        assert get_bytes(guest, url, LOGO)[2] == logo

        status, _, _ = open_panel(browser, url, SKIN, {"csrf": csrf, "revision": revision, "action": "skin:save", "reset_all": "1"})
        assert status == 200 and b"--primary: #f5cf74;" in get_bytes(guest, url, STYLES)[2]
        assert get_bytes(guest, url, LOGO)[2] == default_logo


def test_skin_validates_request_and_preserves_existing_configuration(skin_panel, tmp_path, monkeypatch):
    php, config, _ = skin_panel
    browser, _ = new_browser()
    guest, _ = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        config.write_text('schema_version = 1\n[palette]\nbackground = "#181216"\n', encoding="utf-8")
        original = config.read_bytes()
        status, _, page = open_panel(browser, url, SKIN)
        assert status == 200
        fields = {"csrf": csrf, "revision": skin_field(page, "revision"), "action": "skin:save"}

        assert open_panel(guest, url, SKIN, fields)[0] == 401
        assert open_panel(browser, url, SKIN, fields | {"csrf": "inválido"})[0] == 403
        status, _, error = open_panel(browser, url, SKIN, fields | {"palette[text]": "#181216"})
        assert status == 422 and 'id="skin-error-text"' in error and "Aumente o contraste" in error
        status, error = submit_skin(browser, url, fields, {"logo": b'arquivo que nao e uma imagem'})
        assert status == 422 and 'id="skin-error-logo_image"' in error
        assert config.read_bytes() == original
        assert b"--background: #181216;" in get_bytes(guest, url, STYLES)[2]

        config.write_text('schema_version = 99\n[palette]\nbackground = "#181216"\n', encoding="utf-8")
        status, _, fallback = open_panel(browser, url, SKIN)
        assert status == 200 and "A versão da configuração de Skin não é reconhecida." in fallback
        assert b"--background: #0b101c;" in get_bytes(guest, url, STYLES)[2]
        assert config.read_text(encoding="utf-8").startswith("schema_version = 99")


def test_menu_logo_preserves_portal_logo_and_pwa_resources(skin_panel, tmp_path, monkeypatch):
    php, config, default_logo = skin_panel
    if subprocess.run([php, "-r", "exit(extension_loaded('gd') ? 0 : 1);"], check=False).returncode:
        pytest.skip("GD não disponível no PHP CLI.")
    browser, _ = new_browser()
    guest, _ = new_browser()

    logo_upload = BytesIO()
    Image.new("RGB", (16, 16), (250, 234, 217)).save(logo_upload, format="PNG")
    menu_upload = BytesIO()
    menu_image = Image.new("RGBA", (16, 16))
    menu_image.paste((248, 54, 56, 255), (4, 4, 12, 12))
    menu_image.save(menu_upload, format="PNG")

    def logo_src(page, element):
        image = re.search(rf'{element}\s*<img\b[^>]*\bsrc="([^"]+)"', page)
        assert image is not None
        return unescape(image.group(1))

    def resource(path):
        status, headers, body = get_bytes(guest, url, path)
        assert status == 200
        return headers, body

    def pwa_resources():
        status, _, login = open_panel(guest, url)
        assert status == 401
        head_links = re.findall(r'<link rel="(?:icon|apple-touch-icon|apple-touch-startup-image)"[^>]*>', login)
        assert head_links
        hrefs = [unescape(re.search(r'\bhref="([^"]+)"', link).group(1)) for link in head_links]
        icons = [href for href in hrefs if "/pwa-icon-" in href]
        splash = next(href for href in hrefs if "/pwa-startup.png" in href)
        _, manifest = resource("/manifest.webmanifest")
        icons.extend(icon["src"] for icon in json.loads(manifest)["icons"])
        offline_headers, offline = resource("/offline.html")
        assert offline_headers["X-Onmyoji-Offline-Revision"]
        return (
            head_links, manifest, [resource(path)[1] for path in dict.fromkeys([*icons, splash])],
            offline_headers["X-Onmyoji-Offline-Revision"], offline, resource("/service-worker.js")[1],
        )

    topbar = r'<button class="brand settings-toggle"[^>]*>'
    with panel(php, tmp_path, monkeypatch) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        status, _, initial = open_panel(browser, url, SKIN)
        assert status == 200 and resource(logo_src(initial, topbar))[1] == default_logo

        base = {"csrf": csrf, "brand[display_name]": "Minha marca"}
        fields = base | {"revision": skin_field(initial, "revision")}
        status, ordinary_skin = submit_skin(
            browser, url, fields | {"action": "skin:save"},
            {"logo": logo_upload.getvalue(), "splash": logo_upload.getvalue()},
        )
        assert status == 200
        ordinary_topbar = logo_src(ordinary_skin, topbar)
        ordinary_logo = resource(LOGO)[1]
        assert resource(ordinary_topbar)[1] == resource(MENU_LOGO)[1] == ordinary_logo
        ordinary_pwa = pwa_resources()

        fields = base | {"revision": skin_field(ordinary_skin, "revision")}
        status, preview = submit_skin(
            browser, url, fields | {"action": "skin:preview"}, {"menuLogo": menu_upload.getvalue()},
        )
        assert status == 200 and logo_src(preview, topbar) == ordinary_topbar
        preview_id = skin_field(preview, "preview_id")
        preview_path = f"/?skin-preview={preview_id}&image=menuLogo"
        assert f'src="{preview_path.replace("&", "&amp;")}"' in preview
        assert get_bytes(guest, url, preview_path)[0] == 401

        status, _, saved = open_panel(browser, url, SKIN, fields | {"action": "skin:save", "preview_id": preview_id})
        assert status == 200 and "Skin salva." in saved
        menu_path = logo_src(saved, topbar)
        assert menu_path != ordinary_topbar
        menu_headers, menu_png = resource(menu_path)
        assert menu_path == f"/assets/brand/{sha256(menu_png).hexdigest()}.png"
        assert "immutable" in menu_headers["Cache-Control"]
        assert resource(ordinary_topbar)[1] == ordinary_logo
        with Image.open(BytesIO(menu_png)) as published:
            assert published.getpixel((0, 0))[3] == 0
            assert published.getpixel((8, 8)) == (248, 54, 56, 255)
        assert "menu_logo =" in config.read_text(encoding="utf-8")
        assert resource(LOGO)[1] == ordinary_logo
        assert pwa_resources() == ordinary_pwa

        status, _, removed = open_panel(browser, url, SKIN, base | {
            "revision": skin_field(saved, "revision"), "action": "skin:save", "remove[menuLogo]": "1",
        })
        assert status == 200 and logo_src(removed, topbar) == ordinary_topbar
        assert resource(MENU_LOGO)[1] == ordinary_logo
        assert "menu_logo =" not in config.read_text(encoding="utf-8")
        assert pwa_resources() == ordinary_pwa

        def login_logo_src():
            status, _, login = open_panel(guest, url)
            assert status == 401
            body = login.split("<body>", 1)[1]
            assert "Minha marca" not in body
            assert body.index('class="admin-login-logo"') < body.index('class="panel admin-login-panel"')
            return logo_src(body, r'<div class="admin-login-layout">')

        default_login = login_logo_src()
        assert default_login == f"/assets/brand/{sha256(default_logo).hexdigest()}.png"
        assert resource(default_login)[1] == default_logo
        fields = base | {"revision": skin_field(removed, "revision")}
        status, preview = submit_skin(
            browser, url, fields | {"action": "skin:preview"}, {"loginLogo": menu_upload.getvalue()},
        )
        assert status == 200 and login_logo_src() == default_login
        preview_id = skin_field(preview, "preview_id")
        assert f'src="/?skin-preview={preview_id}&amp;image=loginLogo"' in preview

        status, _, saved = open_panel(browser, url, SKIN, fields | {"action": "skin:save", "preview_id": preview_id})
        assert status == 200 and "login_logo =" in config.read_text(encoding="utf-8")
        custom_login = login_logo_src()
        assert custom_login != default_login
        assert resource(custom_login)[1] == menu_png
        assert pwa_resources() == ordinary_pwa

        status, _, _ = open_panel(browser, url, SKIN, base | {
            "revision": skin_field(saved, "revision"), "action": "skin:save", "remove[loginLogo]": "1",
        })
        assert status == 200 and login_logo_src() == default_login
        assert resource(default_login)[1] == default_logo
        assert resource(menu_path)[1] == menu_png


def test_login_logo_fits_a_square_relative_to_the_card(skin_panel, tmp_path, monkeypatch):
    php, _, _ = skin_panel
    Image.new("RGB", (600, 1200)).save(tmp_path / "etc/ID Visual/logo_small.png")
    _, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, _):
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Page.navigate', {url: base + '/?auth=entrar'});
    for (const width of [320, 1440]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: width === 320});
        await waitFor(`(() => {
            const logo = document.querySelector('.admin-login-logo');
            const card = document.querySelector('.admin-login-panel')?.getBoundingClientRect();
            if (innerWidth !== ${width} || logo?.naturalHeight !== 1200 || !card) return false;
            const box = logo.getBoundingClientRect();
            return Math.abs(box.width - card.width * 0.8) < 1
                && Math.abs(box.height - box.width) < 1
                && Math.abs(box.left + box.width / 2 - card.left - card.width / 2) < 1
                && card.left >= 0 && card.right <= innerWidth
                && getComputedStyle(logo).objectFit === 'contain';
        })()`, 'O logo deve caber em um quadrado de 80% centralizado sobre o cartão.');
    }
""")


def test_skin_stays_accessible_from_settings_on_desktop_and_mobile(skin_panel, tmp_path, monkeypatch):
    php, _, _ = skin_panel
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=visao-geral'});
    await waitFor("document.querySelector('[data-settings-toggle]:enabled')", 'O menu não ficou disponível.');
    await evaluate(`(() => {
        if (document.querySelector('[data-settings-drawer]').inert) document.querySelector('[data-settings-toggle]').click();
        document.querySelector('[data-settings-next]').click();
        document.querySelector('a[href="?section=skin"]').click();
    })()`);
    await waitFor("document.querySelector('a[href=\"?section=skin\"][aria-current=page]') && document.querySelector('.skin-form')",
        'A Skin não abriu pelo menu de configurações.');
    await evaluate(`(() => {
        const color = document.querySelector('#skin-primary');
        color.value = '#80DFFF';
        color.dispatchEvent(new Event('input', {bubbles: true}));
        if (color.previousElementSibling.value !== '#80dfff') throw new Error('A amostra de cor não acompanhou o campo.');
        color.closest('[data-skin-color]').querySelector('[data-skin-default]').click();
        if (color.value || color.previousElementSibling.value !== '#f5cf74') throw new Error('Herdar não restaurou a amostra.');
        color.value = '#80DFFF';
        document.querySelector('[value="skin:preview"]').click();
    })()`);
    await waitFor(`document.querySelector('#skin-preview-title')?.textContent.trim() === 'Prévia da Skin'
        && getComputedStyle(document.querySelector('.skin-preview')).getPropertyValue('--primary').trim() === '#80dfff'
        && getComputedStyle(document.documentElement).getPropertyValue('--primary').trim() === '#f5cf74'`,
        'A prévia deve aplicar o valor somente à amostra.');

    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 680, deviceScaleFactor: 1, mobile: true});
    await waitFor(`(() => {
        const grid = document.querySelector('.skin-grid');
        const form = document.querySelector('.skin-form');
        const sample = document.querySelector('.skin-preview');
        return innerWidth === 320 && grid.scrollWidth <= grid.clientWidth + 1
            && form.scrollWidth <= form.clientWidth + 1
            && sample.getBoundingClientRect().right <= innerWidth + 1;
    })()`, 'A página Skin deve caber em uma tela de 320 px.');
""")
