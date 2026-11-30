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
MAX_QUERY = 4096
MAX_CATALOG_PAGE = 100
MAX_HISTORY_PAGE = 20
MAX_BROWSER_INTEGER = 2**53 - 1
IDENTIFIER = r"[A-Za-z0-9_-]{16,64}"
CONVERSATION_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})")
HISTORY_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/messages(?:/({IDENTIFIER}))?")
ERROR_STATUS = {"invalid_request": 400, "not_found": 404, "idempotency_conflict": 409, "revision_conflict": 409, "capacity_exceeded": 429}


def _integer(value: str, minimum: int, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]{1,16}", value):
        raise ValueError
    parsed = int(value)
    if not minimum <= parsed <= maximum:
        raise ValueError
    return parsed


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

    def _reply(self, status, body, allow=None):
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=UTF-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if allow is not None:
            self.send_header("Allow", allow)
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
        if path == "/api/conversations":
            if self.command == "GET":
                if query.keys() - {"q", "cursor", "limit"}:
                    raise ValueError
                limit = _integer(query.get("limit", "50"), 1, MAX_CATALOG_PAGE)
                return 200, store.web_catalog(owner, q=query.get("q", ""), cursor=query.get("cursor"), limit=limit)
            if query:
                raise ValueError
            fields = self._json()
            if fields.keys() - {"title"} or "title" in fields and not isinstance(fields["title"], str):
                raise ValueError
            return 201, {"conversation": store.web_create(owner, **fields)}
        resource = CONVERSATION_PATH.fullmatch(path)
        if resource:
            if query:
                raise ValueError
            fields = self._json()
            revision = fields.pop("revision", None)
            if (type(revision) is not int or not 1 <= revision <= MAX_BROWSER_INTEGER or not fields
                    or fields.keys() - {"title", "pinned"}
                    or "title" in fields and not isinstance(fields["title"], str)
                    or "pinned" in fields and type(fields["pinned"]) is not bool):
                raise ValueError
            return 200, {"conversation": store.web_update_preferences(owner, resource[1], revision=revision, **fields)}
        match = HISTORY_PATH.fullmatch(path)
        if not match:
            return 404, {"error": {"code": "not_found"}}
        conversation, message = match.groups()
        if self.command == "GET":
            if message and not query:
                return 200, {"message": store.web_message(owner, conversation, message)}
            if message or query.keys() - {"after", "before", "limit"} or {"after", "before"} <= query.keys():
                raise ValueError
            limit = _integer(query.get("limit", str(MAX_HISTORY_PAGE)), 1, MAX_HISTORY_PAGE)
            after = _integer(query["after"], 0, MAX_BROWSER_INTEGER) if "after" in query else None
            before = _integer(query["before"], 1, MAX_BROWSER_INTEGER) if "before" in query else None
            return 200, store.web_history(owner, conversation, after=after, before=before, limit=limit)
        if query:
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
            if (target.scheme or target.netloc or target.fragment or len(target.query) > MAX_QUERY
                    or re.search(r"%(?![0-9A-Fa-f]{2})", target.query)):
                raise ValueError
            allowed = None
            if target.path == "/api/conversations" or (HISTORY_PATH.fullmatch(target.path) and target.path.endswith("/messages")):
                allowed = "GET, POST"
            elif CONVERSATION_PATH.fullmatch(target.path):
                allowed = "PATCH"
            elif HISTORY_PATH.fullmatch(target.path):
                allowed = "GET"
            if allowed is not None and self.command not in allowed.split(", "):
                self._reply(405, {"error": {"code": "method_not_allowed"}}, allow=allowed)
                return
            params = parse_qs(target.query, keep_blank_values=True, strict_parsing=True, max_num_fields=3, errors="strict")
            if any(len(values) != 1 for values in params.values()):
                raise ValueError
            query = {field: values[0] for field, values in params.items()}
            status, result = self._dispatch(principals[0], target.path, query)
        except WebConversationError as error:
            status, result = ERROR_STATUS.get(error.code, 503), {"error": {"code": error.code}}
            if error.code == "revision_conflict":
                result["conversation"] = error.current
        except OverflowError:
            status, result = 413, {"error": {"code": "request_too_large"}}
        except (ValueError, RecursionError):
            status, result = 400, {"error": {"code": "invalid_request"}}
        except Exception:
            status, result = 503, {"error": {"code": "service_unavailable"}}
        self._reply(status, result)

    do_GET = _handle
    do_POST = _handle
    do_PATCH = _handle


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
