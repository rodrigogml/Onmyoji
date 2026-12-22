"""Respostas Web a perguntas que aguardam no turno de planejamento do Codex."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import secrets
import threading
from typing import Any

from ..codex_app_server import CodexServerRequestClosed
from .runtime_limits import TurnDeadline
from ..web_conversations.repository import WebConversationError


@dataclass
class _PlanningQuestionRequest:
    identifier: str
    questions: list[dict[str, Any]]
    deadline: TurnDeadline
    changed: threading.Event = field(default_factory=threading.Event)
    answers: dict[str, Any] | None = None
    closed: bool = False


def _questions(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= 3:
        raise ValueError("Perguntas de planejamento inválidas.")
    questions = []
    identifiers: set[str] = set()
    for question in value:
        if not isinstance(question, dict):
            raise ValueError("Pergunta de planejamento inválida.")
        identifier, header, title = (question.get(key) for key in ("id", "header", "question"))
        if (not isinstance(header, str) or not all(isinstance(text, str) and text.strip() for text in (identifier, title))
                or identifier in identifiers):
            raise ValueError("Identificação de pergunta de planejamento inválida.")
        options = question.get("options")
        if options is None:
            options = []
        if not isinstance(options, list) or any(
            not isinstance(option, dict) or not isinstance(option.get("label"), str)
            or not option["label"].strip() or not isinstance(option.get("description"), str)
            for option in options
        ):
            raise ValueError("Opções de planejamento inválidas.")
        identifiers.add(identifier)
        questions.append({
            "id": identifier, "header": header, "question": title,
            "isOther": question.get("isOther") is True,
            "isSecret": question.get("isSecret") is True,
            "options": [{"label": option["label"], "description": option["description"]} for option in options],
        })
    return questions


def _answers(questions: list[dict[str, Any]], answers: object) -> dict[str, dict[str, list[str]]]:
    error = WebConversationError("invalid_request", "Responda a cada pergunta de planejamento com uma opção válida ou texto livre quando permitido.")
    if not isinstance(answers, dict) or answers.keys() != {question["id"] for question in questions}:
        raise error
    result = {}
    for question in questions:
        identifier = question["id"]
        entry = answers[identifier]
        values = entry.get("answers") if isinstance(entry, dict) and entry.keys() == {"answers"} else None
        if not isinstance(values, list) or len(values) != 1 or not isinstance(value := values[0], str) or not value.strip():
            raise error
        labels = {option["label"] for option in question["options"]}
        if value in labels:
            result[identifier] = {"answers": [value]}
        elif (not labels or question["isOther"]) and len(value) <= 4000:
            result[identifier] = {"answers": [f"user_note: {value.strip()}"]}
        else:
            raise error
    return result


class WebPlanningQuestions:
    def _web_planning_turn_open(self, active: Any) -> bool:
        client = self.app_server
        return (
            not self.stop_event.is_set() and client is not None and client.running()
            and str(client.process_epoch) == active.process_epoch
            and self.app_turns.get(active.thread_id) is active
            and active.status == "inProgress" and not active.completed.is_set()
            and not active.suppressed and not active.cancel_requested and not active.user_cancelled
        )

    def _owned_web_planning_turn(self, owner: str, conversation: str) -> Any:
        repository = self.store.web
        gateway_id, generation = repository._owned(owner, conversation)[-2:]
        active = self.app_turns.get(repository._thread(gateway_id))
        if (active and getattr(active, "web_planning", False) and active.conversation_id == gateway_id
                and active.generation == generation and self._web_planning_turn_open(active)):
            return active
        return None

    def web_planning_questions(self, owner: str, conversation: str) -> dict[str, Any] | None:
        with self.store.lock, self.app_server_lock:
            active = self._owned_web_planning_turn(owner, conversation)
            pending = getattr(active, "web_question_requests", {})
            for request in pending.values():
                if not request.closed and request.answers is None and request.deadline.remaining() > 0:
                    return {"id": request.identifier, "questions": request.questions}
        return None

    def answer_web_planning_questions(self, owner: str, conversation: str, identifier: str, answers: object) -> dict[str, bool]:
        with self.store.lock, self.app_server_lock:
            active = self._owned_web_planning_turn(owner, conversation)
            pending = getattr(active, "web_question_requests", {})
            for request in pending.values():
                if (request.identifier == identifier and not request.closed and request.answers is None
                        and request.deadline.remaining() > 0):
                    request.answers = _answers(request.questions, answers)
                    request.changed.set()
                    return {"answered": True}
        raise WebConversationError("planning_question_stale", "As perguntas deste planejamento já foram resolvidas ou venceram.")

    def _request_web_planning_questions(self, active: Any, params: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
        if not getattr(active, "web_planning", False):
            raise RuntimeError("Perguntas indisponíveis neste turno Web.")
        request_id = event["request_id"]
        with self.app_server_lock:
            if active.deadline is None:
                active.deadline = TurnDeadline(self.settings.turn_timeout)
            request = _PlanningQuestionRequest(secrets.token_urlsafe(24), _questions(params.get("questions")), active.deadline)
            if request_id in getattr(active, "web_question_resolved", ()) or not self._web_planning_turn_open(active):
                raise CodexServerRequestClosed()
            if not hasattr(active, "web_question_requests"):
                active.web_question_requests = {}
            active.web_question_requests[request_id] = request
        try:
            while True:
                with self.app_server_lock:
                    if request.closed or not self._web_planning_turn_open(active):
                        raise CodexServerRequestClosed()
                    if request.answers is not None:
                        return {"answers": request.answers}
                    request.changed.clear()
                    remaining = request.deadline.remaining()
                    if remaining <= 0:
                        raise TimeoutError("O prazo para responder às perguntas de planejamento venceu.")
                request.changed.wait(min(0.2, remaining))
        finally:
            with self.app_server_lock:
                active.web_question_requests.pop(request_id, None)

    def _resolve_web_planning_questions(self, params: dict[str, Any], event: dict[str, Any] | None) -> None:
        request_id = params.get("requestId")
        thread = params.get("threadId")
        if not event or not isinstance(thread, str) or type(request_id) not in {int, str}:
            return
        with self.app_server_lock:
            active = self.app_turns.get(thread)
            if not getattr(active, "web_planning", False) or active.process_epoch != event.get("process_epoch"):
                return
            if not hasattr(active, "web_question_resolved"):
                # Notificações e solicitações RPC são distribuídas a filas diferentes.
                active.web_question_resolved = deque(maxlen=64)
            active.web_question_resolved.append(request_id)
            request = getattr(active, "web_question_requests", {}).get(request_id)
            if request:
                request.closed = True
                request.changed.set()
