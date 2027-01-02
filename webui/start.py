"""Inicia o painel Onmyōji em loopback ou em um endereço explícito com HTTPS."""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

if __package__:
    from .start_setup import available_port, find_php, stop_server
else:
    from start_setup import available_port, find_php, stop_server


ROOT = Path(__file__).resolve().parent.parent
DAEMON_SOURCE = str(ROOT / "onmyoji-daemon" / "src")
if DAEMON_SOURCE not in sys.path:
    sys.path.insert(0, DAEMON_SOURCE)

from onmyoji_daemon.mcp.oauth_broker import OAUTH_CALLBACKS
from onmyoji_daemon.miniapp_catalog.http_policy import APP_CSP, DEDICATED_APP_MOUNT
from onmyoji_daemon.public_hosts import proof
from onmyoji_daemon.public_hosts.callbacks import callback_connection
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from onmyoji_daemon.public_hosts.exception import PublicHostError
from onmyoji_daemon.registry import CALLBACKS_HTTPS_PORT, SERVICES
from onmyoji_daemon.runtime import python as instance_python
from onmyoji_daemon.state_layout import service_tls_path, state_path
from onmyoji_daemon.tasks.web import MAX_DICTATION, TASK_PATH
from onmyoji_daemon.web_panel_hosts import https_origin, read_panel_hosts
from onmyoji_daemon.web_panel_origin import PanelOriginRegistration
from onmyoji_daemon.web_request import conversation_operation, log_web_request


BACKEND_HOST = "127.0.0.1"
READY_PATH = "/.onmyoji-panel-ready"
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_EDITOR_BODY_BYTES = 8 * 1024 * 1024
MAX_APP_BODY_BYTES = 8 * 1024 * 1024
MAX_SIGNATURE_BODY_BYTES = 12 * 1024 * 1024
MAX_SKIN_BODY_BYTES = 6 * 1024 * 1024
CLIENT_HEADERS = ("Host", "Content-Type", "Cookie", "Origin", "Referer", "User-Agent", "Accept",
                  "Accept-Language", "If-None-Match", "If-Modified-Since", "Range", "X-CSRF-Token")
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
               "te", "trailer", "transfer-encoding", "upgrade"}
HOST_PATTERN = re.compile(r"(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:.]+\])(?::[0-9]{1,5})?")
ASSET_PATTERN = re.compile(r"/assets/(?:[a-z0-9][a-z0-9_-]*\.(?:css|js)|chat-diagram\.html)")
BRAND_PATTERN = re.compile(r"/assets/brand/([a-f0-9]{64})\.(?:css|png)")
ASSET_TYPES = {".css": "text/css; charset=UTF-8", ".js": "text/javascript; charset=UTF-8",
               ".html": "text/html; charset=UTF-8", ".png": "image/png"}
MAX_ASSET_BYTES = 12 * 1024 * 1024
PANEL_PHP_CONNECTIONS = 16
PANEL_CONNECTIONS = 48
APP_SLUG_PATTERN = r"(?=[a-z0-9-]{1,63}(?:/|$))[a-z0-9]+(?:-[a-z0-9]+)*"
APP_LAUNCH_PATTERN = re.compile(rf"/apps/{APP_SLUG_PATTERN}/?")
APP_CONTENT_PATTERN = re.compile(rf"(?P<mount>/apps/{APP_SLUG_PATTERN}/_/[a-f0-9]{{64}}/)(?:[^\x00-\x20\x7f#]*)")
APP_REQUEST_HEADERS = ("Accept", "Accept-Language", "Content-Type", "Content-Encoding", "Origin",
                       "Access-Control-Request-Method", "Access-Control-Request-Headers", "Range",
                       "If-Range", "If-Match", "If-None-Match", "If-Modified-Since", "X-Mini-App-Authorization")
APP_RESPONSE_HEADERS = {"content-type", "content-length", "content-encoding", "content-range", "accept-ranges", "allow",
                        "etag", "last-modified", "access-control-allow-methods", "access-control-allow-headers",
                        "access-control-expose-headers", "vary"}
PWA_PATHS = {
    "/manifest.webmanifest", "/service-worker.js", "/offline.html",
    "/assets/pwa-icon-180.png", "/assets/pwa-icon-192.png", "/assets/pwa-icon-512.png",
    "/assets/pwa-icon-maskable-512.png", "/assets/pwa-startup.png",
}
CODEX_API_PATTERN = re.compile(r"/api/codex/[a-z0-9]+(?:-[a-z0-9]+)*")
CONVERSATION_ID = r"[A-Za-z0-9_-]{16,64}"
CONVERSATION_PATTERN = re.compile(
    rf"/api/conversations(?:/execution-settings|/notifications|/options|/learning|/memory-sessions|/voice-session|/transcribe|/{CONVERSATION_ID}"
    rf"(?:/messages(?:/{CONVERSATION_ID}(?:/(?:queue|resume|read))?)?"
    rf"|/attachments(?:/{CONVERSATION_ID})?|/planning-questions/{CONVERSATION_ID}/answer|/fork/{CONVERSATION_ID}|/browser|/stop|/resume-queue)?)?"
)
SPECIALIST_PATTERN = re.compile(r"/api/specialists(?:/[a-z0-9][a-z0-9_-]*(?:/profile)?)?")
PROJECT_PATTERN = re.compile(rf"/api/projects(?:/workspace/(?:validate|browse)|/{CONVERSATION_ID})?")
OAUTH_RESULT_PATTERN = re.compile(r"/oauth/result/[a-f0-9]{32}")
UPLOAD_PATTERN = re.compile(rf"/api/conversations/(?:transcribe|{CONVERSATION_ID}/attachments)")
LAN_NETWORKS = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


class PanelLaunchError(RuntimeError):
    """Indica que o painel não conseguiu iniciar ou perdeu seu servidor PHP."""


def _lan_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in LAN_NETWORKS)


def _gateway_file_limit() -> int:
    endpoint = ROOT / "tmp/web-ui/conversations-endpoint.json"
    try:
        if endpoint.resolve() == endpoint:
            with endpoint.open("rb") as source:
                raw = source.read(4097)
            limit = json.loads(raw).get("max_attachment_bytes") if len(raw) <= 4096 else None
            if type(limit) is int and limit > 0:
                return limit
    except (OSError, ValueError, AttributeError):
        pass
    raise PanelLaunchError("Gateway de anexos indisponível.")


def _miniapps_connection() -> http.client.HTTPSConnection:
    ca_file = service_tls_path(ROOT, "mini-apps") / "ca.pem"
    context = ssl.create_default_context(cafile=ca_file)
    return http.client.HTTPSConnection(BACKEND_HOST, SERVICES["mini-apps"].publication_port, context=context, timeout=35)


def _app_location_allowed(location: str, mount: str) -> bool:
    try:
        target = urlsplit(location)
    except ValueError:
        return False
    if re.search(r"[\\\x00-\x20\x7f]", location) or target.scheme or target.netloc or not target.path.startswith(mount):
        return False
    path = target.path
    for _ in range(3):
        path = unquote(path)
        if not path.startswith(mount) or re.search(r"[\\\x00-\x1f\x7f]", path) or "//" in path or any(
            part in {".", ".."} for part in path.split("/")
        ):
            return False
    return "%" not in path


class _ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Onmyoji"
    sys_version = ""
    timeout = 15
    _request_id = None

    def log_message(self, _format, *_args):
        # Caminhos, cookies e cabeçalhos privados não aparecem no terminal.
        pass

    def send_response_only(self, code, message=None):
        self._trace_status = code
        super().send_response_only(code, message)

    def end_headers(self):
        if self._request_id is not None:
            self.send_header("X-Request-ID", self._request_id)
        super().end_headers()

    def _request_headers(self) -> tuple[dict[str, str], bool]:
        headers = {}
        for name in CLIENT_HEADERS:
            values = self.headers.get_all(name, [])
            if len(values) > 1 or any(re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value) for value in values):
                raise ValueError("Cabeçalhos inválidos.")
            if values:
                headers[name] = values[0]
        if not HOST_PATTERN.fullmatch(headers.get("Host", "")):
            raise ValueError("Host inválido.")
        authority = urlsplit("//" + headers["Host"])
        hostname = authority.hostname.rstrip(".")
        try:
            hostname = str(ipaddress.ip_address(hostname))
        except ValueError:
            pass
        client = ipaddress.ip_address(self.client_address[0].split("%", 1)[0])
        if self.server.secure:
            origin = https_origin("https://" + headers["Host"])
            try:
                dedicated, slug = PublicHostCatalog(ROOT).mini_app_host(origin)
            except PublicHostError as error:
                raise ValueError("Catálogo de hosts indisponível.") from error
            if dedicated:
                if not slug:
                    raise FileNotFoundError("Mini App indisponível.")
                return headers, True
        if not self.server.accepts_host(hostname, authority.port, client):
            raise ValueError("Host não habilitado para o painel.")
        headers["X-Onmyoji-Proxy-Token"] = self.server.proxy_token
        headers["X-Onmyoji-Client"] = str(client)
        headers["X-Onmyoji-Static-Assets"] = "1"
        headers["Connection"] = "close"
        return headers, False

    def _app_headers(self, dedicated_host: str | None = None) -> dict[str, str]:
        headers = {"Host": dedicated_host or BACKEND_HOST, "Connection": "close"}
        names = (*APP_REQUEST_HEADERS, "Authorization", "Cookie") if dedicated_host else APP_REQUEST_HEADERS
        for name in names:
            values = self.headers.get_all(name, [])
            if len(values) > 1 or any(re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value) for value in values):
                raise ValueError("Cabeçalhos do Mini App inválidos.")
            if values:
                headers[name] = values[0]
        if dedicated_host and "Cookie" in headers:
            headers["Cookie"] = "; ".join(part.strip() for part in headers["Cookie"].split(";")
                                          if not part.lstrip().startswith("ONMYOJI_ADMIN_"))
        return headers

    def _request_body_length(
        self, upload: bool, editor_api: bool = False, app_content: bool = False, skin_form: bool = False,
        *, signature: bool = False, dictation: bool = False,
    ) -> int | None:
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get_all("Transfer-Encoding") or len(lengths) > 1:
            raise ValueError("Enquadramento HTTP inválido.")
        if lengths and not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            raise ValueError("Tamanho HTTP inválido.")
        length = int(lengths[0]) if lengths else 0
        limit = MAX_APP_BODY_BYTES if app_content else MAX_EDITOR_BODY_BYTES if editor_api else MAX_BODY_BYTES
        if skin_form:
            limit = MAX_SKIN_BODY_BYTES
        if signature:
            limit = MAX_SIGNATURE_BODY_BYTES
        if dictation:
            limit = MAX_DICTATION
        if upload:
            limit = _gateway_file_limit()
        if length > limit:
            raise OverflowError
        allows_body = self.command in {"POST", "PATCH", "DELETE"} or (self.command == "PUT" and app_content)
        if length and not allows_body:
            raise ValueError("Método sem corpo HTTP.")
        return length if allows_body else None

    def _body_chunks(self, remaining: int):
        while remaining:
            chunk = self.rfile.read(min(remaining, 64 * 1024))
            if not chunk:
                raise ValueError("Corpo HTTP incompleto.")
            remaining -= len(chunk)
            yield chunk

    def _json_error(self, status: int, code: str):
        body = json.dumps({"error": {"code": code}}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _callbacks_unavailable(self) -> None:
        """Orienta a recuperação sem ecoar o caminho, o código OAuth ou detalhes do servidor."""
        instruction = ("Volte a Hosts da aplicação, confira o serviço Callbacks e gere outro link de validação."
                       if proof.is_proof_target("callbacks", self.path)
                       else "Volte à aplicação e confira a autorização antes de tentar novamente.")
        body = ("<!doctype html><html lang=\"pt-BR\"><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                "<title>Callbacks indisponível</title><h1>Serviço de retorno indisponível</h1>"
                f"<p>{instruction}</p></html>").encode("utf-8")
        self.send_response(503)
        for name, value in proof.RESPONSE_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _static_asset(self, path: str, query: str, brand_revision: str | None) -> None:
        if self.command not in {"GET", "HEAD"}:
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        base = state_path(ROOT, "web-ui", "public-skin") if brand_revision else ROOT / "webui/public/assets"
        asset = base / path.rsplit("/", 1)[1]
        try:
            if asset.resolve() != asset or not asset.is_file():
                raise FileNotFoundError
            with asset.open("rb") as stream:
                data = stream.read(MAX_ASSET_BYTES + 1)
            digest = sha256(data).hexdigest()
            if len(data) > MAX_ASSET_BYTES or (brand_revision and brand_revision != digest):
                raise FileNotFoundError
        except (OSError, RuntimeError):
            self.send_response(404)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        revision = brand_revision or (digest[:16] if query == "v=" + digest[:16] else None)
        etag = f'"{digest}"'
        not_modified = self.headers.get("If-None-Match") == etag
        self.send_response(304 if not_modified else 200)
        self.send_header("Content-Type", ASSET_TYPES[asset.suffix])
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("ETag", etag)
        if revision:
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.send_header("X-Onmyoji-Asset-Revision", revision)
        else:
            self.send_header("Cache-Control", "no-cache")
            self.send_header("CDN-Cache-Control", "no-store")
        if not not_modified:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command == "GET" and not not_modified:
            self.wfile.write(data)

    def _forward(self):
        self.close_connection = True
        operation = conversation_operation(self.command, self.path)
        self._request_id = secrets.token_hex(12) if operation else None
        self._trace_status, self._trace_reason, self._trace_timings = 0, "", ""
        started = time.monotonic()
        try:
            self._dispatch(operation)
        finally:
            if operation:
                log_web_request("panel_proxy", self._request_id, operation, self._trace_status,
                                round((time.monotonic() - started) * 1000), reason=self._trace_reason,
                                timings=self._trace_timings)

    def _dispatch(self, operation: str | None):
        path, _, query = self.path.partition("?")
        brand = BRAND_PATTERN.fullmatch(path)
        panel_path = path in {"/", "/index.php"}
        android_package = path in {
            "/api/applications/android", "/api/applications/instance/apk", "/api/applications/instance/manifest",
        }
        gateway_path = (path == "/api/browser/settings" or CODEX_API_PATTERN.fullmatch(path) or CONVERSATION_PATTERN.fullmatch(path)
                        or SPECIALIST_PATTERN.fullmatch(path) or PROJECT_PATTERN.fullmatch(path) or TASK_PATH.fullmatch(path))
        dictation = self.command == "POST" and path == "/api/tasks/dictation"
        panel_proof = self.server.secure and proof.is_proof_target("web-ui", self.path)
        oauth_path = self.server.secure and (path in OAUTH_CALLBACKS or OAUTH_RESULT_PATTERN.fullmatch(path)
                                            or proof.is_proof_target("callbacks", self.path))
        app_launch = APP_LAUNCH_PATTERN.fullmatch(path)
        app_content = APP_CONTENT_PATTERN.fullmatch(path)
        upload = self.command == "POST" and UPLOAD_PATTERN.fullmatch(path) is not None
        try:
            headers, dedicated = self._request_headers()
            if dedicated:
                if android_package:
                    self.send_error(404)
                    return
                if not path.startswith("/"):
                    raise ValueError("Caminho inválido.")
                length = self._request_body_length(False, app_content=True)
                headers = self._app_headers(headers["Host"])
                self._forward_dedicated(headers, length)
                return
            if brand or ASSET_PATTERN.fullmatch(path):
                self._request_body_length(False)
                self._static_asset(path, query, brand[1] if brand else None)
                return
            if not (panel_path or panel_proof or android_package or gateway_path or app_launch or app_content or oauth_path or path in PWA_PATHS):
                self.send_error(404)
                return
            params = parse_qs(query, max_num_fields=64) if panel_path and self.command == "POST" else {}
            editor_api = params.get("section") in (["skills"], ["notas"]) and len(params.get("api", [])) == 1
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            skin_form = params.get("section") == ["skin"] and "api" not in params and content_type == "multipart/form-data"
            signature = (params.get("section") == ["mcp-email"] and params.get("signature_prepare") == ["1"]
                         and content_type == "application/octet-stream")
            length = self._request_body_length(upload, editor_api, app_content is not None, skin_form,
                                               signature=signature, dictation=dictation)
            if operation:
                headers["X-Onmyoji-Request-Id"] = self._request_id
            if app_content:
                headers = self._app_headers()
        except PanelLaunchError:
            self._json_error(503, "service_unavailable")
            return
        except OverflowError:
            if upload or dictation:
                self._json_error(413, "attachment_too_large")
            elif signature:
                self._json_error(413, "signature_image_too_large")
            else:
                self.send_error(413)
            return
        except ValueError:
            self.send_error(400)
            return
        except FileNotFoundError:
            self.send_error(404)
            return
        except OSError:
            return
        if panel_proof:
            response = proof.receive(ROOT, "web-ui", self.path, self.command, headers["Host"])
            if response is None:
                self.send_error(404)
                return
            self.send_response(200)
            for name, value in {**proof.RESPONSE_HEADERS, proof.HEADER: response}.items():
                self.send_header(name, value)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(proof.RESPONSE)))
            self.end_headers()
            self.wfile.write(proof.RESPONSE)
            return
        if self.command in {"PUT", "OPTIONS"} and not app_content:
            self.send_error(501)
            return
        if oauth_path and self.command != "GET":
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.command in {"PATCH", "DELETE"} and not gateway_path and not app_content:
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD, POST" if panel_path else "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if app_content or oauth_path:
            self._relay(headers, length, app_content, oauth_path, operation)
            return
        if not self.server.php_slots.acquire(blocking=False):
            if operation:
                self._trace_reason = "php_busy"
                self._json_error(503, "panel_busy")
            else:
                self.send_error(503)
            return
        try:
            self._relay(headers, length, app_content, oauth_path, operation)
        finally:
            self.server.php_slots.release()

    def _relay(self, headers, length, app_content, oauth_path: bool, operation: str | None):
        if app_content:
            try:
                upstream = _miniapps_connection()
            except (OSError, ValueError):
                self.send_error(503)
                return
        elif oauth_path:
            try:
                upstream = callback_connection(ROOT, CALLBACKS_HTTPS_PORT, timeout=200)
            except (OSError, ValueError):
                self._callbacks_unavailable()
                return
            # A requisição OAuth usa o host validado e dispensa qualquer sessão administrativa.
            headers = {"Host": headers["Host"], "Connection": "close"}
        else:
            timeout = {"catalog": 7.5, "history": 7.5, "create": 70, "models": 4.5, "submit": 70}.get(operation, 510)
            upstream = http.client.HTTPConnection(BACKEND_HOST, self.server.backend_port, timeout=timeout)
        try:
            body = None
            if length is not None:
                headers["Content-Length"] = str(length)
                body = self._body_chunks(length)
            upstream.request(self.command, self.path, body=body, headers=headers)
            response = upstream.getresponse()
        except ValueError:
            upstream.close()
            self.send_error(400)
            return
        except (http.client.HTTPException, OSError) as error:
            upstream.close()
            if oauth_path:
                self._callbacks_unavailable()
            elif operation:
                if isinstance(error, TimeoutError):
                    self._trace_reason = "php_timeout"
                    self._json_error(504, "panel_timeout")
                else:
                    self._trace_reason = "php_connection"
                    self._json_error(502, "panel_unavailable")
            else:
                self.send_error(503 if app_content else 502)
            return
        try:
            if app_content:
                location = response.getheader("Location")
                if location is not None and not _app_location_allowed(location, app_content["mount"]):
                    self.send_error(502)
                    return
            self.send_response_only(response.status)
            for name, value in response.getheaders():
                lower = name.lower()
                if operation and lower == "x-onmyoji-upstream":
                    if value in {"gateway_unconfigured", "gateway_endpoint_missing", "gateway_connect", "gateway_timeout", "gateway_reply"}:
                        self._trace_reason = value
                elif operation and lower == "server-timing":
                    if re.fullmatch(r"php;dur=[0-9]{1,8}(?:, gateway;dur=[0-9]{1,8})?", value):
                        self._trace_timings = value
                        self.send_header(name, value)
                elif operation and lower == "x-request-id":
                    continue
                elif app_content:
                    allowed = lower in APP_RESPONSE_HEADERS or (lower == "location" and value == location) or (
                        lower == "access-control-allow-origin" and value == "null"
                    )
                    if allowed and not re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value):
                        self.send_header(name, value)
                elif lower not in HOP_HEADERS and (not oauth_path or lower != "set-cookie"):
                    self.send_header(name, value)
            if app_content:
                self.send_header("Content-Security-Policy", APP_CSP)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(response, self.wfile, length=64 * 1024)
        except (http.client.HTTPException, OSError):
            if operation and not self._trace_reason:
                self._trace_reason = "response_interrupted"
        finally:
            upstream.close()

    def _forward_dedicated(self, headers: dict[str, str], length: int | None) -> None:
        try:
            upstream = _miniapps_connection()
        except (OSError, ValueError):
            self.send_error(503)
            return
        with closing(upstream):
            try:
                if length is not None:
                    headers["Content-Length"] = str(length)
                body = self._body_chunks(length) if length is not None else None
                upstream.request(self.command, DEDICATED_APP_MOUNT + self.path, body=body, headers=headers)
                response = upstream.getresponse()
            except (http.client.HTTPException, OSError):
                self.send_error(503)
                return
            try:
                self.send_response_only(response.status)
                for name, value in response.getheaders():
                    if name.lower() not in HOP_HEADERS:
                        self.send_header(name, value)
                self.send_header("Connection", "close")
                self.end_headers()
                if self.command != "HEAD":
                    shutil.copyfileobj(response, self.wfile, length=64 * 1024)
            except (http.client.HTTPException, OSError):
                pass

    do_GET = _forward
    do_HEAD = _forward
    do_POST = _forward
    do_PATCH = _forward
    do_DELETE = _forward
    do_PUT = _forward
    do_OPTIONS = _forward


class _TlsProxy(ThreadingHTTPServer):
    daemon_threads = True
    timeout = 0.5
    request_queue_size = PANEL_CONNECTIONS

    def __init__(self, address: tuple[str, int], context: ssl.SSLContext | None, backend_port: int, proxy_token: str,
                 hostname: str | None = None, *, php_slots: threading.BoundedSemaphore | None = None):
        self.address_family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        self.secure = context is not None
        self.backend_port = backend_port
        self.proxy_token = proxy_token
        self.allowed_hosts = {address[0], hostname}
        self._slots = threading.BoundedSemaphore(PANEL_CONNECTIONS)
        self.php_slots = php_slots if php_slots is not None else threading.BoundedSemaphore(PANEL_PHP_CONNECTIONS)
        super().__init__(address, _ProxyHandler)
        if context is not None:
            try:
                self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
            except BaseException:
                self.server_close()
                raise

    def accepts_host(self, hostname: str, port: int | None, client: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        if not self.secure:
            return client.is_loopback and hostname in {"localhost", "127.0.0.1", "::1"} and port in {None, self.server_port}
        if hostname in self.allowed_hosts:
            return port in {None, self.server_port}
        if not (client.is_loopback or str(client) == self.server_address[0] or (port or 443) == self.server_port):
            return False
        try:
            origins, _ = read_panel_hosts(ROOT)
            origin = https_origin("https://" + _authority(hostname, 443 if port is None else port))
            return origin in origins or PublicHostCatalog(ROOT).accepts_origin(origin)
        except (OSError, ValueError, PublicHostError):
            return False

    def process_request(self, request, client_address):
        client = ipaddress.ip_address(client_address[0].split("%", 1)[0])
        if (not client.is_loopback and not _lan_ip(client)) or not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, _request, _client_address):
        # Falhas de handshake e desconexões não imprimem dados do cliente.
        pass


def _authority(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _readiness(process: subprocess.Popen, host: str, port: int, token: str) -> bool:
    deadline = time.monotonic() + 5
    expected = token.encode("ascii")
    while process.poll() is None and time.monotonic() < deadline:
        connection = http.client.HTTPConnection(host, port, timeout=0.25)
        try:
            connection.request("GET", READY_PATH)
            response = connection.getresponse()
            if response.status == 200 and response.read(len(expected) + 1) == expected:
                return process.poll() is None
        except (http.client.HTTPException, OSError):
            pass
        finally:
            connection.close()
        time.sleep(0.1)
    return False


def _start_php(php: Path, host: str, port: int, ready: str, proxy_token: str = "", *, secure_proxy: bool = True) -> subprocess.Popen:
    removed = {"PHP_CLI_SERVER_WORKERS", "ONMYOJI_WEBUI_PASSWORD", "ONMYOJI_WEBUI_PROXY_TOKEN", "ONMYOJI_WEBUI_PROXY_SCHEME"}
    environment = {key: value for key, value in os.environ.items() if key not in removed and not key.startswith("ONMYOJI_SETUP_")}
    if proxy_token:
        environment["ONMYOJI_WEBUI_PROXY_TOKEN"] = proxy_token
        environment["ONMYOJI_WEBUI_PROXY_SCHEME"] = "https" if secure_proxy else "http"
    environment["ONMYOJI_WEBUI_READY_TOKEN"] = ready
    # A manutenção precisa continuar acessível quando o ambiente escolhido não inicia.
    environment["ONMYOJI_WEBUI_PYTHON"] = sys.executable
    php_tmp = ROOT / "tmp/web-ui/php"
    upload_tmp = ROOT / "tmp/web-ui/uploads"
    for directory in (php_tmp, upload_tmp):
        if directory.resolve() != directory:
            raise PanelLaunchError("Diretório temporário do PHP inválido.")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return subprocess.Popen(
        [str(php), "-d", "display_errors=0", "-d", f"sys_temp_dir={php_tmp}", "-d", f"upload_tmp_dir={upload_tmp}",
         "-d", "post_max_size=12M", "-S", _authority(host, port), "-t",
         str(ROOT / "webui" / "public"), str(ROOT / "webui" / "panel_router.php")],
        cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _tls_context(certificate: Path, key: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(certificate, key, password=lambda: "")
    except (OSError, ssl.SSLError) as error:
        raise PanelLaunchError("Não foi possível carregar o certificado e a chave privada PEM do painel.") from error
    return context


def _launcher_message(message: str, *, error: bool = False) -> None:
    """Escreve na codificação do terminal ou do arquivo de log redirecionado."""
    stream = sys.stderr if error else sys.stdout
    encoding = getattr(stream, "encoding", None)
    if encoding:
        message = message.encode(encoding, errors="replace").decode(encoding)
    print(message, file=stream, flush=True)


def _register_panel_origin(host: str, port: int, certificate: Path, hostname: str | None, loopback: str | None,
                           *, managed: bool = False):
    try:
        return PanelOriginRegistration(ROOT, host, port, certificate, hostname, loopback, managed=managed)
    except (OSError, ValueError) as error:
        if managed:
            raise PanelLaunchError("A origem HTTPS da Web UI não pôde ser registrada.") from error
        _launcher_message("A origem HTTPS da Web UI não pôde ser registrada.", error=True)
        return None


def _migrate_panel_hosts() -> None:
    from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
    from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
    from onmyoji_daemon.setup_initial import InitialSetupError

    try:
        CloudflareManagementCatalog(ROOT).migrate_panel_hosts()
    except (InitialSetupError, TunnelError, OSError, ValueError):
        _launcher_message("Não foi possível migrar os hosts HTTPS para configs/web-ui/hosts.json.", error=True)


def _check_android(php: Path, worker: subprocess.Popen | None) -> subprocess.Popen | None:
    """Só agenda em instâncias que optaram por acompanhar as entradas nativas."""
    if worker is not None and worker.poll() is None:
        return worker
    try:
        settings = ROOT / "configs/android-instance/settings.json"
        if not settings.is_file() or settings.resolve() != settings:
            return None
        data = json.loads(settings.read_bytes())
        if not isinstance(data, dict) or data.get("policy") not in ("prepare", "publish"):
            return None
        python = instance_python(ROOT)
        return subprocess.Popen(
            [str(python if python.is_file() else sys.executable), "-B", "-X", "utf8",
             str(ROOT / "android-app/instance.py"), "--auto", "--php", str(php)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError, RuntimeError):
        return None  # O painel permanece acessível mesmo com o compilador indisponível.


def _serve(php: Path, listen: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int, context: ssl.SSLContext | None,
           hostname: str | None, certificate: Path | None = None, *,
           stopped: threading.Event | None = None, online: threading.Event | None = None) -> None:
    """Mantém o proxy e o PHP ativos até a parada ou a perda do backend."""
    host = str(listen)
    ready = secrets.token_urlsafe(32)
    process = None
    try:
        for _ in range(3):
            backend_port = available_port()
            if backend_port == port:
                continue
            proxy_token = secrets.token_urlsafe(32)
            process = _start_php(php, BACKEND_HOST, backend_port, ready, proxy_token, secure_proxy=context is not None)
            if _readiness(process, BACKEND_HOST, backend_port, ready):
                break
            stop_server(process)
        else:
            raise PanelLaunchError("Não foi possível iniciar o PHP em uma porta local para o proxy do painel.")
        try:
            with ExitStack() as stack:
                proxy = stack.enter_context(_TlsProxy((host, port), context, backend_port, proxy_token, hostname))
                android_worker = None
                check_at = time.monotonic() + 30
                registration = None
                if certificate:
                    _migrate_panel_hosts()
                    loopback = host
                    if host not in {"127.0.0.1", "::1"}:
                        loopback = "127.0.0.1"
                        try:
                            local_proxy = stack.enter_context(
                                _TlsProxy((loopback, port), context, backend_port, proxy_token, hostname, php_slots=proxy.php_slots)
                            )
                        except OSError:
                            loopback = None
                            _launcher_message(f"A Web UI não pôde abrir a porta {port} em loopback.", error=True)
                        else:
                            worker = threading.Thread(target=local_proxy.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
                            worker.start()
                            stack.callback(worker.join)
                            stack.callback(local_proxy.shutdown)
                    registration = _register_panel_origin(host, port, certificate, hostname, loopback, managed=online is not None)
                scheme = "https" if context is not None else "http"
                _launcher_message(f"Painel Onmyōji em {scheme}://{_authority(hostname or host, port)}/")
                if online is not None:
                    online.set()
                else:
                    _launcher_message("Ctrl+C encerra o painel.")
                try:
                    while process.poll() is None:
                        if stopped is not None and stopped.is_set():
                            return
                        if registration is not None:
                            try:
                                registration.refresh()
                            except OSError:
                                pass  # O painel continua acessível e o registro tenta novamente.
                        if time.monotonic() >= check_at:
                            android_worker = _check_android(php, android_worker)
                            check_at = time.monotonic() + 300
                        proxy.handle_request()
                finally:
                    if online is not None:
                        online.clear()
                    if registration is not None:
                        try:
                            registration.close()
                        except OSError:
                            pass  # O daemon descarta registros sem heartbeat.
        except OSError as error:
            raise PanelLaunchError("Não foi possível abrir o endereço informado para o painel.") from error
        if stopped is None or not stopped.is_set():
            raise PanelLaunchError("O servidor PHP encerrou durante a execução do painel.")
    finally:
        if process is not None:
            stop_server(process)


def main() -> int:
    parser = argparse.ArgumentParser(description="Painel Onmyōji com acesso local ou HTTPS em endereço explícito.")
    parser.add_argument("--listen", default="127.0.0.1", help="IP de escuta. Use certificado e chave para rede.")
    parser.add_argument("--port", type=int, help="Porta de escuta. Padrão 8080 local ou 8443 com HTTPS.")
    parser.add_argument("--cert", type=Path, help="Certificado ou cadeia PEM para HTTPS.")
    parser.add_argument("--key", type=Path, help="Chave privada PEM para HTTPS.")
    parser.add_argument("--lan-hostname", help="Nome DNS local adicional coberto pelo certificado.")
    arguments = parser.parse_args()
    try:
        listen = ipaddress.ip_address(arguments.listen)
    except ValueError:
        parser.error("informe um endereço IPv4 ou IPv6 válido em --listen")
    if getattr(listen, "scope_id", None):
        parser.error("informe o endereço IPv6 sem sufixo de interface")
    local = listen.is_loopback
    if local and str(listen) not in {"127.0.0.1", "::1"}:
        parser.error("use 127.0.0.1 ou ::1 para acesso local")
    if not local and not _lan_ip(listen):
        parser.error("o acesso de rede exige um endereço privado RFC 1918 ou IPv6 ULA explícito")
    tls = arguments.cert is not None and arguments.key is not None
    port = arguments.port if arguments.port is not None else (8443 if tls else 8080)
    if not 1 <= port <= 65535:
        parser.error("--port deve estar entre 1 e 65535")
    if not local and not tls:
        parser.error("o acesso de rede exige --cert e --key para HTTPS")
    if not tls and (arguments.cert or arguments.key or arguments.lan_hostname):
        parser.error("para configurar HTTPS, informe --cert e --key")
    hostname = arguments.lan_hostname.rstrip(".").lower() if arguments.lan_hostname else None
    if hostname is not None and (
        len(hostname) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in hostname.split("."))
    ):
        parser.error("informe um nome DNS válido em --lan-hostname")

    try:
        context = _tls_context(arguments.cert, arguments.key) if tls else None
        php = find_php(ROOT)
        if php is None:
            raise PanelLaunchError("PHP CLI compatível não encontrado. Use PHP 8.1 ou superior com sessões, proc_open e hash de senhas.")
        _serve(php, listen, port, context, hostname, arguments.cert)
    except KeyboardInterrupt:
        return 0
    except (PanelLaunchError, OSError) as error:
        message = str(error) if isinstance(error, PanelLaunchError) else "Não foi possível iniciar o painel Onmyōji."
        _launcher_message(message, error=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
