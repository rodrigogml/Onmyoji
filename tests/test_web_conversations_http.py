"""Exercita a fronteira navegador, PHP e Gateway sem iniciar o Codex."""

from contextlib import closing, contextmanager
import http.client
from importlib.util import find_spec
import json
from pathlib import Path
import re
import shutil
import sqlite3
import ssl
import sys
import sysconfig
import threading
import time
from types import SimpleNamespace
import urllib.error
from urllib.parse import urlencode
import urllib.request
from uuid import uuid4
import venv

import pytest

from onmyoji_daemon.telegram import Gateway, Settings
from onmyoji_daemon.web_conversations.goals import goal_revision
from onmyoji_daemon.web_conversations.service import ENDPOINT, start_web_conversations
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from webui import start


@pytest.fixture(autouse=True)
def no_codex_for_http_tests(monkeypatch):
    monkeypatch.setattr(Gateway, "web_planning_available", lambda self: False)


@contextmanager
def panel(php, root, monkeypatch, *, tls_context=None, proxied=False):
    monkeypatch.setattr(start, "ROOT", root)
    port = start.available_port()
    ready, token = uuid4().hex, uuid4().hex if tls_context or proxied else ""
    server = start._start_php(Path(php), "127.0.0.1", port, ready, token, secure_proxy=tls_context is not None)
    try:
        assert start._readiness(server, "127.0.0.1", port, ready)
        if not token:
            yield f"http://127.0.0.1:{port}", server
            return
        with start._TlsProxy(("127.0.0.1", 0), tls_context, port, token) as proxy:
            worker = threading.Thread(target=proxy.serve_forever, daemon=True)
            worker.start()
            try:
                scheme = "https" if tls_context else "http"
                yield f"{scheme}://127.0.0.1:{proxy.server_address[1]}", server
            finally:
                proxy.shutdown()
                worker.join(timeout=5)
    finally:
        start.stop_server(server)


def request(browser, url, path, data=None, *, method=None, csrf=None, headers=None, timeout=5):
    outgoing = {"Accept": "application/json", "Content-Type": "application/json", **(headers or {})}
    if csrf is not None:
        outgoing["X-CSRF-Token"] = csrf
    req = urllib.request.Request(url + path, headers=outgoing, method=method,
                                 data=None if data is None else json.dumps(data).encode("utf-8"))
    try:
        response = browser.open(req, timeout=timeout)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, json.load(response)


def gateway_for(root):
    service = root / "configs/daemon/services/telegram"
    service.mkdir(parents=True)
    workspace = root / "workspace"
    workspace.mkdir()
    (root / "configs/onmyoji-system.toml").write_text(
        '[codex]\nproject_directory=' + json.dumps(workspace.as_posix()) + '\nmodel="fixture"\n', encoding="utf-8",
    )
    (root / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    (service / "config.toml").write_text('schema_version=1\n[telegram]\nvault_profile="fixture"\ntoken_entry="fixture"\n',
                                         encoding="utf-8")
    return Gateway(Settings.load(root, service))


def test_channel_media_pages_save_web_policy_without_changing_telegram(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    checkout = Path(__file__).resolve().parents[1]
    shutil.copytree(checkout / "webui", tmp_path / "webui")
    shutil.copytree(checkout / "onmyoji-daemon/src", tmp_path / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    environment = tmp_path / "venv"
    venv.EnvBuilder(system_site_packages=True).create(environment)
    site_packages = Path(sysconfig.get_path("purelib", vars={"base": str(environment), "platbase": str(environment)}))
    dependencies = dict.fromkeys(str(Path(find_spec(name).origin).parent.parent) for name in ("aiohttp", "pykeepass"))
    (site_packages / "test-dependencies.pth").write_text("\n".join(dependencies), encoding="utf-8")
    interpreter = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    with (tmp_path / "configs/onmyoji-system.toml").open("a", encoding="utf-8") as config:
        config.write(f'\n[python]\nmode="global"\nexecutable={json.dumps(interpreter.as_posix())}\n')
    browser, _ = new_browser()
    with closing(gateway.database), panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        route = "/?section=anexos"
        status, _, page = open_panel(browser, url, route)
        assert status == 200 and "Anexos das conversas Web" in page
        assert page.index(">Skin</span>") < page.index(">Anexos</span>") < page.index(">Áudio</span>")
        assert page.index("Canais de comunicação</p>") < page.index("MCP: Ferramentas</p>")
        revision = re.search(r'name="revision" value="([0-9a-f]{64})"', page)[1]
        form = {"csrf": csrf_from(page), "action": "channel-media:web_files", "revision": revision,
                "fields[max_attachment_bytes]": "2", "fields[max_batch_attachment_bytes]": "4",
                "fields[max_inbound_count]": "50", "fields[max_outbound_media_bytes]": "8",
                "fields[max_outbound_batch_bytes]": "16", "fields[max_outbound_media_per_turn]": "50",
                "fields[max_retained_attachment_bytes]": "32", "fields[extensions]": "PDF, xml"}
        status, _, saved = open_panel(browser, url, route, form, headers={"Accept": "application/json"})
        assert status == 200 and json.loads(saved)["ok"] is True
        assert gateway.settings.web_files.max_attachment_bytes == 20 * 1024**2
        settings = Settings.load(tmp_path, gateway.settings.data_dir)
        assert settings.web_files.max_attachment_bytes == 2 * 1024**2
        assert settings.web_files.max_outbound_media_bytes == 8 * 1024**2
        assert settings.web_files.max_inbound_count == settings.web_files.max_outbound_media_per_turn == 50
        assert settings.web_files.extensions == "pdf,xml"
        assert settings.telegram_files.max_attachment_bytes == 20 * 1024**2
        assert open_panel(browser, url, route, form, headers={"Accept": "application/json"})[0] == 409
        form["revision"] = re.search(r'name="revision" value="([0-9a-f]{64})"', json.loads(saved)["markup"])[1]
        for field in ("fields[max_inbound_count]", "fields[max_outbound_media_per_turn]"):
            status, _, error = open_panel(browser, url, route, form | {field: "51"}, headers={"Accept": "application/json"})
            assert status == 422 and "entre 1 e 50" in json.loads(error)["message"]["text"]
        audio_page = open_panel(browser, url, "/?section=audio")[2]
        assert "Áudio das conversas Web" in audio_page and "Configurar transcrição e voz no EccoVox" in audio_page
        assert 'name="fields[voice_format]"' not in audio_page
        audio_form = {"csrf": csrf_from(audio_page), "action": "channel-media:web_audio",
                      "revision": re.search(r'name="revision" value="([0-9a-f]{64})"', audio_page)[1],
                      "fields[audio_in_bytes]": "1", "fields[audio_out_bytes]": "2",
                      "fields[audio_in_seconds]": "0", "fields[audio_out_seconds]": "0"}
        assert open_panel(browser, url, "/?section=audio", audio_form, headers={"Accept": "application/json"})[0] == 200
        telegram_page = open_panel(browser, url, "/?section=telegram")[2]
        assert "Anexos do Telegram" in telegram_page
        assert 'class="primary-button secondary-button">Gerar PIN de pareamento' in telegram_page
        assert 'class="primary-button secondary-button">Desabilitar recebimento' in telegram_page
        gateway.settings = Settings.load(tmp_path, gateway.settings.data_dir)
        assert gateway.settings.web_audio.voice_max_text == 3500
        assert gateway.settings.telegram_audio.voice_max_text == 3500
        (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
        with closing(start_web_conversations(gateway)):
            status, options = request(browser, url, "/api/conversations/options?attachments=1")
            assert status == 200 and options["limits"] == {
                "max_files": 50, "max_file_bytes": 2 * 1024**2, "max_batch_bytes": 4 * 1024**2,
                "max_audio_bytes": 1024**2, "max_audio_seconds": 0,
            }


def install_model_catalog(gateway, monkeypatch):
    def model_list(method, params, **_kwargs):
        assert method == "model/list"
        if params.get("cursor") == "next-model-page":
            return {"data": [{"model": "sem-esforco", "supportedReasoningEfforts": []}]}
        return {"nextCursor": "next-model-page", "data": [
            {"model": "fixture", "defaultReasoningEffort": "medium",
             "supportedReasoningEfforts": [{"reasoningEffort": "medium"}, {"reasoningEffort": "high"}]},
            {"model": "rapido", "defaultReasoningEffort": "low",
             "supportedReasoningEfforts": [{"reasoningEffort": "low"}], "serviceTiers": [{"id": "fast", "name": "Fast"}]},
            {"model": "indisponivel", "hidden": True, "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]},
        ]}

    monkeypatch.setattr(gateway, "_app_client", lambda: SimpleNamespace(request=model_list))


def test_chat_submission_survives_a_slow_catalogue_refresh_through_the_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    install_model_catalog(gateway, monkeypatch)
    browser, _ = new_browser()
    with closing(gateway.database), closing(start_web_conversations(gateway)) as service, panel(
        php, tmp_path, monkeypatch, proxied=True,
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        status, response = request(browser, url, "/api/conversations", {"model": "rapido"}, csrf=csrf)
        assert status == 201, response
        path = f"/api/conversations/{response['conversation']['id']}/messages"
        service.invalidate_options()
        client = gateway._app_client()
        model_list = client.request

        def slow_model_list(method, params, *, timeout):
            if not params.get("cursor"):
                assert timeout > 12.2
                time.sleep(12.2)  # A consulta excede o antigo prazo de 12 s do PHP.
            return model_list(method, params, timeout=timeout)

        client.request = slow_model_list
        monkeypatch.setattr(gateway, "_app_client", lambda: client)
        prompt = {"client_message_id": str(uuid4()), "text": "Primeiro envio após invalidar o cache"}
        status, response = request(browser, url, path, prompt, csrf=csrf, timeout=20)
        assert status == 202, response
        assert request(browser, url, path, prompt, csrf=csrf) == (202, response)
        admitted, = gateway.database.execute("SELECT turn_context FROM inbox_items WHERE origin='web'").fetchall()
        assert json.loads(admitted[0])["web_execution"]["model"] == "rapido"


def test_global_browser_settings_apply_to_chats_with_and_without_projects(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    install_model_catalog(gateway, monkeypatch)
    browser_ready = threading.Event()
    monkeypatch.setattr("onmyoji_daemon.mcp.browser.service.diagnostics", lambda _root: {
        "windows": True, "browser": "chrome" if browser_ready.is_set() else None, "ready": browser_ready.is_set(),
        "chrome": browser_ready.is_set(), "playwright": browser_ready.is_set(), "mcp": browser_ready.is_set(),
    })
    monkeypatch.setattr(gateway.browser.runtime.dependencies, "install", lambda _announce: browser_ready.set())
    async def browser_check():
        assert browser_ready.is_set()
    monkeypatch.setattr(gateway.browser.runtime, "check_rendering", browser_check)
    browser, _ = new_browser()
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
        settings = "/?browser-api=settings"
        assert request(browser, url, settings)[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))
        status, _, page = open_panel(browser, url, "/?section=mcp-browser")
        assert status == 200 and "Acesso por projeto" not in page and "Carregar cofres" in page
        status, initial = request(browser, url, settings)
        assert status == 200 and initial["configuration"] == {"revision": 0, "enabled": False, "portals": {}}
        assert "projects" not in initial
        assert request(browser, url, "/api/browser/settings") == (200, initial)
        invalid = (400, {"error": {"code": "invalid_request"}})
        assert request(browser, url, "/?browser-api=/api/projects") == invalid
        assert request(browser, url, "/?browser-api=conversation&conversation=../settings") == invalid
        body = {"action": "vault_catalog"}
        assert request(browser, url, settings, body, csrf=csrf, headers={"X-Onmyoji-Browser-Vault": "real"}) == (
            403, {"error": {"code": "vault_unlock_required"}},
        )
        status, created = request(browser, url, "/api/projects", {"name": "Pesquisa"}, csrf=csrf)
        assert status == 201
        project = created["project"]["id"]
        status, created = request(browser, url, "/api/conversations",
                                  {"project_id": project, "client_creation_id": str(uuid4())}, csrf=csrf)
        assert status == 201
        conversation = created["conversation"]["id"]
        route = f"/?browser-api=conversation&conversation={conversation}"
        status, created = request(browser, url, "/api/conversations", {}, csrf=csrf)
        assert status == 201
        independent = created["conversation"]["id"]
        independent_route = f"/?browser-api=conversation&conversation={independent}"
        assert request(browser, url, route) == (200, {"enabled": False})
        assert request(browser, url, independent_route) == (200, {"enabled": False})
        assert request(browser, url, f"/api/conversations/{conversation}/browser") == (200, {"enabled": False})
        body = {"action": "save", "configuration": {
            "enabled": True, "revision": 0, "portals": {},
        }}
        assert request(browser, url, settings, body)[0] == 403
        assert request(browser, url, settings, body, csrf=csrf) == (
            409, {"error": {"code": "browser_preparation_required"}},
        )
        assert request(browser, url, settings, {"action": "prepare"}, csrf=csrf)[0] == 200
        for _ in range(20):
            _, state = request(browser, url, settings)
            if state["preparation"]["status"] != "running":
                break
            threading.Event().wait(0.05)
        assert state["preparation"]["status"] == "done"
        assert request(browser, url, settings, body, csrf=csrf) == (200, {"revision": 1})
        browser_state = {"enabled": True, "approval": None, "activity": "idle"}
        assert request(browser, url, route) == (200, browser_state)
        assert request(browser, url, independent_route) == (200, browser_state)
        status, history = request(browser, url, f"/api/conversations/{independent}/messages")
        assert status == 200 and history["browser"] == browser_state
        status, projects = request(browser, url, "/api/projects")
        assert status == 200 and "browser_access" not in projects["projects"][0]
        assert request(browser, url, independent_route, {"action": "frame", "viewer": "fixture-viewer-id"}, csrf=csrf) == (
            200, {"status": "browser_not_open", "activity": "idle"},
        )
        assert request(browser, url, settings, body, csrf=csrf) == (409, {"error": {"code": "revision_conflict"}})
        assert open_panel(browser, url, "/_onmyoji/browser-tool")[0] == 404


def test_browser_panel_prepares_and_previews_through_older_proxy(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    from onmyoji_daemon.mcp.browser.dependencies import BrowserDependencies, chrome_executable
    from onmyoji_daemon.mcp.browser.runtime import BrowserRuntime
    from onmyoji_daemon.web_conversations.usage import WebCodexUsage

    php, executable = shutil.which("php"), chrome_executable()
    if not php or executable is None:
        pytest.skip("PHP e Chrome do Windows são necessários.")
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(tmp_path))
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(WebCodexUsage, "_load", lambda *_args, **_kwargs: None)
    installed = threading.Event()
    inspect = BrowserDependencies.inspect
    monkeypatch.setattr(BrowserDependencies, "inspect", lambda self: inspect(self) if installed.is_set() else {
        "windows": True, "browser": None, "ready": False, "playwright": False, "mcp": False, "chrome": False,
    })

    def prepare(_dependencies, announce):
        announce("packages")
        installed.set()

    monkeypatch.setattr(BrowserDependencies, "install", prepare)

    async def portal(route, origins):
        assert origins == {"https://portal.example.test"}
        await route.fulfill(
            status=200, content_type="text/html",
            body='<form method="post"><input id="test-user" style="position:absolute;left:64px;top:88px;'
                 'width:200px;height:28px" name="username"></form>',
        )

    monkeypatch.setattr(BrowserRuntime, "_route", staticmethod(portal))
    forward = start._ProxyHandler._forward

    def older_proxy(handler):
        path = handler.path.partition("?")[0]
        if path == "/api/browser/settings" or re.fullmatch(r"/api/conversations/[^/]+/browser", path):
            handler.send_error(404)
            return
        forward(handler)

    monkeypatch.setattr(start._ProxyHandler, "do_GET", older_proxy)
    monkeypatch.setattr(start._ProxyHandler, "do_POST", older_proxy)
    certificate, key = tls_certificate(tmp_path)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)
    client_context = ssl.create_default_context(cafile=str(certificate))
    browser, cookies = new_browser(urllib.request.HTTPSHandler(context=client_context))
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch, tls_context=server_context) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        assert open_panel(browser, url, "/api/browser/settings")[0] == 404
        status, created = request(browser, url, "/api/conversations", {"title": "Conversa independente"}, csrf=csrf)
        assert status == 201
        independent = created["conversation"]["id"]
        with playwright.sync_playwright() as driver:
            chrome = driver.chromium.launch_persistent_context(
                str(tmp_path / "panel-profile"), executable_path=str(executable), headless=True,
                viewport={"width": 390, "height": 844}, ignore_https_errors=True,
            )
            try:
                chrome.add_cookies([{"name": item.name, "value": item.value, "url": url} for item in cookies])
                page = chrome.pages[0]
                page.set_default_timeout(12000)
                page.goto(url + "/?section=mcp-browser")
                page.locator("[data-settings-close]").click()
                playwright.expect(page.locator("[data-browser-prepare]")).to_be_visible()
                playwright.expect(page.locator("[data-browser-toggle]")).to_be_hidden()
                page.locator("[data-browser-prepare]").click()
                playwright.expect(page.locator("[data-browser-job-status]")).to_contain_text("testado com sucesso")
                playwright.expect(page.locator("[data-browser-prepare]")).to_be_hidden()
                page.locator("[data-browser-toggle]").click()
                playwright.expect(page.locator("[data-browser-state]")).to_have_text("Ativo")
                playwright.expect(page.locator("[data-browser-next]")).to_contain_text("com ou sem projeto")
                playwright.expect(page.get_by_text("Acesso por projeto")).to_have_count(0)
                page.set_viewport_size({"width": 1280, "height": 900})
                page.locator("[data-browser-add-portal]").click()
                page.locator("input[name=label]").fill("Portal de teste")
                page.locator("input[name=url]").fill("https://portal.example.test/")
                page.locator(".browser-step .browser-target button").first.click()
                preview = page.locator("[data-browser-view-image]")
                preview.wait_for()
                rect = preview.bounding_box()
                preview.click(position={"x": 100 * rect["width"] / 1280, "y": 100 * rect["height"] / 800})
                playwright.expect(page.locator("[data-browser-pick-help]")).to_contain_text("Campo registrado")
                page.locator("[data-browser-view-close]").click()
                playwright.expect(page.locator(".browser-step .browser-target input").first).to_have_value("#test-user")
                page.goto(url + "/?section=conversas")
                page.locator(f'[data-chat-thread="{independent}"]').click()
                page.locator("[data-chat-browser-open]").click()
                playwright.expect(page.locator("[data-chat-browser-dialog] [data-browser-view-status]")).to_have_text(
                    "O agente ainda não abriu uma aba.",
                )
            finally:
                chrome.close()


def test_projects_and_workspace_revisions_cross_the_authenticated_tls_panel(tmp_path, monkeypatch, capsys):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    install_model_catalog(gateway, monkeypatch)
    old = tmp_path / "primeiro"
    new = tmp_path / "segundo"
    old.mkdir()
    new.mkdir()
    (tmp_path / "ruido.txt").write_text("arquivo fora do seletor", encoding="utf-8")
    certificate, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(certificate))))
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        assert request(browser, url, "/api/projects", {"name": "Pesquisa"})[0] == 403
        assert request(browser, url, "/api/projects/workspace/validate", {"workspace": str(tmp_path / "configs")}, csrf=csrf)[0] == 400
        browse = "/api/projects/workspace/browse"
        assert request(browser, url, browse, {"workspace": None})[0] == 403
        assert request(browser, url, browse, method="GET")[0] == 405
        status, roots = request(browser, url, browse, {"workspace": None}, csrf=csrf)
        assert status == 200 and roots["workspace"] is None and not roots["selectable"]
        assert old.anchor in {entry["workspace"] for entry in roots["directories"]}
        status, folders = request(browser, url, browse, {"workspace": str(tmp_path)}, csrf=csrf)
        assert status == 200 and not folders["selectable"]
        entries = {entry["name"]: entry["workspace"] for entry in folders["directories"]}
        assert entries["primeiro"] == str(old.resolve()) and entries["segundo"] == str(new.resolve())
        assert not {"configs", "state", "ruido.txt"} & entries.keys()
        assert request(browser, url, browse, {"workspace": str(tmp_path / "configs")}, csrf=csrf)[0] == 409
        assert request(browser, url, browse, {"workspace": "primeiro"}, csrf=csrf)[0] == 400
        status, selected = request(browser, url, browse, {"workspace": entries["primeiro"]}, csrf=csrf)
        assert status == 200 and selected["selectable"] and selected["parent"] == str(tmp_path.resolve())
        assert request(browser, url, "/api/projects", {"name": "Pesquisa", "icon": "icon.svg"}, csrf=csrf)[0] == 400
        status, response = request(browser, url, "/api/projects", {
            "name": "Pesquisa", "workspace": str(old), "model": "rapido", "reasoning_effort": "low", "service_tier": "fast",
            "instructions": "Use as referências do projeto.", "icon": 32,
        }, csrf=csrf)
        assert status == 201, response
        project = response["project"]
        assert project["icon"] == 32
        endpoint = "/api/projects/" + project["id"]
        creation = {"project_id": project["id"], "client_creation_id": str(uuid4())}
        status, response = request(browser, url, "/api/conversations", creation, csrf=csrf)
        assert status == 201, response
        first = response["conversation"]["id"]
        second = request(browser, url, "/api/conversations", {"project_id": project["id"]}, csrf=csrf)[1]["conversation"]["id"]
        assert request(browser, url, "/api/conversations?project=" + project["id"])[1]["conversations"][0]["project_id"] == project["id"]
        assert request(browser, url, "/api/conversations?project=none")[1]["conversations"] == []
        status, trace_headers, _ = open_panel(browser, url, "/api/conversations")
        assert status == 200 and re.fullmatch(r"[a-f0-9]{24}", trace_headers["X-Request-ID"])
        assert re.fullmatch(r"php;dur=\d+, gateway;dur=\d+", trace_headers["Server-Timing"])

        def unavailable_catalog(*_args, **_kwargs):
            raise sqlite3.OperationalError("fixture private database information")

        with monkeypatch.context() as unavailable:
            unavailable.setattr(gateway.store, "web_catalog", unavailable_catalog)
            assert request(browser, url, "/api/conversations", headers={"X-Onmyoji-Request-Id": "a" * 24}) == (
                503, {"error": {"code": "database_error"}},
            )
        recorded = capsys.readouterr().out
        events = [json.loads(line.removeprefix("web_request ")) for line in recorded.splitlines() if line.startswith("web_request ")]
        relevant = [item for item in events if item["operation"] == "catalog" and item["status"] == 503]
        assert len(relevant) == 2 and {item["layer"] for item in relevant} == {"gateway", "panel_proxy"}
        assert relevant[0]["request_id"] == relevant[1]["request_id"] != "a" * 24
        assert "fixture private database information" not in recorded
        path = f"/api/conversations/{first}"
        assert request(browser, url, path, {"revision": 1, "project_id": None}, method="PATCH", csrf=csrf)[0] == 400
        assert request(browser, url, path, {"revision": 1, "instructions": "Registre as fontes."}, method="PATCH", csrf=csrf)[0] == 200
        send = {"client_message_id": str(uuid4()), "text": "Pedido anterior"}
        assert request(browser, url, f"{path}/messages", send, csrf=csrf)[0] == 202
        assert request(browser, url, endpoint, {"revision": 1, "icon": 208}, method="PATCH", csrf=csrf)[0] == 400
        status, response = request(browser, url, endpoint, {"revision": 1, "workspace": str(new), "icon": 207}, method="PATCH", csrf=csrf)
        assert status == 200 and response["project"]["revision"] == 2 and response["project"]["icon"] == 207
        assert request(browser, url, endpoint)[1]["project"]["icon"] == 207
        status, response = request(browser, url, endpoint, {"revision": 1, "name": "Aba antiga"}, method="PATCH", csrf=csrf)
        assert status == 409 and response["project"]["workspace"] == str(new.resolve())
        for identifier in (first, second):
            send = {"client_message_id": str(uuid4()), "text": "Pedido no novo diretório"}
            assert request(browser, url, f"/api/conversations/{identifier}/messages", send, csrf=csrf)[0] == 202
        rows = gateway.store.db.execute("SELECT text,turn_context FROM inbox_items WHERE origin='web' ORDER BY global_sequence").fetchall()
        assert [json.loads(ctx)["web_project"]["workspace"] for _, ctx in rows] == [str(old.resolve()), str(new.resolve()), str(new.resolve())]
        admitted = json.loads(rows[0][1])
        assert admitted["web_execution"]["model"] == "rapido" and admitted["web_execution"]["service_tier"] == "fast"
        assert admitted["web_instructions"] == "Registre as fontes."
        assert request(browser, url, endpoint, {"revision": 2, "archived": True}, method="PATCH", csrf=csrf)[0] == 200
        assert request(browser, url, "/api/conversations", creation, csrf=csrf)[0] == 201
        assert request(browser, url, "/api/conversations", {"project_id": project["id"]}, csrf=csrf)[0] == 409
        assert request(browser, url, endpoint, {"revision": 3}, method="DELETE", csrf=csrf)[0] == 409


@pytest.mark.parametrize("action", ["edit", "discard", "steer"])
def test_queue_actions_cross_https_proxy_php_and_durable_gateway(tmp_path, monkeypatch, action):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    # A capacidade é controlada; transporte, sessão, revisão e escrita são reais.
    monkeypatch.setattr(gateway, "web_steering_available", lambda _conversation: True)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    conversation = gateway.store.web_create(owner)["id"]
    address = "web:" + conversation
    gateway.store.web_submit(owner, conversation, uuid4().hex, "Turno em andamento")
    inbox = gateway.store.next_input(address, 0)["id"]
    execution = gateway.store.reserve(address, 0, inbox, 30)
    gateway.store.bind(execution, "epoch", "thread", "turn")
    gateway.store.operation_result(gateway.store.operation(inbox, execution, "turn/start", None), "accepted")
    certificate, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(certificate))))
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        path = f"/api/conversations/{conversation}/messages"
        status, response = request(browser, url, path, {"client_message_id": uuid4().hex, "text": "Mensagem pendente"}, csrf=csrf)
        assert status == 202
        queued = response["message"]
        route = f"{path}/{queued['id']}/queue"
        payload = {"action": action, "revision": queued["queue_revision"]}
        assert request(browser, url, route, payload)[0] == 403
        assert request(browser, url, route, method="GET")[0] == 405
        assert request(browser, url, route, dict(payload, revision=0), csrf=csrf)[0] == 400
        status, response = request(browser, url, route, payload, csrf=csrf)
        assert status == 200
        observed = request(browser, url, f"{path}/{queued['id']}")[1]["message"]
        assert observed == response["message"]
        if action == "steer":
            assert observed["queue_routing"] is True
            assert gateway.store.next_web_steer_input(address, 0)["text"] == queued["text"]
        else:
            assert observed["queue_removed"] and observed["queue_removal"] == action
            assert gateway.store.next_input(address, 0) is None


def test_planning_controls_cross_the_authenticated_tls_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    conversation = gateway.store.web_create(owner)["id"]
    question_id = uuid4().hex
    question = {"id": question_id, "questions": [{"id": "scope", "question": "Qual é o escopo?"}]}
    allowed = True
    observed = []
    monkeypatch.setattr(gateway, "web_planning_available", lambda: allowed)
    monkeypatch.setattr(gateway, "web_planning_questions", lambda *_args: question)

    def answer(principal, identifier, request_id, answers):
        observed.append((principal, identifier, request_id, answers))
        return {"answered": True}

    monkeypatch.setattr(gateway, "answer_web_planning_questions", answer)
    certificate, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(certificate))))
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        assert request(browser, url, "/api/conversations")[1]["planning_available"] is True
        path = f"/api/conversations/{conversation}/messages"
        payload = {"client_message_id": uuid4().hex, "text": "Planeje a alteração", "planning": True}
        status, receipt = request(browser, url, path, payload, csrf=csrf)
        assert status == 202 and receipt["message"]["planning"] is True
        status, history = request(browser, url, path)
        assert status == 200 and history["planning_questions"] == question
        assert history["composer_status"]["planning"] is True

        answer_path = f"/api/conversations/{conversation}/planning-questions/{question_id}/answer"
        answers = {"scope": {"answers": ["Interface"]}}
        assert request(browser, url, answer_path, {"answers": answers})[0] == 403
        assert request(browser, url, answer_path, method="GET")[0] == 405
        assert request(browser, url, answer_path, {"answers": []}, csrf=csrf)[0] == 400
        assert request(browser, url, answer_path, {"answers": answers}, csrf=csrf) == (200, {"answered": True})
        assert observed == [(owner, conversation, question_id, answers)]

        allowed = False
        assert request(browser, url, path, payload, csrf=csrf) == (202, receipt)
        status, rejected = request(browser, url, path, {**payload, "client_message_id": uuid4().hex}, csrf=csrf)
        assert status == 503 and rejected["error"]["code"] == "planning_unavailable"


def test_authenticated_web_input_reaches_durable_gateway_inbox(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    wakes = []
    monkeypatch.setattr(gateway, "_wake_worker", wakes.append)
    create_admin(php, tmp_path)
    browser, _ = new_browser()
    guest, _ = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        initial = sign_in(browser, url, server=process)
        assert 'data-portal-view="conversas"' in initial and 'data-portal-chat="preview"' in initial
        csrf = csrf_from(initial)
        assert request(guest, url, "/api/conversations")[0] == 401
        assert request(browser, url, "/api/conversations")[0] == 503
        (tmp_path / "configs/web-ui/conversations.toml").write_text("# Piloto\nenabled = true\n", encoding="utf-8")
        api = start_web_conversations(gateway)
        assert api is not None
        try:
            status, _, page = open_panel(browser, url)
            assert status == 200 and 'data-portal-view="conversas"' in page and 'data-portal-chat="live"' in page
            assert request(browser, url, "/api/conversations", {"title": "Conversa HTTP"})[0] == 403
            assert request(browser, url, "/api/conversations", {}, csrf=csrf,
                           headers={"Origin": "http://outro.exemplo"})[0] == 403
            attachment_options_path = "/api/conversations/options?attachments=1"
            assert request(guest, url, attachment_options_path)[0] == 401
            status, attachment_options = request(browser, url, attachment_options_path)
            assert status == 200 and set(attachment_options) == {"limits", "voice_replies"}
            assert request(browser, url, "/api/conversations", {"client_creation_id": "invalid"}, csrf=csrf)[0] == 400
            creation = {"title": "Conversa HTTP", "client_creation_id": str(uuid4())}
            status, response = request(browser, url, "/api/conversations", creation, csrf=csrf)
            assert status == 201
            assert request(browser, url, "/api/conversations", creation, csrf=csrf) == (201, response)
            conversation = response["conversation"]["id"]
            status, attachments = request(browser, url, f"/api/conversations/{conversation}/attachments")
            assert status == 200 and {key: attachments[key] for key in attachment_options} == attachment_options
            path = f"/api/conversations/{conversation}/messages"
            payload = {"client_message_id": str(uuid4()), "text": "Texto recebido pelo Gateway"}
            status, receipt = request(browser, url, path, payload, csrf=csrf)
            assert status == 202
            assert request(browser, url, path, payload, csrf=csrf) == (202, receipt)
            assert request(browser, url, path, dict(payload, text="Outra mensagem"), csrf=csrf)[0] == 409
            assert wakes and all(destination == "web:" + conversation for destination in wakes)
            pending = gateway.store.next_input("web:" + conversation, 0)
            assert pending is not None and pending["origin"] == "web" and pending["text"] == payload["text"]
            assert request(browser, url, path)[1]["messages"] == [receipt["message"]]
            assert request(browser, url, f"{path}/{receipt['message']['id']}")[1] == receipt

            fragment = {"client_message_id": str(uuid4()), "text": "Complemento em fila"}
            status, combined = request(browser, url, path, fragment, csrf=csrf)
            assert status == 202 and combined["message"]["id"] == receipt["message"]["id"]
            assert combined["message"]["text"] == payload["text"] + "\n\n" + fragment["text"]
            assert request(browser, url, path, fragment, csrf=csrf) == (202, combined)
            history = request(browser, url, path)[1]
            assert len(history["messages"]) == 1
            assert history["queued_message"]["text"] == combined["message"]["text"]
            queue_path = f"{path}/{receipt['message']['id']}/queue"
            edit = {"action": "edit", "revision": combined["message"]["queue_revision"]}
            assert request(guest, url, queue_path, edit)[0] == 401
            assert request(browser, url, queue_path, edit)[0] == 403
            assert request(browser, url, queue_path, dict(edit, revision=receipt["message"]["queue_revision"]), csrf=csrf)[0] == 409
            assert request(browser, url, queue_path, dict(edit, action="steer"), csrf=csrf)[0] == 409
            status, removed = request(browser, url, queue_path, edit, csrf=csrf)
            assert status == 200 and removed["message"]["queue_removal"] == "edit"
            history = request(browser, url, path)[1]
            assert history["queued_message"] is None and history["messages"] == []
            assert gateway.store.next_input("web:" + conversation, 0) is None

            endpoint = json.loads((tmp_path / ENDPOINT).read_text(encoding="utf-8"))
            link = http.client.HTTPConnection("127.0.0.1", endpoint["port"], timeout=5)
            try:
                link.request("GET", path)
                response = link.getresponse()
                assert response.status == 401
                response.read()
                link.request("GET", path, headers={"Authorization": "Bearer " + endpoint["token"],
                                                   "X-Onmyoji-Principal": "a" * 64})
                response = link.getresponse()
                assert response.status == 404
                response.read()
            finally:
                link.close()
        finally:
            api.close()
            gateway.database.close()
        assert not (tmp_path / ENDPOINT).exists()


def test_web_catalog_preferences_and_history_through_tls_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    install_model_catalog(gateway, monkeypatch)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    certificate, key = tls_certificate(tmp_path)
    client_context = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    guest, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    api = start_web_conversations(gateway)
    assert api is not None

    try:
        with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process):
            csrf = csrf_from(sign_in(browser, url, server=process))
            catalog = "/api/conversations"
            options = f"{catalog}/options"
            assert request(guest, url, options + "?refresh=1")[0] == 401
            assert request(browser, url, options, {}, csrf=csrf) == (405, {"error": {"code": "method_not_allowed"}})
            assert request(browser, url, options + "?limit=1")[0] == 400
            assert request(browser, url, options + "?refresh=1&refresh=1")[0] == 400
            status, execution_options = request(browser, url, options + "?refresh=1")
            assert status == 200
            assert execution_options == {
                "editable": True, "available": True,
                "defaults": {"model": "fixture", "reasoning_effort": gateway.settings.effort, "service_tier": ""},
                "models": [
                    {"id": "fixture", "reasoning_efforts": ["medium", "high"], "default_reasoning_effort": "medium", "service_tiers": []},
                    {"id": "rapido", "reasoning_efforts": ["low"], "default_reasoning_effort": "low",
                     "service_tiers": [{"id": "fast", "label": "Fast"}]},
                    {"id": "sem-esforco", "reasoning_efforts": [], "default_reasoning_effort": "", "service_tiers": []},
                ],
            }
            assert request(browser, url, options) == (200, execution_options)
            first = request(browser, url, catalog, {"title": "Plano de execução"}, csrf=csrf)[1]["conversation"]
            second = request(browser, url, catalog, {"title": "Outra conversa"}, csrf=csrf)[1]["conversation"]
            resource = f"{catalog}/{first['id']}"
            assert first["model"] is None and first["reasoning_effort"] is None and first["show_activity"] is False
            preferences = {"revision": first["revision"], "title": "Decisão técnica", "pinned": True,
                           "model": "rapido", "reasoning_effort": "low", "service_tier": "fast", "show_activity": True}
            assert request(guest, url, resource, preferences, method="PATCH", csrf=csrf)[0] == 401
            assert request(browser, url, resource, preferences, method="PATCH")[0] == 403
            assert request(browser, url, resource, preferences, method="PATCH", csrf=csrf,
                           headers={"Origin": "https://outro.exemplo"})[0] == 403
            assert request(browser, url, resource, dict(preferences, pinned=1), method="PATCH", csrf=csrf)[0] == 400
            assert request(browser, url, resource, dict(preferences, reasoning_effort="high"), method="PATCH", csrf=csrf) == (
                400, {"error": {"code": "invalid_execution_preferences"}},
            )
            assert request(browser, url, resource, dict(preferences, service_tier="ultrafast"), method="PATCH", csrf=csrf) == (
                400, {"error": {"code": "invalid_execution_preferences"}},
            )
            assert request(browser, url, resource)[0] == 405
            assert request(browser, url, catalog, preferences, method="PATCH", csrf=csrf)[0] == 405
            status, body = request(browser, url, resource, preferences, method="PATCH", csrf=csrf, headers={"Origin": url})
            assert status == 200
            current = body["conversation"]
            assert current["pinned"] is True and current["title"] == preferences["title"]
            assert current["model"] == "rapido" and current["reasoning_effort"] == "low" and current["show_activity"] is True
            assert current["service_tier"] == "fast" and second["service_tier"] is None
            assert current["revision"] == first["revision"] + 1
            assert request(browser, url, resource, preferences, method="PATCH", csrf=csrf) == (
                409, {"error": {"code": "revision_conflict"}, "conversation": current},
            )

            page = request(browser, url, catalog + "?limit=1")[1]
            assert page["conversations"] == [current] and page["next_cursor"]
            query = urlencode({"cursor": page["next_cursor"], "limit": 1})
            assert request(browser, url, f"{catalog}?{query}")[1] == {"conversations": [second], "next_cursor": None,
                                                                     "planning_available": False}
            query = urlencode({"q": "Decisão técnica"})
            assert request(browser, url, f"{catalog}?{query}")[1] == {"conversations": [current], "next_cursor": None,
                                                                     "planning_available": False}
            assert request(browser, url, catalog + "?q=%ZZ")[0] == 400
            assert request(browser, url, catalog + "?q=one&q=two")[0] == 400

            history = f"{resource}/messages"
            oldest_unread = catalog + "?oldest_unread=1"
            assert request(guest, url, oldest_unread)[0] == 401
            assert request(browser, url, oldest_unread) == (200, {"conversation": None})
            mark_unread = {"read_state": {"unread": True}}
            assert request(guest, url, resource, mark_unread, method="PATCH", csrf=csrf)[0] == 401
            assert request(browser, url, resource, mark_unread, method="PATCH")[0] == 403
            for invalid in (False, {"unread": False}, {"sequence": None, "revision": 0}, {"sequence": 0, "revision": False}):
                payload = {"read_state": invalid}
                assert request(browser, url, resource, payload, method="PATCH", csrf=csrf)[0] == 400
            unread = {"revision": 1, "last_read_sequence": None}
            assert request(browser, url, resource, mark_unread, method="PATCH", csrf=csrf) == (200, {"read_state": unread})
            assert request(browser, url, history)[1]["conversation"]["read_state"] == unread
            assert request(browser, url, catalog)[1]["conversations"][0]["read_state"] == unread
            assert request(browser, url, oldest_unread)[1]["conversation"]["id"] == first["id"]
            read = {"revision": 2, "last_read_sequence": 0}
            mark_read = {"read_state": {"sequence": 0, "revision": 1}}
            assert request(browser, url, resource, mark_read, method="PATCH", csrf=csrf) == (200, {"read_state": read})
            assert request(browser, url, oldest_unread) == (200, {"conversation": None})

            messages = []
            destination = "web:" + first["id"]
            for text in ("Uma", "Duas", "Três"):
                status, body = request(browser, url, history, {"text": text, "client_message_id": str(uuid4())}, csrf=csrf)
                assert status == 202
                if text != "Três":
                    inbox = gateway.store.next_input(destination, 0)["id"]
                    execution = gateway.store.reserve(destination, 0, inbox, 30)
                    gateway.store.save_terminal_output(execution, "completed_silent", None, "", "text", False)
                    status, body = request(browser, url, f"{history}/{body['message']['id']}")
                    assert status == 200
                messages.append(body["message"])
            latest = request(browser, url, f"{history}?limit=2")[1]
            assert latest["messages"] == messages[1:]
            assert latest["previous_cursor"] == messages[1]["sequence"]
            assert latest["has_older"] is True and latest["has_newer"] is False
            older = request(browser, url, f"{history}?before={latest['previous_cursor']}")[1]
            assert older["messages"][1:] == messages[:1] and older["previous_cursor"] is None
            assert older["messages"][0]["role"] == "model_change"
            assert older["messages"][0]["text"] == "fixture / medium / Velocidade padrão → rapido / low / Fast"
            assert older["has_older"] is False and older["has_newer"] is True
            incremental = request(browser, url, f"{history}?after={older['next_cursor']}&limit=1")[1]
            assert incremental["messages"] == messages[1:2]
            assert incremental["previous_cursor"] == incremental["next_cursor"] == messages[1]["sequence"]
            assert incremental["has_older"] is True and incremental["has_newer"] is True
            last = request(browser, url, f"{history}?after={incremental['next_cursor']}")[1]
            assert last["messages"] == messages[2:] and last["next_cursor"] == latest["next_cursor"]
            assert last["has_older"] is True and last["has_newer"] is False
            empty = request(browser, url, f"{history}?after={last['next_cursor']}")[1]
            assert empty["messages"] == [] and empty["next_cursor"] == last["next_cursor"] and empty["previous_cursor"] is None
            assert empty["has_older"] is False and empty["has_newer"] is False
            assert request(browser, url, f"{history}?after=1&before=2")[0] == 400

            reset = {"revision": current["revision"], "model": None, "reasoning_effort": None,
                     "service_tier": None, "show_activity": False}
            status, reset_body = request(browser, url, resource, reset, method="PATCH", csrf=csrf)
            assert status == 200
            restored = reset_body["conversation"]
            assert restored["model"] is None and restored["reasoning_effort"] is None and restored["show_activity"] is False
            assert restored["service_tier"] is None
            queued = gateway.store.next_input("web:" + first["id"], 0)
            assert json.loads(queued["turn_context"])["web_execution"] == {
                "model": "rapido", "reasoning_effort": "low", "service_tier": "fast", "show_activity": True,
            }

            assert request(browser, url, catalog, {"title": None}, csrf=csrf)[0] == 400
            status, created = request(browser, url, catalog, {}, csrf=csrf)
            assert status == 201 and created["conversation"]["title"] == "Nova conversa"
            automatic = created["conversation"]
            automatic_history = f"{catalog}/{automatic['id']}/messages"
            payload = {"text": "Primeiro passo\nMais detalhes", "client_message_id": str(uuid4())}
            assert request(browser, url, automatic_history, payload, csrf=csrf)[0] == 202
            renamed = request(browser, url, automatic_history)[1]["conversation"]
            assert renamed["title"] == "Primeiro passo" and renamed["revision"] == automatic["revision"] + 1
            inherited = gateway.store.next_input("web:" + automatic["id"], 0)
            assert json.loads(inherited["turn_context"])["web_execution"] == {
                "model": "fixture", "reasoning_effort": gateway.settings.effort, "show_activity": False,
            }

            archived_path = f"{catalog}/{second['id']}"
            assert request(browser, url, f"{catalog}?archived=talvez")[0] == 400
            archive = {"revision": second["revision"], "archived": True}
            status, body = request(browser, url, archived_path, archive, method="PATCH", csrf=csrf)
            archived = body["conversation"]
            assert status == 200 and archived["archived"] is True
            assert request(browser, url, f"{catalog}?archived=true&q=Outra")[1]["conversations"] == [archived]
            assert second["id"] not in [record["id"] for record in request(browser, url, catalog)[1]["conversations"]]
            assert request(browser, url, archived_path + "/messages")[0] == 200
            assert request(browser, url, archived_path + "/messages", payload, csrf=csrf)[1]["error"]["code"] == "conversation_archived"
            status, body = request(browser, url, archived_path, {"revision": archived["revision"], "archived": False},
                                   method="PATCH", csrf=csrf)
            assert status == 200 and body["conversation"]["archived"] is False
            delete = {"revision": body["conversation"]["revision"]}
            assert request(guest, url, archived_path, delete, method="DELETE", csrf=csrf)[0] == 401
            assert request(browser, url, archived_path, delete, method="DELETE")[0] == 403
            assert request(browser, url, catalog, delete, method="DELETE", csrf=csrf)[0] == 405
            assert request(browser, url, archived_path, {"revision": second["revision"]}, method="DELETE", csrf=csrf)[0] == 409
            assert request(browser, url, resource, {"revision": restored["revision"]}, method="DELETE", csrf=csrf) == (
                409, {"error": {"code": "conversation_busy"}},
            )
            assert request(browser, url, archived_path, delete, method="DELETE", csrf=csrf) == (200, {"deleted": True})
            assert request(browser, url, archived_path + "/messages")[0] == 404

            endpoint = json.loads((tmp_path / ENDPOINT).read_text(encoding="utf-8"))
            link = http.client.HTTPConnection("127.0.0.1", endpoint["port"], timeout=5)
            try:
                link.request("PATCH", resource, body=json.dumps(preferences), headers={
                    "Authorization": "Bearer " + endpoint["token"], "X-Onmyoji-Principal": "a" * 64,
                    "Content-Type": "application/json",
                })
                response = link.getresponse()
                assert response.status == 404 and json.load(response) == {"error": {"code": "not_found"}}
            finally:
                link.close()
    finally:
        api.close()
        gateway.database.close()


def test_web_turn_details_and_lazy_diff_through_tls(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    store = gateway.store
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    certificate, key = tls_certificate(tmp_path)
    client_context = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    guest, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    conversation = store.web_create(owner, "Alterações do turno")["id"]
    address = "web:" + conversation
    message = store.web_submit(owner, conversation, uuid4().hex, "Atualize a regra de juros.")["id"]
    inbox = store.next_input(address, 0)["id"]
    execution = store.reserve(address, 0, inbox, 30)
    with gateway.database:
        gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", ("thread", address))
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    patch = "@@ -1 +1 @@\n-antigo\n+novo\n"
    plan = {"steps": [{"step": "Revisar a regra", "status": "inProgress"}]}
    usage = {"used_tokens": 48000, "context_window": 128000, "percent_used": 31}
    assert store.web.record_turn_plan(inbox, execution, plan)
    assert store.web.record_turn_files(inbox, execution, [
        {"path": "regra.py", "kind": "modified", "added": 1, "removed": 1, "diff": patch, "truncated": False},
    ])
    assert store.web.record_context_usage(inbox, execution, usage)
    store.save_terminal_output(execution, "completed", "Regra atualizada.", "item", "text", False)
    api = start_web_conversations(gateway)
    assert api is not None

    try:
        with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process):
            sign_in(browser, url, server=process)
            history = f"/api/conversations/{conversation}/messages"
            status, page = request(browser, url, history)
            assert status == 200 and page["context_usage"] == usage
            user, assistant = page["messages"]
            assert user["id"] == message and user["turn_details"]["plan"] == plan
            summary, = user["turn_details"]["files"]
            assert summary["path"] == "regra.py" and summary["has_diff"] and "diff" not in summary
            assert "turn_details" not in assistant
            query = f"?change={summary['id']}"
            resource = f"{history}/{message}{query}"
            assert request(browser, url, resource)[1]["file"]["diff"] == patch
            assert request(guest, url, resource)[0] == 401
            assert request(browser, url, f"{history}/{assistant['id']}{query}")[0] == 404
            assert request(browser, url, f"{history}/{message}?change=invalid")[0] == 400
            assert request(browser, url, resource + "&activity_before=1")[0] == 400
            assert request(browser, url, resource, method="POST")[0] == 405
    finally:
        api.close()
        gateway.database.close()


def test_native_goal_controls_are_validated_and_relayed_through_tls(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    conversation = gateway.store.web_create(owner, "Meta Web")["id"]
    other = gateway.store.web_create("b" * 64, "Conversa de outra conta")["id"]
    goal = {"threadId": "private-goal-thread", "objective": "Concluir a revisão", "status": "paused",
            "updatedAt": 123, "tokensUsed": 42}
    reads, actions = [], []

    def rpc(method, params, **_kwargs):
        reads.append((method, params))
        if method == "experimentalFeature/list":
            return {"data": [{"name": "goals", "enabled": True}]}
        assert method == "thread/goal/get" and params == {"threadId": goal["threadId"]}
        return {"goal": goal}

    def admit(principal, chat, action, objective, expected, confirmed, *, resolve_options):
        actions.append((principal, chat, action, objective, expected, confirmed))
        assert callable(resolve_options)
        return {"pending": True, "goal": None}

    client = SimpleNamespace(request=rpc, process_epoch="fixture")
    monkeypatch.setattr(gateway, "_app_client", lambda: client)
    monkeypatch.setattr(gateway, "web_goal_admit", admit)
    certificate, key = tls_certificate(tmp_path)
    context = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=context))
    guest, _ = new_browser(urllib.request.HTTPSHandler(context=context))
    api = start_web_conversations(gateway)
    assert api is not None
    try:
        with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process):
            csrf = csrf_from(sign_in(browser, url, server=process))
            resource = f"/api/conversations/{conversation}/messages?goal=1"
            assert request(guest, url, resource)[0] == 401
            assert request(browser, url, f"/api/conversations/{other}/messages?goal=1")[0] == 404
            assert not reads
            assert request(browser, url, resource)[1] == {"available": True, "goal": None, "pending": False}
            assert [method for method, _ in reads] == ["experimentalFeature/list"]
            assert request(browser, url, resource, {"action": "set", "objective": "Uma meta"})[0] == 403
            assert request(browser, url, resource, {"action": "clear"}, csrf=csrf)[0] == 409
            assert request(browser, url, resource, {"action": "set", "objective": "a" * 4001}, csrf=csrf)[0] == 400
            assert request(browser, url, resource, {"action": "set", "objective": "a", "threadId": "forged"}, csrf=csrf)[0] == 400
            assert request(browser, url, resource + "&confirm=true", {"action": "clear", "confirm": True}, csrf=csrf)[0] == 400
            assert not actions

            assert request(browser, url, resource, {"action": "set", "objective": " Uma meta "}, csrf=csrf)[0] == 202
            assert actions == [(owner, conversation, "start", "Uma meta", None, False)]
            with gateway.store.lock, gateway.database:
                gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                         (goal["threadId"], "web:" + conversation))
            visible = request(browser, url, resource)[1]
            revision = visible["goal"]["revision"]
            assert visible["goal"] == {"objective": "Concluir a revisão", "status": "paused", "updated_at": 123,
                                       "tokens_used": 42, "revision": goal_revision(goal)}
            goal.update(updatedAt=124, tokensUsed=43)
            assert request(browser, url, resource)[1]["goal"]["revision"] == revision
            assert request(browser, url, resource, {"action": "resume", "expected_revision": revision}, csrf=csrf)[0] == 202
            assert actions[-1] == (owner, conversation, "resume", None, revision, False)
            assert {method for method, _ in reads} == {"experimentalFeature/list", "thread/goal/get"}
    finally:
        api.close()
        gateway.database.close()


def test_web_fork_preserves_selected_turn_and_allows_branching_again_through_tls(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    store = gateway.store
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    certificate, key = tls_certificate(tmp_path)
    client_context = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    guest, _ = new_browser(urllib.request.HTTPSHandler(context=client_context))
    original_thread, branch_thread, nested_thread = (str(uuid4()) for _ in range(3))
    original_turns = [str(uuid4()), str(uuid4())]
    calls = []

    def codex_request(method, parameters, **_kwargs):
        calls.append((method, parameters))
        thread = {original_thread: branch_thread, branch_thread: nested_thread}[parameters["threadId"]]
        return {"thread": {"id": thread, "turns": []}}

    monkeypatch.setattr(gateway, "_app_client", lambda: SimpleNamespace(request=codex_request))
    api = start_web_conversations(gateway)
    assert api is not None

    try:
        with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process):
            csrf = csrf_from(sign_in(browser, url, server=process))
            catalog = "/api/conversations"
            status, created = request(browser, url, catalog, {"title": "Conversa de origem"}, csrf=csrf)
            assert status == 201
            source = created["conversation"]["id"]
            source_gateway = "web:" + source
            with gateway.database:
                gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                         (original_thread, source_gateway))

            source_path = f"{catalog}/{source}"
            history = f"{source_path}/messages"
            for number, turn in enumerate(original_turns, 1):
                payload = {"text": f"Pergunta {number}", "client_message_id": str(uuid4())}
                assert request(browser, url, history, payload, csrf=csrf)[0] == 202
                inbox = store.next_input(source_gateway, 0)["id"]
                execution = store.reserve(source_gateway, 0, inbox, 30)
                store.bind(execution, "fixture", original_thread, turn)
                store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
                store.save_terminal_output(execution, "completed", f"Resposta {number}", f"item-{number}", "text", False)

            original_history = request(browser, url, history)[1]["messages"]
            first_reply = original_history[1]
            assert first_reply["role"] == "assistant" and first_reply["text"] == "Resposta 1"
            fork = f"{source_path}/fork/{first_reply['id']}"
            assert request(guest, url, fork, {}, csrf=csrf)[0] == 401
            assert request(browser, url, fork)[0] == 405
            assert request(browser, url, fork, {})[0] == 403
            assert not calls

            status, created = request(browser, url, fork, {"title": "Ramo escolhido"}, csrf=csrf)
            assert status == 201
            assert created["conversation"]["title"] == "Ramo escolhido"
            branch = created["conversation"]["id"]
            branch_path = f"{catalog}/{branch}"
            inherited = request(browser, url, f"{branch_path}/messages")[1]["messages"]
            assert [(message["role"], message["text"]) for message in inherited] == [
                ("user", "Pergunta 1"), ("assistant", "Resposta 1"),
            ]
            assert inherited[1]["id"] != first_reply["id"]
            assert calls == [("thread/fork", {"threadId": original_thread, "lastTurnId": original_turns[0], "excludeTurns": True})]

            status, created = request(browser, url, f"{branch_path}/fork/{inherited[1]['id']}", {"title": "Ramo aninhado"}, csrf=csrf)
            assert status == 201
            assert calls[-1] == ("thread/fork", {"threadId": branch_thread, "lastTurnId": original_turns[0], "excludeTurns": True})
            nested = created["conversation"]["id"]
            assert len({source, branch, nested}) == 3
            nested_history = request(browser, url, f"{catalog}/{nested}/messages")[1]["messages"]
            assert [(message["role"], message["text"]) for message in nested_history] == [
                ("user", "Pergunta 1"), ("assistant", "Resposta 1"),
            ]
            assert request(browser, url, history)[1]["messages"] == original_history
    finally:
        api.close()
        gateway.database.close()
