"""Acesso ao catálogo e entrega HTTP com isolamento da origem administrativa."""
from __future__ import annotations

import asyncio
import hmac
import re
import secrets
import threading
import time
from collections.abc import Callable
from hashlib import sha256
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from aiohttp import web

from ..gateway.component.proxy import route_prefix
from .http_policy import APP_CSP
from .runtime import BackendRuntime, BackendRuntimeError
from .store import CatalogError, CatalogRelease, CatalogStore, static_file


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
class MiniAppCatalog:
    """Entrega somente versões ativas com autorização delimitada por aplicativo."""

    def __init__(self, root: Path, data_dir: Path, workspace: Callable[[], Path],
                 publication: Callable[[], dict[str, Any]]):
        self.runtime = BackendRuntime(root, data_dir)
        self.store = CatalogStore(root, data_dir, workspace, authorize_image=self.runtime.authorize)
        self.publication = publication
        self.launch_key = secrets.token_bytes(32)
        self.backend_slots = asyncio.Semaphore(8)
        self.release_lock = threading.RLock()

    def _app_urls(self, app: dict[str, Any]) -> dict[str, Any]:
        slug = app["slug"]
        published = app["state"] == "published"
        publication = self.publication()
        origin = publication.get("public_origin")
        configured = bool(
            published and app["external_enabled"] and isinstance(origin, str)
            and origin.startswith("https://")
        )
        return {
            **app,
            "private_path": f"/apps/{slug}" if published else None,
            "external_url": f"{origin.rstrip('/')}/a/catalog/{slug}/" if configured else None,
            "external_available": configured and bool(publication.get("available")),
        }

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

    def rpc(self, action: str, params: dict[str, Any]) -> Any:
        if action == "open":
            return self._open(params.get("slug"))
        if action == "list":
            return {"apps": [self._app_urls(app) for app in self.store.rpc(action, params)]}
        if action not in {"publish", "rollback", "unpublish"}:
            return self._app_urls(self.store.rpc(action, params))
        with self.release_lock:
            previous = self.store.release(params.get("slug"))
            result = self._app_urls(self.store.rpc(action, params))
            if previous and previous.kind == "backend":
                try:
                    self.runtime.retire(previous.app_id, self._runtime_id(previous))
                except BackendRuntimeError:
                    result["runtime_cleanup_pending"] = True
            return result

    def register_routes(self, router: web.UrlDispatcher) -> None:
        private_mount = f"/apps/{{slug:{SLUG}}}/_/{{token:{LAUNCH_TOKEN}}}"
        router.add_route("*", private_mount + "/{tail:.*}", self.private_request)
        external_mount = f"/a/catalog/{{slug:{SLUG}}}"
        router.add_route("*", external_mount, self.external_request)
        router.add_route("*", external_mount + "/{tail:.*}", self.external_request)

    @staticmethod
    def _headers(request: web.Request) -> dict[str, str]:
        headers = {
            "Cache-Control": "no-store",
            "Content-Security-Policy": APP_CSP,
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Vary": "Origin",
        }
        if request.headers.getall("Origin", []) == ["null"]:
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

    async def _serve(self, request: web.Request, release: CatalogRelease, mount: str) -> web.StreamResponse:
        headers = self._headers(request)
        if not request.raw_path.startswith(mount + "/"):
            raise web.HTTPNotFound(headers=headers)
        allowed = APP_METHODS if release.kind == "backend" else ("GET", "HEAD", "OPTIONS")
        if request.method not in allowed:
            raise web.HTTPMethodNotAllowed(request.method, allowed, headers=headers)
        if request.method == "OPTIONS":
            return web.Response(status=204, headers={**headers, "Allow": ", ".join(allowed)})
        if release.kind == "static":
            return self._static(request, release.path, headers)
        return await self._backend(request, release, mount, headers)

    @staticmethod
    def _static(request: web.Request, root: Path, headers: dict[str, str]) -> web.StreamResponse:
        try:
            candidate, directory = static_file(root, request.match_info["tail"])
        except (OSError, CatalogError, RuntimeError) as error:
            raise web.HTTPNotFound(headers=headers) from error
        if directory and not request.path.endswith("/"):
            raise web.HTTPPermanentRedirect(request.rel_url.with_path(
                request.rel_url.raw_path + "/", encoded=True, keep_query=True,
            ), headers=headers)
        content_type = "text/javascript" if candidate.suffix.lower() in {".js", ".mjs"} else guess_type(candidate)[0]
        return web.FileResponse(candidate, headers={**headers, "Content-Type": content_type or "application/octet-stream"})

    @staticmethod
    def _location(location: str, target: str, mount: str) -> str:
        parsed = urlsplit(location)
        if parsed.netloc or parsed.scheme or location.startswith("//") or "\\" in location:
            raise ValueError("O aplicativo retornou um redirecionamento externo.")
        relative = urlsplit(urljoin(target, location))
        path = relative.path
        if not path.startswith(mount + "/"):
            path = mount + path
        route_prefix(path)
        return urlunsplit(("", "", path, relative.query, relative.fragment))

    async def _backend(self, request: web.Request, release: CatalogRelease, mount: str,
                       headers: dict[str, str]) -> web.StreamResponse:
        if self.backend_slots.locked():
            raise web.HTTPServiceUnavailable(text="Aplicativos ocupados. Aguarde e tente novamente.", headers=headers)
        target = request.raw_path[len(mount):]
        upstream_headers = {name: value for name, value in request.headers.items() if name.lower() in APP_REQUEST_HEADERS}
        upstream_headers["X-Forwarded-Prefix"] = mount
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
                    self.runtime.request, release.app_id, self._runtime_id(release), release.path, release.image,
                    release.command, request.method, target, upstream_headers, bytes(body), expected_image=release.image_id,
                )
                for name, value in response.headers:
                    if name.lower() in APP_RESPONSE_HEADERS:
                        headers[name] = value
                    elif name.lower() == "location":
                        headers["Location"] = self._location(value, target, mount)
            except (BackendRuntimeError, ValueError) as error:
                raise web.HTTPBadGateway(text=str(error), headers=headers) from error
        return web.Response(status=response.status, headers=headers, body=response.body)

    def close(self) -> None:
        self.runtime.close()
