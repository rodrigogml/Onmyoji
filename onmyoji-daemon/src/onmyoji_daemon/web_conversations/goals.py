"""Controles autenticados para a meta nativa de uma conversa Web."""
from __future__ import annotations

from hashlib import sha256
import json
import re
import threading
import time

from ..codex_app_server import CodexProtocolError
from ..specialists import SpecialistError
from .repository import WebConversationError


GOAL_ACTIONS = frozenset({"set", "edit", "pause", "resume", "clear"})
GOAL_STATES = frozenset({"active", "paused", "blocked", "usageLimited", "budgetLimited", "complete"})
MAX_OBJECTIVE = 4000
MAX_PUBLIC_INTEGER = 2**53 - 1
_REVISION = re.compile(r"[a-f0-9]{64}")


def goal_revision(value):
    """Distingue mudanças de objetivo e estado das atualizações de consumo."""
    if value is None:
        return None
    identity = [value.get(key) for key in ("threadId", "createdAt", "objective", "status", "tokenBudget")]
    return sha256(json.dumps(identity, separators=(",", ":")).encode("ascii")).hexdigest()


def goal_binding(web, gateway_id, generation):
    """A meta pode continuar em outra thread enquanto o chat atende um participante diferente."""
    row = web.db.execute("SELECT goal_owner FROM web_specialist_sessions WHERE gateway_id=?",
                         (gateway_id,)).fetchone()
    if row and row[0]:
        binding = json.loads(row[0])
        if binding["generation"] == generation:
            return binding
    return None


def save_goal_binding(web, gateway_id, binding):
    """Atualiza somente o vínculo da meta, preservando a fronteira de isolamento do chat."""
    web.db.execute("""INSERT INTO web_specialist_sessions(gateway_id,goal_owner) VALUES (?,?)
        ON CONFLICT(gateway_id) DO UPDATE SET goal_owner=excluded.goal_owner""",
        (gateway_id, json.dumps(binding) if binding else None))


def public_goal(value, specialist=None):
    """Projeta a resposta nativa sem expor a identidade interna da thread."""
    if not isinstance(value, dict):
        return None
    objective, status = value.get("objective"), value.get("status")
    if not isinstance(objective, str) or not isinstance(status, str) or status not in GOAL_STATES:
        return None
    goal = {"objective": objective[:MAX_OBJECTIVE], "status": status, "revision": goal_revision(value)}
    if specialist:
        goal["specialist"] = {key: specialist[key] for key in
                              ("specialist_id", "specialist_project_id", "work_id", "name", "version", "revision")
                              if key in specialist}
    for source, target in (("tokensUsed", "tokens_used"), ("tokenBudget", "token_budget"),
                           ("timeUsedSeconds", "time_used_seconds"), ("updatedAt", "updated_at")):
        number = value.get(source)
        if type(number) is int and 0 <= number <= MAX_PUBLIC_INTEGER:
            goal[target] = number
    return goal


class WebConversationGoals:
    """Lê a thread vinculada e encaminha mutações explícitas pelo Gateway."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.capability_cache = None

    def invalidate(self):
        with self.lock:
            self.capability_cache = None

    def available(self):
        gateway = self.gateway
        if not gateway.settings.app_server_enabled or gateway.stop_event.is_set():
            return False
        try:
            client = gateway._app_client()
            epoch = getattr(client, "process_epoch", None)
            with self.lock:
                cache = self.capability_cache
            if cache is not None and cache[:2] == (client, epoch) and time.monotonic() < cache[2]:
                return cache[3]
            cursor = None
            available = False
            for _ in range(6):
                params = {"limit": 100}
                if cursor:
                    params["cursor"] = cursor
                result = client.request("experimentalFeature/list", params, timeout=3)
                features = result.get("data") if isinstance(result, dict) else None
                if not isinstance(features, list):
                    break
                feature = next((item for item in features if isinstance(item, dict) and item.get("name") == "goals"), None)
                if feature is not None:
                    available = feature.get("enabled") is True
                    break
                cursor = result.get("nextCursor")
                if not isinstance(cursor, str) or not cursor:
                    break
            with self.lock:
                if epoch == getattr(client, "process_epoch", None):
                    self.capability_cache = (client, epoch, time.monotonic() + (30 if available else 5), available)
            return available
        except (OSError, CodexProtocolError, ValueError):
            return False

    def public(self, owner, conversation):
        gateway = self.gateway
        store = gateway.store
        with store.lock:
            row = store.web._owned(owner, conversation)
            binding = goal_binding(store.web, *row[-2:])
            thread = binding["thread"] if binding else store.web._thread(row[-2])
        result = {"available": self.available(), "goal": None, "pending": gateway.web_goal_pending(conversation)}
        if error := gateway.web_goal_error(conversation):
            result["error"] = error
        if not thread or not result["available"]:
            return result
        try:
            value = gateway._app_client().request("thread/goal/get", {"threadId": thread}, timeout=3)
        except (OSError, CodexProtocolError, ValueError):
            result["available"] = False
            return result
        if not isinstance(value, dict) or "goal" not in value:
            return {**result, "available": False}
        goal = value["goal"]
        if goal is not None and (not isinstance(goal, dict) or goal.get("threadId") != thread):
            return {**result, "available": False}
        if goal is None and binding and binding.get("replaces") and not result["pending"]:
            # Queda durante a recriação. A thread candidata confirmou que não iniciou a nova meta.
            with store.web._write():
                current = store.web._owned(owner, conversation)
                if binding != goal_binding(store.web, *current[-2:]) or gateway.web_goal_pending(conversation):
                    return {**result, "available": False}
                save_goal_binding(store.web, current[-2], binding["replaces"])
            return self.public(owner, conversation)
        with store.lock:
            current = store.web._owned(owner, conversation)
            latest = goal_binding(store.web, *current[-2:])
            if (current[-2:] != row[-2:] or binding != latest
                    or not binding and store.web._thread(row[-2]) != thread):
                return {**result, "available": False}
            result["goal"] = public_goal(goal, binding and binding.get("specialist"))
            if goal and binding and binding.get("syncing") and not result["pending"]:
                result["error"] = {"code": "goal_specialist_changed",
                                   "message": "A sincronização da meta ficou sem confirmação. Recrie a meta para continuar."}
        return result

    def submit(self, owner, conversation, fields, *, resolve_options):
        action = fields.get("action")
        if not isinstance(action, str) or action not in GOAL_ACTIONS or fields.keys() - {
            "action", "objective", "expected_revision", "confirm", "specialist_id", "specialist_project_id", "work_id",
        }:
            raise WebConversationError("invalid_request", "Comando de meta inválido.")
        selection = None
        if fields.keys() & {"specialist_id", "specialist_project_id", "work_id"}:
            specialist_id, work_id = fields.get("specialist_id"), fields.get("work_id")
            if (action != "set" or not isinstance(specialist_id, str) or not specialist_id.strip()
                    or work_id is not None and (not isinstance(work_id, str) or not work_id.strip())):
                raise WebConversationError("invalid_request", "Ao definir a meta, informe o especialista e, se quiser, o trabalho.")
            selection = {"specialist_id": specialist_id, "work_id": work_id}
            if "specialist_project_id" in fields:
                if not isinstance(fields["specialist_project_id"], str) or not fields["specialist_project_id"]:
                    raise WebConversationError("invalid_request", "Origem de especialista inválida.")
                selection["specialist_project_id"] = fields["specialist_project_id"]
        objective = fields.get("objective")
        if action in ("set", "edit"):
            if not isinstance(objective, str):
                raise WebConversationError("invalid_request", "Informe o objetivo da meta.")
            objective = objective.strip()
            if not 1 <= len(objective) <= MAX_OBJECTIVE or any(not char.isprintable() and char not in "\n\r\t" for char in objective):
                raise WebConversationError("invalid_request", "O objetivo deve ter entre 1 e 4.000 caracteres de texto.")
        elif "objective" in fields:
            raise WebConversationError("invalid_request", "Esta ação não aceita um objetivo.")
        expected = fields.get("expected_revision")
        if "expected_revision" in fields and (not isinstance(expected, str) or _REVISION.fullmatch(expected) is None):
            raise WebConversationError("invalid_request", "Versão da meta inválida.")
        confirm = fields.get("confirm", False)
        if type(confirm) is not bool or (action == "clear" and not confirm):
            raise WebConversationError("goal_confirmation_required", "Confirme a remoção da meta.")
        gateway = self.gateway
        with gateway.store.lock:
            gateway.store.web._owned(owner, conversation)
        if not self.available():
            raise WebConversationError("goal_unavailable", "O executável atual não oferece metas.")
        project = gateway.store.web.conversation_project(owner, conversation) if "specialist_project_id" in fields else None
        try:
            specialist = gateway._resolve_web_specialist(selection, project).metadata() if selection else None
        except SpecialistError as error:
            raise WebConversationError("specialist_unavailable", str(error)) from error
        result = gateway.web_goal_admit(
            owner, conversation, "start" if action == "set" else action, objective, expected, confirm,
            resolve_options=resolve_options, **({"specialist": specialist} if specialist else {}),
            **({"expected_project": project} if project else {}),
        )
        if "goal" in result:
            result["goal"] = public_goal(result["goal"], result.pop("specialist", None))
        return {"available": True, **result}
