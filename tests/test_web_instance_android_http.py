"""APK particular da instância e administração via painel autenticado."""
import hashlib
import json
import shutil
import subprocess
import urllib.error
import urllib.request
import zipfile

import pytest

from tests.test_web_applications_http import DOWNLOAD, PAGE, package, server  # noqa: F401
from tests.test_web_conversations_http import request
from tests.web_admin_http import csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check
from webui import start


APK = "/api/applications/instance/apk"
MANIFEST = "/api/applications/instance/manifest"
ADMIN = "/?section=android"
API = ADMIN + "&api=android"
BUNDLE = API + "&view=bundle"
ORIGIN = "https://panel.test"
FILE = "Teste-2.0.1.apk"


def published(root):
    universal, _, data = package(root)
    directory = root / "state/android/releases/456"
    directory.mkdir(parents=True)
    shutil.copyfile(universal, directory / FILE)
    bundle = directory / "Teste-2.0.1.aab"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("BundleConfig.pb", b"fixture")
        archive.writestr("base/manifest/AndroidManifest.xml", b"fixture")
    manifest = directory.parents[1] / "published.json"
    info = data | {
        "versionCode": 456, "file": FILE, "version": "2.0.1", "baseVersion": "1.0.0",
        "setupVersion": "2026.12.31.4", "applicationId": "org.onmyoji.teste",
        "name": "Teste", "origin": ORIGIN, "notes": "<script>12345</script>", "publishedAt": 1798935511,
        "bundle": {"file": bundle.name, "bytes": bundle.stat().st_size,
                   "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest()},
    }
    manifest.write_text(json.dumps(info), encoding="utf-8")
    source = root / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    source.parent.mkdir(parents=True)
    source.write_text('SETUP_VERSION = "2027.01.01.3"\n', encoding="utf-8")
    return directory / FILE, bundle, manifest, info


def test_published_package_uses_local_version_and_private_routes(tmp_path, server, monkeypatch):
    url, process = server
    browser, _ = new_browser()
    for path in (API, APK, BUNDLE, MANIFEST):
        assert open_panel(browser, url, path)[0] == 401
    sign_in(browser, url, server=process)
    for path in (APK, BUNDLE, MANIFEST):
        assert open_panel(browser, url, path)[0] == 404
    apk, bundle, manifest, info = published(tmp_path)
    manifest.write_text(json.dumps(info | {"sourceSha256": "f" * 64, "fingerprint": "internal"}), encoding="utf-8")
    html = open_panel(browser, url, PAGE)[2]
    assert html.index(APK) < html.index(DOWNLOAD)
    assert f'download="{FILE}"' in html and 'Versão 2.0.1' in html
    assert '<script>12345' not in html and '&lt;script&gt;12345' in html
    assert "AAB" not in html and bundle.name not in html
    for path, source in ((APK, apk), (BUNDLE, bundle), (MANIFEST, manifest)):
        with browser.open(url + path) as response:
            assert response.status == 200 and response.url == url + path
            assert "no-store" in response.headers["Cache-Control"]
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            body = response.read()
            assert int(response.headers["Content-Length"]) == len(body)
            if path == MANIFEST:
                assert json.loads(body) == info
                assert "application/json" in response.headers["Content-Type"]
            else:
                assert body == source.read_bytes()
                assert response.headers["Content-Disposition"] == f'attachment; filename="{source.name}"'
        assert open_panel(browser, url, path, {})[0] == 405
        assert open_panel(browser, url, path + ("&" if path == BUNDLE else "?") + "file=abc")[0] == 404
    for path in ("/api/applications/instance/aab", "/state/android/published.json",
                 "/state/android/releases/456/" + FILE, "/android_skin.php"):
        assert open_panel(browser, url, path)[0] == 404
    monkeypatch.setattr(start._ProxyHandler, "_request_headers", lambda self: ({"Host": "app.example"}, True))
    for path in (APK, MANIFEST):
        assert open_panel(browser, url, path)[0] == 404


def test_unpublished_or_tampered_local_package_is_not_served(tmp_path, server):
    url, process = server
    browser, _ = new_browser()
    sign_in(browser, url, server=process)
    apk, bundle, manifest, info = published(tmp_path)
    for update in ({"file": "../" + FILE}, {"file": "..\\" + FILE}, {"file": str(apk)},
                   {"file": "Teste-2.0.2.apk"}, {"version": "2.0.0"}, {"versionCode": "../456"},
                   {"versionCode": 457}, {"origin": "https://a@b.test"}, {"origin": "http://panel.test"},
                   {"bytes": info["bytes"] - 1}, {"sha256": "0" * 64}, {"applicationId": ""},
                   {"bundle": info["bundle"] | {"file": "../" + bundle.name}}, {"publishedAt": 0}):
        manifest.write_text(json.dumps(info | update), encoding="utf-8")
        for path in (APK, MANIFEST):
            assert open_panel(browser, url, path)[0] == 404
    manifest.write_text(json.dumps(info), encoding="utf-8")
    bundle.write_bytes(b"invalid")
    assert open_panel(browser, url, BUNDLE)[0] == 404
    apk.write_bytes(b"PK\x03\x04" + b"0" * 200)
    info.update(bytes=apk.stat().st_size, sha256=hashlib.sha256(apk.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(info), encoding="utf-8")
    assert open_panel(browser, url, MANIFEST)[0] == open_panel(browser, url, APK)[0] == 404
    html = open_panel(browser, url, PAGE)[2]
    assert APK not in html and DOWNLOAD in html


def fake_cli(root):
    script = root / 'android-app/instance.py'
    script.write_text(r'''
import json, sys, time
from pathlib import Path

assert len(sys.argv) == 3 and sys.argv[1] == "--php" and Path(sys.argv[2]).is_file()
args = json.load(sys.stdin)
assert args["skin"]["name"] == "Aplicativo de teste"
assert args["skin"]["background"] == "#0b101c"
assert args["skin"]["logo"] == ""
assert args["skin"]["invalid"] is False
assert {"name", "icon", "logo", "splash", "background", "splashBackground", "bar", "iconBackground",
        "primary", "text", "muted", "revision", "invalid"} <= args["skin"].keys()
assert "ONMYOJI_WEBUI_PROXY_TOKEN" not in __import__("os").environ
action = args["action"]
if action == "probe":
    assert set(args) == {"action", "skin"}
    nonce = "a" * 48
    origin = "http://panel.test" if Path("invalid-link").exists() else "https://panel.test"
    print(json.dumps({"ok": True, "url": origin + "/.well-known/onmyoji-host-proof/" + nonce,
                      "nonce": nonce, "expires_at": time.time() + 120}))
    raise SystemExit
if action == "confirm":
    assert args["nonce"] == "a" * 48
if action == "backup":
    print(json.dumps({"ok": True, "backup": "YQ=="}))
    raise SystemExit
if action == "restore":
    if args["backup"] != "YQ==":
        print(json.dumps({"ok": False, "error": "Erro: " + args["password"] + " / " + args["backup"]}))
        raise SystemExit
if action == "save":
    assert args["origin"] == "https://panel.test" and args["policy"] == "prepare"
if action == "build":
    assert args["store"] is True and args["notes"] == "$;&"
if action == "publish":
    assert args["versionCode"] == 457
if action == "rollback":
    assert args["versionCode"] == 455
published = json.loads(Path("state/android/published.json").read_text())
print(json.dumps({"ok": True, "settings": {"origin": "https://panel.test", "policy": "prepare"},
 "hosts": ["https://panel.test", "https://other.test"],
 "job": {"running": action == "build", "stage": action, "log": ["ok"], "error": ""},
 "environment": {"ready": True, "components": [{"name": "Java", "ready": True, "status": "Pronto"}]},
 "identity": {"applicationId": "org.onmyoji.teste", "certificateSha256": "1" * 64}, "outdated": False,
 "published": published, "candidate": published | {"versionCode": 457, "version": "2.0.2"},
 "history": [published, published | {"versionCode": 455, "version": "2.0.0"}]}))
''', encoding="utf-8")
    (root / 'configs/web-ui/appearance.toml').write_text(
        'schema_version = 1\n[brand]\ndisplay_name = "Aplicativo de teste"\n'
        '[pwa]\ntheme_color = "#121212"\nbackground_color = "#343434"\n', encoding='utf-8')


def test_settings_restrict_actions_and_do_not_expose_secrets(tmp_path, server):
    url, process = server
    published(tmp_path)
    fake_cli(tmp_path)
    skin = subprocess.check_output([shutil.which("php"), "webui/android_skin.php"], cwd=tmp_path)
    assert json.loads(skin)["name"] == "Aplicativo de teste"
    assert json.loads(skin)["splashBackground"] == "#343434" and json.loads(skin)["bar"] == "#121212"
    browser, _ = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=process))
    assert "data-android-admin" in open_panel(browser, url, ADMIN)[2]
    assert request(browser, url, API)[1]["hosts"] == [ORIGIN, "https://other.test"]
    save = {"action": "save", "origin": ORIGIN, "policy": "prepare"}
    assert request(browser, url, API, save)[0] == 403
    assert request(browser, url, API, {"action": "probe"})[0] == 403
    assert request(browser, url, API, {"action": "confirm", "nonce": "../"}, csrf=csrf)[0] == 400
    assert request(browser, url, API, {"action": "probe", "origin": "https://other.test"}, csrf=csrf)[0] == 400
    code, challenge = request(browser, url, API, {"action": "probe"}, csrf=csrf)
    assert code == 200 and challenge["url"] == ORIGIN + "/.well-known/onmyoji-host-proof/" + challenge["nonce"]
    assert request(browser, url, API, {"action": "confirm", "nonce": challenge["nonce"]}, csrf=csrf)[0] == 200
    (tmp_path / "invalid-link").touch()
    assert request(browser, url, API, {"action": "probe"}, csrf=csrf)[0] == 503
    assert request(browser, url, API, save, csrf=csrf, headers={"Origin": "https://other.test"})[0] == 403
    assert request(browser, url, API, save, csrf=csrf, headers={"Content-Type": "text/plain"})[0] == 415
    with pytest.raises(urllib.error.HTTPError) as error:
        browser.open(urllib.request.Request(url + API, method="HEAD"))
    assert error.value.code == 405
    for data in (save | {"skin": {}}, save | {"policy": "always"}, save | {"origin": "http://other.test"},
                 {"action": "prepare", "acceptLicenses": False}, {"action": "backup", "password": "abc"},
                 {"action": "build", "notes": "", "bump": "patch", "store": 1}, {"action": "unknown"},
                 {"action": "rollback", "versionCode": "-1"}, {"action": "publish", "versionCode": 0},
                 {"action": "restore", "password": "abcdef123456", "backup": "a" * 65537}):
        assert request(browser, url, API, data, csrf=csrf)[0] == 400
    for data in (save, {"action": "prepare", "acceptLicenses": True}, {"action": "publish", "versionCode": 457},
                 {"action": "build", "notes": "$;&", "bump": "patch", "store": True},
                 {"action": "rollback", "versionCode": 455},
                 {"action": "restore", "password": "abcdef123456", "backup": "YQ=="}):
        code, payload = request(browser, url, API, data, csrf=csrf)
        assert code == 200 and payload["job"]["stage"] == data["action"]
    password = "fixture-123456"
    code, error = request(browser, url, API, {"action": "restore", "password": password, "backup": "Yg=="}, csrf=csrf)
    assert code == 409 and password not in error["message"] and "Yg==" not in error["message"]
    req = urllib.request.Request(url + API, headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                                 data=json.dumps({"action": "backup", "password": password}).encode())
    with browser.open(req) as response:
        assert response.read() == b"YQ==" and "no-store" in response.headers["Cache-Control"]
        assert response.headers["Content-Disposition"] == 'attachment; filename="android-identity.backup"'
    assert not list((tmp_path / "tmp/web-ui").glob("python-operation-*"))


def test_mobile_publication_flow_and_native_updates(tmp_path, server):
    url, process = server
    published(tmp_path)
    fake_cli(tmp_path)
    browser, cookies = new_browser()
    sign_in(browser, url, server=process)
    run_browser_check(tmp_path, url, cookies, r"""
        const stub = () => {
            window.q = selector => document.querySelector(selector);
            window.field = key => q('[data-android="' + key + '"]');
            window.action = key => q('button[data-action="' + key + '"]');
            window.calls = [];
            window.OnmyojiNative = {
                postMessage(raw) {
                    const { method, id } = JSON.parse(raw);
                    calls.push(method);
                    const result = method === 'hello' ? {version:1, capabilities:{instanceUpdates:true}} : {};
                    queueMicrotask(() => this.onmessage({data:JSON.stringify({id,result})}));
                }
            };
        };
        await command('Page.enable');
        await command('Emulation.setDeviceMetricsOverride', {width:360,height:800,mobile:true,deviceScaleFactor:1});
        await command('Page.addScriptToEvaluateOnNewDocument', {source:'(' + stub + ')()'});
        await command('Page.navigate', {url:base + '/?section=aplicativos'});
        await waitFor("window.q && q('[data-android-updates]')?.hidden === false", "Botão nativo ausente.");
        if (!await evaluate("q('.android-cards a[download]').download === 'Teste-2.0.1.apk'"))
            throw Error("O download da instância não veio primeiro.");
        await evaluate("q('[data-android-updates]').click()");
        await waitFor("calls.includes('updates.settings')", "Ajustes nativos não foram solicitados.");
        await evaluate("q('.android-applications a[href=\"?section=android\"]').click()");
        await waitFor("field('controls')?.disabled === false", "Não carregou o estado do aplicativo.");
        if (!await evaluate("field('origin').value === 'https://panel.test' && !field('bundle').hidden " +
              "&& !field('store').checked && !action('build').disabled && !field('changes').querySelector('script')"))
            throw Error("Campos do aplicativo incorretos.");
        if (!await evaluate("[...document.querySelectorAll('.android-admin button')].filter(b=>b.offsetHeight).every(b=>" +
              "b.getBoundingClientRect().left>=0 && b.getBoundingClientRect().right<=innerWidth && b.offsetHeight>=44) " +
              "&& document.documentElement.scrollWidth<=innerWidth")) throw Error("Controles fora da tela em celular.");
        await evaluate("action('probe').closest('details').open=true; action('probe').click()");
        await waitFor("!field('proof').hidden && field('link').href.startsWith('https://panel.test/.well-known/')",
            "Não exibiu o link de validação do endereço salvo.");
        await evaluate("action('confirm').click()");
        await waitFor("field('proof').hidden && field('stage').textContent === 'confirm'", "Não confirmou o acesso.");
        await evaluate("field('origin').value='https://other.test'; field('origin').dispatchEvent(new Event('change',{bubbles:true}))");
        if (!await evaluate("!field('migration').hidden && action('probe').disabled && action('build').disabled"))
            throw Error("O host sem salvar não deve ser validado nem incorporado ao APK.");
        await evaluate("field('origin').value='https://panel.test'; action('save').click()");
        await waitFor("field('stage').textContent === 'save'", "Não salvou a conexão.");
        await evaluate("action('publish').click()");
        await waitFor("field('confirm-dialog').open", "Publicação sem confirmação.");
        await evaluate("field('cancel').click()");
        await waitFor("!field('confirm-dialog').open", "Falha ao cancelar publicação.");
        await evaluate("action('publish').click(); field('proceed').click()");
        await waitFor("field('stage').textContent === 'publish'", "Falha ao publicar.");
        await evaluate("action('rollback').click(); field('proceed').click()");
        await waitFor("field('stage').textContent === 'rollback'", "Falha ao retomar revisão.");
        await evaluate("field('store').click(); field('notes').value = '$;&'; action('build').click()");
        await waitFor("field('stage').textContent === 'build' && !field('progress').hidden", "Não mostrou progresso.");
        await waitFor("field('stage').textContent === 'status' && field('progress').hidden", "Não atualizou o estado.");
    """)
