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
from onmyoji_daemon.mcp.browser.runtime import BrowserRuntime
from onmyoji_daemon.mcp.browser.dependencies import chrome_executable
from onmyoji_daemon.mcp.browser.service import BrowserService
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.credentials.keepass import KeePassCredentialResolver
from onmyoji_daemon.telegram import Gateway, Settings
from onmyoji_daemon.web_conversations.service import WebConversationsServer


PORTAL = "https://portal.example.test"
OWNER = "a" * 64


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


def active_project(gateway):
    created = gateway.store.projects.create(OWNER, "Projeto autorizado")
    identifier = gateway.store.web_create(OWNER, project_id=created["id"])["id"]
    conversation = "web:" + identifier
    thread = "thread-fixture"
    with gateway.database_lock, gateway.database:
        gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", (thread, conversation))
    active = SimpleNamespace(conversation_id=conversation, generation=0, origin="web", source_trust="WEB_OPERATOR",
                             cancel_requested=False, suppressed=False, completed=threading.Event(), web_planning=False,
                             turn_id="turn-fixture", process_epoch="epoch-fixture", execution_id="execution-fixture")
    gateway.app_server = SimpleNamespace(process_epoch=active.process_epoch)
    gateway.app_turns[thread] = active
    return created["id"], conversation, active


def test_portal_configuration_normalizes_origins_and_rejects_untrusted_submit(tmp_path):
    entry = str(uuid4())
    definition = portal(entry)
    definition["origins"] = ["https://PORTAL.example.test:443", PORTAL]
    assert portal_definition(definition)["origins"] == [PORTAL]
    assert BrowserConfiguration(tmp_path).load() == {"revision": 0, "enabled": False, "projects": {}, "portals": {}}
    definition["steps"][0]["destination"] = "https://foreign.example.test"
    with pytest.raises(BrowserError, match="invalid_step"):
        portal_definition(definition)
    for url in (None, "file:///C:/fixture", "https://user@portal.example.test", "https://portal.example.test:0"):
        with pytest.raises(BrowserError, match="invalid_url"):
            origin(url)


def test_grant_is_project_and_turn_scoped_and_revocation_invalidates_transport(gateway, vault_entry):
    service: BrowserService = gateway.browser
    project, conversation, active = active_project(gateway)
    other = gateway.store.projects.create(OWNER, "Mesmo workspace")["id"]
    other_conversation = "web:" + gateway.store.web_create(OWNER, project_id=other)["id"]
    definition = {"revision": 0, "enabled": True, "projects": {project: {"public": True, "portals": ["finance"]}},
                  "portals": {"finance": portal(vault_entry)}}
    with pytest.raises(BrowserError, match="vault_unlock_required"):
        service.save(OWNER, definition, False)
    assert service.save(OWNER, definition, True) == {"revision": 1}
    entry, stamp = service.thread_configuration(conversation, 0, project)
    token = entry["env"]["ONMYOJI_BROWSER_CAPABILITY"]
    assert stamp and token not in stamp
    assert service.thread_configuration(other_conversation, 0, other) == (None, None)
    assert service.call(token, "list_portals", {}) == {
        "public": True, "portals": [{"id": "finance", "label": "Portal de teste"}],
    }
    with pytest.raises(BrowserError, match="portal_denied"):
        service.call(token, "login", {"portal": "another"})
    with pytest.raises(BrowserError, match="not_found"):
        service.user_state("b" * 64, conversation)
    active.web_planning = True
    with pytest.raises(BrowserError, match="browser_turn_inactive"):
        service.call(token, "inspect", {})
    active.web_planning = False
    assert service.save(OWNER, definition | {"revision": 1, "projects": {}}, False) == {"revision": 2}
    with pytest.raises(BrowserError, match="unauthorized"):
        service.call(token, "list_portals", {})
    assert service.user_state(OWNER, conversation) == {"enabled": False}


def test_operator_approval_is_bound_to_one_attempt_and_does_not_return_credentials(gateway, vault_entry, monkeypatch):
    service = gateway.browser
    project, conversation, _ = active_project(gateway)
    service.save(OWNER, {"revision": 0, "enabled": True, "portals": {"finance": portal(vault_entry)},
                         "projects": {project: {"public": False, "portals": ["finance"]}}}, True)
    entry, _ = service.thread_configuration(conversation, 0, project)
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
    project, conversation, active = active_project(gateway)
    gateway.browser.save(OWNER, {"revision": 0, "enabled": True, "portals": {},
                                 "projects": {project: {"public": True, "portals": []}}}, False)

    async def exchange(parameters):
        async with stdio_client(parameters) as (incoming, outgoing):
            async with ClientSession(incoming, outgoing, read_timeout_seconds=10) as session:
                await session.initialize()
                tools = {item.name: item for item in (await session.list_tools()).tools}
                assert tools["login"].input_schema["required"] == ["portal"]
                allowed = await session.call_tool("list_portals", {})
                assert allowed.structured_content == {"public": True, "portals": []}
                assert not allowed.is_error
                invalid = await session.call_tool("list_portals", {"project": project})
                assert invalid.structured_content == {"error": {"code": "invalid_request"}}
                active.cancel_requested = True
                stopped = await session.call_tool("list_portals", {})
                assert stopped.structured_content == {"error": {"code": "browser_turn_inactive"}}

    with closing(WebConversationsServer(gateway)) as server:
        server.start()
        entry, _ = gateway.browser.thread_configuration(conversation, 0, project)
        parameters = StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"])
        asyncio.run(exchange(parameters))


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
                assert runtime.submit(runtime.viewer, "conversation", "frame", view, check) == {"status": "authentication_in_progress"}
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
