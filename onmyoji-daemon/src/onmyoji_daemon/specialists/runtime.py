"""Autoriza as ferramentas MCP no turno Web e correlaciona eventos das sessões privadas."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import secrets
import threading
from typing import Any

from .contracts import get_specialist, list_specialists, prepare_call
from .manifest import SpecialistError
from .transport import configuration, SERVER_NAME, TOOLS


def failure(error):
    data = {"code": error.code, "message": str(error)}
    for key in ("field", "rule"):
        if value := getattr(error, key, None):
            data[key] = value
    return {"error": data}


@dataclass
class Participant:
    active: Any
    identity: dict | None
    ancestors: tuple = ()
    delegation: str = ""
    depth: int = 0
    thread: str = ""
    turn: str = ""
    previous_turn: str = ""
    final: str = ""
    status: str = ""
    completed: threading.Event = field(default_factory=threading.Event)
    serial: threading.Lock = field(default_factory=threading.Lock)
    jobs: dict = field(default_factory=dict)

    @property
    def path(self):
        if not self.identity:
            return self.ancestors
        return self.ancestors + ((self.identity.get("specialist_project_id", "global"), self.identity["specialist_id"]),)


class SpecialistRuntime:
    """As capacidades permanecem no servidor local. O modelo nunca escolhe a conta, conversa ou cadeia."""

    def __init__(self, gateway, catalog):
        self.gateway = gateway
        self.catalog = catalog
        self.port = None
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.public = {}
        self.children = {}
        self.by_conversation = {}

    def configure_public(self, params, previous=None):
        with self.lock:
            existing = self.public.get(previous)
            token = (existing[SERVER_NAME]["env"]["ONMYOJI_SPECIALISTS_TOKEN"]
                     if existing else secrets.token_urlsafe(32))
        params["config"].setdefault("mcp_servers", {})[SERVER_NAME] = configuration(
            self.gateway.settings.root, self.port, token)

    def known_thread(self, thread):
        with self.lock:
            return thread in self.public

    def bind_public(self, conversation, thread, params):
        servers = params["config"].get("mcp_servers", {})
        with self.lock:
            self.public.pop(self.by_conversation.pop(conversation, None), None)
            if SERVER_NAME in servers:
                self.by_conversation[conversation] = thread
                self.public[thread] = servers

    def _participant(self, token):
        gateway = self.gateway
        with gateway.app_server_lock, self.lock:
            for active in gateway.app_turns.values():
                servers = self.public.get(active.thread_id)
                if servers and secrets.compare_digest(servers[SERVER_NAME]["env"]["ONMYOJI_SPECIALISTS_TOKEN"], token):
                    if not hasattr(active, "specialist_sender"):
                        active.specialist_sender = Participant(active, active.web_context.get("specialist"))
                    return active.specialist_sender
            for cap, child in self.children.values():
                if secrets.compare_digest(cap, token) and not child.completed.is_set() and child.turn:
                    return child
        raise PermissionError

    def check(self, sender):
        gateway, active = self.gateway, sender.active
        project = active.web_context.get("web_project")
        with gateway.database_lock, gateway.app_server_lock:
            if (gateway.stop_event.is_set() or active.origin != "web" or active.source_trust != "WEB_OPERATOR"
                    or not active.turn_id or active.cancel_requested or active.suppressed or active.completed.is_set()
                    or sender.completed.is_set()
                    or gateway.app_turns.get(active.thread_id) is not active
                    or active.process_epoch != getattr(gateway.app_server, "process_epoch", "legacy")):
                raise PermissionError
            row = gateway.database.execute("""SELECT w.project_id FROM web_conversations w
                JOIN conversations c ON c.chat_id=w.gateway_id
                JOIN execution_turns e ON e.conversation_id=c.chat_id AND e.generation=c.generation
                LEFT JOIN web_projects p ON p.id=w.project_id AND p.owner=w.owner
                WHERE w.gateway_id=? AND c.generation=? AND e.execution_id=? AND e.state='active'
                AND w.archived=0 AND (w.project_id IS NULL OR p.archived=0) AND e.user_cancelled=0""",
                (active.conversation_id, active.generation, active.execution_id)).fetchone()
            if row != ((project or {}).get("id"),):
                raise PermissionError
        if not self.catalog.enabled():
            raise SpecialistError("specialists_disabled", "O catálogo de especialistas está desativado.")
        return project

    def dispatch(self, token, body):
        """Uma chamada longa usa consultas curtas e idempotentes. Não reserva outra vaga de conversa."""
        sender = self._participant(token)
        identifier = body.get("request_id")
        if not isinstance(identifier, str) or not re.fullmatch("[0-9a-f]{64}", identifier):
            raise ValueError
        try:
            project = self.check(sender)
            if body.keys() == {"request_id"}:
                with self.lock:
                    if identifier not in sender.jobs:
                        raise PermissionError
                    response = sender.jobs[identifier]
                    if response is not None:
                        del sender.jobs[identifier]
                return {"pending": True} if response is None else {"response": response}
            name, args = body.get("tool"), body.get("arguments")
            if (body.keys() != {"tool", "arguments", "request_id"} or not isinstance(name, str) or name not in TOOLS
                    or not isinstance(args, dict) or args.keys() != TOOLS[name][1].keys()
                    or any(not isinstance(v, str) or not v for k, v in args.items() if k != "inputs")):
                raise SpecialistError("invalid_request", "Informe os campos exatos da ferramenta.")
            if project:
                self.gateway._web_run_workspace(project)
            if name == "list_specialists":
                return {"response": list_specialists(self.catalog, project)}
            if name == "get_specialist":
                return {"response": get_specialist(self.catalog, project=project, **args)}
            if sender.active.web_planning:
                raise SpecialistError("planning_only", "No modo Planejamento, consulte o catálogo sem executar trabalhos.")
            with self.lock:
                if identifier not in sender.jobs:
                    if len(sender.jobs) >= 16:
                        raise SpecialistError("busy", "Aguarde os trabalhos solicitados.")
                    sender.jobs[identifier] = None
                    threading.Thread(target=self._invoke, args=(sender, identifier, args), daemon=True,
                                     name="specialist-delegation").start()
            return {"pending": True}
        except SpecialistError as exc:
            return {"response": failure(exc)}

    def _invoke(self, sender, identifier, args):
        from .session import DelegatedSession

        try:
            with sender.serial:
                project = self.check(sender)
                call_id = sha256((sender.active.execution_id + sender.delegation + identifier).encode()).hexdigest()
                session = DelegatedSession(self, sender, call_id, args)
                result = session.previous_result()
                if result is None:
                    prepared = prepare_call(self.catalog, project=project, **args)
                    result = session.execute(prepared)
        except SpecialistError as error:
            result = failure(error)
        except PermissionError:
            result = failure(SpecialistError("turn_cancelled", "O pedido foi interrompido."))
        except Exception as error:
            self.gateway._diagnostic("specialist.unavailable", reason=type(error).__name__)
            result = failure(SpecialistError("specialist_unavailable", "Verifique o estado do trabalho antes de retomá-lo."))
        with self.lock:
            sender.jobs[identifier] = result
            self.changed.notify_all()

    def drain(self, active):
        """O executor público aguarda a interrupção dos descendentes fora do leitor de eventos."""
        sender = active.specialist_sender
        with self.changed:
            sender.completed.set()
            finished = self.changed.wait_for(
                lambda: all(value is not None for value in sender.jobs.values())
                and not any(child.active is active for _, child in self.children.values()),
                timeout=self.gateway.settings.interrupt_grace_seconds + 1)
        if not finished:
            self.gateway._diagnostic("specialist.stop_unconfirmed", execution_id=active.execution_id)

    def event(self, method, params, event):
        """Coleta só a resposta final privada. O log comum continua recebendo os itens de ferramentas."""
        thread = params.get("threadId")
        if not isinstance(thread, str):
            return False
        with self.lock:
            match = self.children.get(thread)
        if not match:
            return False
        child = match[1]
        if (event or {}).get("process_epoch", child.active.process_epoch) != child.active.process_epoch:
            return True
        if method not in ("turn/started", "turn/completed", "item/started", "item/completed"):
            return True
        turn = params.get("turn") or {}
        turn_id = params.get("turnId") or turn.get("id")
        # Ao retomar uma thread, estatísticas e notificações do turno anterior podem chegar atrasadas.
        if (not turn_id or turn_id == child.previous_turn or child.completed.is_set()
                or child.turn and child.turn != turn_id):
            return True
        if method == "turn/started":
            child.turn = turn_id
        item = params.get("item")
        if method == "turn/completed":
            child.status = turn.get("status", "failed")
            child.final = self.gateway._visible_final_item(turn).get("text") or child.final
            child.completed.set()
        elif method in ("item/started", "item/completed") and isinstance(item, dict):
            if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                if method == "item/completed":
                    child.final = item.get("text", "")
            elif item.get("type") not in ("agentMessage", "reasoning"):
                self.gateway._record_web_activity(child.active, item, started=method == "item/started")
        return True
