"""Exercita a autorização, o isolamento e o login sem credenciais reais."""

from __future__ import annotations

import asyncio
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs
from uuid import uuid4

import pytest
from pykeepass import create_database

from onmyoji_daemon.mcp.browser.configuration import BrowserConfiguration, BrowserError, origin, portal_definition
from onmyoji_daemon.mcp.browser.network import BrowserProxy, allowed_address
from onmyoji_daemon.mcp.browser.runtime import BrowserRuntime, BrowserSession
from onmyoji_daemon.mcp.browser.dependencies import chrome_executable
from onmyoji_daemon.mcp.browser.service import BrowserService
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.credentials.keepass import KeePassCredentialResolver
from onmyoji_daemon.telegram import AppServerTurn, Gateway, Settings
from onmyoji_daemon.web_conversations.service import WebConversationsServer, start_web_conversations


PORTAL = "https://portal.example.test"
OWNER = "a" * 64


def test_browser_viewer_returns_control_on_close_or_lease_expiration(tmp_path):
    async def scenario():
        async def record_move(x, y):
            events.append(("move", x, y))

        async def record_wheel(dx, dy):
            events.append(("wheel", dx, dy))

        events = []
        runtime = BrowserRuntime(tmp_path, tmp_path)
        page = SimpleNamespace(url=PORTAL, is_closed=lambda: False,
                               mouse=SimpleNamespace(move=record_move, wheel=record_wheel))
        session = BrowserSession(("test",), "lane", page, None, None)
        session.casting = True
        runtime.selected["lane"] = session
        check = lambda: None

        async def viewer(action, identifier, **fields):
            return await runtime.viewer("lane", action, {"viewer": identifier, **fields}, check)

        assert await runtime.user_activity("lane") == "idle"
        await viewer("frame", "observer")
        assert await runtime.user_activity("lane") == "idle"
        assert (await viewer("take", "hand"))["controlling"]
        assert (await viewer("frame", "observer"))["control_taken"]
        with pytest.raises(BrowserError, match="viewer_busy"):
            await viewer("release", "observer")
        with pytest.raises(BrowserError, match="browser_paused"):
            runtime._check_selection("lane", ("other",))
        await viewer("close", "observer")
        assert await runtime.user_activity("lane") == "paused"
        await viewer("input", "hand", kind="wheel", x=0.25, y=0.75, dx=18, dy=-42)
        assert events == [("move", 320, 600), ("wheel", 18, -42)]
        await viewer("frame", "observer")
        await viewer("close", "hand")
        assert (await viewer("frame", "observer"))["status"] == "ready"
        assert await runtime.user_activity("lane") == "idle"

        await viewer("take", "hand")
        session.viewers["hand"] = time.monotonic() - 1
        async with runtime._agent_operation(session, check):
            assert await runtime.user_activity("lane") == "active"
        assert await runtime.user_activity("lane") == "active"
        assert session.control is None
        assert (await viewer("frame", "observer"))["status"] == "ready"
        session.suspended = True
        orphaned = await viewer("frame", "observer")
        assert orphaned["status"] == "paused" and not orphaned["control_taken"]
        assert (await viewer("release", "observer"))["status"] == "ready"

    asyncio.run(scenario())


def target(selector):
    return {"selector": selector, "frame": []}


def portal(entry):
    return {
        "label": "Portal de teste", "url": PORTAL + "/login", "origins": [PORTAL], "policy": "approval",
        "login": {"profile": "fixture", "entry": str(entry)}, "totp": None,
        "steps": [
            {"origin": PORTAL, "destination": PORTAL, "fields": {"username": target("#user"), "password": target("#pass")},
             "submit": target("#go")},
            {"origin": PORTAL, "destination": PORTAL, "fields": {"totp": target("#totp")}, "submit": target("#send")},
        ],
        "success": {"origin": PORTAL, "target": target("#logged")},
    }


@pytest.fixture
def vault_entry(tmp_path, monkeypatch):
    path = tmp_path / "fixture.kdbx"
    kdbx = create_database(path, password="synthetic-master")
    folder = kdbx.add_group(kdbx.root_group, "Portais")
    entry = kdbx.add_entry(folder, "Portal", "fixture-user", "fixture-password",
                           otp="otpauth://totp/Fixture?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ")
    kdbx.save()
    config = McpConfiguration(tmp_path)
    document = config.credentials()
    document["vaults"]["fixture"] = {"cli_command": ["keepassxc-cli"], "database": {"windows": str(path), "linux": str(path)}}
    document["profiles"]["fixture"] = {"vault": "fixture", "allowed_entry_roots": ["Portais"], "auth": {
        "windows": {"mode": "windows_credential_manager", "target": "fixture"},
        "linux": {"mode": "command", "command": ["fixture"]},
    }}
    config.save_credentials(document)
    monkeypatch.setattr(KeePassCredentialResolver, "_master_password", lambda *_args, **_kwargs: "synthetic-master")
    return str(entry.uuid)


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    service = tmp_path / "configs" / "daemon" / "services" / "telegram"
    service.mkdir(parents=True)
    workspace = tmp_path / "work"
    workspace.mkdir()
    (tmp_path / "configs" / "onmyoji-system.toml").write_text(
        "[codex]\nproject_directory=" + json.dumps(workspace.as_posix()), encoding="utf-8",
    )
    (service.parent.parent / "daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    (service / "config.toml").write_text(
        'schema_version=1\n[telegram]\nvault_profile="fixture"\ntoken_entry="fixture"\n', encoding="utf-8",
    )
    gateway = Gateway(Settings.load(tmp_path, service))
    gateway.browser.port = 23456
    monkeypatch.setattr("onmyoji_daemon.mcp.browser.service.diagnostics",
                        lambda _root: {"windows": True, "chrome": True, "playwright": True, "ready": True})
    try:
        yield gateway
    finally:
        gateway.browser.close()
        gateway.deliveries._executor.shutdown(wait=True)
        gateway.database.close()


def active_conversation(gateway, project_id=None):
    identifier = gateway.store.web_create(OWNER, project_id=project_id)["id"]
    conversation = "web:" + identifier
    thread = "thread-" + identifier
    with gateway.database_lock, gateway.database:
        gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", (thread, conversation))
    active = SimpleNamespace(conversation_id=conversation, generation=0, origin="web", source_trust="WEB_OPERATOR",
                             cancel_requested=False, suppressed=False, completed=threading.Event(), web_planning=False,
                             turn_id="turn-fixture", process_epoch="epoch-fixture", execution_id="execution-fixture")
    gateway.app_server = SimpleNamespace(process_epoch=active.process_epoch)
    gateway.app_turns[thread] = active
    return conversation, active


def test_portal_configuration_normalizes_origins_and_rejects_untrusted_submit(tmp_path):
    entry = str(uuid4())
    definition = portal(entry)
    definition["origins"] = ["https://PORTAL.example.test:443", PORTAL]
    assert portal_definition(definition)["origins"] == [PORTAL]
    assert BrowserConfiguration(tmp_path).load() == {"revision": 0, "enabled": False, "portals": {}}
    definition["steps"][0]["destination"] = "https://foreign.example.test"
    with pytest.raises(BrowserError, match="invalid_step"):
        portal_definition(definition)
    for url in (None, "file:///C:/fixture", "https://user@portal.example.test", "https://portal.example.test:0"):
        with pytest.raises(BrowserError, match="invalid_url"):
            origin(url)


def test_global_activation_and_revocation_apply_to_all_projects_and_standalone_chats(gateway, vault_entry, monkeypatch):
    service: BrowserService = gateway.browser
    project = gateway.store.projects.create(OWNER, "Primeiro projeto")["id"]
    other = gateway.store.projects.create(OWNER, "Segundo projeto")["id"]
    conversation, active = active_conversation(gateway, project)
    other_conversation, _ = active_conversation(gateway, other)
    independent, _ = active_conversation(gateway)
    definition = {"revision": 0, "enabled": True, "portals": {"finance": portal(vault_entry)}}
    with pytest.raises(BrowserError, match="vault_unlock_required"):
        service.save(definition, False)
    assert service.save(definition, True) == {"revision": 1}
    tokens = []
    navigations = []
    monkeypatch.setattr(service.runtime, "submit", lambda *args: navigations.append(args))
    for chat in (conversation, other_conversation, independent):
        entry, stamp = service.thread_configuration(chat, 0)
        token = entry["env"]["ONMYOJI_BROWSER_CAPABILITY"]
        assert stamp and token not in stamp
        tokens.append(token)
        assert service.user_state(OWNER, chat)["enabled"]
        assert service.call(token, "list_portals", {}) == {
            "public": True, "portals": [{"id": "finance", "label": "Portal de teste"}],
        }
        service.call(token, "open_url", {"url": "https://example.test"})
        service.call(token, "open_portal", {"portal": "finance"})
    assert len(set(tokens)) == 3
    assert len({args[2] for args in navigations}) == 6
    token = tokens[0]
    with pytest.raises(BrowserError, match="not_found"):
        service.call(token, "login", {"portal": "another"})
    with pytest.raises(BrowserError, match="not_found"):
        service.user_state("b" * 64, conversation)
    active.web_planning = True
    with pytest.raises(BrowserError, match="browser_turn_inactive"):
        service.call(token, "inspect", {})
    active.web_planning = False
    assert service.save(definition | {"revision": 1, "enabled": False}, False) == {"revision": 2}
    for token in tokens:
        with pytest.raises(BrowserError, match="unauthorized"):
            service.call(token, "list_portals", {})
    assert service.user_state(OWNER, independent) == {"enabled": False}


def test_legacy_browser_configuration_preserves_activation_and_portals(tmp_path):
    configuration = BrowserConfiguration(tmp_path)
    configuration.path.parent.mkdir(parents=True)
    current = {"revision": 5, "enabled": True, "portals": {"finance": portal(uuid4())}}
    legacy = current | {"projects": {"a" * 32: {"public": False, "portals": ["finance"]}}}
    configuration.path.write_text(json.dumps(legacy), encoding="utf-8")
    assert configuration.load() == current
    with pytest.raises(BrowserError, match="invalid_configuration"):
        configuration.save(legacy, current)
    assert configuration.save(current, current) == current | {"revision": 6}
    assert json.loads(configuration.path.read_text(encoding="utf-8")) == current | {"revision": 6}


def test_gateway_loads_global_mcp_for_web_and_telegram_threads(gateway, monkeypatch):
    calls = []

    def request(method, params):
        calls.append((method, params))
        return {"thread": {"id": "web-thread" if params.get("serviceName") == "onmyoji_web" else "telegram-thread"},
                "cwd": str(gateway.settings.project)}

    client = SimpleNamespace(request=request, process_epoch="epoch-fixture")
    monkeypatch.setattr(gateway, "_unload_web_thread", lambda _client, thread: calls.append(("unload", thread)))
    conversation, _ = active_conversation(gateway)
    chat = 123
    context = {"source_trust": "AUTHORIZED_USER"}
    configuration = {"revision": 0, "enabled": True, "portals": {}}
    gateway.browser.save(configuration, False)
    assert gateway._app_web_thread(conversation, client, 0, "") == "web-thread"
    web_tool = calls[-1][1]["config"]["mcp_servers"]["onmyoji_browser"]
    assert web_tool["default_tools_approval_mode"] == "approve"
    assert calls[-1][1]["approvalPolicy"] == gateway.settings.approval
    assert gateway._app_thread(chat, client, context) == "telegram-thread"
    telegram_tool = calls[-1][1]["config"]["mcp_servers"]["onmyoji_browser"]
    assert telegram_tool["default_tools_approval_mode"] == "approve"
    assert calls[-1][1]["approvalPolicy"] == gateway.settings.approval
    assert web_tool["env"]["ONMYOJI_BROWSER_CAPABILITY"] != telegram_tool["env"]["ONMYOJI_BROWSER_CAPABILITY"]

    gateway.browser.save(configuration | {"revision": 1, "enabled": False}, False)
    assert gateway._app_web_thread(conversation, client, 0, "") == "web-thread"
    assert calls[-2] == ("unload", "web-thread")
    assert "mcp_servers" not in calls[-1][1]["config"]
    assert gateway._app_thread(chat, client, context) == "telegram-thread"
    assert calls[-2] == ("unload", "telegram-thread")
    assert "config" not in calls[-1][1]


def test_operator_approval_is_bound_to_one_attempt_and_does_not_return_credentials(gateway, vault_entry, monkeypatch):
    service = gateway.browser
    conversation, _ = active_conversation(gateway)
    service.save({"revision": 0, "enabled": True, "portals": {"finance": portal(vault_entry)}}, True)
    entry, _ = service.thread_configuration(conversation, 0)
    token = entry["env"]["ONMYOJI_BROWSER_CAPABILITY"]
    calls = []

    def runtime_call(method, *_args, **_kwargs):
        calls.append(method.__name__)
        return {"status": "authenticated"} if method.__name__ == "login" else False

    monkeypatch.setattr(service.runtime, "submit", runtime_call)
    with ThreadPoolExecutor(max_workers=1) as executor:
        work = executor.submit(service.call, token, "login", {"portal": "finance"})
        deadline = time.monotonic() + 5
        approval = None
        while not approval and time.monotonic() < deadline:
            approval = service.user_state(OWNER, conversation)["approval"]
            time.sleep(0.02)
        assert approval and approval["portal"] == "Portal de teste"
        assert calls == ["prepare_login"]
        vote = {"action": "approve", "id": approval["id"], "allow": True}
        assert service.user_action(OWNER, conversation, vote) == {"status": "approved"}
        assert work.result(5) == {"status": "authenticated"}
        with pytest.raises(BrowserError, match="approval_expired"):
            service.user_action(OWNER, conversation, vote)
        expired = executor.submit(service.call, token, "login", {"portal": "finance"})
        deadline = time.monotonic() + 5
        with service.changed:
            while not service.pending and time.monotonic() < deadline:
                service.changed.wait(0.05)
            next(iter(service.pending.values())).expires = time.monotonic() - 1
            service.changed.notify_all()
        assert expired.result(5) == {"status": "intervention_required", "reason": "approval_expired"}
    assert calls == ["prepare_login", "login", "prepare_login"]
    audit = service.settings(OWNER)["audit"]
    assert [(item["portal"], item["decision"], item["result"]) for item in audit] == [
        ("finance", "approval", "approval_expired"), ("finance", "approval", "authenticated"),
    ]
    assert "fixture-password" not in json.dumps(audit)


def test_global_transport_works_without_web_and_keeps_restricted_events_out(gateway):
    from onmyoji_daemon.mcp.browser.tools import _call

    browser = gateway.browser
    browser.save({"revision": 0, "enabled": True, "portals": {}}, False)
    gateway._generation("123")
    gateway.app_server = SimpleNamespace(process_epoch="epoch-fixture")
    active = AppServerTurn(123, "telegram-thread", threading.Event(), conversation_id="123",
                           turn_id="turn-fixture", source_trust="AUTHORIZED_USER", process_epoch="epoch-fixture")
    gateway.app_turns[active.thread_id] = active
    with closing(start_web_conversations(gateway)) as endpoint:
        assert not endpoint.server.conversations_enabled
        entry, _ = browser.thread_configuration("123", 0)
        env = entry["env"]
        port, token = int(env["ONMYOJI_BROWSER_PORT"]), env["ONMYOJI_BROWSER_CAPABILITY"]
        assert _call(port, token, "list_portals", {}) == {"public": True, "portals": []}

        active.origin = "event"
        with pytest.raises(BrowserError, match="browser_turn_inactive"):
            _call(port, token, "list_portals", {})
        active.browser_event_allowed = True
        assert _call(port, token, "list_portals", {}) == {"public": True, "portals": []}


def test_public_proxy_requires_auth_and_rejects_loopback():
    async def probe():
        proxy = BrowserProxy(None)
        configuration = await proxy.start()
        port = int(configuration["server"].rsplit(":", 1)[1])
        try:
            for auth, status in ((b"", b"407"), (b"Proxy-Authorization: " + proxy.authorization + b"\r\n", b"403")):
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                try:
                    writer.write(b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n" + auth + b"\r\n")
                    await writer.drain()
                    assert (await reader.readline()).split()[1] == status
                finally:
                    writer.close()
                    await writer.wait_closed()
        finally:
            await proxy.close()

    asyncio.run(probe())
    assert not allowed_address("::ffff:127.0.0.1", portal=True)
    assert not allowed_address("169.254.169.254", portal=True)
    assert not allowed_address("10.25.0.1", portal=False)
    assert allowed_address("10.25.0.1", portal=True)
    assert allowed_address("9.9.9.9", portal=False)


def test_stdio_delegates_to_gateway_without_trusting_a_project_argument(gateway, monkeypatch):
    pytest.importorskip("mcp")
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    monkeypatch.setattr("onmyoji_daemon.mcp.browser.service.mcp_runtime_python", lambda _root: Path(sys.executable))
    conversation, active = active_conversation(gateway)
    gateway.browser.save({"revision": 0, "enabled": True, "portals": {}}, False)

    async def exchange(parameters):
        async with stdio_client(parameters) as (incoming, outgoing):
            async with ClientSession(incoming, outgoing, read_timeout_seconds=10) as session:
                await session.initialize()
                tools = {item.name: item for item in (await session.list_tools()).tools}
                assert tools["login"].input_schema["required"] == ["portal"]
                fill = tools["fill"].input_schema
                assert fill["required"] == ["target", "text"]
                assert fill["properties"]["sensitive"]["type"] == "boolean"
                allowed = await session.call_tool("list_portals", {})
                assert allowed.structured_content == {"public": True, "portals": []}
                assert not allowed.is_error
                invalid = await session.call_tool("list_portals", {"project": "a" * 32})
                assert invalid.structured_content == {"error": {"code": "invalid_request"}}
                active.cancel_requested = True
                stopped = await session.call_tool("list_portals", {})
                assert stopped.structured_content == {"error": {"code": "browser_turn_inactive"}}

    with closing(WebConversationsServer(gateway)) as server:
        server.start()
        entry, _ = gateway.browser.thread_configuration(conversation, 0)
        parameters = StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"])
        asyncio.run(exchange(parameters))


def test_browser_submits_external_credentials_without_a_registered_portal(gateway, monkeypatch):
    pytest.importorskip("playwright")
    if chrome_executable() is None:
        pytest.skip("Chrome do Windows não disponível.")
    from io import BytesIO
    from urllib.parse import urlsplit
    from PIL import Image
    from onmyoji_daemon.mcp.browser.tools import _call

    posted = {}

    async def route(route, origins):
        assert origins is None
        path = urlsplit(route.request.url).path
        if path == "/login":
            html = ('<form method="post" action="/otp"><label>Usuário <input name="user"></label>'
                    '<label>Senha <input name="password" type="password"></label><button>Avançar</button></form>')
        elif path == "/otp":
            posted.update(parse_qs(route.request.post_data))
            html = ('<form method="post" action="/done"><label>Código <input name="otp" autocomplete="section-auth one-time-code"></label>'
                    '<label>Código adicional <input name="extra" style="position:absolute;left:50px;top:100px;width:200px;height:30px" '
                    'oninput="document.querySelector(\'p\').textContent = \'eco: \' + this.value"></label>'
                    '<button>Entrar</button></form><p></p>')
        else:
            posted.update(parse_qs(route.request.post_data))
            html = '<h1>Sessão autenticada</h1>'
        await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    monkeypatch.setattr(BrowserRuntime, "_route", staticmethod(route))
    conversation, _ = active_conversation(gateway)
    gateway.browser.save({"revision": 0, "enabled": True, "portals": {}}, False)
    with closing(WebConversationsServer(gateway)) as server:
        server.start()
        entry, _ = gateway.browser.thread_configuration(conversation, 0)
        env = entry["env"]
        port, token = int(env["ONMYOJI_BROWSER_PORT"]), env["ONMYOJI_BROWSER_CAPABILITY"]

        def operate(tool, arguments):
            return _call(port, token, tool, arguments)

        def target(label):
            return next(item["target"] for item in operate("inspect", {})["elements"] if item["label"] == label)

        def fill(label, value, **options):
            return operate("fill", {"target": target(label), "text": value, **options})

        def viewer(action):
            return gateway.browser.user_action(OWNER, conversation, {"action": action, "viewer": "viewer-for-tests"})

        def wait_for_frame():
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                result = viewer("frame")
                if result.get("frame"):
                    assert b64decode(result["frame"]).startswith(b"\xff\xd8")
                    return
                time.sleep(0.1)
            pytest.fail("O visualizador não recebeu a captura da aba aberta.")

        assert operate("list_portals", {}) == {"public": True, "portals": []}
        assert operate("open_url", {"url": PORTAL + "/login"})["status"] == "ready"
        wait_for_frame()
        assert viewer("close") == {"status": "closed"}
        wait_for_frame()
        assert viewer("take")["controlling"] is True
        assert viewer("release")["controlling"] is False
        assert fill("Usuário", "external-user")["status"] == "ready"
        assert fill("Senha", "external-password")["status"] == "ready"
        assert operate("click", {"target": target("Avançar")})["status"] == "ready"
        assert fill("Código", "189473")["status"] == "ready"
        with pytest.raises(BrowserError, match="invalid_request"):
            fill("Código adicional", "254611", sensitive="true")
        assert fill("Código adicional", "254611", sensitive=True)["status"] == "ready"
        inspected = operate("inspect", {})["text"]
        assert "eco: •••" in inspected and "254611" not in inspected

        shot = operate("screenshot", {})["image"]
        frame = viewer("frame")
        for encoded in (shot, frame["frame"]):
            with Image.open(BytesIO(b64decode(encoded))) as image:
                red, green, blue = image.getpixel((130, 115))
                assert red > 220 and green < 40 and blue > 220

        assert operate("click", {"target": target("Entrar")})["status"] == "ready"
        assert posted == {"user": ["external-user"], "password": ["external-password"],
                          "otp": ["189473"], "extra": ["254611"]}
        assert "Sessão autenticada" in operate("inspect", {})["text"]


def test_native_chrome_uses_vault_and_totp_and_preserves_live_session(tmp_path, monkeypatch, vault_entry):
    pytest.importorskip("playwright")
    if chrome_executable() is None:
        pytest.skip("Chrome do Windows não disponível.")
    deployment = portal(vault_entry)
    posted = {}
    finished = threading.Event()
    continue_login = threading.Event()
    deny_destination = threading.Event()

    async def route(request, allowed):
        from urllib.parse import urlsplit

        path = urlsplit(request.request.url).path
        assert allowed == {PORTAL}
        content = ""
        headers = {}
        if path == "/login":
            cookies = await request.request.all_headers()
            if "fixture-session=ok" in cookies.get("cookie", ""):
                content = '<h1 id="logged">Portal autenticado</h1>'
            else:
                action = "https://foreign.example.test" if deny_destination.is_set() else "/otp"
                content = (f'<form method="post" action="{action}"><input id="user" name="username">'
                           '<input id="pass" name="password" type="password"><button id="go">Avançar</button></form>')
        elif path == "/otp":
            posted.update(parse_qs(request.request.post_data))
            finished.set()
            await asyncio.to_thread(continue_login.wait, 8)
            content = ('<form method="post" action="/done"><input id="totp" name="otp" autocomplete="one-time-code">'
                       '<button id="send">Entrar</button></form>')
        elif path == "/done":
            posted.update(parse_qs(request.request.post_data))
            headers["Set-Cookie"] = "fixture-session=ok; Secure; HttpOnly; Path=/; Max-Age=300"
            content = '<h1 id="logged">Portal autenticado</h1>'
        await request.fulfill(status=200, content_type="text/html", headers=headers, body=content)

    monkeypatch.setattr(BrowserRuntime, "_route", staticmethod(route))
    key = ("portal", "fixture", "finance")
    view = {"viewer": "viewer-for-tests"}
    runtime = BrowserRuntime(tmp_path, tmp_path)
    check = lambda: None
    try:
        assert not runtime.submit(runtime.prepare_login, "conversation", key, deployment, check)
        with pytest.raises(BrowserError, match="browser_busy"):
            runtime.submit(runtime.prepare_login, "different", key, deployment, check)
        with ThreadPoolExecutor(max_workers=1) as executor:
            login = executor.submit(runtime.submit, runtime.login, "conversation", key, deployment, check)
            try:
                assert finished.wait(10)
                assert runtime.submit(runtime.viewer, "conversation", "frame", view, check) == {
                    "status": "authentication_in_progress", "activity": "active",
                }
            finally:
                continue_login.set()
            assert login.result(18) == {"status": "authenticated"}
        assert posted["username"] == ["fixture-user"]
        assert posted["password"] == ["fixture-password"]
        assert len(posted["otp"][0]) == 6 and posted["otp"][0].isdigit()
        public = runtime.submit(runtime.tool, "conversation", "inspect", {}, check)
        assert "Portal autenticado" in public["text"]
        assert "fixture-password" not in json.dumps(public)
        shot = runtime.submit(runtime.tool, "conversation", "screenshot", {}, check)
        assert b64decode(shot["image"]).startswith(b"\xff\xd8")
        runtime.submit(runtime.viewer, "conversation", "take", view, check)
        with pytest.raises(BrowserError, match="browser_paused"):
            runtime.submit(runtime.tool, "conversation", "inspect", {}, check)
        runtime.submit(runtime.viewer, "conversation", "release", view, check)
        assert runtime.submit(runtime.viewer, "conversation", "frame", view, check)["status"] == "ready"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            frame = runtime.submit(runtime.viewer, "conversation", "frame", view, check).get("frame")
            if frame:
                break
            time.sleep(0.1)
        assert frame and b64decode(frame).startswith(b"\xff\xd8")
    finally:
        runtime.close()

    restored = BrowserRuntime(tmp_path, tmp_path)
    try:
        assert restored.submit(restored.prepare_login, "conversation", key, deployment, check)
        deny_destination.set()
        posted.clear()
        wrong = restored.submit(restored.login, "different", ("test", "wrong"), deployment, check)
        assert wrong == {"status": "intervention_required", "reason": "login_destination_denied"}
        assert not posted
    finally:
        restored.close()
