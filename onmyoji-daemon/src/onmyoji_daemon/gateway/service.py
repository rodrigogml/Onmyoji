"""Serviço HTTPS e RPC de publicação compartilhada da instância."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import os
import secrets
import ssl
import threading
import tomllib
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aiohttp import web

from .component.proxy import HttpProxy, MAX_BODY_BYTES
from .component.publication_test import PublicationTest
from .component.tls import ensure_material, server_context
from .exception import GatewayError
from .repository import ListenerRegistry
from ..cloudflare_tunnel.management.health import check_http
from ..config_publication import write_instance_text
from ..state_layout import LISTENER_TLS_SERVICES, gateway_tls_path, service_tls_path


_LOG = logging.getLogger(__name__)
_HEALTH_PATH = "/internal/publication-health/"


class PublicGateway:
    """Mantém reservas duráveis e encaminha tráfego sem administrar o Tunnel.

    Somente o Supervisor, autenticado pelo token RPC privado deste serviço,
    fornece declarações e contexto público. Destinos retornam indisponíveis
    após reinício até a próxima declaração de uma geração viva. O teste público
    efêmero responde no próprio listener HTTPS, sem publicar consumidores.
    """

    def __init__(self, root: Path, data_dir: Path, token: str, http_port: int | None = None):
        self.root, self.data_dir, self.token = root.resolve(), data_dir.resolve(), token
        if not self.data_dir.is_relative_to(self.root / "configs"):
            raise GatewayError("invalid_state_directory", "O estado do Gateway deve permanecer em configs/.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.toml"
        self.tls_dir = gateway_tls_path(self.root)
        self.http_port = http_port if http_port is not None else self._configuration()["http_port"]
        if type(self.http_port) is not int or not 0 <= self.http_port <= 65535:
            raise GatewayError("invalid_config", "Porta HTTPS inválida.")
        self.registry = ListenerRegistry(self.data_dir / "listeners.sqlite3")
        self.public_origin: str | None = None
        self.tunnel: dict[str, Any] = {}
        self.context_lock = threading.RLock()
        self.http_loop: asyncio.AbstractEventLoop | None = None
        self.http_thread: threading.Thread | None = None
        self.http_runner: web.AppRunner | None = None
        self.ready = False
        self.last_error: str | None = None
        self.proxy = HttpProxy(self.registry, self._origin, lambda: f"localhost:{self.http_port}", route_policy=self._authorize_publication)
        self.publication_test = PublicationTest()
        self.publication_health: dict[str, Any] = {}
        self.health_path: str | None = None
        self.health_stop = threading.Event()

    def _configuration(self) -> dict:
        try:
            result = tomllib.loads(self.config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema_version": 1, "http_port": 39390}
        except (OSError, ValueError):
            raise GatewayError("invalid_config", "Configuração do Gateway inválida.")
        if result.get("schema_version") != 1 or type(result.get("http_port")) is not int or not 1 <= result["http_port"] <= 65535:
            raise GatewayError("invalid_config", "Versão ou porta do Gateway inválida.")
        return result

    def configure(self, params: dict) -> dict:
        """Persiste a porta desejada; alterações entram em vigor após reinício."""
        if params.get("confirm") is not True:
            raise GatewayError("confirmation_required", "Configurar exige confirm=true.")
        port = params.get("http_port")
        if type(port) is not int or not 1 <= port <= 65535:
            raise GatewayError("invalid_config", "Porta HTTPS inválida.")
        write_instance_text(self.root, self.config_path, f"schema_version = 1\nhttp_port = {port}\n")
        return {"http_port": port, "restart_required": port != self.http_port}

    def _origin(self) -> str | None:
        with self.context_lock:
            return self.public_origin

    def _authorize_publication(self, request: web.Request, prefix: str | None) -> None:
        """Restringe a publicação vinculada às Mini Apps aos namespaces a e oauth.

        Usa a autoridade HTTP original. O acesso em loopback mantém os mesmos
        limites e também suporta um Tunnel que envie Host da origem local.
        """
        with self.context_lock:
            if self.tunnel.get("publication_scope") != "mini-apps":
                return
            origin = self.public_origin
        authority = request.headers.getall("Host", [])
        hosts = {"localhost", "127.0.0.1", f"localhost:{self.http_port}", f"127.0.0.1:{self.http_port}"}
        if origin:
            hostname = urlsplit(origin).hostname
            hosts.update((hostname, f"{hostname}:443"))
        if len(authority) != 1 or authority[0].lower() not in hosts or prefix not in {None, "a", "oauth"}:
            raise web.HTTPNotFound()

    def context(self, params: dict) -> dict:
        """Recebe a origem e o estado sanitizado do Tunnel fornecidos pelo Supervisor."""
        origin = params.get("public_origin")
        if origin is not None:
            try:
                parsed = urlsplit(origin) if isinstance(origin, str) else None
                valid = parsed and not any(ord(char) <= 32 or ord(char) == 127 for char in origin) and parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment and parsed.port in {None, 443}
            except (ValueError, TypeError):
                valid = False
            if not valid:
                raise GatewayError("invalid_origin", "Origem pública inválida.")
            origin = origin.rstrip("/")
        tunnel = params.get("tunnel", {})
        if not isinstance(tunnel, dict):
            raise GatewayError("invalid_context", "Estado público inválido.")
        # The context is operational state, never a transport for credentials or
        # arbitrary errors returned by a remote API.
        fields = {"configured", "provisioned", "running", "connected", "ingress_ready", "hostname", "cloudflared_available", "last_error", "state",
                  "publication_scope"}
        with self.context_lock:
            if origin != self.public_origin:
                self.publication_test.close()
                self.publication_health = {}
                self.health_path = None
            self.public_origin = origin
            self.tunnel = {key: value for key, value in tunnel.items() if key in fields and isinstance(value, (str, bool, int, type(None)))}
        return self.status()

    def status(self) -> dict:
        ca_file = self.tls_dir / "ca.pem"
        listeners = self.registry.list()
        with self.context_lock:
            return {"service": "gateway", "ready": self.ready, "http_url": f"https://localhost:{self.http_port}", "http_port": self.http_port, "ca_file": str(ca_file), "public_origin": self.public_origin, "tunnel": dict(self.tunnel), "listeners": listeners, "publications": listeners, "last_error": self.last_error,
                    "publication_health": dict(self.publication_health)}

    def _probe_publication(self) -> None:
        with self.context_lock:
            origin = self.public_origin
            if not self.ready or not origin or not self.tunnel.get("provisioned"):
                self.publication_health = {}
                return
            path = _HEALTH_PATH + secrets.token_urlsafe(24)
            self.health_path = path
        local = check_http(f"https://localhost:{self.http_port}", "Gateway local",
                           ca_file=str(self.tls_dir / "ca.pem"), path=path, expected_status=204,
                           timeout=2)
        public = check_http(origin, "Rota pública do Gateway", public=True, path=path, expected_status=204,
                            timeout=2, max_addresses=2) if local["state"] == "ok" else None
        with self.context_lock:
            if self.health_path != path:
                return
            self.health_path = None
            if self.publication_health.get("origin") != local or self.publication_health.get("public") != public:
                _LOG.info("Saúde da publicação HTTPS do Gateway. Origem HTTP=%s, rota pública HTTP=%s.",
                          local.get("http_status"), public.get("http_status") if public else None)
            self.publication_health = {
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "origin": local,
                "public": public,
            }

    def _monitor_publication(self, stopped: threading.Event) -> None:
        while not stopped.wait(15):
            self._probe_publication()

    def _validate_ca_files(self, owner: Any, listeners: Any) -> None:
        if not isinstance(listeners, list):
            return
        state_ca = service_tls_path(self.root, owner) / "ca.pem" if owner in LISTENER_TLS_SERVICES else None
        for item in listeners:
            ca = item.get("ca_file") if isinstance(item, dict) else None
            target = item.get("target") if isinstance(item, dict) else None
            if isinstance(target, str) and target.partition(":")[0].lower() == "https" and ca is None:
                raise GatewayError("invalid_ca", "Destinos HTTPS exigem uma CA explícita.")
            if ca is not None:
                path = Path(ca) if isinstance(ca, str) else None
                if path is None or not path.is_absolute() or not path.is_file():
                    raise GatewayError("invalid_ca", "A CA do destino deve ser um arquivo local da instância.")
                resolved = path.resolve()
                if not resolved.is_relative_to(self.root / "configs") and not (path == state_ca == resolved):
                    raise GatewayError("invalid_ca", "A CA do destino deve estar em configs/ ou na pasta TLS do próprio serviço.")
                try:
                    ssl.create_default_context(cafile=ca)
                except (OSError, ValueError):
                    raise GatewayError("invalid_ca", "A CA do destino não contém certificados válidos.") from None

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        """Administra o Gateway e a tentativa efêmera de acesso público.

        Iniciar o teste exige confirmação (``confirmation_required``) e origem,
        HTTPS e Tunnel prontos (``publication_unavailable``). Consultar ou cancelar
        uma sessão desconhecida resulta em ``test_not_found``.
        """
        action = method.removeprefix("gateway.")
        if action == "status":
            return self.status()
        if action == "configure":
            return self.configure(params)
        if action == "publication-test.start":
            if params.get("confirm") is not True:
                raise GatewayError("confirmation_required", "Criar o teste temporário exige confirm=true.")
            with self.context_lock:
                if not self.ready or not self.public_origin or not all(self.tunnel.get(field) is True for field in ("configured", "provisioned", "running", "connected", "ingress_ready")):
                    raise GatewayError("publication_unavailable", "Teste indisponível: inicie Gateway e Tunnel, conclua o provisionamento e aguarde a conexão em Publicação externa.")
                return self.publication_test.start(self.public_origin)
        if action == "publication-test.status":
            return self.publication_test.status(params.get("test_id"))
        if action == "publication-test.cancel":
            return self.publication_test.cancel(params.get("test_id"))
        if action == "publication.context":
            return self.context(params)
        if action == "publication.sync":
            owner, listeners = params.get("owner"), params.get("listeners")
            self._validate_ca_files(owner, listeners)
            return {"listeners": self.registry.sync(owner, params.get("generation"), listeners, params.get("available", True))}
        if action == "publication.unavailable":
            return {"listeners": self.registry.unavailable(params.get("owner"), params.get("generation"))}
        if action == "listeners.list":
            return {"listeners": self.registry.list(params.get("owner"))}
        if action == "listeners.inspect":
            return self.registry.inspect(params.get("path_prefix"), params.get("owner"))
        if action in {"listeners.enable", "listeners.disable", "listeners.remove", "listeners.restore"}:
            return self.registry.change(action.split(".")[1], params.get("path_prefix"), params.get("owner"), params.get("confirm", False))
        raise GatewayError("unsupported_operation", "Operação do Gateway desconhecida.")

    async def _http_main(self) -> None:
        app = web.Application(client_max_size=MAX_BODY_BYTES)
        app.on_startup.append(self.proxy.start)
        app.on_cleanup.append(self.proxy.close)
        async def handle(request):
            if request.raw_path.startswith(PublicationTest.PATH_PREFIX):
                self._authorize_publication(request, None)
                return await self.publication_test.handle(request)
            if request.raw_path.startswith(_HEALTH_PATH):
                self._authorize_publication(request, None)
                with self.context_lock:
                    if request.method in {"GET", "HEAD"} and request.raw_path == self.health_path:
                        return web.Response(status=204, headers={"Cache-Control": "no-store"})
                raise web.HTTPNotFound(headers={"Cache-Control": "no-store"})
            return await self.proxy.handle(request)
        app.router.add_route("*", "/{tail:.*}", handle)
        ensure_material(self.tls_dir)
        runner = web.AppRunner(app, access_log=None, auto_decompress=False)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", self.http_port, ssl_context=server_context(self.tls_dir))
            await site.start()
        except Exception:
            await runner.cleanup()
            raise
        if self.http_port == 0:
            self.http_port = site._server.sockets[0].getsockname()[1]
        self.http_runner, self.ready = runner, True

    def start_http(self) -> None:
        """Inicia HTTPS em loopback ou falha sem deixar um serviço aparentemente pronto."""
        if self.ready:
            return
        started = threading.Event()
        def worker():
            self.http_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.http_loop)
            try:
                self.http_loop.run_until_complete(self._http_main())
            except Exception:
                self.last_error = "O listener HTTPS não iniciou; verifique a porta e os certificados."
                started.set()
                self.http_loop.close()
                return
            started.set()
            try:
                self.http_loop.run_forever()
            finally:
                pending = asyncio.all_tasks(self.http_loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self.http_loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.http_loop.close()
        self.http_thread = threading.Thread(target=worker, name="onmyoji-public-gateway", daemon=True)
        self.http_thread.start()
        if not started.wait(10) or not self.ready:
            raise GatewayError("http_start_failed", self.last_error or "O listener HTTPS não iniciou.")
        self.health_stop = threading.Event()
        threading.Thread(target=self._monitor_publication, args=(self.health_stop,),
                         name="onmyoji-publication-health", daemon=True).start()

    def stop_http(self) -> None:
        with self.context_lock:
            self.ready = False
            self.publication_test.close()
            self.health_stop.set()
            self.health_path = None
            self.publication_health = {}
        if self.http_loop and self.http_loop.is_running():
            if self.http_runner:
                asyncio.run_coroutine_threadsafe(self.http_runner.cleanup(), self.http_loop).result(10)
            self.http_loop.call_soon_threadsafe(self.http_loop.stop)
        if self.http_thread:
            self.http_thread.join(10)
        self.http_runner = None

    def close(self) -> None:
        self.stop_http()
        self.registry.close()
