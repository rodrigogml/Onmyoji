"""API privada e autenticada para o painel PHP, no processo do Gateway."""
from __future__ import annotations

from dataclasses import dataclass
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import threading
import time
import tomllib
from urllib.parse import parse_qs, quote, urlsplit

from ..codex_cli_configuration import CodexCliConfigurationError
from ..codex_thread_lifecycle import apply_thread_lifecycle
from ..setup_initial import load_system
from ..specialists import SpecialistCatalog, SpecialistError
from ..tasks import TasksError
from ..tasks.service import TasksService
from ..tasks.web import TASK_PATH, dispatch as dispatch_tasks
from ..state_layout import codex_home
from ..web_request import conversation_operation, log_web_request
from ..config_publication import write_instance_text
from .account_login import WebCodexLogin
from .attachments import IO_CHUNK, RASTER_FORMATS, WebAttachmentFiles, attachment_media_type, image_thumbnail
from ..execution_gateway.media_policy import MediaPolicyError, channel_audio, channel_files
from ..execution_gateway.web_attachments import reject_links, web_execution_staging
from ..mcp.eccovox.service import EccoVoxError
from .audio import AUDIO_SUFFIXES
from .codex_configuration import WebCodexConfiguration
from .goals import WebConversationGoals
from .notifications import PATH as NOTIFICATIONS_PATH, WebNotifications
from .project_browser import browse_project_workspaces
from .projects import PROJECT_OPTIONS, normalize_specialists_folder, validate_project_workspace
from .repository import REPLY_MODES, WebConversationError
from .skills import web_skill_catalog
from .titles import WebConversationTitles
from .turn_control import resume_queue, stop
from .usage import WebCodexUsage
from .voice import WebVoiceReplies
from .voice_sessions import PATH as VOICE_SESSION_PATH, VoiceSessions


CONFIGURATION = Path("configs/web-ui/conversations.toml")
ADMIN_CONFIGURATION = Path("configs/web-ui/admin-auth.json")
ENDPOINT = Path("tmp/web-ui/conversations-endpoint.json")
MAX_REQUEST = 256 * 1024
MAX_QUERY = 4096
MAX_CATALOG_PAGE = 100
MAX_HISTORY_PAGE = 20
MAX_BROWSER_INTEGER = 2**53 - 1
OPTIONS_PATH = "/api/conversations/options"
TRANSCRIPTION_PATH = "/api/conversations/transcribe"
SPECIALIST_PATH = re.compile(r"/api/specialists(?:/([a-z0-9][a-z0-9_-]*)(/profile)?)?")
PROJECTS_PATH = "/api/projects"
PROJECT_WORKSPACE_PATH = "/api/projects/workspace/validate"
PROJECT_BROWSER_PATH = "/api/projects/workspace/browse"
USAGE_PATH = "/api/codex/usage"
CODEX_LOGIN_PATH = "/api/codex/login"
CODEX_SETTINGS_PATH = "/api/codex/settings"
EXECUTION_SETTINGS_PATH = "/api/conversations/execution-settings"
_OPTIONS_WAIT = 0.9
_OPTIONS_QUERY_TIMEOUT = 25
_OPTIONS_VALIDATION_WAIT = 60
_OPTIONS_TTL = 30
_OPTIONS_STALE_TTL = 300
_OPTIONS_FAILURE_TTL = 4
IDENTIFIER = r"[A-Za-z0-9_-]{16,64}"
MEMORY_SESSIONS_PATH = "/api/conversations/memory-sessions"
CONVERSATION_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})")
PROJECT_PATH = re.compile(rf"/api/projects/({IDENTIFIER})")
HISTORY_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/messages(?:/({IDENTIFIER}))?")
QUEUE_ACTION_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/messages/({IDENTIFIER})/queue")
TURN_CONTROL_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/(stop|resume-queue)")
PLANNING_ANSWER_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/planning-questions/({IDENTIFIER})/answer")
READ_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/messages/({IDENTIFIER})/read")
RESUME_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/messages/({IDENTIFIER})/resume")
FORK_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/fork/({IDENTIFIER})")
ATTACHMENT_PATH = re.compile(rf"/api/conversations/({IDENTIFIER})/attachments(?:/({IDENTIFIER}))?")
ERROR_STATUS = {"invalid_request": 400, "not_found": 404, "idempotency_conflict": 409, "revision_conflict": 409,
                "turn_changed": 409, "queue_changed": 409, "turn_busy": 409, "voice_session_expired": 409,
                "conversation_archived": 409, "conversation_busy": 409, "conversation_sync_pending": 409,
                "invalid_attachments": 400, "attachment_already_sent": 409, "attachment_too_large": 413,
                "attachment_quota_exceeded": 429,
                "unsupported_image": 415, "unsupported_audio": 415, "transcription_empty": 400,
                "fork_unavailable": 409, "steer_unavailable": 409, "voice_unavailable": 409, "queue_limit": 400,
                "resume_unavailable": 409, "resume_in_progress": 409, "resume_superseded": 409, "resume_history_unavailable": 503,
                "capacity_exceeded": 429, "invalid_execution_preferences": 400,
                "execution_options_loading": 503, "execution_options_unavailable": 503}
RESET_ERROR_STATUS = {
    "reset_selection_stale": 409, "reset_not_eligible": 409, "reset_credit_unavailable": 409, "reset_busy": 409,
    "reset_unsupported": 503, "reset_unavailable": 503, "reset_failed": 503, "reset_uncertain": 503,
}
LOGIN_ERROR_STATUS = {
    "login_unavailable": 503, "login_busy": 409, "login_runtime_busy": 409,
    "login_updating": 409, "login_job_missing": 404,
}
COMPOSER_ERROR_STATUS = {
    "invalid_skills": 400, "skills_unavailable": 503,
    "invalid_specialist_root": 400, "invalid_specialist": 400, "specialist_unavailable": 409, "steer_specialist_conflict": 409,
    "continuation_unavailable": 409, "goal_specialist_changed": 409,
    "invalid_block_reply": 400, "block_already_answered": 409,
    "planning_unavailable": 503, "planning_question_stale": 409, "steer_mode_conflict": 409,
    "goal_confirmation_required": 409, "goal_conflict": 409, "goal_busy": 409, "goal_missing": 409,
    "goal_unavailable": 503, "goal_failed": 503, "goal_uncertain": 503,
    "project_archived": 409, "project_has_conversations": 409, "project_context_changed": 409,
    "invalid_project_workspace": 400, "project_workspace_unavailable": 409, "invalid_project_icon": 400,
}


@dataclass(frozen=True)
class _AttachmentDownload:
    metadata: dict
    view: str


def _integer(value: str, minimum: int, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]{1,16}", value):
        raise ValueError
    parsed = int(value)
    if not minimum <= parsed <= maximum:
        raise ValueError
    return parsed


def _audio_range(values: list[str], size: int) -> tuple[int, int]:
    """Resolve uma faixa HTTP inclusiva, inclusive o sufixo requisitado por tocadores móveis."""
    match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", values[0], re.IGNORECASE) if len(values) == 1 else None
    if not match or size == 0 or not any(match.groups()):
        raise ValueError
    first, last = match.groups()
    if not first:
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(size - 1, int(last)) if last else size - 1
    if start > end:
        raise ValueError
    return start, end


class _CatalogueRequired(RuntimeError):
    """Pede confirmação do catálogo fora da transação que lê as preferências."""


class _ExecutionOptions:
    """Compartilha a consulta de modelos do App Server entre requisições Web."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.refresh = None
        self.expires = 0.0
        self.stale_until = 0.0
        self.retry_at = 0.0
        self.attempt_epoch = None
        self.catalogue = None
        self.epoch = None
        self.revision = 0

    def invalidate(self):
        """Descarta catálogos de uma autenticação anterior, inclusive consultas em curso."""
        with self.lock:
            self.revision += 1
            self.expires = 0.0
            self.stale_until = 0.0
            self.retry_at = 0.0
            self.catalogue = None

    def _process_epoch(self):
        client = self.gateway.app_server
        return client.process_epoch if client is not None and client.running() else None

    def _usable(self):
        return (self.catalogue is not None and time.monotonic() < self.stale_until
                and self._process_epoch() == self.epoch)

    def _load(self, done, revision, initial_epoch):
        catalogue = None
        try:
            if not self.gateway.stop_event.is_set():
                catalogue = self.gateway._execution_model_catalog(timeout=_OPTIONS_QUERY_TIMEOUT)
        except (OSError, RuntimeError, ValueError):
            pass  # A resposta pública informa indisponibilidade com código estável.
        finally:
            with self.lock:
                epoch = self._process_epoch()
                if revision == self.revision and initial_epoch in (None, epoch):
                    now = time.monotonic()
                    self.attempt_epoch = epoch
                    if catalogue is not None and (epoch is not None or self.gateway.app_server is None):
                        self.catalogue = catalogue
                        self.epoch = epoch
                        self.expires = now + _OPTIONS_TTL
                        self.stale_until = now + _OPTIONS_STALE_TTL
                        self.retry_at = 0.0
                    else:
                        self.retry_at = now + _OPTIONS_FAILURE_TTL
                self.refresh = None
                done.set()

    def _fresh(self):
        return self.refresh is None and self._usable() and time.monotonic() < self.expires and self.retry_at == 0

    def _start_refresh(self, *, force=False):
        if self.gateway.stop_event.is_set():
            return None
        epoch = self._process_epoch()
        if self.refresh is None and (force or time.monotonic() >= self.retry_at or epoch != self.attempt_epoch):
            self.refresh = threading.Event()
            args = (self.refresh, self.revision, epoch)
            threading.Thread(target=self._load, args=args, daemon=True, name="web-execution-options").start()
        return self.refresh

    def _wait_for_fresh(self, deadline):
        while (remaining := deadline - time.monotonic()) > 0:
            with self.lock:
                if self._fresh():
                    return self.catalogue
                done = self._start_refresh()
            if done is None or not done.wait(remaining):
                return None
            # Uma troca de conta ou de processo pode ter descartado a consulta.
        return None

    def public(self, *, refresh=False):
        with self.lock:
            done = self._start_refresh(force=refresh) if refresh or not self._fresh() else None
            wait = done is not None and (refresh or not self._usable())
        if wait:
            done.wait(_OPTIONS_WAIT)
        with self.lock:
            catalogue = self.catalogue if self._usable() else None
            refreshing = self.refresh is not None and not self.gateway.stop_event.is_set()
            stale = catalogue is not None and (time.monotonic() >= self.expires or self.retry_at > 0)
        settings = self.gateway.settings
        result = {
            "editable": True, "available": catalogue is not None,
            "defaults": {"model": settings.model, "reasoning_effort": settings.effort,
                         "service_tier": settings.service_tier},
            "models": [{"id": model, "reasoning_efforts": efforts, "default_reasoning_effort": default,
                        "service_tiers": tiers}
                       for model, (efforts, default, tiers) in (catalogue or {}).items()],
        }
        if refreshing and catalogue is None:
            result["loading"] = True
        if catalogue is not None and (refreshing or stale):
            result["refreshing" if refreshing else "stale"] = True
        return result

    def _resolver(self, catalogue, *, may_fetch, defaults=None, validate_defaults=False):
        if defaults is None:
            settings = self.gateway.settings
            defaults = (settings.model, settings.effort, settings.service_tier)
        default_model, default_effort, default_speed = defaults

        def with_speed(model, reasoning_effort, service_tier, *, strict_speed=False):
            speed = default_speed if service_tier is None else service_tier
            if model is None and reasoning_effort is None and speed in ("", "default") and not validate_defaults:
                return default_model, default_effort, speed
            with self.lock:
                current = catalogue is not None and catalogue is self.catalogue and self._fresh()
            if not current:
                if may_fetch:
                    raise _CatalogueRequired
                raise WebConversationError("execution_options_unavailable", "Não foi possível confirmar o catálogo de modelos do Codex.")
            selected = model if model is not None else default_model
            if model is None and validate_defaults and selected not in catalogue:
                system_model = self.gateway.settings.model
                selected = system_model if system_model in catalogue else next(iter(catalogue), "")
            if selected not in catalogue:
                raise WebConversationError("invalid_execution_preferences", "O modelo selecionado não está disponível.")
            efforts, default, tiers = catalogue[selected]
            if reasoning_effort is not None and reasoning_effort not in efforts:
                raise WebConversationError("invalid_execution_preferences", "O esforço não é compatível com o modelo selecionado.")
            if reasoning_effort is None:
                reasoning_effort = default_effort if default_effort in efforts else default
            if speed not in ("", "default") and not any(tier["id"] == speed for tier in tiers):
                if strict_speed:
                    raise WebConversationError("invalid_execution_preferences", "A velocidade não é compatível com o modelo selecionado.")
                speed = "default"
            return selected, reasoning_effort, speed

        def resolve(model, reasoning_effort):
            return with_speed(model, reasoning_effort, None)[:2]

        resolve.defaults = defaults
        resolve.model_defaults = {model: values[:2] for model, values in (catalogue or {}).items()}
        resolve.model_tiers = {model: {tier["id"] for tier in values[2]} for model, values in (catalogue or {}).items()}
        resolve.tier_labels = {tier["id"]: tier["label"] for _, _, tiers in (catalogue or {}).values() for tier in tiers}
        resolve.with_speed = with_speed
        resolve.for_defaults = lambda model, effort, speed: self._resolver(catalogue, may_fetch=may_fetch, defaults=(model, effort, speed))
        resolve.for_project = lambda model, effort, speed: self._resolver(
            catalogue, may_fetch=may_fetch, defaults=(model, effort, speed), validate_defaults=True)
        return resolve

    def resolve_for(self, operation):
        """Aguarda o catálogo vigente fora da transação que admite a operação."""
        deadline = time.monotonic() + _OPTIONS_VALIDATION_WAIT
        with self.lock:
            catalogue = self.catalogue if self._fresh() else None
        while True:
            try:
                return operation(self._resolver(catalogue, may_fetch=True))
            except _CatalogueRequired:
                catalogue = self._wait_for_fresh(deadline)
                if catalogue is None:
                    return operation(self._resolver(None, may_fetch=False))


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, gateway, conversations_enabled):
        self.gateway = gateway
        self.conversations_enabled = conversations_enabled
        self.options = _ExecutionOptions(gateway)
        self.voice_sessions = VoiceSessions(gateway)
        self.skills = web_skill_catalog(gateway)
        self.specialists = SpecialistCatalog(gateway.settings.root)
        from ..specialists.runtime import SpecialistRuntime
        self.delegations = SpecialistRuntime(gateway, self.specialists)
        self.goals = WebConversationGoals(gateway)
        self.usage = WebCodexUsage(gateway)
        self.codex_login = WebCodexLogin(gateway, self.invalidate_codex_state)
        self.codex_configuration = WebCodexConfiguration(gateway, self.invalidate_codex_state)
        self.lifecycle = _ThreadLifecycleWorker(gateway)
        self.titles = WebConversationTitles(gateway) if conversations_enabled else None
        self.notifications = WebNotifications(gateway) if conversations_enabled else None
        self.token = secrets.token_urlsafe(32)
        self.slots = threading.BoundedSemaphore(self.request_queue_size)
        self.thumbnail_lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _Handler)
        self.delegations.port = self.server_address[1]

    def invalidate_codex_state(self):
        self.options.invalidate()
        self.skills.invalidate()
        self.goals.invalidate()
        self.usage.invalidate()

    @property
    def attachment_files(self):
        settings = self.gateway.settings
        return WebAttachmentFiles(settings.root, settings.project)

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
    trace = None

    def log_message(self, _format, *_args):
        pass

    def _reply(self, status, body, allow=None, *, headers=None):
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=UTF-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if self.trace is not None:
            request_id, operation, started = self.trace
            elapsed = round((time.monotonic() - started) * 1000)
            self.send_header("Server-Timing", f"gateway;dur={elapsed}")
            log_web_request("gateway", request_id, operation, status, elapsed,
                            reason=body.get("error", {}).get("code", "") if status >= 500 else "")
        if allow is not None:
            self.send_header("Allow", allow)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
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

    def _upload_size(self, maximum):
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,18}", lengths[0])
                or self.headers.get("Transfer-Encoding") is not None
                or self.headers.get_content_type() != "application/octet-stream"):
            raise ValueError
        size = int(lengths[0])
        if size > maximum:
            raise WebConversationError("attachment_too_large", "O arquivo ultrapassa o limite de tamanho.")
        return size

    def _upload(self, owner, conversation, query):
        settings = self.server.gateway.settings
        policy = channel_files(settings, "web")
        repository = self.server.gateway.store.web.attachments
        if "name" not in query or query.keys() - {"name", "upload_id"}:
            raise ValueError
        size = self._upload_size(policy.max_attachment_bytes)
        if not policy.accepts(query["name"]):
            raise WebConversationError("invalid_attachments", "A extensão do arquivo não é aceita na Web UI.")
        upload_id = query.get("upload_id")
        if upload_id is not None and re.fullmatch(IDENTIFIER, upload_id) is None:
            raise ValueError
        generation = repository.authorize_upload(owner, conversation)
        files = self.server.attachment_files
        attachment = files.prepare(self.rfile, size, query["name"])
        retained = False
        try:
            if attachment.media_type.startswith("audio/"):
                self._validate_audio(channel_audio(settings, "web"), attachment.path, name=attachment.name)
            record = repository.stage(owner, conversation, generation, upload_id, attachment,
                                      retained_bytes=policy.max_retained_attachment_bytes)
            retained = record["id"] == attachment.id
            return 201, {"attachment": record}
        finally:
            if not retained:
                files.remove(attachment.id, str(attachment.path))

    @staticmethod
    def _validate_audio(policy, path, *, name=None):
        try:
            policy.validate_file(path, name=name)
        except MediaPolicyError as error:
            code = "attachment_too_large" if error.code == "audio_too_large" else "invalid_attachments"
            raise WebConversationError(code, str(error)) from error

    def _transcribe(self, query):
        """Usa o perfil de voz Web em um arquivo temporário, sem criar conversa ou turno."""
        if query:
            raise ValueError
        gateway = self.server.gateway
        settings = gateway.settings
        policy = channel_audio(settings, "web")
        files = channel_files(settings, "web")
        maximum = files.max_attachment_bytes
        size = self._upload_size(min(maximum, policy.audio_in_bytes or maximum))
        if not size:
            raise WebConversationError("unsupported_audio", "A gravação está vazia.")
        staging = web_execution_staging(settings.project, secrets.token_hex(16)).parent
        reject_links(staging)
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="transcribe-", dir=staging) as temporary:
            path = Path(temporary) / "recording"
            with path.open("w+b") as stream:
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(IO_CHUNK, remaining))
                    if not chunk:
                        raise ValueError
                    stream.write(chunk)
                    remaining -= len(chunk)
                suffix = AUDIO_SUFFIXES.get(attachment_media_type(stream, size))
            if not suffix or not files.accepts("recording" + suffix):
                raise WebConversationError("unsupported_audio", "O formato da gravação não é aceito na Web UI.")
            audio = path.rename(path.with_suffix(suffix))
            self._validate_audio(policy, audio)
            try:
                transcript = gateway._transcribe_voice(audio, channel="web")
            except EccoVoxError as error:
                code = "transcription_empty" if error.code == "empty_transcription" else "transcription_unavailable"
                raise WebConversationError(code, "A transcrição de áudio está indisponível.") from error
            if not transcript:
                raise WebConversationError("transcription_empty", "Nenhuma fala foi reconhecida.")
            return 200, {"text": transcript}

    def _attachment_options(self):
        settings = self.server.gateway.settings
        files, audio = channel_files(settings, "web"), channel_audio(settings, "web")
        return {"voice_replies": audio.voice_enabled, "limits": {
            "max_files": files.max_inbound_count,
            "max_file_bytes": files.max_attachment_bytes,
            "max_batch_bytes": files.max_batch_attachment_bytes,
            "max_audio_bytes": min(files.max_attachment_bytes, audio.audio_in_bytes or files.max_attachment_bytes),
            "max_audio_seconds": audio.audio_in_seconds,
        }}

    def _attachment(self, owner, conversation, identifier, query):
        gateway = self.server.gateway
        repository = gateway.store.web.attachments
        if self.command == "POST":
            return self._upload(owner, conversation, query)
        if identifier:
            if self.command == "DELETE":
                if (query or self.headers.get("Transfer-Encoding") is not None
                        or self.headers.get_all("Content-Length", []) not in ([], ["0"])):
                    raise ValueError
                repository.discard(owner, conversation, identifier)
                self.server.lifecycle.wake.set()
                return 200, {"deleted": True}
            view = query.get("view", "download")
            if query and (query.keys() != {"view"} or view not in {"image", "thumbnail", "audio", "sticker"}):
                raise ValueError
            return 200, _AttachmentDownload(repository.get(owner, conversation, identifier), view)
        if query.keys() - {"cursor", "limit"}:
            raise ValueError
        limit = _integer(query.get("limit", "50"), 1, MAX_CATALOG_PAGE)
        result = repository.catalog(owner, conversation, cursor=query.get("cursor"), limit=limit)
        result.update(self._attachment_options())
        return 200, result

    def _send_download(self, download):
        attachment = download.metadata
        inline = download.view != "download"
        media_type = attachment["mime_type"] if inline else "application/octet-stream"
        audio = download.view == "audio"
        if audio and media_type not in AUDIO_SUFFIXES:
            raise WebConversationError("unsupported_audio", "O anexo não é um áudio reproduzível.")
        if download.view in {"thumbnail", "image"} and media_type not in RASTER_FORMATS:
            raise WebConversationError("unsupported_image", "O anexo não admite prévia de imagem.")
        if download.view == "sticker" and media_type not in {"image/webp", "video/webm"}:
            raise WebConversationError("unsupported_image", "O anexo não admite visualização de figurinha.")
        try:
            with self.server.attachment_files.open(attachment) as stream:
                if download.view == "thumbnail":
                    with self.server.thumbnail_lock:
                        thumbnail = image_thumbnail(stream, media_type)
                    with BytesIO(thumbnail) as preview:
                        self._send_file(preview, len(thumbnail), "image/png", "inline")
                    return
                disposition = "inline" if inline else "attachment; filename*=UTF-8''" + quote(attachment["name"], safe="")
                size = attachment["size"]
                ranges = self.headers.get_all("Range", [])
                if audio and ranges:
                    try:
                        start, end = _audio_range(ranges, size)
                    except ValueError:
                        self._reply(416, {"error": {"code": "range_not_satisfiable"}},
                                    headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"})
                        return
                    stream.seek(start)
                    self._send_file(stream, end - start + 1, media_type, disposition, status=206,
                                    headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{size}"})
                else:
                    self._send_file(stream, size, media_type, disposition, headers={"Accept-Ranges": "bytes"} if audio else None)
        except OSError as error:
            raise WebConversationError("not_found", "Anexo não encontrado.") from error

    def _send_file(self, stream, length, media_type, disposition, *, status=200, headers=None):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Disposition", disposition)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        try:
            self.end_headers()
            while length:
                chunk = stream.read(min(IO_CHUNK, length))
                if not chunk:
                    break
                self.wfile.write(chunk)
                length -= len(chunk)
        except OSError:
            return

    def _projects(self, owner, path, query):
        if query:
            raise ValueError
        gateway = self.server.gateway
        store = gateway.store
        resource = PROJECT_PATH.fullmatch(path)
        browser = getattr(gateway, "browser", None)
        if self.command == "GET":
            if resource:
                return 200, {"project": store.projects.get(owner, resource[1])}
            return 200, {"projects": store.projects.list(owner), "default_workspace": str(gateway.settings.project)}
        fields = self._json()
        if path == PROJECT_BROWSER_PATH and "specialists_folder" not in fields:
            if "workspace" not in fields or fields.keys() - {"workspace", "after"}:
                raise ValueError
            return 200, browse_project_workspaces(gateway.settings, fields["workspace"], after=fields.get("after"))

        def project_workspace(configured):
            settings = gateway.settings
            return validate_project_workspace(settings, str(settings.project) if configured is None else configured,
                                              inherited=configured is None)

        if path in (PROJECT_WORKSPACE_PATH, PROJECT_BROWSER_PATH):
            allowed = {"workspace", "specialists_folder"}
            if path == PROJECT_BROWSER_PATH:
                allowed.add("after")
            if "workspace" not in fields or fields.keys() - allowed:
                raise ValueError
            workspace = project_workspace(fields["workspace"])
            if "specialists_folder" not in fields:
                return 200, {"workspace": str(workspace), "mode": gateway.settings.sandbox}
            folder = normalize_specialists_folder(fields["specialists_folder"])
            catalog = self.server.specialists
            if path == PROJECT_BROWSER_PATH:
                directory = catalog.project_root(workspace, folder) if folder else workspace
                return 200, browse_project_workspaces(gateway.settings, str(directory), boundary=workspace,
                                                      after=fields.get("after"))
            if not folder:
                raise WebConversationError("invalid_specialist_root", "Informe a subpasta de especialistas.")
            return 200, catalog.inspect_project(workspace, folder)
        if self.command == "DELETE":
            if fields.keys() != {"revision"}:
                raise ValueError
            store.projects.delete(owner, resource[1], revision=fields["revision"])
            if browser:
                browser.revoke(project=resource[1])
            return 200, {"deleted": True}
        revision = fields.pop("revision", None) if resource else None
        allowed = {"name", "description", "workspace", "specialists_folder", "instructions", "icon", *PROJECT_OPTIONS}
        if resource:
            allowed.add("archived")
        if fields.keys() - allowed or (not resource and "name" not in fields):
            raise ValueError
        workspace = None
        if fields.get("workspace") is not None:
            workspace = project_workspace(fields["workspace"])
            fields["workspace"] = str(workspace)
        if "specialists_folder" in fields:
            fields["specialists_folder"] = normalize_specialists_folder(fields["specialists_folder"])
        if folder := fields.get("specialists_folder"):
            previous = store.projects.get(owner, resource[1]) if resource else {}
            # Uma mudança de base preserva a subpasta cadastrada, mesmo que ainda não exista no novo local.
            if folder != previous.get("specialists_folder"):
                base = workspace or project_workspace(fields.get("workspace", previous.get("workspace")))
                self.server.specialists.project_root(base, folder)

        def save(resolve):
            with store.lock:
                if resource:
                    saved = store.projects.get(owner, resource[1])
                    selection = saved | fields
                else:
                    selection = fields
                if any(key in fields for key in PROJECT_OPTIONS):
                    options = [selection.get(key) for key in PROJECT_OPTIONS]
                    if any(value is not None and (not isinstance(value, str) or not value.strip()) for value in options):
                        raise ValueError
                    resolve.with_speed(*options, strict_speed=True)
                if resource:
                    project = store.projects.update(owner, resource[1], revision=revision, changes=fields)
                    if any(project[key] != saved[key] for key in ("workspace", "specialists_folder", "instructions", *PROJECT_OPTIONS)):
                        gateway.web_project_changed(resource[1])
                    return 200, {"project": project}
                return 201, {"project": store.projects.create(owner, **fields)}

        result = self.server.options.resolve_for(save)
        if browser and resource and fields.get("archived") is True:
            browser.revoke(project=resource[1])
        return result

    def _resolve_specialist(self, identifier: str, work: str | None, project=None):
        try:
            target = self.server.specialists.resolve(identifier, work, project)
            return target.metadata()
        except SpecialistError as exc:
            raise WebConversationError("specialist_unavailable", str(exc)) from exc

    def _specialists(self, owner, route, query):
        catalog = self.server.specialists
        key, portrait = route.groups()
        project = None
        if "project_id" in query:
            if self.command != "GET" or key == "settings" and not portrait:
                raise ValueError
            gateway = self.server.gateway
            try:
                project = gateway.store.projects.context(owner, query.pop("project_id"), gateway.settings)
            except WebConversationError as error:
                if key is not None or error.code not in {"project_workspace_unavailable", "invalid_project_workspace"}:
                    raise
                # A conversa ainda pode exibir o catálogo global se a base local saiu do ar.
        if portrait:
            if query and (query.keys() != {"v"} or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", query["v"])):
                raise ValueError
            return 200, catalog.profile(key, project)
        if query:
            raise ValueError
        if self.command == "POST":
            fields = self._json()
            if key == "refresh" and not fields:
                return 200, catalog.refresh()
            if key in ("settings", "validate", "browse"):
                return 200, {"settings": catalog.save, "validate": catalog.validate, "browse": catalog.browse}[key](fields)
            raise ValueError
        if key is None:
            return 200, catalog.list(project)
        return 200, catalog.settings() if key == "settings" else catalog.detail(key, project)

    def _dispatch(self, owner, path, query):
        if path == VOICE_SESSION_PATH:
            if query:
                raise ValueError
            if self.command == "GET":
                return 200, {**self._attachment_options(), **self.server.voice_sessions.capabilities()}
            return 200, self.server.voice_sessions.control(owner, self._json())
        if path == NOTIFICATIONS_PATH:
            if query:
                raise ValueError
            return self.server.notifications.dispatch(owner, self._json() if self.command == "POST" else None,
                                                      self.headers.get("X-Onmyoji-Push-Host", ""))
        if route := SPECIALIST_PATH.fullmatch(path):
            return self._specialists(owner, route, query)
        from ..mcp.browser.service import CONVERSATION_PATH as BROWSER_SESSION_PATH, SETTINGS_PATH as BROWSER_SETTINGS_PATH

        if path == EXECUTION_SETTINGS_PATH:
            from .execution_settings import execution_settings

            if query:
                raise ValueError
            return 200, execution_settings(self.server.gateway, self._json() if self.command == "POST" else None)
        if path == MEMORY_SESSIONS_PATH:
            from ..mcp.memory.assistant_sessions import DialogError
            from ..mcp.memory.store import MemoryStoreError

            if self.command == "GET" and len(query) <= 1 and not query.keys() - {"id", "conversation", "project"}:
                fields = {"action": "get" if "id" in query else "list", **query}
            elif self.command == "POST" and not query:
                fields = self._json()
            else:
                raise ValueError
            try:
                return 200, self.server.gateway.learning.assistant.control(owner, fields)
            except (DialogError, MemoryStoreError) as error:
                return getattr(error, "status", 409), {"error": {"code": error.code, "message": str(error)}}
        if path == "/api/conversations/learning":
            from ..mcp.memory.store import MemoryStoreError

            if self.command == "GET" and len(query) <= 1 and not query.keys() - {"conversation", "project"}:
                fields = {"action": "options" if "conversation" in query else "draft", **query}
            elif self.command == "POST" and not query:
                fields = self._json()
            else:
                raise ValueError
            try:
                return 200, self.server.gateway.learning.control(owner, fields)
            except (MemoryStoreError, ValueError) as error:
                code = error.code if isinstance(error, MemoryStoreError) else str(error)
                messages = {
                    "revision_conflict": "As preferências mudaram. Reabra a configuração.",
                    "stale_revision": "A regra mudou. Reavalie a sugestão.",
                    "duplicate_condition": "Já existe uma regra para essa condição.",
                    "conversation_busy": "Aguarde o término da tarefa para mudar o isolamento.",
                    "learning_disabled": "O aprendizado está desligado.",
                    "no_pending": "Nenhum turno disponível para análise.",
                    "selection_expired": "A seleção expirou. Atualize a conversa.",
                    "not_found": "Item indisponível.",
                }
                if code not in messages:
                    raise ValueError from error
                return (404 if code == "not_found" else 409), {"error": {"code": code, "message": messages[code]}}
        browser_session = BROWSER_SESSION_PATH.fullmatch(path)
        if path == BROWSER_SETTINGS_PATH or browser_session:
            browser = self.server.gateway.browser
            if query:
                raise ValueError
            if self.command not in ("GET", "POST"):
                return 405, {"error": {"code": "method_not_allowed"}}
            if path == BROWSER_SETTINGS_PATH:
                if self.command == "GET":
                    return 200, browser.settings(owner)
                return 200, browser.admin(owner, self._json(),
                                          vault_access=self.headers.get_all("X-Onmyoji-Browser-Vault") == ["real"])
            conversation = "web:" + browser_session[1]
            if self.command == "GET":
                return 200, browser.user_state(owner, conversation)
            return 200, browser.user_action(owner, conversation, self._json())
        if path in (PROJECTS_PATH, PROJECT_WORKSPACE_PATH, PROJECT_BROWSER_PATH) or PROJECT_PATH.fullmatch(path):
            return self._projects(owner, path, query)
        if path == CODEX_LOGIN_PATH:
            if query:
                raise ValueError
            login = self.server.codex_login
            if self.command == "GET":
                return 200, login.public(owner)
            fields = self._json()
            action = fields.get("action")
            if fields.keys() == {"action", "confirm"} and action == "logout" and fields["confirm"] is True:
                return 202, login.logout(owner)
            if fields.keys() == {"action"} and action in ("start", "replace"):
                return 202, login.start(owner)
            identifier = fields.get("job")
            if (fields.keys() == {"action", "job"} and action == "cancel"
                    and isinstance(identifier, str) and re.fullmatch(IDENTIFIER, identifier)):
                return 202, login.cancel(owner, identifier)
            raise ValueError
        if path == CODEX_SETTINGS_PATH:
            configuration = self.server.codex_configuration
            if self.command == "GET" and query == {"diagnostics": "1"}:
                return 200, configuration.diagnostics()
            if query:
                raise ValueError
            if self.command == "GET":
                return 200, configuration.public()
            fields = self._json()
            status, result = configuration.execute(fields)
            if fields["action"] in ("save_executable", "save_defaults"):
                self.server.options.invalidate()
                if fields["action"] == "save_executable":
                    self.server.usage.invalidate()
            return status, result
        if path == USAGE_PATH:
            if self.command == "GET":
                if query and query != {"details": "1"}:
                    raise ValueError
                return 200, self.server.usage.public(details=bool(query), owner=owner)
            if query:
                raise ValueError
            fields = self._json()
            reference = fields.get("credit")
            if (fields.keys() != {"credit", "confirm"} or fields["confirm"] is not True
                    or not isinstance(reference, str) or re.fullmatch(r"[a-f0-9]{64}", reference) is None):
                raise ValueError
            return 200, self.server.usage.redeem(owner, reference)
        gateway = self.server.gateway
        store = gateway.store
        attachment = ATTACHMENT_PATH.fullmatch(path)
        if attachment:
            return self._attachment(owner, *attachment.groups(), query)
        if path == TRANSCRIPTION_PATH:
            return self._transcribe(query)
        if path == OPTIONS_PATH:
            if query == {"attachments": "1"}:
                return 200, self._attachment_options()
            if query.get("extensions") == "1" and not query.keys() - {"extensions", "refresh", "project"}:
                project = (store.projects.context(owner, query["project"], gateway.settings) if "project" in query else None)
                workspace = Path(project["workspace"]) if project else None
                return 200, {"skills": self.server.skills.public(refresh=query.get("refresh") == "1", workspace=workspace),
                             "goals": {"available": self.server.goals.available()}}
            if query and query != {"refresh": "1"}:
                raise ValueError
            return 200, self.server.options.public(refresh=bool(query))
        if path == "/api/conversations":
            if self.command == "GET":
                if query == {"oldest_unread": "1"}:
                    return 200, {"conversation": store.web.oldest_manually_unread(owner)}
                archived = query.get("archived", "false")
                if query.keys() - {"q", "cursor", "limit", "archived", "project", "pinned", "project_archived", "event_type",
                                   "specialist_id", "specialist_project_id", "has_specialist"} or any(
                    query.get(flag, "false") not in {"true", "false"} for flag in ("archived", "pinned", "project_archived", "has_specialist")
                ):
                    raise ValueError
                limit = _integer(query.get("limit", "50"), 1, MAX_CATALOG_PAGE)
                with store.lock:
                    catalog = store.web_catalog(owner, q=query.get("q", ""), cursor=query.get("cursor"), limit=limit,
                                                archived=archived == "true", project=query.get("project"),
                                                pinned=query.get("pinned") == "true", project_archived=query.get("project_archived") == "true",
                                                event_type=query.get("event_type"), specialist_id=query.get("specialist_id"),
                                                specialist_project_id=query.get("specialist_project_id"),
                                                has_specialist=query["has_specialist"] == "true" if "has_specialist" in query else None)
                    for conversation in catalog["conversations"]:
                        if (not conversation["archived"] and "execution_started_at" in conversation
                                and gateway.web_planning_questions(owner, conversation["id"])):
                            conversation["planning_question_pending"] = True
                if not catalog.get("participants") and not {"specialist_id", "has_specialist"}.intersection(query):
                    catalog.pop("participants", None)
                # O compositor pode oferecer a busca antes de terminar a descoberta dos pacotes.
                try:
                    if self.server.specialists.enabled():
                        catalog["specialists_enabled"] = True
                except SpecialistError:
                    # A consulta do catálogo apresenta a falha sem impedir a abertura de conversas.
                    pass
                return 200, {**catalog, "planning_available": gateway.web_planning_available()}
            if query:
                raise ValueError
            fields = self._json()
            nullable = {"project_id", "model", "reasoning_effort", "service_tier"}
            if fields.keys() - (nullable | {"title", "client_creation_id", "learning_mode"}) or any(
                not isinstance(value, str) and not (key in nullable and value is None) for key, value in fields.items()
            ):
                raise ValueError
            title = fields.pop("title", None)

            def create(resolve):
                with store.lock:
                    settings = gateway.settings
                    output = load_system(settings.root)
                    return store.web.create(owner, title,
                                            defaults=(settings.model, settings.effort, settings.service_tier),
                                            show_activity=output["show_comments"],
                                            reasoning_summary=output["model_reasoning_summary"],
                                            show_execution=output["show_execution"], resolve_options=resolve, **fields)

            return 201, {"conversation": self.server.options.resolve_for(create)}
        fork = FORK_PATH.fullmatch(path)
        if fork:
            if query:
                raise ValueError
            fields = self._json()
            if fields.keys() - {"title"} or not isinstance(fields.get("title"), str):
                raise ValueError
            repository = store.web
            # Serialize admission with submissions so a new turn cannot race the fork boundary.
            with store.lock:
                _gateway_id, source_thread, last_turn = repository.fork_source(owner, fork[1], fork[2])
                project = repository.conversation_project(owner, fork[1])
                params = {"threadId": source_thread, "lastTurnId": last_turn, "excludeTurns": True}
                if project is not None:
                    params.update(cwd=project["workspace"], approvalPolicy=gateway.settings.approval, sandbox=gateway.settings.sandbox)
                response = gateway._app_client().request("thread/fork", params)
                if project is not None:
                    gateway._check_web_thread_workspace(response, Path(project["workspace"]))
                forked = response.get("thread", response)
                thread_id = forked.get("id") if isinstance(forked, dict) else None
                if not isinstance(thread_id, str) or not thread_id or thread_id == source_thread:
                    raise WebConversationError("fork_unavailable", "O Codex não retornou a thread ramificada.")
                conversation = repository.create_fork(owner, fork[1], fork[2], thread_id, fields["title"],
                                                      files=self.server.attachment_files)
            return 201, {"conversation": conversation}
        resource = CONVERSATION_PATH.fullmatch(path)
        if resource:
            if query:
                raise ValueError
            fields = self._json()
            if self.command == "PATCH" and fields.keys() == {"read_state"}:
                read_state = fields["read_state"]
                if not isinstance(read_state, dict):
                    raise ValueError
                if read_state.keys() == {"unread"} and read_state["unread"] is True:
                    state = store.web.set_read_state(owner, resource[1])
                elif read_state.keys() == {"revision", "sequence"} and type(read_state["sequence"]) is int:
                    state = store.web.set_read_state(owner, resource[1], **read_state)
                else:
                    raise ValueError
                return 200, {"read_state": state}
            revision = fields.pop("revision", None)
            if type(revision) is not int or not 1 <= revision <= MAX_BROWSER_INTEGER:
                raise ValueError
            if self.command == "DELETE":
                if fields:
                    raise ValueError
                store.web_delete(owner, resource[1], revision=revision)
                self.server.lifecycle.wake.set()
                if getattr(gateway, "browser", None):
                    gateway.browser.revoke(conversation="web:" + resource[1])
                return 200, {"deleted": True}
            if (not fields or fields.keys() - {"title", "pinned", "model", "reasoning_effort", "service_tier",
                                                "show_activity", "reasoning_summary", "show_execution", "archived", "instructions"}
                    or "title" in fields and not isinstance(fields["title"], str)
                    or any(field in fields and type(fields[field]) is not bool
                           for field in ("pinned", "show_activity", "show_execution", "archived"))
                    or any(field in fields and fields[field] is not None and not isinstance(fields[field], str)
                           for field in ("model", "reasoning_effort", "service_tier"))):
                raise ValueError
            conversation = self.server.options.resolve_for(
                lambda resolve: store.web_update_preferences(owner, resource[1], revision=revision, resolve_options=resolve, **fields)
            )
            if "archived" in fields:
                self.server.lifecycle.wake.set()
                if fields["archived"] and getattr(gateway, "browser", None):
                    gateway.browser.revoke(conversation="web:" + resource[1])
            return 200, {"conversation": conversation}
        control = TURN_CONTROL_PATH.fullmatch(path)
        if control:
            if query:
                raise ValueError
            fields = self._json()
            action, field = (stop, "token") if control[2] == "stop" else (resume_queue, "revision")
            if fields.keys() != {field}:
                raise ValueError
            return 200, action(gateway, owner, control[1], fields[field])
        queued = QUEUE_ACTION_PATH.fullmatch(path)
        if queued:
            if query:
                raise ValueError
            fields = self._json()
            if fields.keys() != {"action", "revision"} or fields["action"] not in ("edit", "discard", "steer"):
                raise ValueError
            message = store.web.queue_action(owner, queued[1], queued[2], fields["action"], revision=fields["revision"],
                                             steering_available=gateway.web_steering_available)
            gateway._wake_worker("web:" + queued[1])
            return 200, {"message": message}
        planning_answer = PLANNING_ANSWER_PATH.fullmatch(path)
        if planning_answer:
            if query:
                raise ValueError
            fields = self._json()
            if fields.keys() != {"answers"} or not isinstance(fields["answers"], dict):
                raise ValueError
            return 200, gateway.answer_web_planning_questions(owner, *planning_answer.groups(), fields["answers"])
        reading = READ_PATH.fullmatch(path)
        if reading:
            if query or self._json():
                raise ValueError
            message = self.server.voice_replies.request(owner, reading[1], reading[2])
            return (202 if message["voice_state"] == "pending" else 200), {"message": message}
        resume = RESUME_PATH.fullmatch(path)
        if resume:
            if query:
                raise ValueError
            fields = self._json()
            if fields.keys() != {"resume_token"}:
                raise ValueError
            message = gateway.resume_web_turn(owner, resume[1], resume[2], fields["resume_token"])
            return 200, {"message": message}
        match = HISTORY_PATH.fullmatch(path)
        if not match:
            return 404, {"error": {"code": "not_found"}}
        conversation, message = match.groups()
        if message is None and query == {"goal": "1"}:
            if self.command == "GET":
                return 200, self.server.goals.public(owner, conversation)
            fields = self._json()
            result = self.server.options.resolve_for(
                lambda resolve: self.server.goals.submit(owner, conversation, fields, resolve_options=resolve)
            )
            return (202 if result.get("pending") else 200), result
        if self.command == "GET":
            export_activity = "export" in query
            if export_activity and query["export"] != "1":
                raise ValueError
            if message:
                if query.keys() == {"change"} and re.fullmatch(IDENTIFIER, query["change"]):
                    return 200, {"file": store.web.turn_file(owner, conversation, message, query["change"])}
                if query.keys() - {"activity_before", "export"} or (export_activity and "activity_before" not in query):
                    raise ValueError
                before = _integer(query["activity_before"], 1, MAX_BROWSER_INTEGER) if query else None
                if export_activity:
                    return 200, {"message": store.web.message(owner, conversation, message, activity_before=before,
                                                               export_activity=True)}
                return 200, {"message": store.web_message(owner, conversation, message, activity_before=before)}
            if query.keys() - {"after", "before", "limit", "export"} or {"after", "before"} <= query.keys():
                raise ValueError
            limit = _integer(query.get("limit", str(MAX_HISTORY_PAGE)), 1, MAX_HISTORY_PAGE)
            after = _integer(query["after"], 0, MAX_BROWSER_INTEGER) if "after" in query else None
            before = _integer(query["before"], 1, MAX_BROWSER_INTEGER) if "before" in query else None
            if export_activity:
                return 200, store.web.history(owner, conversation, after=after, before=before, limit=limit,
                                              export_activity=True)
            history = store.web_history(owner, conversation, after=after, before=before, limit=limit)
            browser = getattr(gateway, "browser", None)
            if browser and browser.configuration.path.is_file():
                from ..mcp.browser.configuration import BrowserError

                try:
                    history["browser"] = browser.user_state(owner, "web:" + conversation)
                except BrowserError:
                    history["browser"] = {"enabled": False}
            return 200, {**history, "planning_available": gateway.web_planning_available(),
                         "planning_questions": gateway.web_planning_questions(owner, conversation)}
        if query:
            raise ValueError
        fields = self._json()
        if "client_message_id" not in fields or fields.keys() - {"client_message_id", "text", "attachment_ids", "voice_note_ids", "reply_mode", "skill_ids", "block_reply", "planning",
                "specialist_id", "specialist_project_id", "work_id", "continue_from_message_id", "specialist_prompt", "voice_session"}:
            raise ValueError
        if type(fields.get("specialist_prompt", False)) is not bool or any(
                key in fields and not isinstance(fields[key], str)
                for key in ("specialist_id", "specialist_project_id", "continue_from_message_id")):
            raise ValueError
        if ("work_id" in fields or "specialist_project_id" in fields) and "specialist_id" not in fields:
            raise WebConversationError("invalid_specialist", "Informe o especialista para selecionar um trabalho.")
        if "block_reply" in fields and not isinstance(fields["block_reply"], dict):
            raise ValueError
        reply_mode = fields.get("reply_mode", "text")
        planning = fields.get("planning", False)
        if reply_mode not in REPLY_MODES or type(planning) is not bool:
            raise ValueError
        identifiers = fields.get("attachment_ids", [])
        voice_notes = fields.get("voice_note_ids", [])
        if not isinstance(identifiers, list) or not isinstance(voice_notes, list):
            raise WebConversationError("invalid_attachments", "Lista de anexos inválida.")
        policy = channel_files(gateway.settings, "web")
        text = fields.get("text", "")
        require_voice_session = None
        if "voice_session" in fields:
            if (reply_mode != "radio" or text != "" or len(voice_notes) != 1 or voice_notes != identifiers
                    or "block_reply" in fields):
                raise ValueError
            require_voice_session = self.server.voice_sessions.admission(owner, fields["voice_session"])
        skill_ids = fields.get("skill_ids")
        planning_available = not planning or gateway.web_planning_available()
        resolve_skills = self.server.skills.prepare(text, skill_ids)
        if resolve_skills is not None:
            project = store.web.conversation_project(owner, conversation)
            if project is not None:
                resolve_skills = self.server.skills.prepare(text, skill_ids, workspace=Path(project["workspace"]))
            resolve_skills.project = project
        receipt = self.server.options.resolve_for(
            lambda resolve: store.web_submit(owner, conversation, fields["client_message_id"], text,
                                             limit=gateway.settings.max_pending_items, resolve_options=resolve,
                                             attachment_ids=identifiers, voice_note_ids=voice_notes,
                                             require_voice_session=require_voice_session,
                                             reply_mode=reply_mode, skill_ids=skill_ids, resolve_skills=resolve_skills,
                                             attachment_batch_limit=policy.max_batch_attachment_bytes,
                                             attachment_count_limit=policy.max_inbound_count,
                                             suggest_title=self.server.titles is not None, block_reply=fields.get("block_reply"),
                                             planning=planning, planning_available=planning_available,
                                             specialist_id=fields.get("specialist_id"), work_id=fields.get("work_id"),
                                             specialist_project_id=fields.get("specialist_project_id"),
                                             continue_from_message_id=fields.get("continue_from_message_id"),
                                             specialist_prompt=fields.get("specialist_prompt", False),
                                             resolve_specialist=self._resolve_specialist)
        )
        gateway._wake_worker("web:" + conversation)
        if self.server.titles is not None:
            self.server.titles.wake.set()
        return 202, {"message": receipt}

    def _handle(self):
        from ..mcp.browser.configuration import BrowserError
        from ..mcp.browser.service import SETTINGS_PATH as BROWSER_SETTINGS_PATH, TOOL_PATH

        from ..mcp.memory.session import TOOL_PATH as MEMORY_TOOL_PATH
        from ..specialists.transport import TOOL_PATH as SPECIALIST_TOOL_PATH
        if self.path == SPECIALIST_TOOL_PATH:
            self._handle_session_tool(specialists=True)
            return
        if self.path in (TOOL_PATH, MEMORY_TOOL_PATH):
            self._handle_session_tool(memory=self.path == MEMORY_TOOL_PATH)
            return
        authorizations = self.headers.get_all("Authorization", [])
        principals = self.headers.get_all("X-Onmyoji-Principal", [])
        if (len(authorizations) != 1 or not hmac.compare_digest(authorizations[0].encode("latin-1"),
                                                               ("Bearer " + self.server.token).encode("ascii"))
                or len(principals) != 1 or not re.fullmatch(r"[a-f0-9]{64}", principals[0])):
            self._error(401, "unauthorized")
            return
        request_ids = self.headers.get_all("X-Onmyoji-Request-Id", [])
        if len(request_ids) == 1 and re.fullmatch(r"[a-f0-9]{24}", request_ids[0]):
            operation = conversation_operation(self.command, self.path)
            if operation:
                self.trace = (request_ids[0], operation, time.monotonic())
        if self.server.gateway.stop_event.is_set():
            self._error(503, "service_unavailable")
            return
        try:
            target = urlsplit(self.path)
            if (target.scheme or target.netloc or target.fragment or len(target.query) > MAX_QUERY
                    or re.search(r"%(?![0-9A-Fa-f]{2})", target.query)):
                raise ValueError
            task_path = TASK_PATH.fullmatch(target.path)
            if (not task_path and not self.server.conversations_enabled
                    and target.path not in ("/api/specialists/settings", "/api/specialists/browse",
                                            "/api/specialists/validate", "/api/specialists/refresh")
                    and target.path not in (USAGE_PATH, CODEX_SETTINGS_PATH, EXECUTION_SETTINGS_PATH, CODEX_LOGIN_PATH, BROWSER_SETTINGS_PATH, "/api/conversations/learning", MEMORY_SESSIONS_PATH)):
                self._error(404, "not_found")
                return
            allowed = None
            attachment = ATTACHMENT_PATH.fullmatch(target.path)
            specialist = SPECIALIST_PATH.fullmatch(target.path)
            if specialist:
                allowed = ("GET" if specialist[2] else "GET, POST" if specialist[1] == "settings" else
                           "POST" if specialist[1] in ("browse", "validate", "refresh") else "GET")
            elif attachment:
                allowed = "GET, DELETE" if attachment[2] else "GET, POST"
            elif (target.path in (PROJECT_WORKSPACE_PATH, PROJECT_BROWSER_PATH, TRANSCRIPTION_PATH) or FORK_PATH.fullmatch(target.path)
                  or QUEUE_ACTION_PATH.fullmatch(target.path) or RESUME_PATH.fullmatch(target.path)
                  or TURN_CONTROL_PATH.fullmatch(target.path)
                  or READ_PATH.fullmatch(target.path) or PLANNING_ANSWER_PATH.fullmatch(target.path)):
                allowed = "POST"
            elif target.path in ("/api/conversations", "/api/conversations/learning", MEMORY_SESSIONS_PATH, VOICE_SESSION_PATH,
                                  NOTIFICATIONS_PATH, PROJECTS_PATH, CODEX_SETTINGS_PATH, EXECUTION_SETTINGS_PATH, USAGE_PATH,
                                  CODEX_LOGIN_PATH) or (HISTORY_PATH.fullmatch(target.path) and target.path.endswith("/messages")):
                allowed = "GET, POST"
            elif target.path == OPTIONS_PATH:
                allowed = "GET"
            elif CONVERSATION_PATH.fullmatch(target.path):
                allowed = "PATCH, DELETE"
            elif PROJECT_PATH.fullmatch(target.path):
                allowed = "GET, PATCH, DELETE"
            elif HISTORY_PATH.fullmatch(target.path):
                allowed = "GET"
            if allowed is not None and self.command not in allowed.split(", "):
                self._reply(405, {"error": {"code": "method_not_allowed"}}, allow=allowed)
                return
            params = parse_qs(target.query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=10 if task_path or target.path == "/api/conversations" else 6, errors="strict")
            if any(len(values) != 1 for values in params.values()):
                raise ValueError
            query = {field: values[0] for field, values in params.items()}
            if task_path:
                if self.server.tasks is None:
                    raise TasksError("O serviço de Tarefas está indisponível.", "service_unavailable")
                status, result = dispatch_tasks(self.server.tasks, self, principals[0], target.path, query)
            else:
                status, result = self._dispatch(principals[0], target.path, query)
            if specialist and specialist[2] and isinstance(result, bytes):
                self._send_file(BytesIO(result), len(result), "image/png", "inline")
                return
            if isinstance(result, _AttachmentDownload):
                self._send_download(result)
                return
        except SpecialistError as error:
            status = {"revision_conflict": 409, "specialist_unavailable": 409, "not_found": 404}.get(error.code, 400)
            result = {"error": {"code": error.code, "message": str(error)}}
        except BrowserError as error:
            status, result = error.status, {"error": {"code": error.code}}
        except CodexCliConfigurationError as error:
            if error.code in {"revision_conflict", "discovery_required", "configuration_busy", "update_plan_expired"}:
                status = 409
            elif error.code == "update_job_missing":
                status = 404
            elif error.code in {"invalid_executable", "invalid_execution_preferences", "invalid_execution_permissions"}:
                status = 400
            else:
                status = 503
            result = {"error": {"code": error.code, "message": str(error)}}
        except TasksError as error:
            status = {"not_found": 404, "service_unavailable": 503, "dictation_unavailable": 503,
                      "conflict": 409, "revision_conflict": 409, "protected_folder": 409,
                      "validation_required": 409, "execution_blocked": 409}.get(error.code, 400)
            result = {"error": {"code": error.code, "message": str(error)}}
        except WebConversationError as error:
            if error.code in RESET_ERROR_STATUS:
                status, result = RESET_ERROR_STATUS[error.code], {"error": {"code": error.code, "message": str(error)}}
            elif error.code in LOGIN_ERROR_STATUS:
                status, result = LOGIN_ERROR_STATUS[error.code], {"error": {"code": error.code, "message": str(error)}}
            elif error.code in COMPOSER_ERROR_STATUS:
                status, result = COMPOSER_ERROR_STATUS[error.code], {"error": {"code": error.code, "message": str(error)}}
            else:
                status, result = ERROR_STATUS.get(error.code, 503), {"error": {"code": error.code}}
                if error.code == "revision_conflict":
                    result["project" if PROJECT_PATH.fullmatch(target.path) else "conversation"] = error.current
        except OverflowError:
            status, result = 413, {"error": {"code": "request_too_large"}}
        except (ValueError, RecursionError):
            status, result = 400, {"error": {"code": "invalid_request"}}
        except sqlite3.Error as error:
            database_code = getattr(error, "sqlite_errorcode", 0) & 0xff
            code = "database_busy" if database_code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} else "database_error"
            status, result = 503, {"error": {"code": code if self.trace is not None else "service_unavailable"}}
        except Exception:
            status, result = 503, {"error": {"code": "service_unavailable"}}
        self._reply(status, result)

    def _handle_session_tool(self, *, memory=False, specialists=False):
        from ..mcp.browser.configuration import BrowserError

        if self.command != "POST" or not self.server.gateway.settings.app_server_enabled:
            self._error(404, "not_found")
            return
        authorization = self.headers.get_all("Authorization", [])
        if len(authorization) != 1 or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", authorization[0]):
            self._error(401, "unauthorized")
            return
        try:
            fields = self._json()
            if specialists:
                result = self.server.delegations.dispatch(authorization[0][7:], fields)
                self._reply(200, result)
                return
            if fields.keys() != {"tool", "arguments"}:
                raise ValueError
            service = self.server.gateway.memory_sessions if memory else self.server.gateway.browser
            result = service.call(authorization[0][7:], fields["tool"], fields["arguments"])
        except PermissionError:
            self._error(403, "session_inactive")
        except BrowserError as error:
            self._error(error.status, error.code)
        except (ValueError, OverflowError, RecursionError):
            self._error(400, "invalid_request")
        except Exception:
            self._error(503, "specialists_unavailable" if specialists else "memory_unavailable" if memory else "browser_unavailable")
        else:
            self._reply(200, result)

    do_GET = _handle
    do_POST = _handle
    do_PATCH = _handle
    do_DELETE = _handle


class _ThreadLifecycleWorker:
    """Drena o journal Web após reinício e preserva tarefas sem resposta confirmada."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.repository = gateway.store.web
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="web-thread-lifecycle")
        self.next_cleanup = self.next_sweep = 0.0
        self.classify_before = time.time()
        self.classify_after = ""

    def start(self):
        self.thread.start()

    def close(self):
        self.closed.set()
        self.wake.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=2)

    def _stopping(self) -> bool:
        return self.closed.is_set() or self.gateway.stop_event.is_set()

    def _run(self):
        while not self._stopping():
            self.wake.clear()
            try:
                now = time.monotonic()
                if now >= self.next_cleanup:
                    self.next_cleanup = now + 5
                    sweep = now >= self.next_sweep
                    if sweep:
                        self.next_sweep = now + 300
                    settings = self.gateway.settings
                    self.repository.attachments.cleanup(WebAttachmentFiles(settings.root, settings.project), sweep_orphans=sweep)
                if self.classify_after is not None:
                    settings = self.gateway.settings
                    files = WebAttachmentFiles(settings.root, settings.project)
                    self.classify_after = self.repository.attachments.classify_older_audio(files, self.classify_before, self.classify_after)
                if self.gateway.settings.app_server_enabled and self._sync_one():
                    continue
            except (OSError, RuntimeError, sqlite3.Error):
                pass  # Uma falha na sessão mantém as operações no journal.
            self.wake.wait(1)

    def _sync_one(self) -> bool:
        task = self.repository.next_thread_operation()
        if task is None or self._stopping():
            return False
        operation, _, action, thread, shared = task
        if thread is None or shared:
            self.repository.finish_thread_operation(operation, missing_thread=thread if action == "unarchive" else None)
            return True
        try:
            client = self.gateway._app_client()
            if self._stopping():
                return False
            missing = apply_thread_lifecycle(client, action, thread, home=codex_home(self.gateway.settings.root))
        except (OSError, RuntimeError, ValueError):
            if not self._stopping():
                self.repository.finish_thread_operation(operation, retry=True)
            return True
        if not self._stopping():
            self.repository.finish_thread_operation(operation, missing_thread=thread if missing else None)
        return True


class WebConversationsServer:
    def __init__(self, gateway, *, conversations_enabled=True, maintenance_pending=False):
        self.root = gateway.settings.root.resolve()
        self.endpoint = self.root / ENDPOINT
        if self.endpoint.resolve() != self.endpoint:
            raise ValueError("Caminho de descoberta Web inválido.")
        self.server = _LocalServer(gateway, conversations_enabled)
        try:
            self.server.tasks = TasksService(self.server)
        except (OSError, ValueError, sqlite3.Error):
            self.server.tasks = None
            gateway._diagnostic("tasks.unavailable", reason="repository_unavailable")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name="web-conversations-http")
        self.maintain_conversations = conversations_enabled or maintenance_pending
        self.voice_replies = WebVoiceReplies(gateway) if conversations_enabled else None
        self.server.voice_replies = self.voice_replies
        self.lock = threading.Lock()
        self.closed = False

    @property
    def titles(self):
        return self.server.titles

    @property
    def notifications(self):
        return self.server.notifications

    def start(self):
        host, port = self.server.server_address
        browser = getattr(self.server.gateway, "browser", None)
        if browser is not None and self.server.gateway.settings.app_server_enabled:
            browser.port = port
        sessions = getattr(self.server.gateway, "memory_sessions", None)
        if sessions is not None:
            sessions.port = port
        self.thread.start()
        if self.server.tasks is not None:
            self.server.tasks.thread.start()
        write_instance_text(self.root, self.endpoint, json.dumps({"host": host, "port": port, "token": self.server.token,
            "max_attachment_bytes": channel_files(self.server.gateway.settings, "web").max_attachment_bytes}))
        if self.maintain_conversations:
            self.server.lifecycle.start()
        if self.server.titles is not None:
            self.server.titles.thread.start()
        if self.notifications is not None:
            self.notifications.thread.start()
        if self.voice_replies is not None:
            self.voice_replies.thread.start()

    def invalidate_options(self):
        """Invalida o catálogo e a franquia quando o Codex muda de conta."""
        self.server.invalidate_codex_state()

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
                self.server.codex_configuration.updates.close()
                self.server.codex_login.close()
                if self.thread.ident is not None:
                    self.server.shutdown()
                    self.thread.join(timeout=2)
                self.server.server_close()
                if self.server.tasks is not None:
                    self.server.tasks.close()
                if self.voice_replies is not None:
                    self.voice_replies.close()
                if self.server.titles is not None:
                    self.server.titles.close()
                if self.notifications is not None:
                    self.notifications.close()
                self.server.lifecycle.close()
                browser = getattr(self.server.gateway, "browser", None)
                if browser is not None:
                    browser.close()


def start_web_conversations(gateway):
    """Habilita as APIs locais do painel sem interromper os outros canais."""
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
            settings = {"enabled": False}
        if settings not in ({"enabled": True}, {"enabled": False}) or type(settings["enabled"]) is not bool:
            raise ValueError
        app_server = gateway.settings.app_server_enabled
        conversations = app_server and settings["enabled"]
        if settings["enabled"] and not app_server:
            gateway._diagnostic("web.unavailable", reason="app_server_disabled")

        admin = root / ADMIN_CONFIGURATION
        admin_panel = admin.is_file() and admin.resolve() == admin
        maintenance = not conversations and (gateway.store.web.attachments.maintenance_pending()
                                             or (app_server and gateway.store.web.thread_operations_pending()))
        browser_enabled = False
        if app_server and not (conversations or admin_panel) and (browser := getattr(gateway, "browser", None)):
            from ..mcp.browser.configuration import BrowserError

            try:
                browser_enabled = browser.configuration.load()["enabled"]
            except BrowserError:
                gateway._diagnostic("browser.unavailable", reason="invalid_configuration")
        memory_enabled = app_server and getattr(gateway, "learning", None) and gateway.store.learning.epoch()
        if conversations or admin_panel or browser_enabled or memory_enabled:
            server = WebConversationsServer(gateway, conversations_enabled=conversations, maintenance_pending=maintenance)
            server.start()
            return server
        if maintenance:
            worker = _ThreadLifecycleWorker(gateway)
            worker.start()
            return worker
        return None
    except (OSError, RuntimeError, ValueError):
        if server is not None:
            server.close()
        gateway._diagnostic("web.unavailable", reason="listener_failed")
        return None
