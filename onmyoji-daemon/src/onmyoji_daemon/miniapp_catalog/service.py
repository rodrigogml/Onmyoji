"""Acesso ao catálogo e entrega HTTP com isolamento da origem administrativa."""
from __future__ import annotations

import asyncio
import hmac
import re
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from aiohttp import web

from ..gateway.component.proxy import route_prefix
from ..public_hosts.catalog import PublicHostCatalog
from ..public_hosts.exception import PublicHostError
from ..public_hosts.origin import https_origin
from ..state_layout import MINIAPPS_STATE
from .data import AppDataTransfer
from .http_policy import APP_CSP, DEDICATED_APP_MOUNT
from .runtime import BackendRuntime, BackendRuntimeError
from .store import CatalogError, CatalogRelease, CatalogStore, static_file, validate_publication_request


SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
LAUNCH_TOKEN = r"[a-f0-9]{64}"
LAUNCH_SECONDS = 30 * 60
MAX_BACKEND_BYTES = 8 * 1024 * 1024
APP_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
APP_RESPONSE_HEADERS = {
    "accept-ranges", "content-disposition", "content-language", "content-range",
    "content-type", "etag", "last-modified",
}
APP_REQUEST_HEADERS = {
    "accept", "accept-language", "content-type", "if-match", "if-modified-since",
    "if-none-match", "range", "x-mini-app-authorization",
}
DEDICATED_RESPONSE_HEADERS = {"access-control-allow-credentials", "access-control-allow-headers",
                              "access-control-allow-methods", "access-control-allow-origin",
                              "access-control-expose-headers", "access-control-max-age", "vary"}


class MiniAppCatalog:
    """Entrega somente versões ativas com autorização delimitada por aplicativo."""

    def __init__(self, root: Path, data_dir: Path, workspace: Callable[[], Path],
                 publication: Callable[[], dict[str, Any]]):
        self.hosts = PublicHostCatalog(root)
        self.runtime = BackendRuntime(root, root.resolve() / MINIAPPS_STATE)
        self.store = CatalogStore(root, data_dir, workspace, authorize_image=self.runtime.publication_image)
        self.data = AppDataTransfer(root, workspace)
        self.publication = publication
        self.launch_key = secrets.token_bytes(32)
        self.backend_slots = asyncio.Semaphore(8)
        self.traffic = threading.Condition()
        self.paused: set[str] = set()
        self.inflight: dict[str, int] = {}
        self.backend_results: dict[str, tuple[int, str, int]] = {}
        self.recovery_lock = threading.Lock()

    def _app_urls(self, app: dict[str, Any]) -> dict[str, Any]:
        slug = app["slug"]
        published = app["state"] == "published"
        publication = self.publication()
        origin = publication.get("public_origin")
        configured = bool(
            published and app["external_enabled"] and isinstance(origin, str)
            and origin.startswith("https://")
        )
        try:
            dedicated_urls = self.hosts.mini_app_origins(slug) if published else []
        except PublicHostError:
            dedicated_urls = []
        result = {
            **app,
            "private_path": f"/apps/{slug}" if published else None,
            "external_url": f"{origin.rstrip('/')}/a/catalog/{slug}/" if configured else None,
            "external_available": configured and bool(publication.get("available")),
            "dedicated_urls": dedicated_urls,
        }
        if published and app["kind"] == "backend":
            with self.traffic:
                recorded = self.backend_results.get(slug)
            if recorded and recorded[0] == app["revision"]:
                result["backend_status"] = {"state": recorded[1], "http_status": recorded[2]}
            else:
                result["backend_status"] = {"state": "awaiting_request"}
        return result

    def _record_backend_result(self, release: CatalogRelease, state: str, status: int) -> None:
        with self.traffic:
            recorded = self.backend_results.get(release.slug)
            if recorded is None or recorded[0] <= release.revision:
                self.backend_results[release.slug] = (release.revision, state, status)

    def _sign(self, release: CatalogRelease, payload: str) -> str:
        context = f"{release.app_id}\n{release.id}\n{release.revision}\n{payload}".encode("ascii")
        return hmac.digest(self.launch_key, context, "sha256").hex()[:32]

    @staticmethod
    def _runtime_id(release: CatalogRelease) -> str:
        return sha256(f"{release.id}:{release.revision}".encode("ascii")).hexdigest()[:32]

    def _open(self, slug: str) -> dict[str, str]:
        app = self.store.rpc("inspect", {"slug": slug})
        release = self.store.release(slug)
        if release is None:
            raise CatalogError("app_unpublished", "Publique o aplicativo antes de abri-lo.")
        payload = f"{int(time.time()) + LAUNCH_SECONDS:08x}" + secrets.token_hex(12)
        token = payload + self._sign(release, payload)
        return {"path": f"/apps/{slug}/_/{token}/", "title": app["title"]}

    def _valid_launch(self, release: CatalogRelease, token: str) -> bool:
        return int(token[:8], 16) > time.time() and hmac.compare_digest(token[32:], self._sign(release, token[:32]))

    @contextmanager
    def _maintenance(self, slug: str):
        with self.traffic:
            if slug in self.paused:
                raise CatalogError("app_busy", "Já existe uma operação em andamento neste Mini App.")
            self.paused.add(slug)
        try:
            with self.traffic:
                ready = self.traffic.wait_for(lambda: not self.inflight.get(slug), timeout=35)
            if not ready:
                raise CatalogError("app_busy", "O Mini App ainda está atendendo requisições. Tente novamente.")
            yield
        finally:
            with self.traffic:
                self.paused.remove(slug)

    @contextmanager
    def _serving(self, release: CatalogRelease, external: bool):
        slug = release.slug
        with self.traffic:
            if slug in self.paused:
                raise web.HTTPServiceUnavailable(headers={"Cache-Control": "no-store", "Retry-After": "2"})
            self.inflight[slug] = self.inflight.get(slug, 0) + 1
        try:
            current = self.store.release(slug, external=external)
            if current is None or current.revision != release.revision or current.id != release.id:
                raise web.HTTPNotFound(headers={"Cache-Control": "no-store"})
            yield
        finally:
            with self.traffic:
                if self.inflight[slug] == 1:
                    del self.inflight[slug]
                    self.traffic.notify_all()
                else:
                    self.inflight[slug] -= 1

    def _data_path(self, slug: str, release: CatalogRelease | None = None) -> Path:
        path = self.store.data_root(slug, create=False)
        if self.data.needs_recovery(slug):
            with self.recovery_lock:
                if self.data.needs_recovery(slug):
                    if release is not None and release.kind == "backend":
                        self.runtime.pause(release.app_id, self._runtime_id(release))
                    self.data.recover(slug, path)
        return self.store.data_root(slug, create=True)

    def _prepare_data(self, release: CatalogRelease, path: Path) -> None:
        if self.store.has_legacy_data(release.slug):
            self.runtime.prepare_data(
                release.app_id, self._runtime_id(release), path, release.image, expected_image=release.image_id,
            )
            self.store.mark_data_migrated(release.slug)

    def _transfer_data(self, action: str, slug: str, release: CatalogRelease | None, params: dict[str, Any]) -> dict:
        legacy = self.store.has_legacy_data(slug)
        if legacy and release is None:
            raise CatalogError("backend_unavailable", "Publique o backend para importar os dados legados primeiro.")
        path = self._data_path(slug, release)
        if release is not None and release.kind == "backend":
            access = self.runtime.data_access(
                release.app_id, self._runtime_id(release), path, release.image,
                expected_image=release.image_id, migrate_legacy=legacy,
            )
        else:
            access = nullcontext()
        with access:
            if legacy:
                self.store.mark_data_migrated(slug)
            if action == "copy-data":
                return self.data.copy(slug, path, params.get("target_path"))
            return self.data.restore(slug, path, params.get("source_path"), params.get("expected_revision"))

    def rpc(self, action: str, params: dict[str, Any]) -> Any:
        if action == "open":
            return self._open(params.get("slug"))
        if action == "check-backend":
            return self.runtime.check_backend(params.get("image"))
        if action == "list":
            return {"apps": [self._app_urls(app) for app in self.store.rpc(action, params)]}
        if action not in {"publish", "unpublish", "copy-source", "copy-data", "restore-data"}:
            return self._app_urls(self.store.rpc(action, params))
        if params.get("confirm") is not True:
            raise CatalogError("confirmation_required", "Confirme a operação com confirm=true.")
        slug = params.get("slug")
        inspected = self.store.rpc("inspect", {"slug": slug})
        with self._maintenance(inspected["slug"]):
            if action == "publish":
                validate_publication_request(self.store.rpc("inspect", {"slug": slug}), params)
            previous = self.store.release(slug)
            try:
                if action == "copy-source":
                    return self.store.rpc(action, params)
                if action in {"copy-data", "restore-data"}:
                    return self._transfer_data(action, slug, previous, params)
                if previous and previous.kind == "backend":
                    self.runtime.pause(previous.app_id, self._runtime_id(previous))
                if self.data.needs_recovery(slug):
                    self._data_path(slug)
                return self._app_urls(self.store.rpc(action, params))
            except BackendRuntimeError as error:
                raise CatalogError("backend_unavailable", str(error)) from error

    def register_routes(self, router: web.UrlDispatcher) -> None:
        private_mount = f"/apps/{{slug:{SLUG}}}/_/{{token:{LAUNCH_TOKEN}}}"
        router.add_route("*", private_mount + "/{tail:.*}", self.private_request)
        external_mount = f"/a/catalog/{{slug:{SLUG}}}"
        router.add_route("*", external_mount, self.external_request)
        router.add_route("*", external_mount + "/{tail:.*}", self.external_request)
        router.add_route("*", DEDICATED_APP_MOUNT + "/{tail:.*}", self.dedicated_request)

    async def dedicated_request(self, request: web.Request) -> web.StreamResponse:
        route_prefix(request.raw_path)
        try:
            authorities = request.headers.getall("Host", [])
            if len(authorities) != 1:
                raise ValueError("Host inválido.")
            _, slug = self.hosts.mini_app_host(https_origin("https://" + authorities[0]))
        except (ValueError, PublicHostError):
            raise web.HTTPNotFound() from None
        release = self.store.release(slug) if slug else None
        if release is None:
            raise web.HTTPNotFound()
        return await self._serve(request, release, DEDICATED_APP_MOUNT, dedicated=True)

    @staticmethod
    def _headers(request: web.Request, *, dedicated: bool = False) -> dict[str, str]:
        headers = {
            "Cache-Control": "no-store",
            "Content-Security-Policy": APP_CSP,
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Vary": "Origin",
        }
        if not dedicated and request.headers.getall("Origin", []) == ["null"]:
            headers.update({
                "Access-Control-Allow-Origin": "null",
                "Access-Control-Allow-Methods": ", ".join(APP_METHODS),
                "Access-Control-Allow-Headers": ", ".join(sorted(APP_REQUEST_HEADERS)),
                "Access-Control-Expose-Headers": "Content-Range, ETag, Location",
            })
        return headers

    async def private_request(self, request: web.Request) -> web.StreamResponse:
        route_prefix(request.raw_path)
        slug, token = request.match_info["slug"], request.match_info["token"]
        if len(slug) > 63:
            raise web.HTTPNotFound(headers={"Cache-Control": "no-store"})
        release = self.store.release(slug)
        if release is None or not self._valid_launch(release, token):
            raise web.HTTPNotFound(headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        return await self._serve(request, release, f"/apps/{slug}/_/{token}")

    async def external_request(self, request: web.Request) -> web.StreamResponse:
        route_prefix(request.raw_path)
        slug = request.match_info["slug"]
        if len(slug) > 63:
            raise web.HTTPNotFound(headers={"Cache-Control": "no-store"})
        release = self.store.release(slug, external=True)
        origin = self.publication().get("public_origin")
        if release is None or not origin or request.headers.getall("Host", []) != [urlsplit(origin).netloc]:
            raise web.HTTPNotFound(headers={"Cache-Control": "no-store"})
        mount = f"/a/catalog/{slug}"
        if "tail" not in request.match_info:
            if request.method not in {"GET", "HEAD"}:
                raise web.HTTPMethodNotAllowed(request.method, ("GET", "HEAD"))
            raise web.HTTPPermanentRedirect(
                request.rel_url.with_path(mount + "/", encoded=True, keep_query=True), headers=self._headers(request),
            )
        return await self._serve(request, release, mount)

    async def _serve(self, request: web.Request, release: CatalogRelease, mount: str, *, dedicated: bool = False) -> web.StreamResponse:
        headers = self._headers(request, dedicated=dedicated)
        if dedicated:
            headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'self'; worker-src 'none'"
        if not request.raw_path.startswith(mount + "/"):
            raise web.HTTPNotFound(headers=headers)
        allowed = APP_METHODS if release.kind == "backend" else ("GET", "HEAD", "OPTIONS")
        if request.method not in allowed:
            raise web.HTTPMethodNotAllowed(request.method, allowed, headers=headers)
        if request.method == "OPTIONS" and (not dedicated or release.kind == "static"):
            return web.Response(status=204, headers={**headers, "Allow": ", ".join(allowed)})
        if release.kind == "static":
            with self._serving(release, external=mount.startswith("/a/catalog/")):
                response = self._static(request, release.path, headers, mount if dedicated else "")
                await response.prepare(request)
                return response
        return await self._backend(request, release, mount, headers, dedicated=dedicated)

    @staticmethod
    def _static(request: web.Request, root: Path, headers: dict[str, str], hidden_mount: str = "") -> web.StreamResponse:
        try:
            candidate, directory = static_file(root, request.match_info["tail"])
        except (OSError, CatalogError, RuntimeError) as error:
            raise web.HTTPNotFound(headers=headers) from error
        if directory and not request.path.endswith("/"):
            raise web.HTTPPermanentRedirect(request.rel_url.with_path(
                request.rel_url.raw_path[len(hidden_mount):] + "/", encoded=True, keep_query=True,
            ), headers=headers)
        content_type = "text/javascript" if candidate.suffix.lower() in {".js", ".mjs"} else guess_type(candidate)[0]
        return web.FileResponse(candidate, headers={**headers, "Content-Type": content_type or "application/octet-stream"})

    @staticmethod
    def _location(location: str, target: str, mount: str) -> str:
        parsed = urlsplit(location)
        if not mount and parsed.scheme == "https" and parsed.netloc and "\\" not in location:
            https_origin("https://" + parsed.netloc)
            return location
        if parsed.netloc or parsed.scheme or location.startswith("//") or "\\" in location:
            raise ValueError("O aplicativo retornou um redirecionamento externo.")
        relative = urlsplit(urljoin(target, location))
        path = relative.path
        if not path.startswith(mount + "/"):
            path = mount + path
        route_prefix(path if mount else DEDICATED_APP_MOUNT + path)
        return urlunsplit(("", "", path, relative.query, relative.fragment))

    def _request_backend(self, release: CatalogRelease, method: str, target: str, headers: dict[str, str],
                         body: bytes, external: bool):
        # A requisição continua na contagem enquanto o Docker responde, mesmo se o cliente desconectar.
        with self._serving(release, external):
            data_path = self._data_path(release.slug, release)
            self._prepare_data(release, data_path)
            return self.runtime.request(
                release.app_id, self._runtime_id(release), release.path, release.image,
                release.command, method, target, headers, body, expected_image=release.image_id,
                data_path=data_path, tmp_path=self.store.tmp_root(release.slug, create=True),
                migrate_legacy=False,
            )

    async def _backend(self, request: web.Request, release: CatalogRelease, mount: str,
                       headers: dict[str, str], *, dedicated: bool = False) -> web.StreamResponse:
        if self.backend_slots.locked():
            raise web.HTTPServiceUnavailable(text="Aplicativos ocupados. Aguarde e tente novamente.", headers=headers)
        target = request.raw_path[len(mount):]
        upstream_headers = {name: value for name, value in request.headers.items() if name.lower() in APP_REQUEST_HEADERS}
        public_mount = "" if dedicated else mount
        upstream_headers["X-Forwarded-Prefix"] = public_mount
        if dedicated:
            upstream_headers.update({name: request.headers[name] for name in (
                "Authorization", "Cookie", "Origin", "Access-Control-Request-Method", "Access-Control-Request-Headers",
            )
                                     if name in request.headers})
            upstream_headers["X-Forwarded-Host"] = request.headers["Host"]
            upstream_headers["X-Forwarded-Proto"] = "https"
        async with self.backend_slots:
            if request.content_length is not None and request.content_length > MAX_BACKEND_BYTES:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_BACKEND_BYTES, actual_size=request.content_length, headers=headers)
            body = bytearray()
            try:
                async with asyncio.timeout(15):
                    async for chunk in request.content.iter_chunked(64 * 1024):
                        body.extend(chunk)
                        if len(body) > MAX_BACKEND_BYTES:
                            raise web.HTTPRequestEntityTooLarge(
                                max_size=MAX_BACKEND_BYTES, actual_size=len(body), headers=headers,
                            )
            except TimeoutError as error:
                raise web.HTTPRequestTimeout(headers=headers) from error
            try:
                response = await asyncio.to_thread(
                    self._request_backend, release, request.method, target, upstream_headers, bytes(body),
                    mount.startswith("/a/catalog/"),
                )
                self._record_backend_result(release, "app_error" if response.status >= 500 else "responding", response.status)
                headers = web.Response(headers=headers).headers if dedicated else headers
                for name, value in response.headers:
                    if name.lower() in APP_RESPONSE_HEADERS or (dedicated and name.lower() in DEDICATED_RESPONSE_HEADERS):
                        headers[name] = value
                    elif name.lower() == "location":
                        headers["Location"] = self._location(value, target, public_mount)
                    elif dedicated and name.lower() == "www-authenticate":
                        headers.add(name, value)
                    elif dedicated and name.lower() == "set-cookie" and not re.search(r";\s*domain\s*=", value, re.I):
                        headers.add(name, value)
            except (BackendRuntimeError, ValueError) as error:
                self._record_backend_result(release, "unavailable", 502)
                raise web.HTTPBadGateway(text=str(error), headers=headers) from error
        return web.Response(status=response.status, headers=headers, body=response.body)

    def close(self) -> None:
        self.runtime.close()
