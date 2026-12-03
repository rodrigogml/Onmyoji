"""Controles autenticados para a meta nativa de uma conversa Web."""
from __future__ import annotations

from hashlib import sha256
import json
import re
import threading
import time

from ..codex_app_server import CodexProtocolError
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


def public_goal(value):
    """Projeta a resposta nativa sem expor a identidade interna da thread."""
    if not isinstance(value, dict):
        return None
    objective, status = value.get("objective"), value.get("status")
    if not isinstance(objective, str) or not isinstance(status, str) or status not in GOAL_STATES:
        return None
    goal = {"objective": objective[:MAX_OBJECTIVE], "status": status, "revision": goal_revision(value)}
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
            thread = store.web._thread(row[-2])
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
        with store.lock:
            current = store.web._owned(owner, conversation)
            if current[-2:] != row[-2:] or store.web._thread(row[-2]) != thread:
                return {**result, "available": False}
            result["goal"] = public_goal(goal)
        return result

    def submit(self, owner, conversation, fields, *, resolve_options):
        action = fields.get("action")
        if not isinstance(action, str) or action not in GOAL_ACTIONS or fields.keys() - {
            "action", "objective", "expected_revision", "confirm",
        }:
            raise WebConversationError("invalid_request", "Comando de meta inválido.")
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
        result = gateway.web_goal_admit(
            owner, conversation, "start" if action == "set" else action, objective, expected, confirm,
            resolve_options=resolve_options,
        )
        if "goal" in result:
            result["goal"] = public_goal(result["goal"])
        return {"available": True, **result}
