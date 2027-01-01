"""O instalador é parte versionada do produto. Não depende do SDK para o download."""
from __future__ import annotations

import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import ssl
import urllib.request
import zipfile

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, open_panel, sign_in, tls_certificate
from webui import start

ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("android_distribution", ROOT / "android-app/distribute.py")
dist = module_from_spec(spec)
spec.loader.exec_module(dist)


def test_android_versions_increase_through_day_and_year_changes():
    def code(version):
        return dist.product(f'SETUP_VERSION = "{version}"\n')[1]

    assert 1 < code("2026.12.31.9999") < code("2027.01.01.0") < code("2027.01.01.1")
    for bad in ["2027.01.01.10000", "2027.02.29.0", "2027.01.01.01", "2027.01.01", "2027.01.01.0-dev"]:
        with pytest.raises(ValueError):
            code(bad)


def test_bundled_apk_matches_product_and_includes_native_voice():
    version, code = dist.product((ROOT / dist.VERSION).read_text(encoding="utf-8"))
    record = json.loads(dist.MANIFEST.read_text(encoding="utf-8"))
    assert record["version"] == version and record["versionCode"] == code
    assert record["bytes"] == dist.APK.stat().st_size
    assert record["sha256"] == dist.digest(dist.APK)
    assert len(bytes.fromhex(record["certificateSha256"])) == 32
    with zipfile.ZipFile(dist.APK) as archive:
        assert "assets/model-pt/final.mdl" in archive.namelist()
        assert "androidx.car.app.category.CALLING".encode("utf-16le") in archive.read("AndroidManifest.xml")
        for abi in ["arm64-v8a", "armeabi-v7a", "x86_64", "x86"]:
            assert f"lib/{abi}/libvosk.so" in archive.namelist()
        assert not any(p.endswith((".p12", ".keystore", ".pem", ".jks")) for p in archive.namelist())


def test_hook_never_replaces_an_existing_hook_or_regenerates_a_key(tmp_path, monkeypatch):
    monkeypatch.setattr(dist, "ROOT", tmp_path)
    monkeypatch.setattr(dist, "KEYS", tmp_path / "keys")
    monkeypatch.setattr(dist, "APK", tmp_path / "existing.apk")
    dist.APK.touch()
    with pytest.raises(ValueError, match="original"):
        dist.initialize(tmp_path)
    assert not dist.KEYS.exists()
    hooks = tmp_path / ".git/hooks"
    hooks.mkdir(parents=True)
    guard = hooks / "pre-commit"
    guard.write_text("existing", encoding="utf-8")
    with pytest.raises(ValueError, match="existente"):
        dist.install_hook()
    assert guard.read_text(encoding="utf-8") == "existing"


def test_private_https_serves_exact_signed_apk(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    for relative in (dist.VERSION, *dist.OUTPUTS):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    create_admin(php, tmp_path)
    certificate, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(certificate))))
    record = json.loads(dist.MANIFEST.read_text(encoding="utf-8"))
    with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process):
        route = "/api/applications/android"
        assert open_panel(browser, url, route)[0] == 401
        sign_in(browser, url, server=process)
        status, _, html = open_panel(browser, url, "/?section=aplicativos")
        assert status == 200 and route in html and record["version"] in html
        with browser.open(url + route, timeout=45) as response:
            assert response.headers.get_content_type() == "application/vnd.android.package-archive"
            assert int(response.headers["Content-Length"]) == record["bytes"]
            checksum = hashlib.sha256()
            while block := response.read(65536):
                checksum.update(block)
            assert checksum.hexdigest() == record["sha256"]
