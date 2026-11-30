"""API privada e autenticada para o painel PHP, no processo do Gateway."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import threading
import tomllib
from urllib.parse import parse_qs, urlsplit

from ..config_publication import write_instance_text
from .repository import WebConversationError


CONFIGURATION = Path("configs/web-ui/conversations.toml")
ENDPOINT = Path("tmp/web-ui/conversations-endpoint.json")
MAX_REQUEST = 256 * 1024
MAX_HISTORY_PAGE = 20
IDENTIFIER = r"[A-Za-z0-9_-]{16,64}"
HISTORY_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/messages(?:/({IDENTIFIER}))?")
ERROR_STATUS = {"invalid_request": 400, "not_found": 404, "idempotency_conflict": 409, "capacity_exceeded": 429}


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, gateway):
        self.gateway = gateway
        self.token = secrets.token_urlsafe(32)
        self.slots = threading.BoundedSemaphore(self.request_queue_size)
        super().__init__(("127.0.0.1", 0), _Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, _request, _client_address):
        pass  # O servidor não registra conteúdo das requisições privadas.


class _Handler(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, _format, *_args):
        pass

    def _reply(self, status, body):
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=UTF-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _error(self, status, code):
        self._reply(status, {"error": {"code": code}})

    def _json(self):
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                or self.headers.get("Transfer-Encoding") is not None
                or self.headers.get_content_type() != "application/json"):
            raise ValueError
        length = int(lengths[0])
        if length > MAX_REQUEST:
            raise OverflowError
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError
        return value

    def _dispatch(self, owner, path, query):
        gateway = self.server.gateway
        store = gateway.store
        match = HISTORY_PATH.fullmatch(path)
        if path == "/api/conversations" and not query:
            if self.command == "GET":
                return 200, {"conversations": store.web_list(owner)}
            fields = self._json()
            if fields.keys() - {"title"}:
                raise ValueError
            return 201, {"conversation": store.web_create(owner, fields.get("title", "Nova conversa"))}
        if not match:
            return 404, {"error": {"code": "not_found"}}
        conversation, message = match.groups()
        if self.command == "GET":
            if message and not query:
                return 200, {"message": store.web_message(owner, conversation, message)}
            if message or query.keys() - {"after"}:
                raise ValueError
            cursor = query.get("after", ["0"])
            if len(cursor) != 1 or not re.fullmatch(r"[0-9]{1,15}", cursor[0]):
                raise ValueError
            return 200, store.web_history(owner, conversation, after=int(cursor[0]), limit=MAX_HISTORY_PAGE)
        if message or query:
            raise ValueError
        fields = self._json()
        if fields.keys() != {"client_message_id", "text"}:
            raise ValueError
        receipt = store.web_submit(owner, conversation, fields["client_message_id"], fields["text"],
                                   limit=gateway.settings.max_pending_items)
        gateway._wake_worker("web:" + conversation)
        return 202, {"message": receipt}

    def _handle(self):
        authorizations = self.headers.get_all("Authorization", [])
        principals = self.headers.get_all("X-Onmyoji-Principal", [])
        if (len(authorizations) != 1 or not hmac.compare_digest(authorizations[0].encode("latin-1"),
                                                               ("Bearer " + self.server.token).encode("ascii"))
                or len(principals) != 1 or not re.fullmatch(r"[a-f0-9]{64}", principals[0])):
            self._error(401, "unauthorized")
            return
        if self.server.gateway.stop_event.is_set():
            self._error(503, "service_unavailable")
            return
        try:
            target = urlsplit(self.path)
            if target.scheme or target.netloc or target.fragment:
                raise ValueError
            query = parse_qs(target.query, keep_blank_values=True, max_num_fields=1)
            status, result = self._dispatch(principals[0], target.path, query)
        except WebConversationError as error:
            status, result = ERROR_STATUS.get(error.code, 503), {"error": {"code": error.code}}
        except OverflowError:
            status, result = 413, {"error": {"code": "request_too_large"}}
        except (ValueError, RecursionError):
            status, result = 400, {"error": {"code": "invalid_request"}}
        except Exception:
            status, result = 503, {"error": {"code": "service_unavailable"}}
        self._reply(status, result)

    do_GET = _handle
    do_POST = _handle


class WebConversationsServer:
    def __init__(self, gateway):
        self.root = gateway.settings.root.resolve()
        self.endpoint = self.root / ENDPOINT
        if self.endpoint.resolve() != self.endpoint:
            raise ValueError("Caminho de descoberta Web inválido.")
        self.server = _LocalServer(gateway)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name="web-conversations-http")
        self.lock = threading.Lock()
        self.closed = False

    def start(self):
        host, port = self.server.server_address
        self.thread.start()
        write_instance_text(self.root, self.endpoint, json.dumps({"host": host, "port": port, "token": self.server.token}))

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            try:
                try:
                    endpoint = json.loads(self.endpoint.read_text(encoding="utf-8"))
                    if endpoint.get("token") == self.server.token:
                        self.endpoint.unlink(missing_ok=True)
                except (AttributeError, OSError, ValueError):
                    pass
            finally:
                if self.thread.ident is not None:
                    self.server.shutdown()
                    self.thread.join(timeout=2)
                self.server.server_close()


def start_web_conversations(gateway):
    """Habilita a API Web pelo arquivo local, sem interromper os outros canais."""
    root = gateway.settings.root.resolve()
    configuration = root / CONFIGURATION
    server = None
    try:
        if configuration.resolve() != configuration:
            raise ValueError
        try:
            with configuration.open("rb") as file:
                settings = tomllib.load(file)
        except FileNotFoundError:
            return None
        if settings not in ({"enabled": True}, {"enabled": False}) or type(settings["enabled"]) is not bool:
            raise ValueError
        if not settings["enabled"]:
            return None
        if not gateway.settings.app_server_enabled:
            gateway._diagnostic("web.unavailable", reason="app_server_disabled")
            return None
        server = WebConversationsServer(gateway)
        server.start()
        return server
    except (OSError, RuntimeError, ValueError):
        if server is not None:
            server.close()
        gateway._diagnostic("web.unavailable", reason="listener_failed")
        return None
