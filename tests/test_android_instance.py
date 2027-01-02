"""Publicação por Shikigami, sem rede, sem SDK e sem assinatura de produção."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import zipfile
import xml.etree.ElementTree as ET

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "android-app"))
import instance as android
from instance_brand import ICON

ORIGIN = "https://radio.example"


@pytest.fixture
def app(tmp_path, monkeypatch):
    config = tmp_path / "configs/web-ui"
    config.mkdir(parents=True)
    (config / "hosts.json").write_text(json.dumps({"origins": [ORIGIN]}))
    for path in [ROOT / ICON, *android.brand.sources(ROOT / "android-app"),
                 *(ROOT / "android-app" / name for name in ("version.txt", "instance_brand.py", "instance_build.py"))]:
        target = tmp_path / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    skin = dict(name="Aurora & 'Lua' 春", background="#114477", primary="#F0AC67", text="#FFFFFF",
                muted="#EEEEEE", splashBackground="#112233", bar="#010203", revision="a")
    monkeypatch.setattr(android.android_toolchain, "diagnose", lambda root: {"ready": True})
    monkeypatch.setattr(android.android_toolchain, "prepare", lambda *args: None)
    monkeypatch.setattr(android.brand.HostValidation, "probe", lambda *args: {
        "origin": ORIGIN, "service": "web-ui", "code": "verified", "scope": "server_public_address"})

    def compile_app(root, workspace, release, metadata, identity, store, progress):
        path = release / ("Aurora-" + metadata["version"] + ".apk")
        path.write_bytes((workspace / "android-app/src/brand/res/values/brand.xml").read_bytes())
        data = dict(metadata, file=path.name, sha256=android.distribute.digest(path), bytes=path.stat().st_size)
        if store:
            bundle = path.with_suffix(".aab")
            bundle.write_bytes(b"bundle")
            data["bundle"] = dict(file=bundle.name, sha256=android.distribute.digest(bundle), bytes=6)
        return {**data, **{k: identity[k] for k in ("applicationId", "certificateSha256")}}

    monkeypatch.setattr(android.build, "compile_app", compile_app)
    return android.Android(tmp_path, skin)


def invoke(app, action, **kwargs):
    return app.dispatch({"action": action, **kwargs}, wait=True)


def test_status_public_hosts_and_refusal_of_unverified_origin(app, monkeypatch):
    status = invoke(app, "status")
    assert status["hosts"] == [ORIGIN] and status["settings"] == {"origin": ORIGIN, "policy": "prepare"}
    assert status["identity"] is None and not app.state.exists() and not app.preferences.exists()
    for origin in ["http://radio.example", "https://unknown.example", ORIGIN + "/elsewhere", ORIGIN + "?a=b"]:
        with pytest.raises(ValueError):
            invoke(app, "save", origin=origin, policy="publish")
    monkeypatch.setattr(android.brand.HostValidation, "probe", lambda *args: {
        "origin": ORIGIN, "service": "web-ui", "code": "verified", "scope": "server_local_address"})
    with pytest.raises(ValueError, match="HTTPS"):
        invoke(app, "build")
    assert invoke(app, "status")["identity"] is None
    with pytest.raises(ValueError, match="licenças"):
        invoke(app, "prepare", acceptLicenses=False)


def test_skin_resources_and_native_inputs_only(app, tmp_path):
    app.skin["invalid"] = True
    with pytest.raises(ValueError, match="Skin"):
        invoke(app, "build")
    app.skin.update(invalid=False, iconBackground="#090909")
    image = "configs/web-ui/logos/sun.png"
    (tmp_path / image).parent.mkdir()
    Image.new("RGBA", (32, 40), "orange").save(tmp_path / image)
    app.skin["logo"] = image
    fingerprint = lambda: android.brand.fingerprint(app.root, ORIGIN, app.skin)
    original = fingerprint()
    app.skin["revision"] = "web-change"
    (tmp_path / "android-app/version.txt").write_text("90.1.1")
    (tmp_path / "webui/example.php").write_text("web")
    assert original == fingerprint()
    Image.new("RGBA", (32, 40), "green").save(tmp_path / image)
    assert original != fingerprint()
    assets = tmp_path / "resources"
    android.brand.generate(tmp_path, app.skin, assets)
    xml = ET.parse(assets / "values/brand.xml")
    assert xml.find("string").text == '"' + app.skin["name"] + '"'
    assert xml.find("color[@name='panel_bar']").text == app.skin["bar"]
    assert xml.find("color[@name='panel_icon_background']").text == app.skin["iconBackground"]
    assert xml.find("color[@name='panel_splash_background']").text == app.skin["splashBackground"]
    assert (assets / "drawable-nodpi/brand_icon.png").exists()
    app.skin["icon"] = "configs/web-ui/logos/../../secrets.png"
    with pytest.raises(ValueError):
        fingerprint()


def test_manual_review_monotonic_rollback_and_atomic_publication(app):
    first = invoke(app, "build", notes="Inicial", store=True)["candidate"]
    assert first["version"] == "1.0.0" and not app.status()["published"]
    assert not any(k in json.dumps(app.status()) for k in ("pkcs12", "password"))
    with zipfile.ZipFile(app.releases / str(first["versionCode"]) / "source.zip") as archive:
        assert not any("configs" in n or "distribution/" in n or "identity" in n for n in archive.namelist())
    current = invoke(app, "publish", versionCode=first["versionCode"])
    assert current["candidate"] is None and current["history"][0]["publishedAt"]
    app.skin["name"] = "Lua"
    next_release = invoke(app, "build", bump="minor")["candidate"]
    assert next_release["version"] == "1.1.0" and next_release["versionCode"] > first["versionCode"]
    with pytest.raises(ValueError):
        invoke(app, "publish", versionCode=first["versionCode"])
    app.skin["primary"] = "#AAAACC"
    with pytest.raises(ValueError, match="mudou"):
        invoke(app, "publish", versionCode=next_release["versionCode"])
    app.skin["primary"] = "#F0AC67"
    invoke(app, "publish", versionCode=next_release["versionCode"])
    restore = invoke(app, "rollback", versionCode=first["versionCode"])["candidate"]
    assert restore["version"] == "1.1.1" and restore["versionCode"] > next_release["versionCode"]
    assert restore["sourceSha256"] == first["sourceSha256"] and restore["name"] == first["name"]
    assert restore["certificateSha256"] == first["certificateSha256"]
    assert restore["applicationId"] == first["applicationId"]
    assert app.status()["published"]["version"] == "1.1.0"
    (app.releases / str(restore["versionCode"]) / restore["file"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="preservada"):
        invoke(app, "publish", versionCode=restore["versionCode"])
    assert app.status()["published"]["version"] == "1.1.0"


def test_auto_only_for_native_changes_and_configured_policy(app, monkeypatch):
    invoke(app, "save", origin=ORIGIN, policy="prepare")
    invoke(app, "auto")
    assert not app.status()["candidate"]
    first = invoke(app, "build")["candidate"]
    invoke(app, "auto")
    assert app.status()["candidate"] == first
    app.skin["name"] = "Brisa"
    assert app.status()["outdated"]
    invoke(app, "auto")
    assert app.status()["candidate"]["version"] == "1.0.1" and not app.status()["published"]
    invoke(app, "save", origin=ORIGIN, policy="publish")
    app.skin["primary"] = "#FFEEDD"
    invoke(app, "auto")
    assert app.status()["published"]["version"] == "1.0.2"
    invoke(app, "save", origin=ORIGIN, policy="manual")
    app.skin["name"] = "Sol"
    invoke(app, "auto")
    assert app.status()["candidate"] is None and app.status()["outdated"]
    def failure(*args):
        raise OSError("sensitive /internal/path")
    monkeypatch.setattr(android.build, "compile_app", failure)
    with pytest.raises(ValueError):
        invoke(app, "build")
    status = app.status()
    assert "sensitive" not in json.dumps(status)
    assert status["job"]["error"] and not status["job"]["running"]
    assert status["published"]["version"] == "1.0.2"


def test_lock_crash_and_dispatch(app, monkeypatch):
    with android.exclusive(app.lock):
        with pytest.raises(android.Busy):
            invoke(app, "save", origin=ORIGIN, policy="manual")
    app.write("job.json", {"running": True, "started": 1, "log": []})
    assert app.status()["job"]["error"] and not app.status()["job"]["running"]
    with pytest.raises(ValueError):
        invoke(app, "rollback", versionCode="../invalido")
    for bump, expected in [("patch", "1.1.10"), ("minor", "1.2.0"), ("major", "2.0.0")]:
        assert android.build.next_version("1.1.9", bump) == expected


def test_external_validation_proves_the_selected_web_ui(app, monkeypatch):
    from onmyoji_daemon.public_hosts import proof
    challenge = invoke(app, "probe")
    path = challenge["url"].removeprefix(ORIGIN)
    assert proof.receive(app.root, "web-ui", path, "GET", "else.example") is None
    with pytest.raises(ValueError):
        invoke(app, "confirm", nonce=challenge["nonce"])
    assert proof.receive(app.root, "web-ui", path, "GET", "radio.example")
    invoke(app, "confirm", nonce=challenge["nonce"])
    monkeypatch.setattr(android.brand.HostValidation, "probe", lambda *args: pytest.fail("prova repetida"))
    android.brand.verify_host(app.root, ORIGIN)


def test_publication_rechecks_saved_skin_before_switch(app, monkeypatch):
    invoke(app, "save", origin=ORIGIN, policy="publish")
    app.php = "php"
    monkeypatch.setattr(android, "saved_skin", lambda php: dict(app.skin, name="Outra Skin"))
    with pytest.raises(ValueError, match="mudou"):
        invoke(app, "build")
    assert not app.status()["published"] and not app.status()["candidate"]


def test_web_scheduler_skips_disabled_and_running_tasks(tmp_path, monkeypatch):
    from webui import start
    monkeypatch.setattr(start, "ROOT", tmp_path)
    calls = []
    monkeypatch.setattr(start, "instance_python", lambda root: Path(sys.executable))
    monkeypatch.setattr(start.subprocess, "Popen", lambda args, **kw: calls.append(args))
    php = Path("php")
    start._check_android(php, None)
    settings = tmp_path / "configs/android-instance/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"policy":"manual"}')
    start._check_android(php, None)
    settings.write_text('{"policy":"prepare"}')
    worker = type("Worker", (), {"poll": lambda self: None})()
    assert start._check_android(php, worker) is worker and not calls
    start._check_android(php, None)
    assert len(calls) == 1 and calls[0][-3:] == ["--auto", "--php", "php"]
