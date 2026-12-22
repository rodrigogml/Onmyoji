"""Recebe retornos OAuth em loopback e encaminha aos adaptadores MCP cadastrados."""
from __future__ import annotations

import asyncio
import html
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from aiohttp import web

from ..gateway.component.tls import ensure_material, server_context
from ..public_hosts.proof_http import register_proof
from ..mcp.oauth_broker import BTG_INTEGRATION, OAUTH_ADAPTERS, OAUTH_CALLBACKS, McpOAuthBroker, OAuthError, oauth_callback_urls
from ..state_layout import listener_tls_path


class CallbacksService:
    """Disponibiliza o listener OAuth e administra sessões pelo RPC autenticado."""

    def __init__(self, root: Path, data_dir: Path, http_port: int):
        self.root = root.resolve()
        self.data_dir = data_dir.resolve()
        if not self.data_dir.is_relative_to(self.root / "configs"):
            raise ValueError("O estado de Callbacks deve permanecer em configs/.")
        self.tls_dir = listener_tls_path(self.root, "callbacks")
        self.http_port = http_port
        self.http_ready = False
        self.http_loop: asyncio.AbstractEventLoop | None = None
        self.http_thread: threading.Thread | None = None
        self.http_stop: asyncio.Event | None = None
        self.lock = threading.RLock()
        self.publication: dict[str, Any] = {}
        self.oauth_broker: McpOAuthBroker | None = None
        self.oauth_callback_hits: dict[str, list[float]] = {}

    def publication_status(self) -> dict[str, Any]:
        """Avalia o listener a partir do último snapshot autenticado do Supervisor."""
        with self.lock:
            snapshot = self.publication.copy()
        listeners = snapshot.get("listeners") or []
        listener = next((item for item in listeners if item.get("path_prefix") == "oauth"), {})
        snapshot["web_ready"] = bool(self.http_ready and snapshot.get("web_origin"))
        snapshot["legacy_ready"] = bool(
            self.http_ready and snapshot.get("public_ready") and snapshot.get("public_origin")
            and listener.get("enabled") and not listener.get("removed") and listener.get("ready")
        )
        return snapshot

    def _oauth_origins(self) -> tuple[str, ...]:
        publication = self.publication_status()
        origins = []
        if publication["web_ready"]:
            origins.append(publication["web_origin"])
        if publication["legacy_ready"]:
            origins.append(publication["public_origin"])
        if not origins:
            raise OAuthError("Verifique a origem HTTPS pública e a publicação de Callbacks para OAuth remoto")
        return tuple(dict.fromkeys(origin.rstrip("/") for origin in origins))

    def _oauth_broker(self) -> McpOAuthBroker:
        with self.lock:
            if self.oauth_broker is None:
                self.oauth_broker = McpOAuthBroker(self.root, self._oauth_origins)
            return self.oauth_broker

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        action = method.removeprefix("callbacks.")
        if action == "publication.describe":
            return {"schema_version": 1, "listeners": [{
                "path_prefix": "oauth", "target": f"https://127.0.0.1:{self.http_port}",
                "ca_file": str(self.tls_dir / "ca.pem"), "ready": self.http_ready,
            }]}
        if action == "publication.update":
            with self.lock:
                self.publication = params.copy()
            return {"updated": True}
        if action == "status":
            return {"state": "running", "http_port": self.http_port, "http_ready": self.http_ready,
                    "publication": self.publication_status()}
        if action.startswith("oauth."):
            return self._oauth_rpc(action, params)
        raise ValueError("Operação de Callbacks desconhecida")

    def _oauth_rpc(self, action: str, params: dict[str, Any]) -> Any:
        integration = params.get("integration", BTG_INTEGRATION)
        if integration not in OAUTH_ADAPTERS:
            raise ValueError("Integração OAuth inválida")
        if action == "oauth.callback-url":
            urls = oauth_callback_urls(integration, self._oauth_origins())
            result = {"integration": integration, "callbackUrl": urls[0]}
            if "redirect_uri" in params:
                configured = params["redirect_uri"]
                if not isinstance(configured, str):
                    raise ValueError("URI de retorno OAuth inválida")
                matches = configured in urls
                result.update(callbackUrl=configured if matches else urls[0], configuredRedirectUri=configured, redirectMatches=matches)
            return result
        broker = self._oauth_broker()
        if action == "oauth.info":
            return broker.info(integration, str(params["profile"]))
        if action == "oauth.active":
            return broker.active(integration, str(params["profile"]))
        if action == "oauth.cancel-active":
            return broker.cancel_active(integration, str(params["profile"]), params.get("confirm") is True)
        if action == "oauth.start":
            return broker.start(integration, str(params["profile"]), params.get("confirm") is True,
                                expected_callback=params.get("expected_callback"))
        if action == "oauth.status":
            return broker.status(str(params["session_id"]), integration, params.get("profile"))
        if action == "oauth.cancel":
            return broker.cancel(str(params["session_id"]), params.get("confirm") is True, integration, params.get("profile"))
        raise ValueError("Operação OAuth desconhecida")

    @staticmethod
    def _oauth_page(message: str, status: int = 200) -> web.Response:
        body = (
            '<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Autorização da integração</title><main><h1>Autorização da integração</h1><p>'
            + html.escape(message) + '</p></main></html>'
        )
        return web.Response(text=body, content_type="text/html", status=status, headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        })

    async def mcp_oauth_callback(self, request: web.Request) -> web.StreamResponse:
        peer, stamp = request.remote or "unknown", time.monotonic()
        hits = [value for value in self.oauth_callback_hits.get(peer, []) if value > stamp - 60]
        if len(hits) >= 30:
            return self._oauth_page("Muitas tentativas. Aguarde antes de tentar novamente.", 429)
        hits.append(stamp)
        self.oauth_callback_hits[peer] = hits
        try:
            integration = OAUTH_CALLBACKS[request.path]
            hosts = request.headers.getall("Host", [])
            if len(hosts) != 1:
                raise ValueError("Host ausente ou duplicado")
            observed_origin = f"https://{hosts[0]}"
            if observed_origin not in self._oauth_origins():
                raise ValueError("Origem do retorno OAuth indisponível")
            query = {key: request.query.getall(key) for key in set(request.query)}
            identifier = await asyncio.to_thread(self._oauth_broker().callback, integration, query, observed_origin=observed_origin)
        except (KeyError, ValueError, OSError, sqlite3.Error):
            return self._oauth_page("Retorno inválido, expirado ou já utilizado. Consulte o agente no chat.", 400)
        raise web.HTTPSeeOther("/oauth/result/" + identifier, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def mcp_oauth_result(self, request: web.Request) -> web.Response:
        try:
            message = await asyncio.to_thread(self._oauth_broker().result, request.match_info["session_id"])
        except (ValueError, OSError, sqlite3.Error):
            return self._oauth_page("Autorização não encontrada.", 404)
        return self._oauth_page(message)

    async def _http_main(self, started: threading.Event) -> None:
        stop = self.http_stop = asyncio.Event()
        app = web.Application()
        register_proof(app, self.root, "callbacks")
        for callback_path in OAUTH_CALLBACKS:
            app.router.add_route("GET", callback_path, self.mcp_oauth_callback)
        app.router.add_route("GET", "/oauth/result/{session_id}", self.mcp_oauth_result)
        tls_dir = self.tls_dir
        ensure_material(tls_dir)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=3)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", self.http_port, ssl_context=server_context(tls_dir))
            await site.start()
            if self.http_port == 0:
                self.http_port = runner.addresses[0][1]
            self.http_ready = True
            started.set()
            await stop.wait()
        finally:
            self.http_ready = False
            await runner.cleanup()

    def start_http(self) -> None:
        if self.http_ready:
            return
        started = threading.Event()
        errors: list[Exception] = []

        def worker() -> None:
            loop = asyncio.new_event_loop()
            self.http_loop = loop
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self._http_main(started))
            except Exception as error:
                errors.append(error)
            finally:
                started.set()
                loop.close()

        self.http_thread = threading.Thread(target=worker, name="onmyoji-callbacks-http", daemon=True)
        self.http_thread.start()
        if not started.wait(10) or not self.http_ready:
            raise RuntimeError("O listener HTTPS de Callbacks não iniciou.") from (errors[0] if errors else None)

    def stop_http(self) -> None:
        loop, stop = self.http_loop, self.http_stop
        self.http_ready = False
        if stop is not None and loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(stop.set)
        if self.http_thread is not None:
            self.http_thread.join(5)
