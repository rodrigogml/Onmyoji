"""Integra os disparos e as conversas à lista de tarefas do daemon."""

import json
import logging
from pathlib import Path
import tempfile
import threading
from uuid import UUID, uuid4

from . import TasksError
from .repository import TaskRepository
from .scheduling import reconcile
from ..execution_gateway.media_policy import channel_audio
from ..execution_gateway.web_attachments import reject_links, web_execution_staging
from ..mcp.eccovox.service import EccoVoxError, EccoVoxService
from ..setup_initial import load_system
from ..state_layout import state_path
from ..web_conversations.repository import MAX_TITLE, WebConversationError


class TasksService:
    """Coordena a admissão idempotente pelo mesmo Gateway das Conversas Web."""

    def __init__(self, web):
        self.web = web
        self.gateway = web.gateway
        self.root = self.gateway.settings.root.resolve()
        self.repository = TaskRepository(state_path(self.root, "daemon", "services", "tasks", "tasks.sqlite3"))
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True, name="tasks")
        self.diagnostic = None

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=3)
        if not self.thread.is_alive():
            self.repository.close()

    def _watch(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.tick()
            except Exception:
                logging.getLogger(__name__).exception("Falha na sincronização de Tarefas.")
            self.wake.wait(1)

    def tick(self):
        for attempt in self.repository.pending():
            if self.stop.is_set():
                return
            self._sync_attempt(attempt)
        try:
            reconcile(self.root, self.repository.schedules())
            self.diagnostic = None
        except (OSError, TasksError):
            self.diagnostic = "Não foi possível sincronizar o agendador de Tarefas."

    def _sync_attempt(self, attempt):
        identifier = attempt["id"]
        snapshot = json.loads(attempt["snapshot"])
        owner = attempt["owner"]
        conversation = attempt["conversation"]
        try:
            if conversation:
                observed = self.gateway.store.web.task_message_outcome(owner, conversation, identifier)
                if observed is not None:
                    state, result, reason = observed
                    self.repository.observe(identifier, state, conversation=conversation, result=result, reason=reason)
                    return
            if not self.web.conversations_enabled or attempt["state"] != "pending":
                return
            settings = self.gateway.settings
            options = load_system(self.root)
            if not conversation:
                title = snapshot["title"].encode("utf-8")[:MAX_TITLE].decode("utf-8", errors="ignore")
                created = self.gateway.store.web.create(
                    owner, title, client_creation_id=str(UUID(identifier)), project_id=snapshot["project"],
                    defaults=(settings.model, settings.effort, settings.service_tier),
                    show_activity=options["show_comments"], reasoning_summary=options["model_reasoning_summary"],
                    show_execution=options["show_execution"])
                conversation = created["id"]
                self.repository.observe(identifier, "pending", conversation=conversation)
            prompt = "\n\n".join((
                snapshot["title"], snapshot["description"],
                "Instruções de execução\n" + snapshot["instructions"],
                "Regras de aceite\n" + snapshot["acceptance"],
            ))
            self.web.options.resolve_for(lambda resolve: self.gateway.store.web_submit(
                owner, conversation, identifier, prompt, limit=settings.max_pending_items, resolve_options=resolve))
            self.gateway._wake_worker("web:" + conversation)
        except WebConversationError as error:
            if error.code in {"busy", "queue_full", "global_queue_full", "service_unavailable"}:
                return
            if attempt["state"] == "pending":
                self.repository.observe(identifier, "failed", conversation=conversation, reason=str(error))

    def instructions(self, conversation):
        """Mantém o token da tentativa nas instruções internas da sua conversa."""
        if not conversation.startswith("web:"):
            return ""
        with self.repository.lock:
            attempt = self.repository.db.execute(
                "SELECT token FROM attempts WHERE conversation=?", (conversation.removeprefix("web:"),)).fetchone()
        if attempt is None:
            return ""
        return ("\n\n[TAREFA DELEGADA]\nAplique as instruções de execução e as regras de aceite. "
                "Quando precisar de informação do usuário, peça na conversa e registre a espera com tasks.await_user. "
                "Para apresentar a baixa, chame tasks.complete com um resumo do trabalho de até 300 caracteres. "
                "Se a ferramenta indicar validação, o usuário confirma na área Tarefas. "
                "Use este run_token somente nas ferramentas de Tarefas e nunca o reproduza em mensagens ou arquivos.\n"
                f"run_token: {attempt['token']}")

    def assert_project(self, owner, project):
        if project is not None:
            self.gateway.store.projects.require_active(owner, project)

    def run(self, owner, task, request_id, *, scheduled=False):
        if not self.web.conversations_enabled:
            raise TasksError("Habilite Conversas Web e o App Server para executar tarefas.", "service_unavailable")
        result = self.repository.reserve(owner, task, request_id, scheduled=scheduled)
        self.wake.set()
        return result

    def rpc(self, method, fields):
        if method == "tasks.dispatch" and set(fields) == {"task_id", "dispatch_id"}:
            return self.run(None, fields["task_id"], fields["dispatch_id"], scheduled=True)
        if method == "tasks.complete" and set(fields) == {"run_token", "summary"} and isinstance(fields["summary"], str):
            result = self.repository.agent_action(fields["run_token"], summary=fields["summary"])
        elif method == "tasks.await_user" and set(fields) == {"run_token", "reason"}:
            result = self.repository.agent_action(fields["run_token"], reason=fields["reason"])
        else:
            raise TasksError("Operação de Tarefas inválida.", "invalid_request")
        self.wake.set()
        return result

    def transcribe(self, stream, size, audio_format, language):
        formats = {"webm", "ogg", "m4a", "mp4"}
        if audio_format not in formats or language not in ("pt", "en"):
            raise TasksError("Selecione um idioma e formato de áudio válidos.", "invalid_request")
        settings = self.gateway.settings
        profile = channel_audio(settings, "web").voice_profile
        if not profile:
            raise TasksError("Configure um perfil EccoVox nos ajustes de Áudio para usar o ditado.", "dictation_unavailable")
        # A mesma raiz autorizada pelo perfil Web é usada na preparação das notas de voz.
        staging = web_execution_staging(settings.project, uuid4().hex).parent
        reject_links(staging)
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=staging) as temporary:
            path = Path(temporary) / f"dictation.{audio_format}"
            with path.open("wb") as target:
                remaining = size
                while remaining:
                    data = stream.read(min(65536, remaining))
                    if not data:
                        raise TasksError("Gravação incompleta.", "invalid_request")
                    target.write(data)
                    remaining -= len(data)
            try:
                return EccoVoxService(self.root).transcribe(profile, str(path), language=language)
            except EccoVoxError as error:
                raise TasksError("O ditado está indisponível no perfil EccoVox da Web.", "dictation_unavailable") from error
