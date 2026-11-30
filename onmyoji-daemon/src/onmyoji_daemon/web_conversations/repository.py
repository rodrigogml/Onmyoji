"""Catálogo e histórico público de conversas Web no SQLite do Gateway."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..telegram_persistence import GatewayStore


MAX_TITLE = 100
MAX_TEXT = 16_000
MAX_REPLY = 64_000
MAX_PAGE = 100
MAX_HISTORY_BYTES = 512 * 1024
MAX_CURSOR = 2**63 - 1
PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
PRINCIPAL = re.compile(r"[a-f0-9]{64}")
PUBLIC_FAILURES = frozenset({"cancelled", "empty_result", "input_not_sent", "outcome_unknown", "turn_failed", "turn_interrupted"})


class WebConversationError(RuntimeError):
    """Erro público do catálogo Web com código estável e mensagem sanitizada."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def migrate_web_conversations(database: sqlite3.Connection) -> None:
    """Adiciona a projeção Web dentro da transação de migração do Gateway."""
    database.execute("""CREATE TABLE IF NOT EXISTS web_conversations(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, gateway_id TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        FOREIGN KEY(gateway_id) REFERENCES conversations(chat_id)
    )""")
    database.execute("""CREATE INDEX IF NOT EXISTS web_conversations_owner
        ON web_conversations(owner,updated_at DESC,id DESC)""")
    database.execute("""CREATE INDEX IF NOT EXISTS web_inbox_execution
        ON inbox_items(execution_id) WHERE origin='web' AND execution_id IS NOT NULL""")
    database.execute("""CREATE TABLE IF NOT EXISTS web_messages(
        conversation_id TEXT NOT NULL, sequence INTEGER NOT NULL, id TEXT NOT NULL UNIQUE,
        inbox_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','assistant')),
        client_message_id TEXT, payload_hash TEXT, text TEXT NOT NULL,
        state TEXT NOT NULL, failure_code TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        PRIMARY KEY(conversation_id,sequence), UNIQUE(conversation_id,client_message_id), UNIQUE(inbox_id,role),
        CHECK((role='user' AND client_message_id IS NOT NULL AND payload_hash IS NOT NULL)
           OR (role='assistant' AND client_message_id IS NULL AND payload_hash IS NULL)),
        FOREIGN KEY(conversation_id) REFERENCES web_conversations(id), FOREIGN KEY(inbox_id) REFERENCES inbox_items(id)
    )""")


_MESSAGE_COLUMNS = """m.id,m.sequence,m.role,m.text,m.state,m.failure_code,m.client_message_id,
    m.created_at,m.updated_at,i.state,e.state,e.result,e.completed_at,e.user_cancelled,reply.id"""
_MESSAGE_FROM = """FROM web_messages m
    JOIN inbox_items i ON i.id=m.inbox_id
    LEFT JOIN execution_turns e ON e.execution_id=i.execution_id
    LEFT JOIN web_messages reply ON m.role='assistant' AND reply.inbox_id=m.inbox_id AND reply.role='user'"""


def _validate_owner(owner: str) -> None:
    if not isinstance(owner, str) or PRINCIPAL.fullmatch(owner) is None:
        raise WebConversationError("invalid_request", "Identidade Web inválida.")


def _validate_id(identifier: str) -> None:
    if not isinstance(identifier, str) or PUBLIC_ID.fullmatch(identifier) is None:
        raise WebConversationError("invalid_request", "Identificador Web inválido.")


def _validate_page(after: int, limit: int) -> None:
    if type(after) is not int or not 0 <= after <= MAX_CURSOR or type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise WebConversationError("invalid_request", "Cursor ou limite de leitura inválido.")


def _validate_text(value: str, maximum: int, label: str) -> bytes:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\0" in value:
        raise WebConversationError("invalid_request", f"{label} deve conter de 1 a {maximum} caracteres válidos.")
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise WebConversationError("invalid_request", f"{label} contém caracteres inválidos.") from error


def _failure(result: str | None) -> str:
    if result in {"cancelled", "owner_discarded"}:
        return "cancelled"
    if result in {"not_started", "not_sent", "rejected"}:
        return "input_not_sent"
    return "turn_interrupted" if result == "interrupted" else "turn_failed"


def _public_message(row: tuple[Any, ...]) -> dict[str, Any]:
    identifier, sequence, role, text, state, failure, client_id, created, updated, input_state, execution_state, result, completed, cancelled, reply_id = row
    if state not in {"completed", "failed"}:
        if cancelled or input_state in {"failed", "cancelled"}:
            state, failure = "failed", "cancelled" if cancelled or input_state == "cancelled" else _failure(result)
        elif input_state in {"uncertain", "uncertain_legacy"} or execution_state in {"uncertain", "reconciling"}:
            state, failure = "uncertain", "outcome_unknown"
        elif execution_state == "terminal" and result != "completed":
            state, failure = "failed", _failure(result)
        elif input_state in {"running", "accepted", "done"}:
            state, failure = "running", None
        elif input_state == "pending":
            state, failure = "pending", None
    response = {"id": identifier, "sequence": sequence, "role": role, "text": text, "state": state,
                "created_at": created, "updated_at": max(updated, completed or 0)}
    if client_id is not None:
        response["client_message_id"] = client_id
    if failure:
        response["failure_code"] = failure
    if reply_id is not None:
        response["in_reply_to"] = reply_id
    return response


class WebConversationRepository:
    """Mantém identidade pública e histórico sobre o ledger de execução compartilhado.

    Somente o catálogo verifica o dono. A thread, a época do processo e os
    IDs da inbox não saem nas respostas públicas.
    """

    def __init__(self, store: GatewayStore):
        self.store, self.db = store, store.db

    @contextmanager
    def _write(self):
        with self.store.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            yield

    @staticmethod
    def _conversation(row: tuple[Any, ...]) -> dict[str, Any]:
        return dict(zip(("id", "title", "created_at", "updated_at"), row[:4]))

    def _owned(self, owner: str, identifier: str) -> tuple[Any, ...]:
        _validate_owner(owner)
        _validate_id(identifier)
        row = self.db.execute("""SELECT w.id,w.title,w.created_at,w.updated_at,w.gateway_id,c.generation
            FROM web_conversations w JOIN conversations c ON c.chat_id=w.gateway_id
            WHERE w.owner=? AND w.id=?""", (owner, identifier)).fetchone()
        if row is None:
            raise WebConversationError("not_found", "Conversa não encontrada.")
        return row

    def _sequence(self, conversation: str) -> int:
        return self.db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM web_messages WHERE conversation_id=?", (conversation,)).fetchone()[0]

    def create(self, owner: str, title: str) -> dict[str, Any]:
        _validate_owner(owner)
        _validate_text(title, MAX_TITLE, "Título")
        identifier, now = secrets.token_urlsafe(18), time.time()
        gateway_id = "web:" + identifier
        with self._write():
            self.db.execute("INSERT INTO conversations(chat_id,generation,updated_at) VALUES (?,0,?)", (gateway_id, now))
            self.db.execute("INSERT INTO web_conversations VALUES (?,?,?,?,?,?)", (identifier, owner, gateway_id, title.strip(), now, now))
        return self._conversation((identifier, title.strip(), now, now))

    def list(self, owner: str, *, limit: int) -> list[dict[str, Any]]:
        _validate_owner(owner)
        _validate_page(0, limit)
        with self.store.lock:
            rows = self.db.execute("SELECT id,title,created_at,updated_at FROM web_conversations WHERE owner=? ORDER BY updated_at DESC,id DESC LIMIT ?", (owner, limit)).fetchall()
        return [self._conversation(row) for row in rows]

    def _message(self, conversation: str, message: str) -> dict[str, Any]:
        row = self.db.execute(f"SELECT {_MESSAGE_COLUMNS} {_MESSAGE_FROM} WHERE m.conversation_id=? AND m.id=?", (conversation, message)).fetchone()
        if row is None:
            raise WebConversationError("not_found", "Mensagem não encontrada.")
        return _public_message(row)

    def message(self, owner: str, conversation: str, message: str) -> dict[str, Any]:
        _validate_id(message)
        with self.store.lock:
            self._owned(owner, conversation)
            return self._message(conversation, message)

    def history(self, owner: str, conversation: str, *, after: int, limit: int) -> dict[str, Any]:
        _validate_page(after, limit)
        with self.store.lock:
            owned = self._owned(owner, conversation)
            cursor = self.db.execute(f"SELECT {_MESSAGE_COLUMNS} {_MESSAGE_FROM} WHERE m.conversation_id=? AND m.sequence>? ORDER BY m.sequence LIMIT ?", (conversation, after, limit))
            messages, remaining = [], MAX_HISTORY_BYTES
            for row in cursor:
                message = _public_message(row)
                remaining -= len(json.dumps(message, ensure_ascii=False).encode("utf-8")) + 1
                if messages and remaining < 0:
                    break
                messages.append(message)
        return {"conversation": self._conversation(owned), "messages": messages,
                "next_cursor": messages[-1]["sequence"] if messages else after}

    def submit(self, owner: str, conversation: str, client_message_id: str, text: str, *, limit: int, global_limit: int) -> dict[str, Any]:
        from ..telegram_persistence import GatewayPersistenceError

        _validate_id(client_message_id)
        fingerprint = hashlib.sha256(_validate_text(text, MAX_TEXT, "Mensagem")).hexdigest()
        with self._write():
            _, _, _, _, gateway_id, generation = self._owned(owner, conversation)
            prior = self.db.execute("SELECT id,payload_hash FROM web_messages WHERE conversation_id=? AND client_message_id=?", (conversation, client_message_id)).fetchone()
            if prior:
                if not hmac.compare_digest(prior[1], fingerprint):
                    raise WebConversationError("idempotency_conflict", "A solicitação já foi usada para outro conteúdo.")
                return self._message(conversation, prior[0])
            try:
                inbox = self.store._enqueue(gateway_id, generation, text, [], {"source_trust": "AUTHORIZED_USER", "has_text": True},
                                            source=f"{gateway_id}:{client_message_id}", route="queue", limit=limit,
                                            origin="web", global_limit=global_limit)
            except GatewayPersistenceError as error:
                raise WebConversationError("capacity_exceeded", str(error)) from error
            if inbox is None:
                raise WebConversationError("idempotency_conflict", "A solicitação já está associada a outra mensagem.")
            identifier, now = secrets.token_urlsafe(18), time.time()
            self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,client_message_id,payload_hash,text,state,created_at,updated_at)
                VALUES (?,?,?,?,'user',?,?,?,'pending',?,?)""", (conversation, self._sequence(conversation), identifier, inbox, client_message_id, fingerprint, text, now, now))
            self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
            return self._message(conversation, identifier)

    def finish(self, execution: str, *, state: str, text: str = "", failure_code: str = "") -> None:
        """Materializa resposta Web na mesma transação da terminalidade do turno."""
        if state not in {"completed", "failed", "uncertain"}:
            raise ValueError("Estado de projeção Web inválido.")
        row = self.db.execute("""SELECT m.conversation_id,m.inbox_id,m.state,e.state,e.user_cancelled,c.generation,i.generation
            FROM execution_turns e JOIN inbox_items i ON i.execution_id=e.execution_id AND i.origin='web'
            JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            JOIN conversations c ON c.chat_id=e.conversation_id WHERE e.execution_id=?""", (execution,)).fetchone()
        if row is None:
            return
        conversation, inbox, previous, ledger_state, cancelled, generation, submitted_generation = row
        if ledger_state != ("uncertain" if state == "uncertain" else "terminal"):
            return
        if cancelled or generation != submitted_generation:
            state, failure_code = "failed", "cancelled"
        if state == "completed" and not text.strip():
            state, failure_code = "failed", "empty_result"
        if previous not in {"completed", "failed"}:
            now = time.time()
            if state == "completed":
                public_text = text if len(text) <= MAX_REPLY else text[: MAX_REPLY - 1] + "…"
                self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,text,state,created_at,updated_at)
                    VALUES (?,?,?,?,'assistant',?,'completed',?,?)""",
                    (conversation, self._sequence(conversation), secrets.token_urlsafe(18), inbox, public_text, now, now))
            public_failure = failure_code if failure_code in PUBLIC_FAILURES else "outcome_unknown" if state == "uncertain" else "turn_failed"
            self.db.execute("UPDATE web_messages SET state=?,failure_code=?,updated_at=? WHERE inbox_id=? AND role='user'",
                            (state, None if state == "completed" else public_failure, now, inbox))
            self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
        if ledger_state == "terminal" and state != "uncertain":
            self.db.execute("UPDATE execution_turns SET delivery_state='done' WHERE execution_id=?", (execution,))
