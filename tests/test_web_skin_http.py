"""Exercita a edição da aparência com sessões independentes e PHP real."""

from io import BytesIO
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

    # O corpo com quatro imagens passa pelo limite específico da Skin no proxy HTTPS.
    size = (512, 512)
    upload = BytesIO()
    Image.frombytes("RGB", size, random.Random(2606).randbytes(size[0] * size[1] * 3)).save(upload, format="PNG")
    image = upload.getvalue()
    assert 512 * 1024 < len(image) < 1024 * 1024
    assets = dict.fromkeys(("logo", "background", "icon", "splash"), image)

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
