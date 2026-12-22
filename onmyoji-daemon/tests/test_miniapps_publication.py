"""Compatibilidade de URLs e callbacks do consumidor do Gateway compartilhado."""
import asyncio
import json
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

from aiohttp import ClientSession, TCPConnector
import pytest

from onmyoji_daemon.callbacks.service import CallbacksService
from onmyoji_daemon.gateway.service import PublicGateway
from onmyoji_daemon.mcp.oauth_broker import OAUTH_ADAPTERS
from onmyoji_daemon.miniapps import MiniAppsGateway
from onmyoji_daemon.rpc import RpcServer, call
from onmyoji_daemon.registry import SERVICES
from onmyoji_daemon.supervision.publication import PublicationCoordinator


def test_supervisor_retires_the_shared_miniapp_listener(tmp_path):
    """O upgrade retira a reserva persistida sem sincronizar a publicação antiga de novo."""
    gateway = PublicGateway(tmp_path, tmp_path / "configs/gateway", "gateway-token", http_port=0)
    gateway.registry.sync("mini-apps", "previous", [
        {"path_prefix": "a", "target": "http://127.0.0.1:39391", "ready": True},
    ])
    gateway.ready = True
    running = SimpleNamespace(state="running", generation="current", process=SimpleNamespace(poll=lambda: None))
    services = {name: SimpleNamespace(**vars(running), spec=SERVICES[name]) for name in ("gateway", "mini-apps")}

    def rpc(service, method, params, **_kwargs):
        assert service == "gateway"
        return gateway.rpc(method, params)

    try:
        coordinator = PublicationCoordinator(tmp_path, services, rpc)
        coordinator.reconcile()
        coordinator.reconcile()
        assert gateway.registry.inspect("a", "mini-apps")["removed"] is True
        assert gateway.status()["public_origin"] is None
    finally:
        gateway.close()


def test_publication_snapshot_preserves_configured_url_when_public_route_is_unavailable(tmp_path):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    root.mkdir()
    workspace.mkdir()
    config = root / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text("[codex]\nproject_directory=" + json.dumps(str(workspace)), encoding="utf-8")
    app = workspace / "app"
    app.mkdir()
    (app / "app.py").write_text("def create_app(): return None", encoding="utf-8")
    mini = MiniAppsGateway(root, root / "configs/daemon/services/mini-apps", "private", 39391)
    try:
        mini.rpc("mini-apps.publication.update", {"public_origin": "https://gateway.example.com", "public_ready": False, "gateway_ready": True, "listeners": [{"path_prefix": "a", "enabled": True, "ready": True}]})
        publication = mini.create({"root_path": str(app), "entrypoint": "app.py"})
        assert publication["public_url"] == "https://gateway.example.com/a/" + publication["id"] + "/"
        assert publication["local_url"].startswith("https://localhost:39391/a/")
        assert not publication["public_available"]
        assert [item["path_prefix"] for item in mini.rpc("mini-apps.publication.describe", {})["listeners"]] == ["a"]
        for method in ("status", "configure", "start", "stop", "restart", "provision"):
            with pytest.raises(ValueError, match="unknown"):
                mini.rpc("mini-apps.tunnel." + method, {})
    finally:
        mini.db.close()


@pytest.mark.parametrize("gateway_context", [True, False])
@pytest.mark.parametrize("integration,callback", [
    ("btg", "/oauth/mcp/btg/callback"),
    ("email", "/oauth/mcp/email/callback"),
    ("google", "/oauth/mcp/google/callback"),
    ("mercadolivre", "/oauth/mcp/mercadolivre/callback"),
    ("mercadopago", "/oauth/mcp/mercadopago/callback"),
    ("spotify", "/oauth/mcp/spotify/callback"),
])
def test_oauth_callbacks_and_redirect_work_without_miniapps(tmp_path, monkeypatch, integration, callback, gateway_context):
    """Exercita o Gateway HTTPS, as sessões reais e adaptadores simulados."""
    root = tmp_path / "instance"
    root.mkdir()
    callbacks = CallbacksService(root, root / "configs/daemon/services/callbacks", 0)
    gateway = PublicGateway(root, root / "configs/daemon/services/gateway", "gateway-token", http_port=0)
    oauth_started, allow_rpc_reply, rpc_stopped = threading.Event(), threading.Event(), threading.Event()
    rpc_server = RpcServer("127.0.0.1", 0, "callbacks-token", callbacks.rpc)
    rpc_worker = threading.Thread(target=rpc_server.serve_forever, args=(rpc_stopped,), daemon=True)
    rpc_worker.start()
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        callbacks.start_http()
        gateway.start_http()
        origin = "https://gateway.example.com"
        portal = "https://panel.example.com"
        if gateway_context:
            gateway.rpc("gateway.publication.context", {"public_origin": origin, "public_ready": True})
        listeners = callbacks.rpc("callbacks.publication.describe", {})["listeners"]
        assert [item["path_prefix"] for item in listeners] == ["oauth"]
        result = gateway.rpc("gateway.publication.sync", {"owner": "callbacks", "generation": "one", "listeners": listeners})
        callbacks.rpc("callbacks.publication.update", {"web_origin": portal, "public_origin": origin, "public_ready": True, "listeners": result["listeners"]})
        assert callbacks.rpc("callbacks.oauth.callback-url", {"integration": integration}) == {"integration": integration, "callbackUrl": portal + callback}
        assert callbacks.rpc("callbacks.oauth.callback-url", {"integration": integration, "redirect_uri": origin + callback}) == {
            "integration": integration, "callbackUrl": origin + callback, "configuredRedirectUri": origin + callback, "redirectMatches": True,
        }

        dynamic = integration in ("google", "spotify")
        if dynamic:
            # O host escolhido para a Web UI também pode ser atendido pelo Gateway.
            callbacks.rpc("callbacks.publication.update", {"web_origin": origin})
        broker = callbacks._oauth_broker()
        issuer = "https://id.example.com"
        endpoint = issuer + "/authorize"
        exchanges, sessions = [], []

        def adapter(provider, profile, action, **values):
            assert provider == integration and profile == "test"
            if action == "describe":
                assert values == ({"redirectUri": origin + callback} if dynamic else {})
                return {"issuer": issuer, "authorizationEndpoint": endpoint, "redirectUri": origin + callback, "storage_root": str(root / "state" / "mcp" / OAUTH_ADAPTERS[provider][1]), "binding": "test-binding", "requireIssuer": provider == "btg"}
            if action == "start":
                return {"authorizationUrl": endpoint + "?" + urlencode({"state": values["state"], "redirect_uri": values["redirectUri"], "response_type": "code"}), "expiresIn": 60}
            if action == "complete":
                exchanges.append(values)
                return {"authenticated": True}
            raise AssertionError(action)

        original_start = broker.start

        def start_and_wait(*args, **kwargs):
            receipt = original_start(*args, **kwargs)
            sessions.append(receipt)
            oauth_started.set()
            assert allow_rpc_reply.wait(5), "O callback público foi bloqueado pelo RPC OAuth."
            return receipt

        monkeypatch.setattr(broker, "adapter", adapter)
        monkeypatch.setattr(broker, "start", start_and_wait)
        pending = executor.submit(call, "127.0.0.1", rpc_server.port, "callbacks-token", "callbacks.oauth.start", {"integration": integration, "profile": "test", "confirm": True}, 10)
        assert oauth_started.wait(2)
        authorization = sessions[0]
        assert authorization["callbackUrl"] == origin + callback
        state = parse_qs(urlsplit(authorization["authorizationUrl"]).query)["state"][0]
        parameters = {"code": "private-code", "state": state, "iss": issuer}
        result_path = "/oauth/result/" + authorization["sessionId"]

        async def verify():
            gateway_status = gateway.status()
            origin_url = gateway_status["http_url"]
            context = ssl.create_default_context(cafile=gateway_status["ca_file"])
            headers = {"Host": "gateway.example.com"}
            async with ClientSession(connector=TCPConnector(ssl=context)) as session:
                if not gateway_context:
                    for wrong_host in ("unknown.example.com", "panel.example.com"):
                        async with session.get(origin_url + callback, params=parameters, headers={"Host": wrong_host},
                                               allow_redirects=False) as response:
                            assert response.status == 400
                duplicate_state = [(key, value) for key, value in parameters.items()] + [("state", "another-state")]
                async with session.get(origin_url + callback, params=duplicate_state, headers=headers) as response:
                    assert response.status == 400
                async with session.get(origin_url + callback, params=parameters, headers=headers, allow_redirects=False) as response:
                    assert response.status == 303
                    assert response.headers["Location"] == result_path
                async with session.get(origin_url + result_path, headers=headers) as response:
                    assert response.status == 200
                    message = await response.text()
                    assert "Autorização concluída" in message
                    assert "private-code" not in message and state not in message
                async with session.get(origin_url + callback, params=parameters, headers=headers) as response:
                    assert response.status == 400
                async with session.get(origin_url + "/internal/v1/tunnel", headers=headers) as response:
                    assert response.status == 404

        asyncio.run(verify())
        allow_rpc_reply.set()
        assert pending.result(timeout=2) == authorization
        assert exchanges == [{"code": "private-code", "state": state, "sessionId": authorization["sessionId"], "redirectUri": origin + callback}]

        callbacks.rpc("callbacks.publication.update", {"web_origin": portal})
        publication = callbacks.rpc("callbacks.status", {})["publication"]
        assert publication["web_ready"] and not publication["legacy_ready"]
        assert callbacks.rpc("callbacks.oauth.callback-url", {"integration": integration, "redirect_uri": origin + callback}) == {
            "integration": integration, "callbackUrl": portal + callback, "configuredRedirectUri": origin + callback, "redirectMatches": False,
        }
    finally:
        allow_rpc_reply.set()
        executor.shutdown(wait=True)
        rpc_stopped.set()
        rpc_worker.join(2)
        rpc_server.close()
        gateway.close()
        callbacks.stop_http()
