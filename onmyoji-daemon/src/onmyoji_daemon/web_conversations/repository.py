"""Catálogo e histórico público de conversas Web no SQLite do Gateway."""
from __future__ import annotations

import base64
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import sys
import time
from typing import TYPE_CHECKING, Any, NamedTuple
import unicodedata

from ..agent_notification.monitor import WEB_NOTIFICATION_THREAD
from ..agent_notification.origin import EMAIL_MONITOR, EMAIL_RECEIVED, UNKNOWN_EVENT
from ..setup_initial import WEB_REASONING_SUMMARIES
from . import interactions, notification_store

if TYPE_CHECKING:
    from ..telegram_persistence import GatewayStore


DEFAULT_TITLE = "Nova conversa"
MAX_TITLE = 100
MAX_AUTO_TITLE = 60
_AUTOMATIC_TITLE_SOURCE = """SELECT first.id FROM web_messages first
    WHERE first.conversation_id=c.id AND first.state!='removed'
    AND first.role=CASE WHEN c.notification=1 THEN 'assistant' ELSE 'user' END
    ORDER BY first.sequence LIMIT 1"""
MAX_SEARCH = 200
MAX_PREVIEW = 180
MAX_TEXT = 16_000
MAX_REPLY = 64_000
REPLY_MODES = ("text", "audio", "radio")
MAX_ACTIVITY = MAX_REPLY
ACTIVITY_PAGE = 32
ACTIVITY_PAGE_BYTES = 128 * 1024
MAX_PAGE = 100
MAX_HISTORY_BYTES = 512 * 1024
MAX_CURSOR = 2**63 - 1
MAX_TURN_FILES = 64
MAX_TURN_DIFF_BYTES = 64 * 1024
MAX_TURN_PATH_BYTES = 1024
MAX_JS_INTEGER = 2**53 - 1
PLAN_STATES = frozenset({"pending", "inProgress", "completed"})
TURN_FILE_KINDS = frozenset({"added", "modified", "deleted", "renamed"})
PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
_CLIENT_CREATION_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", re.IGNORECASE)
PRINCIPAL = re.compile(r"[a-f0-9]{64}")
CATALOG_CURSOR = re.compile(r"[A-Za-z0-9_-]{1,256}")
PUBLIC_FAILURES = frozenset({
    "cancelled", "context_window_exceeded", "credits_exhausted", "empty_result", "gateway_stopped", "input_not_sent",
    "outcome_unknown", "planning_unavailable", "rate_limit_exceeded", "server_overloaded", "session_budget_exceeded", "spend_limit_exceeded",
    "turn_failed", "turn_interrupted", "turn_timed_out", "usage_limit_exceeded",
})
OMITTED = object()
ExecutionOptions = Callable[[str | None, str | None], tuple[str, str]]
SkillSelection = Callable[[], list[dict[str, str]]]
SpecialistResolver = Callable[[str, str | None], dict[str, Any]] | Callable[[str, str | None, dict], dict[str, Any]]
_SPECIALIST_ID = re.compile(r"[a-z0-9][a-z0-9_-]*")


class WebConversationError(RuntimeError):
    """Erro público do catálogo Web com código estável e mensagem sanitizada."""

    def __init__(self, code: str, message: str, *, current: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.current = current


class WebResumeTarget(NamedTuple):
    """Vínculo do aviso com a execução que o operador selecionou."""

    inbox: str
    conversation: str
    generation: int
    thread: str | None
    turn: str | None
    epoch: str | None
    marker: str | None
    response_schema: str | None
    context: dict[str, Any]
    silent: bool
    retry_unsent: bool
    empty_result: bool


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


def migrate_web_catalog(database: sqlite3.Connection) -> None:
    """Conserva conversas existentes e inicia a revisão de suas preferências."""
    conversation_columns = {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}
    message_columns = {row[1] for row in database.execute("PRAGMA table_info(web_messages)")}
    if "pinned" not in conversation_columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1))")
    if "revision" not in conversation_columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1)")
    if "auto_title" not in conversation_columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN auto_title INTEGER NOT NULL DEFAULT 0 CHECK(auto_title IN (0,1))")
    if "title_search" not in conversation_columns or "text_search" not in message_columns:
        database.create_function("web_search_key", 1, _search_key, deterministic=True)
    if "title_search" not in conversation_columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN title_search TEXT NOT NULL DEFAULT ''")
        database.execute("UPDATE web_conversations SET title_search=web_search_key(title)")
    if "text_search" not in message_columns:
        database.execute("ALTER TABLE web_messages ADD COLUMN text_search TEXT NOT NULL DEFAULT ''")
        database.execute("UPDATE web_messages SET text_search=web_search_key(text)")
    database.execute("DROP INDEX IF EXISTS web_conversations_owner")
    database.execute("""CREATE INDEX IF NOT EXISTS web_conversations_catalog
        ON web_conversations(owner,pinned DESC,updated_at DESC,id DESC)""")


def migrate_web_execution_preferences(database: sqlite3.Connection) -> None:
    """Inclui preferências Web sem alterar revisões ou reescrever turnos admitidos."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}
    if "model" not in columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN model TEXT")
    if "reasoning_effort" not in columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN reasoning_effort TEXT")
    if "show_activity" not in columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN show_activity INTEGER NOT NULL DEFAULT 0 CHECK(show_activity IN (0,1))")
    database.execute("""CREATE TABLE IF NOT EXISTS web_activity(
        inbox_id TEXT PRIMARY KEY, item_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('commentary','reasoning_summary')),
        text TEXT NOT NULL, updated_at REAL NOT NULL,
        FOREIGN KEY(inbox_id) REFERENCES inbox_items(id)
    )""")
    database.execute("""CREATE TRIGGER IF NOT EXISTS clear_web_activity_after_execution
        AFTER UPDATE OF state,user_cancelled ON execution_turns
        WHEN NEW.conversation_id GLOB 'web:*' AND (NEW.state NOT IN ('active','interrupting') OR NEW.user_cancelled=1)
        BEGIN
            DELETE FROM web_activity WHERE inbox_id IN (
                SELECT id FROM inbox_items WHERE origin='web' AND execution_id=NEW.execution_id
            );
        END""")


def migrate_web_lifecycle(database: sqlite3.Connection) -> None:
    """Preserva conversas instaladas e registra a sincronização com o App Server."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}
    if "archived" not in columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1))")
    database.execute("DROP INDEX IF EXISTS web_conversations_catalog")
    database.execute("""CREATE INDEX web_conversations_catalog
        ON web_conversations(owner,archived,pinned DESC,updated_at DESC,id DESC)""")
    database.execute("CREATE INDEX IF NOT EXISTS execution_turns_conversation_history ON execution_turns(conversation_id)")
    database.execute("""CREATE TABLE IF NOT EXISTS web_thread_operations(
        gateway_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE, thread_id TEXT,
        action TEXT NOT NULL CHECK(action IN ('archive','unarchive','delete')), attempt_after REAL NOT NULL DEFAULT 0
    )""")


def migrate_web_activity(database: sqlite3.Connection) -> None:
    """Preserva o último comentário público ainda disponível no esquema anterior."""
    database.execute("DROP TRIGGER IF EXISTS clear_web_activity_after_execution")
    if "sequence" in {row[1] for row in database.execute("PRAGMA table_info(web_activity)")}:
        return
    database.execute("ALTER TABLE web_activity RENAME TO web_activity_v11")
    database.execute("""CREATE TABLE web_activity(
        inbox_id TEXT NOT NULL REFERENCES inbox_items(id), sequence INTEGER NOT NULL,
        item_id TEXT NOT NULL, text TEXT NOT NULL, updated_at REAL NOT NULL,
        PRIMARY KEY(inbox_id,sequence), UNIQUE(inbox_id,item_id)
    )""")
    database.execute("""INSERT INTO web_activity(inbox_id,sequence,item_id,text,updated_at)
        SELECT inbox_id,1,item_id,text,updated_at FROM web_activity_v11 WHERE kind='commentary'""")
    database.execute("DROP TABLE web_activity_v11")


def migrate_web_fork_boundaries(database: sqlite3.Connection) -> None:
    """Registra o turno herdado e corrige a origem de históricos copiados pela primeira versão do fork."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(web_messages)")}
    for column in ("inherited_thread_id", "inherited_turn_id"):
        if column not in columns:
            database.execute(f"ALTER TABLE web_messages ADD COLUMN {column} TEXT")
    database.execute("""UPDATE inbox_items AS i SET origin='web'
        WHERE i.chat_id GLOB 'web:*' AND i.origin='telegram' AND i.state='done' AND i.execution_id IS NULL
            AND i.sequence IS NULL AND i.global_sequence IS NULL
            AND EXISTS (SELECT 1 FROM web_messages m JOIN web_conversations w ON w.id=m.conversation_id
                WHERE m.inbox_id=i.id AND w.gateway_id=i.chat_id)""")


def migrate_web_model_changes(database: sqlite3.Connection) -> None:
    database.execute("""CREATE TABLE IF NOT EXISTS web_model_changes(
        conversation_id TEXT NOT NULL REFERENCES web_conversations(id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL, id TEXT NOT NULL UNIQUE, text TEXT NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY(conversation_id,sequence)
    )""")


def migrate_web_turn_details(database: sqlite3.Connection) -> None:
    """Acrescenta telemetria sem alterar históricos nem criar contexto fictício."""
    database.execute("""CREATE TABLE IF NOT EXISTS web_turn_details(
        inbox_id TEXT PRIMARY KEY REFERENCES inbox_items(id) ON DELETE CASCADE,
        execution_id TEXT, plan TEXT, updated_at REAL NOT NULL
    )""")
    database.execute("""CREATE TABLE IF NOT EXISTS web_turn_files(
        id TEXT PRIMARY KEY, inbox_id TEXT NOT NULL REFERENCES web_turn_details(inbox_id) ON DELETE CASCADE,
        path TEXT NOT NULL, kind TEXT NOT NULL, previous_path TEXT,
        added INTEGER NOT NULL, removed INTEGER NOT NULL, diff TEXT, truncated INTEGER NOT NULL,
        UNIQUE(inbox_id,path)
    )""")
    database.execute("""CREATE TABLE IF NOT EXISTS web_context_usage(
        gateway_id TEXT PRIMARY KEY REFERENCES web_conversations(gateway_id) ON DELETE CASCADE,
        generation INTEGER NOT NULL, thread_id TEXT NOT NULL, used_tokens INTEGER NOT NULL,
        context_window INTEGER, percent_used INTEGER
    )""")


def migrate_web_output_preferences(database: sqlite3.Connection) -> None:
    """Preserva comentários e inicializa as novas opções em conversas já instaladas."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}
    if "reasoning_summary" not in columns:
        database.execute("""ALTER TABLE web_conversations ADD COLUMN reasoning_summary TEXT NOT NULL DEFAULT 'none'
            CHECK(reasoning_summary IN ('none','auto','concise','detailed'))""")
    if "show_execution" not in columns:
        database.execute("""ALTER TABLE web_conversations ADD COLUMN show_execution INTEGER NOT NULL DEFAULT 0
            CHECK(show_execution IN (0,1))""")
    if "kind" not in {row[1] for row in database.execute("PRAGMA table_info(web_activity)")}:
        database.execute("""ALTER TABLE web_activity ADD COLUMN kind TEXT NOT NULL DEFAULT 'commentary'
            CHECK(kind IN ('commentary','reasoning_summary','execution'))""")


def migrate_web_queue_receipts(database: sqlite3.Connection) -> None:
    """Mantém as chaves de idempotência dos envios anexados ao mesmo item da fila."""
    database.execute("""CREATE TABLE IF NOT EXISTS web_queue_receipts(
        conversation_id TEXT NOT NULL, client_message_id TEXT NOT NULL, message_id TEXT NOT NULL,
        payload_hash TEXT NOT NULL, PRIMARY KEY(conversation_id,client_message_id),
        FOREIGN KEY(message_id) REFERENCES web_messages(id) ON DELETE CASCADE
    )""")
    database.execute("CREATE INDEX IF NOT EXISTS web_queue_receipts_message ON web_queue_receipts(message_id)")


_WEB_USER_INPUT = "m.role='user' AND i.origin='web' AND json_type(i.turn_context,'$.has_text') IN ('true','false')"
_QUEUED_WEB_INPUT = f"{_WEB_USER_INPUT} AND m.state='pending' AND i.state='pending'"
_STEERING_WEB_INPUT = f"{_WEB_USER_INPUT} AND m.state='pending' AND i.state IN ('pending','running') AND i.route='steer'"
_MUTABLE_WEB_INPUT = """i.execution_id IS NULL
    AND (json_type(i.turn_context,'$.web_delegation') IS NULL
        OR json_type(i.turn_context,'$.specialist_error')='text')
    AND (json_type(i.turn_context,'$.web_resume') IS NULL OR (
        json_type(i.turn_context,'$.specialist_error')='text'
        AND EXISTS (SELECT 1 FROM web_queue_pauses p WHERE p.gateway_id=i.chat_id AND p.generation=i.generation)))
    AND NOT EXISTS (SELECT 1 FROM input_operations op
    WHERE op.inbox_id=i.id AND op.state IN ('dispatching','accepted','uncertain'))"""
_QUEUE_STATUS = f"""CASE WHEN m.role='user' AND m.state='pending'
    AND i.generation=(SELECT generation FROM conversations WHERE chat_id=w.gateway_id) THEN
        CASE WHEN {_STEERING_WEB_INPUT} THEN 'steer'
             WHEN {_QUEUED_WEB_INPUT} AND i.route='queue' AND {_MUTABLE_WEB_INPUT} THEN 'queue' END END"""
_UNSENT_WEB_TURN = """e.state='terminal' AND e.result IN ('not_started','not_sent','rejected')
    AND e.turn_id IS NULL AND NOT EXISTS (SELECT 1 FROM input_operations o
        WHERE o.execution_id=e.execution_id AND o.state IN ('dispatching','accepted','uncertain'))"""
_RESUMABLE_WEB_TURN = f"""m.role='user' AND i.route='queue' AND i.origin='web'
    AND e.user_cancelled=0 AND e.web_stop_requested=0 AND e.generation=i.generation
    AND i.generation=(SELECT generation FROM conversations WHERE chat_id=w.gateway_id)
    AND json_type(i.turn_context,'$.web_goal') IS NULL
    AND m.state IN ('pending','failed','uncertain') AND COALESCE(m.failure_code,'')!='cancelled'
    AND (({_UNSENT_WEB_TURN}) OR (e.thread_id IS NOT NULL
        AND (e.state IN ('uncertain','reconciling') OR (e.turn_id IS NOT NULL AND e.state='terminal'
            AND (e.result IN ('failed','interrupted') OR m.failure_code='empty_result')))))"""


def migrate_web_event_origins(database: sqlite3.Connection) -> None:
    """Recupera pelo primeiro recibo as origens registradas antes do catálogo de eventos."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}
    for column in ("event_type", "event_source"):
        if column not in columns:
            database.execute(f"ALTER TABLE web_conversations ADD COLUMN {column} TEXT")
    database.execute("""UPDATE web_conversations AS w SET event_type=?,event_source=?
        WHERE w.notification=1 AND w.event_type IS NULL AND EXISTS (
            SELECT 1 FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
            JOIN notification_receipts n ON n.inbox_id=i.id
            WHERE m.conversation_id=w.id AND m.sequence=1 AND m.role='assistant'
              AND i.origin='event' AND i.source_key GLOB 'email-monitor:*'
              AND n.delivery_state='confirmed')""", (EMAIL_RECEIVED, EMAIL_MONITOR))
    database.execute("UPDATE web_conversations SET event_type=? WHERE notification=1 AND event_type IS NULL", (UNKNOWN_EVENT,))
    database.execute("""CREATE INDEX IF NOT EXISTS web_conversations_event_catalog
        ON web_conversations(owner,archived,event_type,pinned DESC,updated_at DESC,id DESC) WHERE event_type IS NOT NULL""")


def migrate_web_specialists(database: sqlite3.Connection) -> None:
    """Registra o autor de cada entrega, mesmo se uma retomada atualizar a entrada de origem."""
    database.execute("""CREATE TABLE IF NOT EXISTS web_specialist_sessions(
        gateway_id TEXT PRIMARY KEY REFERENCES web_conversations(gateway_id) ON DELETE CASCADE,
        context_floor INTEGER NOT NULL DEFAULT 0, goal_owner TEXT)""")
    # Bancos anteriores ao canal Web podem conter apenas a fila legada.
    if database.execute("SELECT 1 FROM web_conversations LIMIT 1").fetchone():
        columns = {row[1] for row in database.execute("PRAGMA table_info(conversations)")}
        thread = "c.codex_thread_id" if "codex_thread_id" in columns else "NULL"
        database.execute(f"""INSERT OR IGNORE INTO web_specialist_sessions(gateway_id,context_floor)
            SELECT w.gateway_id,
                CASE WHEN {thread} IS NULL OR b.clean=1 THEN MAX(m.sequence)
                     ELSE COALESCE(MAX(CASE WHEN COALESCE(m.inherited_thread_id,e.thread_id)={thread} THEN 0
                                            WHEN COALESCE(m.inherited_thread_id,e.thread_id) IS NOT NULL THEN m.sequence END),
                                   MAX(m.sequence)) END
            FROM web_conversations w JOIN conversations c ON c.chat_id=w.gateway_id
            JOIN web_messages m ON m.conversation_id=w.id JOIN inbox_items i ON i.id=m.inbox_id
            LEFT JOIN execution_turns e ON e.execution_id=i.execution_id
            LEFT JOIN learning_boundaries b ON b.chat=c.chat_id AND b.generation=c.generation
            GROUP BY w.gateway_id""")
    database.execute("""CREATE TABLE IF NOT EXISTS web_specialist_replies(
        message_id TEXT PRIMARY KEY REFERENCES web_messages(id) ON DELETE CASCADE,
        conversation_id TEXT NOT NULL REFERENCES web_conversations(id) ON DELETE CASCADE,
        specialist_id TEXT NOT NULL, author TEXT NOT NULL)""")
    database.execute("""CREATE INDEX IF NOT EXISTS web_specialist_participants
        ON web_specialist_replies(conversation_id,specialist_id)""")
    database.execute("""CREATE TRIGGER IF NOT EXISTS web_specialist_reply_author
        AFTER INSERT ON web_messages WHEN NEW.role='assistant'
        BEGIN
            INSERT INTO web_specialist_replies(message_id,conversation_id,specialist_id,author)
            SELECT NEW.id, NEW.conversation_id, json_extract(turn_context,'$.specialist.specialist_id'),
                   json_extract(turn_context,'$.specialist')
            FROM inbox_items WHERE id=NEW.inbox_id AND origin='web' AND json_type(turn_context,'$.specialist')='object';
        END""")


def migrate_web_read_state(database: sqlite3.Connection) -> None:
    """Registra o cursor de leitura e permite remarcar a conversa com um cursor nulo."""
    columns = {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}
    if "last_read_sequence" not in columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN last_read_sequence INTEGER DEFAULT 0 CHECK(last_read_sequence>=0)")
    if "read_revision" not in columns:
        database.execute("ALTER TABLE web_conversations ADD COLUMN read_revision INTEGER NOT NULL DEFAULT 0 CHECK(read_revision>=0)")


def migrate_web_unread_since(database: sqlite3.Connection) -> None:
    if "unread_since" not in {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}:
        database.execute("ALTER TABLE web_conversations ADD COLUMN unread_since REAL")
    # As marcações legadas não gravavam data. Use a última atividade que existia na migração.
    database.execute("UPDATE web_conversations SET unread_since=updated_at WHERE last_read_sequence IS NULL AND unread_since IS NULL")


_CATALOG_FIELDS = ("id", "title", "created_at", "updated_at", "pinned", "revision", "model", "reasoning_effort",
                   "show_activity", "preview", "archived", "sync_pending", "reasoning_summary", "show_execution",
                   "service_tier", "project_id", "instructions", "notification", "event_type", "event_source",
                   "read_revision", "last_read_sequence")
_CATALOG_COLUMNS = """w.id,w.title,w.created_at,w.updated_at,w.pinned,w.revision,w.model,w.reasoning_effort,w.show_activity,
    (SELECT web_preview(CASE WHEN m.text='' THEN COALESCE((SELECT a.name FROM web_attachments a
        WHERE a.message_id=m.id ORDER BY a.position LIMIT 1),'') ELSE m.text END)
        FROM web_messages m WHERE m.conversation_id=w.id AND m.role='assistant' AND m.log_only=0 ORDER BY m.sequence DESC LIMIT 1),
    w.archived, EXISTS (SELECT 1 FROM web_thread_operations op WHERE op.gateway_id=w.gateway_id),
    w.reasoning_summary,w.show_execution,w.service_tier,w.project_id,w.instructions,w.notification,w.event_type,w.event_source,
    w.read_revision,w.last_read_sequence"""
_MESSAGE_PUBLIC_COLUMNS = """m.id,m.sequence,m.role,m.text,m.state,m.failure_code,m.client_message_id,
    m.created_at,m.updated_at,i.state,e.state,e.result,e.completed_at,e.user_cancelled,reply.id"""
_MESSAGE_COLUMN_PATTERN = _MESSAGE_PUBLIC_COLUMNS + """,
    m.voice_state,m.radio_reply,CASE WHEN m.role='assistant' THEN
        json_set(i.turn_context,'$.specialist',json((SELECT a.author FROM web_specialist_replies a WHERE a.message_id=m.id)))
        ELSE i.turn_context END,
    {activity_inbox},
    d.inbox_id,d.plan,d.updated_at,m.blocks,m.intermediate,
    CASE WHEN m.role='user' THEN (SELECT final.id FROM web_messages final
        WHERE final.inbox_id=m.inbox_id AND final.role='assistant' AND final.intermediate=0 AND final.blocks IS NOT NULL) END,
    {queue_status}, {resume_token}"""
_MESSAGE_COLUMNS = _MESSAGE_COLUMN_PATTERN.format(activity_inbox="""CASE WHEN m.role='user'
    AND (w.show_activity=1 OR w.reasoning_summary!='none' OR w.show_execution=1)
    AND i.generation=(SELECT generation FROM conversations WHERE chat_id=w.gateway_id) THEN i.id END""",
    queue_status=_QUEUE_STATUS, resume_token=f"CASE WHEN {_RESUMABLE_WEB_TURN} THEN e.execution_id END")
_EXPORT_MESSAGE_COLUMNS = _MESSAGE_COLUMN_PATTERN.format(
    activity_inbox="CASE WHEN m.role='user' THEN i.id END", queue_status="NULL", resume_token="NULL")
_MESSAGE_FROM = """FROM web_messages m
    JOIN web_conversations w ON w.id=m.conversation_id AND m.log_only=0
    JOIN inbox_items i ON i.id=m.inbox_id
    LEFT JOIN execution_turns e ON e.execution_id=i.execution_id
    LEFT JOIN web_messages reply ON m.role='assistant' AND reply.inbox_id=m.inbox_id AND reply.role='user'
    LEFT JOIN web_turn_details d ON m.role='user' AND d.inbox_id=i.id AND d.execution_id IS i.execution_id"""
_MODEL_CHANGE_COLUMNS = """id,sequence,'model_change',text,'completed',NULL,NULL,created_at,created_at,
    NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,'{}',NULL,NULL,NULL,NULL,NULL,0,NULL,NULL,NULL"""
_FORK_TURN = """CASE WHEN m.role='assistant' AND m.intermediate=0 AND m.state='completed' AND i.state='done' THEN
    CASE WHEN m.inherited_thread_id=:thread THEN m.inherited_turn_id
        WHEN e.thread_id=:thread AND e.state='terminal' AND e.result IN ('completed','completed_silent') THEN e.turn_id END END"""


def _validate_owner(owner: str) -> None:
    if not isinstance(owner, str) or PRINCIPAL.fullmatch(owner) is None:
        raise WebConversationError("invalid_request", "Identidade Web inválida.")


class _SpecialistSelection(NamedTuple):
    """O projeto distingue pacotes homônimos. A revisão do conteúdo não altera o destinatário."""

    identifier: str
    work: str | None
    project_id: str | None


def _specialist_selection(specialist: dict | None) -> _SpecialistSelection | None:
    if specialist is None:
        return None
    return _SpecialistSelection(specialist["specialist_id"], specialist["work_id"], specialist.get("specialist_project_id"))


def _check_specialist_project(project: dict | None, expected: str) -> None:
    if not project or project["id"] != expected:
        raise WebConversationError("invalid_specialist", "O especialista não pertence ao projeto da conversa.")
    if not project.get("specialists_folder"):
        raise WebConversationError("specialist_unavailable", "O projeto não possui pasta de especialistas configurada.")


def _specialist_metadata(selection: _SpecialistSelection, metadata: dict, source: str | None) -> dict:
    """Filtra a projeção persistida para não expor arquivos nem instruções do pacote."""
    fields = ("specialist_id", "work_id", "name", "version", "revision")
    if (not isinstance(metadata, dict) or any(key not in metadata for key in fields)
            or _specialist_selection(metadata) != selection):
        raise WebConversationError("specialist_unavailable", "O catálogo não confirmou a seleção do especialista.")
    public = {field: metadata[field] for field in fields}
    if selection.project_id is not None:
        public["specialist_project_id"] = selection.project_id
    if source:
        public["continue_from_message_id"] = source
    return public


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


def _validate_option(value: object, label: str) -> None:
    if value is None or value is OMITTED:
        return
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise WebConversationError("invalid_request", f"{label} inválido.")


def _search_key(value: str) -> str:
    folded = value.casefold()
    if folded.isascii():
        return folded
    decomposed = unicodedata.normalize("NFD", folded)
    return unicodedata.normalize("NFC", "".join(char for char in decomposed if not unicodedata.combining(char)))


def _short_text(value: str, maximum: int) -> str:
    text = " ".join(value.split())
    return text if len(text) <= maximum else text[: maximum - 1].rstrip() + "…"


def _catalog_cursor(row: tuple[Any, ...], query_key: str) -> str:
    identifier, _, _, updated_at, pinned, *_ = row
    data = json.dumps([pinned, updated_at, identifier, query_key], separators=(",", ":")).encode("ascii")
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _catalog_boundary(cursor: str, query_key: str) -> tuple[int, float, str]:
    if isinstance(cursor, str) and CATALOG_CURSOR.fullmatch(cursor):
        try:
            pinned, at, identifier, key = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if (type(pinned) is int and pinned in (0, 1) and type(at) in (float, int)
                    and 0 <= at <= sys.float_info.max and isinstance(identifier, str)
                    and PUBLIC_ID.fullmatch(identifier) and key == query_key):
                return pinned, float(at), identifier
        except (ValueError, TypeError, RecursionError):
            pass
    raise WebConversationError("invalid_request", "Cursor do catálogo inválido.")


def _failure(result: str | None) -> str:
    if result in {"cancelled", "owner_discarded"}:
        return "cancelled"
    if result in {"not_started", "not_sent", "rejected"}:
        return "input_not_sent"
    return "turn_interrupted" if result == "interrupted" else "turn_failed"


def _bounded_telemetry_text(value: object, maximum: int) -> tuple[str | None, bool]:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        return None, False
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        return None, False
    if len(encoded) > maximum:
        return encoded[:maximum].decode("utf-8", errors="ignore"), True
    return value, False


def _turn_plan(value: object) -> dict | None:
    if not isinstance(value, dict) or not isinstance(value.get("steps"), list):
        return None
    steps = []
    for entry in value["steps"][:32]:
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        text, _ = _bounded_telemetry_text(entry.get("step"), 1024)
        if text is not None and isinstance(status, str) and status in PLAN_STATES:
            steps.append({"step": text, "status": status})
    if not steps:
        return None
    plan = {"steps": steps}
    explanation, _ = _bounded_telemetry_text(value.get("explanation"), 4096)
    if explanation is not None:
        plan["explanation"] = explanation
    return plan


def _turn_file_path(value: object) -> str | None:
    path, trimmed = _bounded_telemetry_text(value, MAX_TURN_PATH_BYTES)
    if (path is None or trimmed or not path.isprintable() or "\\" in path or re.match(r"^[A-Za-z]:", path)
            or any(part in ("", ".", "..") for part in path.split("/"))):
        return None
    return path


def _telemetry_integer(value: object, minimum: int = 0) -> int | None:
    return value if type(value) is int and minimum <= value <= MAX_JS_INTEGER else None


def _turn_file(value: object) -> tuple | None:
    if not isinstance(value, dict):
        return None
    path, kind = _turn_file_path(value.get("path")), value.get("kind")
    added, removed = _telemetry_integer(value.get("added")), _telemetry_integer(value.get("removed"))
    if path is None or not isinstance(kind, str) or kind not in TURN_FILE_KINDS or added is None or removed is None:
        return None
    previous = _turn_file_path(value.get("previous_path")) if kind == "renamed" else None
    if kind == "renamed" and (previous is None or previous == path):
        return None
    diff, clipped = _bounded_telemetry_text(value.get("diff"), MAX_TURN_DIFF_BYTES)
    return path, kind, previous, added, removed, diff, int(clipped or value.get("truncated") is True)


def _turn_file_id(inbox: str, execution: str | None, path: str) -> str:
    digest = hmac.digest(inbox.encode("utf-8"), f"{execution or ''}\0{path}".encode("utf-8"), "sha256")
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _public_turn_file(row: tuple[Any, ...]) -> dict[str, Any]:
    identifier, path, kind, previous, added, removed, has_diff, truncated = row
    result = {"id": identifier, "path": path, "kind": kind, "added": added, "removed": removed,
              "has_diff": bool(has_diff), "truncated": bool(truncated)}
    if previous is not None:
        result["previous_path"] = previous
    return result


def _public_message(row: tuple[Any, ...]) -> dict[str, Any]:
    (identifier, sequence, role, text, state, failure, client_id, created, updated, input_state,
     execution_state, result, completed, cancelled, reply_id) = row
    if state not in {"completed", "failed", "removed"}:
        if cancelled or input_state in {"failed", "cancelled"}:
            state, failure = "failed", "cancelled" if cancelled or input_state == "cancelled" else _failure(result)
        elif input_state in {"uncertain", "uncertain_legacy"} or execution_state in {"uncertain", "reconciling"}:
            state, failure = "uncertain", "outcome_unknown"
        elif execution_state == "terminal" and result not in {"completed", "completed_silent"}:
            state, failure = "failed", _failure(result)
        elif input_state in {"running", "accepted", "done"}:
            state, failure = "running", None
        elif input_state == "pending":
            state, failure = "pending", None
    response = {"id": identifier, "sequence": sequence, "role": role, "text": text, "state": state,
                "created_at": created, "updated_at": max(updated, completed or 0)}
    if client_id is not None:
        response["client_message_id"] = client_id
    if failure and state != "removed":
        response["failure_code"] = failure
    if reply_id is not None:
        response["in_reply_to"] = reply_id
    if state == "removed":
        response["queue_removed"] = True
        response["queue_removal"] = failure
    return response


class WebConversationRepository:
    """Mantém identidade pública e histórico sobre o ledger de execução compartilhado.

    Somente o catálogo verifica o dono. A thread, a época do processo e os
    IDs da inbox não saem nas respostas públicas.
    """

    def __init__(self, store: GatewayStore):
        from .attachments import WebAttachmentRepository

        self.store, self.db = store, store.db
        self.attachments = WebAttachmentRepository(self)
        self._native_goal_epoch: str | None = None
        self.db.create_function("web_preview", 1, lambda value: _short_text(value, MAX_PREVIEW), deterministic=True)
        self.db.create_function("web_interaction_search", 3,
                                lambda header, body, level: _search_key(interactions.search_text(header, body, level)),
                                deterministic=True)

    @contextmanager
    def _write(self):
        with self.store.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            yield

    def _conversation(self, row: tuple[Any, ...]) -> dict[str, Any]:
        result = dict(zip(_CATALOG_FIELDS, row))
        result["read_state"] = {"revision": result.pop("read_revision"), "last_read_sequence": result.pop("last_read_sequence")}
        for flag in ("pinned", "show_activity", "show_execution", "archived", "sync_pending"):
            result[flag] = bool(result[flag])
        if result.pop("notification"):
            result["notification"] = True
        for field in ("event_type", "event_source"):
            if result[field] is None:
                del result[field]
        with self.store.lock:
            latest = self.db.execute(f"""SELECT {_MESSAGE_PUBLIC_COLUMNS} {_MESSAGE_FROM}
                WHERE m.conversation_id=? AND m.role='user' AND m.state!='removed' ORDER BY m.sequence DESC LIMIT 1""",
                (result["id"],)).fetchone()
            result["last_message_state"] = _public_message(latest)["state"] if latest else None
            result["last_reply_sequence"] = self.db.execute("""SELECT COALESCE(MAX(sequence),0)
                FROM web_messages WHERE conversation_id=? AND role='assistant' AND log_only=0""",
                (result["id"],)).fetchone()[0]
            if not result["archived"] and self.db.execute("""SELECT 1
                FROM web_messages m JOIN json_each(m.blocks) question
                WHERE m.conversation_id=? AND m.role='assistant' AND m.state='completed'
                    AND m.intermediate=0 AND m.log_only=0 AND m.blocks IS NOT NULL
                    AND json_extract(question.value,'$.type')='question'
                    AND NOT COALESCE(json_extract(question.value,'$.cancelled'),0)
                    AND NOT EXISTS (SELECT 1 FROM web_messages reply
                        WHERE reply.id=json_extract(question.value,'$.answered') AND reply.conversation_id=m.conversation_id
                            AND reply.role='user' AND reply.state!='removed')
                LIMIT 1""", (result["id"],)).fetchone():
                result["question_pending"] = True
            # A reserva pertence ao turno, mesmo quando outra mensagem está na fila ou foi redirecionada.
            # O JOIN segue o índice parcial execution_conversation_active, com uma única reserva por conversa.
            execution = self.db.execute("""SELECT c.initial_model,c.initial_effort,COALESCE(c.initial_service_tier,''),
                    CASE WHEN e.state IN ('starting','active') AND e.user_cancelled=0
                        AND e.web_stop_requested=0 AND e.web_interrupt_code IS NULL THEN e.created_at END
                FROM web_conversations w JOIN conversations c ON c.chat_id=w.gateway_id
                LEFT JOIN execution_turns e ON e.conversation_id=c.chat_id AND e.generation=c.generation
                    AND e.state IN ('starting','active','interrupting','reconciling','uncertain')
                WHERE w.id=?""", (result["id"],)).fetchone()
            if execution and execution[0] is not None:
                result["execution_defaults"] = dict(zip(("model", "reasoning_effort", "service_tier"), execution[:3]))
            if execution and execution[3] is not None:
                result["execution_started_at"] = execution[3]
                result["execution_observed_at"] = time.time()
        return result

    def _project_snapshot(self, owner, conversation):
        identifier = conversation["project_id"]
        if identifier is None:
            return None
        if self.store.project_settings is None:
            project = self.store.projects.get(owner, identifier)
            return {**project, "inherited_workspace": project["workspace"] is None}
        return self.store.projects.context(owner, identifier, self.store.project_settings())

    def conversation_project(self, owner: str, conversation: str) -> dict | None:
        """Resolve o contexto vigente de uma conversa autorizada."""
        with self.store.lock:
            return self._project_snapshot(owner, dict(zip(_CATALOG_FIELDS, self._owned(owner, conversation))))

    def instruction_context(self, owner: str, identifier: str) -> tuple[dict, dict]:
        """Obtém a mesma configuração de projeto e conversa capturada na admissão de um turno."""
        with self.store.lock:
            conversation = dict(zip(_CATALOG_FIELDS, self._owned(owner, identifier)))
            return conversation, self._execution_context(self._project_snapshot(owner, conversation), conversation)

    @staticmethod
    def _execution_context(project, conversation):
        context = {}
        if project is not None:
            context["web_project"] = {key: project[key] for key in ("id", "revision", "workspace", "inherited_workspace", "instructions")}
            if project.get("specialists_folder"):
                context["web_project"]["specialists_folder"] = project["specialists_folder"]
        if conversation["instructions"] is not None:
            context["web_instructions"] = conversation["instructions"]
        return context

    @staticmethod
    def _resolve_with_defaults(resolve, conversation, project=None):
        if project is not None and hasattr(resolve, "for_defaults"):
            keys = ("model", "reasoning_effort", "service_tier")
            defaults = tuple(project[key] if project[key] is not None else value for key, value in zip(keys, resolve.defaults))
            factory = getattr(resolve, "for_project", resolve.for_defaults) if any(project[key] is not None for key in keys) else resolve.for_defaults
            return factory(*defaults)
        defaults = conversation.get("execution_defaults")
        if defaults and hasattr(resolve, "for_defaults"):
            if hasattr(resolve, "with_speed"):
                return resolve.for_defaults(defaults["model"], defaults["reasoning_effort"], defaults["service_tier"])
            return resolve.for_defaults(defaults["model"], defaults["reasoning_effort"])
        return resolve

    def _owned(self, owner: str, identifier: str) -> tuple[Any, ...]:
        _validate_owner(owner)
        _validate_id(identifier)
        row = self.db.execute(f"""SELECT {_CATALOG_COLUMNS},w.auto_title,w.gateway_id,c.generation
            FROM web_conversations w JOIN conversations c ON c.chat_id=w.gateway_id
            WHERE w.owner=? AND w.id=?""", (owner, identifier)).fetchone()
        if row is None:
            raise WebConversationError("not_found", "Conversa não encontrada.")
        return row

    @staticmethod
    def _check_writable(conversation: dict[str, Any]) -> None:
        if conversation["archived"]:
            raise WebConversationError("conversation_archived", "Restaure a conversa para enviar uma nova mensagem.")
        if conversation["sync_pending"]:
            raise WebConversationError("conversation_sync_pending", "A restauração da conversa ainda está em andamento.")

    def _sequence(self, conversation: str) -> int:
        return self.db.execute("""SELECT COALESCE(MAX(sequence),0)+1 FROM (
            SELECT sequence FROM web_messages WHERE conversation_id=:conversation UNION ALL
            SELECT sequence FROM web_model_changes WHERE conversation_id=:conversation UNION ALL
            SELECT sequence FROM web_specialist_interactions WHERE conversation_id=:conversation)""",
            {"conversation": conversation}).fetchone()[0]

    def record_specialist_interaction(self, execution_id: str, call_id: str, *, phase: str, caller: dict | None,
                                      specialist: dict, work_id: str, payload: dict, work_name: str = "",
                                      schema: dict | None = None, status: str = "") -> bool:
        """Publica uma fase da delegação uma única vez, fora da opção de log de ferramentas."""
        with self._write():
            return interactions.record(self, execution_id, call_id, phase=phase, caller=caller, specialist=specialist,
                                       work_id=work_id, payload=payload, work_name=work_name, schema=schema, status=status)

    def event_destination(self, owner: str, conversation: str) -> bool:
        """Confirma que a conversa de destino continua ativa para o destinatário."""
        with self.store.lock:
            return self.db.execute("""SELECT 1 FROM web_conversations WHERE owner=? AND id=? AND archived=0
                AND NOT EXISTS (SELECT 1 FROM web_thread_operations op WHERE op.gateway_id=web_conversations.gateway_id)""",
                (owner, conversation)).fetchone() is not None

    def publish_event(self, inbox: str, event: dict, text: str, thread: str | None) -> str:
        """Grava a mensagem e agenda título e aviso de novos chats na transação de entrega."""
        if self.db.execute("SELECT 1 FROM web_messages WHERE inbox_id=? AND role='assistant'", (inbox,)).fetchone():
            return "confirmed"
        channel = event["response_channel"]
        now = time.time()
        notify_email = False
        if channel["type"] == "web_existing":
            conversation = channel["conversation"]
            if not self.event_destination(channel["value"], conversation):
                return "failed"
        else:
            conversation = secrets.token_urlsafe(18)
            gateway_id = "web:" + conversation
            linked = thread if event["thread_policy"] == "new" else None
            options = event["execution"]
            email_monitor = bool(event.get("monitor_account"))
            event_type = event.get("event_type", EMAIL_RECEIVED if email_monitor else UNKNOWN_EVENT)
            event_source = event.get("event_source", EMAIL_MONITOR if email_monitor else None)
            notify_email = channel["type"] == "web_new" and event_type == EMAIL_RECEIVED and event_source == EMAIL_MONITOR
            title = "Notificação de e-mail" if event_type == EMAIL_RECEIVED else "Evento"
            self.db.execute("""INSERT INTO conversations(chat_id,generation,updated_at,codex_thread_id,instruction_baseline_hash,
                initial_model,initial_effort,initial_service_tier) VALUES (?,0,?,?,?,?,?,?)""",
                (gateway_id, now, linked, WEB_NOTIFICATION_THREAD if linked else None,
                 options["model"], options["reasoning_effort"], options["service_tier"]))
            self.db.execute("""INSERT INTO web_conversations(id,owner,gateway_id,title,title_search,created_at,updated_at,
                auto_title,notification,event_type,event_source) VALUES (?,?,?,?,?,?,?,1,1,?,?)""",
                (conversation, channel["value"], gateway_id, title, _search_key(title), now, now,
                 event_type, event_source))
        public_text = _short_text(text, MAX_REPLY)
        self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,text,text_search,state,created_at,updated_at)
            VALUES (?,?,?,?,'assistant',?,?,'completed',?,?)""",
            (conversation, self._sequence(conversation), secrets.token_urlsafe(18), inbox, public_text, _search_key(public_text), now, now))
        self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
        if notify_email:
            notification_store.enqueue_email(self.db, channel["value"], conversation, now)
        return "confirmed"

    def _thread(self, gateway_id: str) -> str | None:
        row = self.db.execute("SELECT codex_thread_id FROM conversations WHERE chat_id=?", (gateway_id,)).fetchone()
        return row[0] if row else None

    def _shared_thread(self, gateway_id: str, thread: str) -> bool:
        return self.db.execute("""WITH RECURSIVE linked(thread_id) AS (
                SELECT ? UNION SELECT w.child_thread_id FROM related_work w JOIN linked l ON l.thread_id=w.parent_thread_id
            ) SELECT 1 FROM conversations c JOIN linked l ON l.thread_id=c.codex_thread_id WHERE c.chat_id!=? LIMIT 1""",
            (thread, gateway_id)).fetchone() is not None

    def _busy(self, gateway_id: str) -> bool:
        return bool(self.db.execute("""SELECT
            EXISTS (SELECT 1 FROM inbox_items WHERE chat_id=:chat AND
                (origin!='web' OR state NOT IN ('done','failed','cancelled')))
            OR EXISTS (SELECT 1 FROM execution_turns e WHERE e.conversation_id=:chat AND
                (e.state!='terminal' OR e.delivery_state IN ('pending','sending','sent')
                OR EXISTS (SELECT 1 FROM related_work w WHERE w.execution_id=e.execution_id
                    AND w.state IN ('pendingInit','running','unknown'))
                OR EXISTS (SELECT 1 FROM resource_references r WHERE r.consumer=e.execution_id AND r.state='retained')))
            OR EXISTS (SELECT 1 FROM gateway_checkpoints WHERE key='web_goal:'||:chat)
            OR EXISTS (SELECT 1 FROM gateway_deliveries WHERE conversation_id=:chat
                AND (state IN ('planned','retryable','sending','uncertain') OR cleanup_state='pending'))""",
            {"chat": gateway_id}).fetchone()[0])

    def _queue_thread_operation(self, gateway_id: str, action: str, thread: str | None) -> None:
        self.db.execute("""INSERT INTO web_thread_operations(gateway_id,operation_id,thread_id,action) VALUES (?,?,?,?)
            ON CONFLICT(gateway_id) DO UPDATE SET operation_id=excluded.operation_id,thread_id=excluded.thread_id,
                action=excluded.action,attempt_after=0""", (gateway_id, secrets.token_urlsafe(18), thread, action))

    def next_thread_operation(self) -> tuple[str, str, str, str | None, bool] | None:
        """Escolhe a operação vigente sem manter o mutex durante a RPC."""
        with self.store.lock:
            rows = self.db.execute("""SELECT operation_id,gateway_id,action,thread_id FROM web_thread_operations
                WHERE attempt_after<=? ORDER BY attempt_after,rowid""", (time.time(),)).fetchall()
            for operation, gateway_id, action, thread in rows:
                if action != "delete":
                    if self._busy(gateway_id):
                        continue
                    thread = self._thread(gateway_id)
                shared = thread is not None and self._shared_thread(gateway_id, thread)
                return operation, gateway_id, action, thread, shared
        return None

    def thread_operations_pending(self) -> bool:
        with self.store.lock:
            return bool(self.db.execute("SELECT 1 FROM web_thread_operations LIMIT 1").fetchone())

    def finish_thread_operation(self, operation: str, *, missing_thread: str | None = None, retry: bool = False) -> None:
        """Confirma apenas a operação tentada, preservando uma preferência mais nova."""
        with self._write():
            if retry:
                self.db.execute("UPDATE web_thread_operations SET attempt_after=? WHERE operation_id=?", (time.time() + 10, operation))
                return
            if missing_thread is not None:
                self.db.execute("""UPDATE conversations SET codex_thread_id=NULL,instruction_baseline_hash=NULL
                    WHERE codex_thread_id=? AND chat_id=(SELECT gateway_id FROM web_thread_operations WHERE operation_id=?)""",
                    (missing_thread, operation))
            deleted = self.db.execute("""SELECT gateway_id,thread_id FROM web_thread_operations
                WHERE operation_id=? AND action='delete'""", (operation,)).fetchone()
            self.db.execute("DELETE FROM web_thread_operations WHERE operation_id=?", (operation,))
            if deleted:
                gateway_id, thread = deleted
                self.db.execute("DELETE FROM web_tool_predecessors WHERE gateway_id=? AND thread_id=?", (gateway_id, thread))
                self._queue_predecessor_delete(gateway_id)

    def _queue_predecessor_delete(self, gateway_id: str) -> None:
        row = self.db.execute("""SELECT thread_id FROM web_tool_predecessors WHERE gateway_id=?
            ORDER BY thread_id LIMIT 1""", (gateway_id,)).fetchone()
        if row:
            self._queue_thread_operation(gateway_id, "delete", row[0])

    def delete(self, owner: str, conversation: str, *, revision: int) -> None:
        """Remove a projeção e os dados de execução Web após confirmar a ociosidade."""
        if type(revision) is not int or not 1 <= revision <= MAX_CURSOR:
            raise WebConversationError("invalid_request", "Revisão da conversa inválida.")
        with self._write():
            owned = self._owned(owner, conversation)
            current = self._conversation(owned)
            if current["revision"] != revision:
                raise WebConversationError("revision_conflict", "As preferências da conversa mudaram.", current=current)
            gateway_id = owned[-2]
            if self._busy(gateway_id):
                raise WebConversationError("conversation_busy", "A conversa possui trabalho pendente ou em execução.")
            thread = self._thread(gateway_id)
            if thread and not self._shared_thread(gateway_id, thread):
                self._queue_thread_operation(gateway_id, "delete", thread)
            else:
                self.db.execute("DELETE FROM web_thread_operations WHERE gateway_id=?", (gateway_id,))
                self._queue_predecessor_delete(gateway_id)

            execution = "SELECT execution_id FROM execution_turns WHERE conversation_id=?"
            work = f"SELECT work_id FROM related_work WHERE execution_id IN ({execution})"
            self.db.execute(f"""DELETE FROM input_operation_rpcs WHERE operation_id IN (
                SELECT operation_id FROM input_operations WHERE execution_id IN ({execution})
            )""", (gateway_id,))
            self.db.execute(f"DELETE FROM input_operations WHERE execution_id IN ({execution})", (gateway_id,))
            self.db.execute(f"DELETE FROM related_work_monitor WHERE work_id IN ({work})", (gateway_id,))
            self.db.execute(f"DELETE FROM related_work_continuations WHERE work_id IN ({work})", (gateway_id,))
            self.db.execute(f"DELETE FROM related_work WHERE execution_id IN ({execution})", (gateway_id,))
            self.db.execute(f"DELETE FROM resource_references WHERE consumer IN ({execution})", (gateway_id,))
            self.db.execute("DELETE FROM gateway_deliveries WHERE conversation_id=?", (gateway_id,))
            self.db.execute("DELETE FROM web_activity WHERE inbox_id IN (SELECT id FROM inbox_items WHERE chat_id=?)", (gateway_id,))
            self.db.execute("DELETE FROM web_turn_files WHERE inbox_id IN (SELECT id FROM inbox_items WHERE chat_id=?)", (gateway_id,))
            self.db.execute("DELETE FROM web_turn_details WHERE inbox_id IN (SELECT id FROM inbox_items WHERE chat_id=?)", (gateway_id,))
            self.db.execute("DELETE FROM web_context_usage WHERE gateway_id=?", (gateway_id,))
            self.attachments.drop_conversation(conversation)
            self.db.execute("DELETE FROM web_queue_receipts WHERE conversation_id=?", (conversation,))
            self.db.execute("DELETE FROM web_messages WHERE conversation_id=?", (conversation,))
            self.store.learning.discard(gateway_id, delete=True)
            self.db.execute("DELETE FROM inbox_items WHERE chat_id=? AND origin='web'", (gateway_id,))
            self.db.execute("DELETE FROM execution_turns WHERE conversation_id=?", (gateway_id,))
            notification_store.discard_conversation(self.db, owner, conversation)
            self.db.execute("DELETE FROM web_conversations WHERE id=?", (conversation,))
            # Fences a finalizer that has already been scheduled with the old generation.
            self.db.execute("""UPDATE conversations SET generation=generation+1,codex_thread_id=NULL,
                instruction_baseline_hash=NULL WHERE chat_id=?""", (gateway_id,))

    def create(self, owner: str, title: str | None, *,
               defaults: tuple[str, str] | tuple[str, str, str] | None = None,
               show_activity: bool = False, reasoning_summary: str = "none", show_execution: bool = False,
               client_creation_id: str | None = None, project_id: str | None = None,
               model: str | None = None, reasoning_effort: str | None = None, service_tier: str | None = None,
               resolve_options: ExecutionOptions | None = None, learning_mode: str = "") -> dict[str, Any]:
        """Cria o vínculo uma vez, com conflito se um reenvio trocar o projeto."""
        _validate_owner(owner)
        if project_id is not None:
            _validate_id(project_id)
        _validate_option(model, "Modelo")
        _validate_option(reasoning_effort, "Esforço de raciocínio")
        _validate_option(service_tier, "Velocidade")
        auto_title = title is None
        if title is None:
            title = DEFAULT_TITLE
        else:
            _validate_text(title, MAX_TITLE, "Título")
            title = title.strip()
        if client_creation_id is None:
            identifier = secrets.token_urlsafe(18)
        else:
            if not isinstance(client_creation_id, str) or _CLIENT_CREATION_ID.fullmatch(client_creation_id) is None:
                raise WebConversationError("invalid_request", "Identificador de criação inválido.")
            key = f"onmyoji.web.create.v1:{owner}:{client_creation_id.lower()}"
            identifier = base64.urlsafe_b64encode(hashlib.sha256(key.encode("ascii")).digest()[:18]).decode("ascii")
        now = time.time()
        gateway_id = "web:" + identifier
        with self._write():
            if client_creation_id is not None and self.db.execute(
                "SELECT 1 FROM conversations WHERE chat_id=?", (gateway_id,)
            ).fetchone():
                # A linha do Gateway continua identificando uma conversa excluída.
                current = self._conversation(self._owned(owner, identifier))
                if self.store.learning.policy("chat:" + gateway_id)["mode"] != learning_mode:
                    raise WebConversationError("idempotency_conflict", "O modo de aprendizado da conversa mudou.", current=current)
                if current["project_id"] != project_id:
                    raise WebConversationError("idempotency_conflict", "A conversa já foi criada com outro projeto.", current=current)
                return current
            project = None
            if project_id is not None:
                self.store.projects.require_active(owner, project_id)
                if self.store.project_settings is not None:
                    self.store.projects.context(owner, project_id, self.store.project_settings())
                project = self.store.projects.get(owner, project_id)
            initial_model, initial_effort, initial_speed = (*defaults, "")[:3] if defaults is not None else (None, None, None)
            if any(value is not None for value in (model, reasoning_effort, service_tier)):
                if resolve_options is None:
                    raise WebConversationError("service_unavailable", "Opções de execução indisponíveis.")
                initial = {"execution_defaults": dict(zip(("model", "reasoning_effort", "service_tier"),
                                                           (initial_model, initial_effort, initial_speed)))} if defaults else {}
                resolve = self._resolve_with_defaults(resolve_options, initial, project)
                if hasattr(resolve, "with_speed"):
                    resolve.with_speed(model, reasoning_effort, service_tier, strict_speed=service_tier is not None)
                else:
                    resolve(model, reasoning_effort)
            self.db.execute("""INSERT INTO conversations(chat_id,generation,updated_at,initial_model,initial_effort,initial_service_tier)
                VALUES (?,0,?,?,?,?)""", (gateway_id, now, initial_model, initial_effort, initial_speed))
            self.db.execute("""INSERT INTO web_conversations(id,owner,gateway_id,title,title_search,created_at,updated_at,
                auto_title,show_activity,reasoning_summary,show_execution,project_id,model,reasoning_effort,service_tier)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (identifier, owner, gateway_id, title, _search_key(title), now, now, auto_title, show_activity,
                 reasoning_summary, show_execution, project_id, model, reasoning_effort, service_tier))
            if learning_mode:
                self.store.learning.update("chat:" + gateway_id, {"mode": learning_mode}, 0)
            return self._conversation(self._owned(owner, identifier))

    def fork_source(self, owner: str, conversation: str, message: str) -> tuple[str, str, str]:
        """Valida um ponto concluído do histórico e devolve gateway, thread e turno Codex."""
        _validate_id(message)
        with self.store.lock:
            owned = self._owned(owner, conversation)
            record = self._conversation(owned)
            self._check_writable(record)
            if record["project_id"] is not None:
                self.store.projects.require_active(owner, record["project_id"])
            gateway_id = owned[-2]
            if self._busy(gateway_id):
                raise WebConversationError("conversation_busy", "Aguarde a conclusão da resposta antes de ramificar.")
            point = self._fork_point(gateway_id, conversation, message)
            if point is None:
                raise WebConversationError("fork_unavailable", "Esta resposta ainda não pode ser ramificada.")
            return gateway_id, *point

    def _fork_point(self, gateway_id, conversation, message):
        return self.db.execute("""SELECT COALESCE(m.inherited_thread_id,e.thread_id),
                COALESCE(m.inherited_turn_id,e.turn_id)
            FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
            LEFT JOIN execution_turns e ON e.execution_id=i.execution_id
            WHERE m.conversation_id=:conversation AND m.id=:message AND m.role='assistant'
              AND m.intermediate=0 AND m.state='completed' AND i.state='done'
              AND (m.inherited_turn_id IS NOT NULL OR (e.state='terminal' AND
                   e.result IN ('completed','completed_silent') AND e.turn_id IS NOT NULL))
              AND (COALESCE(m.inherited_thread_id,e.thread_id)=:thread OR EXISTS (
                    SELECT 1 FROM web_tool_predecessors p WHERE p.gateway_id=:gateway
                    AND p.thread_id=COALESCE(m.inherited_thread_id,e.thread_id)))""",
            {"thread": self._thread(gateway_id), "gateway": gateway_id,
             "conversation": conversation, "message": message}).fetchone()

    def create_fork(self, owner: str, source: str, message: str, thread: str, title: str | None = None,
                    *, files=None) -> dict[str, Any]:
        """Cria uma conversa Web com projeção própria das mensagens herdadas pelo fork Codex."""
        _validate_id(message)
        if not isinstance(thread, str) or not thread:
            raise WebConversationError("fork_unavailable", "O Codex não retornou a nova thread.")
        with ExitStack() as cleanup:
            result = self._create_fork(owner, source, message, thread, title, files, cleanup)
            cleanup.pop_all()
            return result

    def _create_fork(self, owner, source, message, thread, title, files, cleanup):
        from .outbound import copy_composition

        with self._write():
            owned = self._owned(owner, source)
            project_id = dict(zip(_CATALOG_FIELDS, owned))["project_id"]
            if project_id is not None:
                self.store.projects.require_active(owner, project_id)
            source_gateway = owned[-2]
            if self._busy(source_gateway):
                raise WebConversationError("conversation_busy", "A conversa recebeu atividade; tente ramificar novamente.")
            target = self.db.execute("""SELECT reply.sequence,prompt.sequence FROM web_messages reply
                JOIN web_messages prompt ON prompt.inbox_id=reply.inbox_id AND prompt.role='user'
                WHERE reply.conversation_id=? AND reply.id=? AND reply.role='assistant' AND reply.intermediate=0
                  AND reply.state='completed'""",
                (source, message)).fetchone()
            if target is None:
                raise WebConversationError("fork_unavailable", "A resposta escolhida não está mais disponível.")
            point = self._fork_point(source_gateway, source, message)
            source_thread = point[0] if point else self._thread(source_gateway)
            new_id, now = secrets.token_urlsafe(18), time.time()
            title = _short_text(title.strip(), MAX_TITLE) if isinstance(title, str) and title.strip() else _short_text("Fork: " + owned[1], MAX_TITLE)
            gateway_id = "web:" + new_id
            self.db.execute("""INSERT INTO conversations(chat_id,generation,updated_at,codex_thread_id,initial_model,initial_effort,initial_service_tier)
                SELECT ?,0,?,?,initial_model,initial_effort,initial_service_tier FROM conversations WHERE chat_id=?""",
                (gateway_id, now, thread, source_gateway))
            self.db.execute("""INSERT INTO web_conversations(id,owner,gateway_id,title,title_search,created_at,updated_at,
                pinned,revision,auto_title,model,reasoning_effort,show_activity,archived,service_tier,reasoning_summary,show_execution,project_id,instructions)
                SELECT ?,?,?,?,?,?,?,0,1,0,model,reasoning_effort,show_activity,0,service_tier,reasoning_summary,show_execution,project_id,instructions
                FROM web_conversations WHERE id=?""",
                (new_id, owner, gateway_id, title, _search_key(title), now, now, source))
            self.db.execute("""INSERT INTO web_specialist_sessions(gateway_id,context_floor)
                SELECT ?,CASE WHEN b.clean=1 THEN ? ELSE MIN(?,s.context_floor) END
                FROM conversations c LEFT JOIN web_specialist_sessions s ON s.gateway_id=c.chat_id
                LEFT JOIN learning_boundaries b ON b.chat=c.chat_id AND b.generation=c.generation
                WHERE c.chat_id=? AND (b.clean=1 OR s.context_floor>0)""",
                            (gateway_id, target[0], target[0], source_gateway))
            rows = self.db.execute(f"""SELECT m.inbox_id,m.role,m.client_message_id,m.payload_hash,m.text,m.text_search,
                m.state,m.failure_code,m.created_at,m.updated_at,i.text,{_FORK_TURN},m.sequence,m.blocks,m.intermediate,
                m.id,json_extract(i.turn_context,'$.specialist'),json_extract(i.turn_context,'$.specialist_prompt'),a.author
                FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
                JOIN web_messages prompt ON prompt.inbox_id=m.inbox_id AND prompt.role='user'
                LEFT JOIN execution_turns e ON e.execution_id=i.execution_id
                LEFT JOIN web_specialist_replies a ON a.message_id=m.id
                WHERE m.conversation_id=:source AND m.log_only=0 AND m.state!='removed'
                  AND m.sequence<=:reply AND prompt.sequence<=:prompt ORDER BY m.sequence""",
                {"source": source, "reply": target[0], "prompt": target[1], "thread": source_thread}).fetchall()
            previous = self.store.learning.policy("chat:" + source_gateway)
            if previous["mode"]:
                self.store.learning.update("chat:" + gateway_id, {"mode": previous["mode"]}, 0)
            inbox_map: dict[str, str] = {}
            message_map = {row[-4]: secrets.token_urlsafe(18) for row in rows}

            def inherited_specialist(data):
                metadata = json.loads(data)
                parent = metadata.pop("continue_from_message_id", None)
                if parent in message_map:
                    metadata["continue_from_message_id"] = message_map[parent]
                return metadata

            for (old_inbox, role, client_id, payload_hash, text, search, state, failure, created, updated, inbox_text,
                 turn_id, sequence, blocks, intermediate, old_message, specialist, specialist_prompt, author) in rows:
                new_inbox = inbox_map.get(old_inbox)
                if new_inbox is None:
                    new_inbox = secrets.token_urlsafe(18)
                    inbox_map[old_inbox] = new_inbox
                    context = {}
                    if specialist:
                        context["specialist"] = inherited_specialist(specialist)
                    if specialist_prompt:
                        context["specialist_prompt"] = True
                    self.db.execute("""INSERT INTO inbox_items(id,chat_id,generation,text,attachment_ids,turn_context,
                        structured_content,state,created_at,origin) VALUES (?,?,0,?,'[]',?,'{}','done',?,'web')""",
                        (new_inbox, gateway_id, inbox_text, json.dumps(context, ensure_ascii=False), created))
                    self._copy_turn_details(old_inbox, new_inbox)
                new_message = message_map[old_message]
                self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,client_message_id,
                    payload_hash,text,text_search,state,failure_code,created_at,updated_at,inherited_thread_id,inherited_turn_id,
                    blocks,intermediate)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (new_id, sequence, new_message, new_inbox, role, client_id, payload_hash,
                     text, search, state, failure, created, updated, thread if turn_id else None, turn_id,
                     blocks, intermediate))
                if author and author != specialist:
                    self.db.execute("UPDATE web_specialist_replies SET author=? WHERE message_id=?",
                                    (json.dumps(inherited_specialist(author), ensure_ascii=False), new_message))
                if blocks is not None:
                    copy_composition(self, files, cleanup, owner, source, new_id, new_message, blocks, now)
            for sequence, text, created in self.db.execute("""SELECT sequence,text,created_at FROM web_model_changes
                    WHERE conversation_id=? AND sequence<=? ORDER BY sequence""", (source, target[0])).fetchall():
                self.db.execute("INSERT INTO web_model_changes VALUES (?,?,?,?,?)",
                                (new_id, sequence, secrets.token_urlsafe(18), text, created))
            interactions.copy_to_fork(self.db, source, new_id, target[0], message_map)
            return self._conversation(self._owned(owner, new_id))

    def _copy_turn_details(self, source: str, target: str) -> None:
        copied = self.db.execute("""INSERT INTO web_turn_details(inbox_id,plan,updated_at)
            SELECT ?,d.plan,d.updated_at FROM web_turn_details d JOIN inbox_items i ON i.id=d.inbox_id
            WHERE d.inbox_id=? AND d.execution_id IS i.execution_id""", (target, source))
        if copied.rowcount:
            files = self.db.execute("""SELECT path,kind,previous_path,added,removed,diff,truncated
                FROM web_turn_files WHERE inbox_id=?""", (source,)).fetchall()
            self.db.executemany("INSERT INTO web_turn_files VALUES (?,?,?,?,?,?,?,?,?)",
                                [(_turn_file_id(target, None, file[0]), target, *file) for file in files])

    def catalog(self, owner: str, *, q: str, cursor: str | None, limit: int, archived: bool,
                project: str | None = None, pinned: bool = False, project_archived: bool = False,
                event_type: str | None = None, specialist_id: str | None = None,
                specialist_project_id: str | None = None, has_specialist: bool | None = None) -> dict[str, Any]:
        _validate_owner(owner)
        _validate_page(0, limit)
        if not isinstance(q, str) or len(q) > MAX_SEARCH or type(archived) is not bool:
            raise WebConversationError("invalid_request", "Busca do catálogo inválida.")
        if event_type not in (None, "all", EMAIL_RECEIVED):
            raise WebConversationError("invalid_request", "Tipo de evento inválido.")
        if (has_specialist is not None and type(has_specialist) is not bool) or (
                specialist_id is not None and (has_specialist is not None or not isinstance(specialist_id, str)
                                                or not _SPECIALIST_ID.fullmatch(specialist_id))):
            raise WebConversationError("invalid_request", "Filtro de especialista inválido.")
        if specialist_project_id is not None:
            if specialist_id is None:
                raise WebConversationError("invalid_request", "Informe o especialista para filtrar por origem.")
            self.store.projects.get(owner, specialist_project_id)
        trimmed = q.strip()
        if trimmed:
            _validate_text(q, MAX_SEARCH, "Busca")
        search = _search_key(trimmed)
        cursor_scope = "\0" + search if archived else search
        if project is not None or pinned or project_archived:
            cursor_scope += f"\0{project or ''}\0{int(pinned)}\0{int(project_archived)}"
        if event_type is not None:
            cursor_scope += f"\0event_type\0{event_type}"
        if specialist_id is not None or has_specialist is not None:
            cursor_scope += f"\0specialist\0{specialist_id or ''}\0{has_specialist}"
            if specialist_project_id is not None:
                cursor_scope += f"\0{specialist_project_id}"
        query_key = hashlib.sha256(cursor_scope.encode("utf-8")).hexdigest()[:16]
        clauses, values = ["w.owner=?", "w.archived=?"], [owner, archived]
        if project == "none":
            clauses.append("w.project_id IS NULL")
        elif project is not None:
            self.store.projects.get(owner, project)
            clauses.append("w.project_id=?")
            values.append(project)
        if pinned:
            clauses.append("w.pinned=1")
        if project_archived:
            clauses.append("EXISTS (SELECT 1 FROM web_projects p WHERE p.id=w.project_id AND p.owner=w.owner AND p.archived=1)")
        if event_type == "all":
            clauses.append("w.event_type IS NOT NULL")
        elif event_type is not None:
            clauses.append("w.event_type=?")
            values.append(event_type)
        if specialist_id is not None or has_specialist is not None:
            author_filter = ""
            if specialist_id is not None:
                author_filter = " AND json_extract(a.author,'$.specialist_id')=? AND json_extract(a.author,'$.specialist_project_id') IS ?"
                values.extend((specialist_id, specialist_project_id))
            clauses.append(("NOT " if has_specialist is False else "") + f"""EXISTS (
                SELECT 1 FROM ({interactions.AUTHORS}) a WHERE a.conversation_id=w.id{author_filter})""")
        if cursor is not None:
            clauses.append("(w.pinned,w.updated_at,w.id)<(?,?,?)")
            values.extend(_catalog_boundary(cursor, query_key))
        if search:
            clauses.append("""(instr(w.title_search,?)>0 OR EXISTS (
                SELECT 1 FROM web_messages m WHERE m.conversation_id=w.id AND m.state!='removed' AND instr(m.text_search,?)>0)
                OR EXISTS (SELECT 1 FROM web_specialist_interactions x WHERE x.conversation_id=w.id
                           AND instr(web_interaction_search(x.header,x.body,?),?)>0))""")
            values.extend((search, search, interactions.current_protection(self.store), search))
        with self.store.lock:
            rows = self.db.execute(f"""SELECT {_CATALOG_COLUMNS} FROM web_conversations w WHERE {' AND '.join(clauses)}
                ORDER BY w.pinned DESC,w.updated_at DESC,w.id DESC LIMIT ?""", (*values, limit + 1)).fetchall()
            participants = self.db.execute(f"""SELECT author FROM (
                SELECT a.author,ROW_NUMBER() OVER (PARTITION BY json_extract(a.author,'$.specialist_id'),
                    json_extract(a.author,'$.specialist_project_id') ORDER BY a.created_at DESC,a.id DESC) position
                FROM ({interactions.AUTHORS}) a JOIN web_conversations w ON w.id=a.conversation_id WHERE w.owner=?)
                WHERE position=1 ORDER BY json_extract(author,'$.name') COLLATE NOCASE,
                    json_extract(author,'$.specialist_project_id'),json_extract(author,'$.specialist_id')""", (owner,)).fetchall()
        return {"conversations": [self._conversation(row) for row in rows[:limit]],
                "participants": [json.loads(row[0]) for row in participants],
                "next_cursor": _catalog_cursor(rows[limit - 1], query_key) if len(rows) > limit else None}

    def oldest_manually_unread(self, owner: str) -> dict[str, Any] | None:
        _validate_owner(owner)
        with self.store.lock:
            row = self.db.execute(f"""SELECT {_CATALOG_COLUMNS} FROM web_conversations w
                WHERE w.owner=? AND w.archived=0 AND w.last_read_sequence IS NULL
                ORDER BY w.unread_since, w.id LIMIT 1""", (owner,)).fetchone()
            return self._conversation(row) if row is not None else None

    def set_read_state(self, owner: str, conversation: str, *, sequence: int | None = None,
                       revision: int | None = None) -> dict[str, int | None]:
        """Grava a leitura observada ou remarca a conversa quando o cursor é nulo.

        Uma leitura com revisão superada devolve o estado vigente e preserva a
        marcação mais recente. Um cursor inválido gera ``invalid_request`` e uma
        conversa ausente ou de outro titular gera ``not_found``.
        """
        _validate_owner(owner)
        _validate_id(conversation)
        if sequence is not None and (type(sequence) is not int or not 0 <= sequence <= MAX_CURSOR
                                     or type(revision) is not int or not 0 <= revision <= MAX_CURSOR):
            raise WebConversationError("invalid_request", "Cursor ou revisão de leitura inválida.")
        with self._write():
            current = self.db.execute("SELECT read_revision,last_read_sequence FROM web_conversations WHERE owner=? AND id=?",
                                      (owner, conversation)).fetchone()
            if current is None:
                raise WebConversationError("not_found", "Conversa não encontrada.")
            current_revision, current_sequence = current
            if sequence is None or (revision == current_revision and (current_sequence is None or sequence > current_sequence)):
                if sequence and not self.db.execute("""SELECT 1 FROM web_messages WHERE conversation_id=?
                    AND sequence=? AND role='assistant' AND log_only=0""", (conversation, sequence)).fetchone():
                    raise WebConversationError("invalid_request", "O cursor não identifica uma resposta da conversa.")
                current_revision, current_sequence = current_revision + 1, sequence
                self.db.execute("""UPDATE web_conversations SET last_read_sequence=?,read_revision=?,
                    unread_since=CASE WHEN ? IS NULL THEN COALESCE(unread_since,?) END WHERE id=?""",
                                (current_sequence, current_revision, current_sequence, time.time(), conversation))
                if current_sequence:
                    notification_store.discard_conversation(self.db, owner, conversation)
            return {"revision": current_revision, "last_read_sequence": current_sequence}

    def update_preferences(self, owner: str, conversation: str, *, revision: int, title: str | None, pinned: bool | None,
                           model: object, reasoning_effort: object, show_activity: object, archived: object,
                           resolve_options: ExecutionOptions | None, service_tier: object = OMITTED,
                           reasoning_summary: object = OMITTED, show_execution: object = OMITTED,
                           instructions: object = OMITTED) -> dict[str, Any]:
        from .projects import project_instructions

        if (type(revision) is not int or not 1 <= revision <= MAX_CURSOR
                or (pinned is not None and type(pinned) is not bool)
                or any(value is not OMITTED and type(value) is not bool for value in (show_activity, show_execution, archived))
                or (reasoning_summary is not OMITTED and reasoning_summary not in WEB_REASONING_SUMMARIES)
                or (title is None and pinned is None and all(value is OMITTED for value in
                    (model, reasoning_effort, service_tier, show_activity, reasoning_summary, show_execution, archived, instructions)))):
            raise WebConversationError("invalid_request", "Preferências ou revisão inválidas.")
        _validate_option(model, "Modelo")
        _validate_option(reasoning_effort, "Esforço de raciocínio")
        _validate_option(service_tier, "Velocidade")
        if title is not None:
            _validate_text(title, MAX_TITLE, "Título")
            title = title.strip()
        with self._write():
            owned = self._owned(owner, conversation)
            current = self._conversation(owned)
            if revision != current["revision"]:
                raise WebConversationError("revision_conflict", "As preferências da conversa mudaram.", current=current)
            previous_auto_title = bool(owned[-3])
            project = self.store.projects.get(owner, current["project_id"]) if current["project_id"] is not None else None
            resolve_options = self._resolve_with_defaults(resolve_options, current, project)
            values = {
                "title": current["title"] if title is None else title,
                "pinned": current["pinned"] if pinned is None else pinned,
                "model": current["model"] if model is OMITTED else model,
                "reasoning_effort": current["reasoning_effort"] if reasoning_effort is OMITTED else reasoning_effort,
                "service_tier": current["service_tier"] if service_tier is OMITTED else service_tier,
                "show_activity": current["show_activity"] if show_activity is OMITTED else show_activity,
                "reasoning_summary": current["reasoning_summary"] if reasoning_summary is OMITTED else reasoning_summary,
                "show_execution": current["show_execution"] if show_execution is OMITTED else show_execution,
                "archived": current["archived"] if archived is OMITTED else archived,
                "instructions": current["instructions"] if instructions is OMITTED else project_instructions(instructions),
            }
            model_changed = (values["model"], values["reasoning_effort"]) != (current["model"], current["reasoning_effort"])
            speed_changed = values["service_tier"] != current["service_tier"]
            if ((model_changed or speed_changed)
                    and any(values[key] is not None for key in ("model", "reasoning_effort", "service_tier"))):
                if resolve_options is None:
                    raise WebConversationError("service_unavailable", "Opções de execução indisponíveis.")
                if hasattr(resolve_options, "with_speed"):
                    resolved = resolve_options.with_speed(values["model"], values["reasoning_effort"], values["service_tier"],
                                                          strict_speed=speed_changed)
                    if values["service_tier"] not in (None, "default") and resolved[2] == "default":
                        values["service_tier"], speed_changed = "default", True
                else:
                    resolve_options(values["model"], values["reasoning_effort"])
            if model_changed or speed_changed:
                def label(preferences):
                    model, effort = preferences["model"], preferences["reasoning_effort"]
                    defaults = getattr(resolve_options, "defaults", (None, None))
                    model = model or defaults[0]
                    efforts, default = getattr(resolve_options, "model_defaults", {}).get(model, ((), defaults[1]))
                    effort = effort if effort is not None else defaults[1] if defaults[1] in efforts else default
                    speed = preferences["service_tier"] or (defaults[2] if len(defaults) > 2 else "")
                    tiers = getattr(resolve_options, "model_tiers", {}).get(model)
                    if speed and tiers is not None and speed not in tiers:
                        speed = "default"
                    speed_label = getattr(resolve_options, "tier_labels", {}).get(speed, speed)
                    suffix = f" / {speed_label if speed not in ('', 'default') else 'Velocidade padrão'}" if speed or speed_changed else ""
                    return f"{model or 'Padrão da instância'} / {effort or 'padrão'}{suffix}"

                previous, selected = label(current), label(values)
                if previous != selected:
                    self.db.execute("INSERT INTO web_model_changes VALUES (?,?,?,?,?)",
                        (conversation, self._sequence(conversation), secrets.token_urlsafe(18),
                         f"{previous} → {selected}", time.time()))
            auto_title = previous_auto_title and title is None
            if auto_title != previous_auto_title or any(value != current[key] for key, value in values.items()):
                self.db.execute("""UPDATE web_conversations SET title=:title,title_search=:title_search,pinned=:pinned,
                    auto_title=:auto_title,model=:model,reasoning_effort=:reasoning_effort,service_tier=:service_tier,
                    show_activity=:show_activity,reasoning_summary=:reasoning_summary,show_execution=:show_execution,
                    archived=:archived,instructions=:instructions,
                    revision=revision+1 WHERE id=:id""", {**values, "title_search": _search_key(values["title"]),
                    "auto_title": auto_title, "id": conversation})
                if values["archived"] != current["archived"]:
                    if values["archived"]:
                        notification_store.discard_conversation(self.db, owner, conversation)
                    gateway_id = owned[-2]
                    thread = self._thread(gateway_id)
                    if thread or current["sync_pending"] or self._busy(gateway_id):
                        self._queue_thread_operation(gateway_id, "archive" if values["archived"] else "unarchive", thread)
                        current["sync_pending"] = True
                current.update(values, revision=revision + 1)
        return current

    def _message(self, conversation: str, message: str, activity_before: int | None = None, *,
                 export_activity: bool = False, protection: str = "hidden") -> dict[str, Any]:
        columns = _EXPORT_MESSAGE_COLUMNS if export_activity else _MESSAGE_COLUMNS
        visible = "AND m.state!='removed'" if export_activity else ""
        row = self.db.execute(f"SELECT {columns} {_MESSAGE_FROM} WHERE m.conversation_id=? AND m.id=? {visible}",
                              (conversation, message)).fetchone()
        if row is None:
            row = self.db.execute(f"SELECT {_MODEL_CHANGE_COLUMNS} FROM web_model_changes WHERE conversation_id=? AND id=?",
                                  (conversation, message)).fetchone()
        if row is None:
            row = self.db.execute(f"""SELECT {interactions.COLUMNS} FROM web_specialist_interactions
                WHERE conversation_id=? AND id=?""", (conversation, message)).fetchone()
            if row is None:
                raise WebConversationError("not_found", "Mensagem não encontrada.")
        return self._project_message(row, activity_before, export_activity=export_activity, protection=protection)

    def task_message_outcome(self, owner, conversation, client_message_id):
        """Consulta o resultado da mensagem inicial e das respostas na mesma conversa."""
        with self.store.lock:
            self._owned(owner, conversation)
            first = self.db.execute("""SELECT sequence FROM web_messages WHERE conversation_id=?
                AND client_message_id=?""", (conversation, client_message_id)).fetchone()
            if first is None:
                return None
            row = self.db.execute("""SELECT m.state,m.failure_code,a.text FROM web_messages m
                LEFT JOIN web_messages a ON a.inbox_id=m.inbox_id AND a.role='assistant' AND a.state='completed'
                WHERE m.conversation_id=? AND m.role='user' AND m.sequence>=? AND m.state!='removed'
                ORDER BY m.sequence DESC LIMIT 1""", (conversation, first[0])).fetchone()
            if row is None:
                return "failed", None, "Mensagem retirada da fila."
            state, failure, reply = row
            if state == "uncertain" or failure in ("outcome_unknown", "gateway_stopped"):
                return "uncertain", reply, failure
            return {"completed": "finished", "failed": "failed", "pending": "pending"}.get(state, "running"), reply, failure

    def _specialist_context_changed(self, recorded: dict) -> bool:
        """A fila mantém a origem admitida. A edição usará a pasta vigente, sem divulgar caminhos no histórico."""
        row = self.db.execute("SELECT workspace,specialists_folder FROM web_projects WHERE id=?", (recorded["id"],)).fetchone()
        if not row or row[1] != recorded.get("specialists_folder"):
            return True
        workspace = row[0]
        if workspace is None and self.store.project_settings is not None:
            workspace = str(self.store.project_settings().project)
        return workspace != recorded["workspace"]

    def _project_message(self, row: tuple[Any, ...], activity_before: int | None = None, *,
                         export_activity: bool = False, protection: str = "hidden") -> dict[str, Any]:
        message = _public_message(row[:-12])
        (voice_state, radio_reply, turn_context, activity_inbox, details_inbox, plan, details_updated,
         blocks, intermediate, media_final, queue, resume_token) = row[-12:]
        if message["role"] == "specialist_interaction":
            event = interactions.present(turn_context, message["text"], protection)
            message["text"] = event["payload"].get("summary", "") if event["phase"] == "response" else ""
            message["interaction"] = event
            return message
        if resume_token:
            message["resume_token"] = resume_token
        if queue == "queue":
            message["queue_revision"] = row[8]
        elif queue == "steer":
            message["queue_routing"] = True
        if media_final:
            message["media_final_id"] = media_final
        if intermediate:
            message["intermediate"] = True
        if blocks is not None:
            message["blocks"] = json.loads(blocks)
            for block in message["blocks"]:
                if block.get("answered") and not self.db.execute(
                    "SELECT 1 FROM web_messages WHERE id=? AND role='user' AND state!='removed'",
                    (block["answered"],),
                ).fetchone():
                    block.pop("answered")
                    block.pop("accepted_changes", None)
        context = json.loads(turn_context) if turn_context else {}
        if not isinstance(context, dict):
            context = {}
        if context.get("specialist"):
            message["specialist"] = context["specialist"]
            if (queue == "queue" and context["specialist"].get("specialist_project_id")
                    and self._specialist_context_changed(context["web_project"])):
                message["specialist_context_changed"] = True
        if context.get("specialist_prompt") is True:
            message["specialist_prompt"] = True
        if queue and context.get("specialist_error"):
            message["specialist_error"] = context["specialist_error"]
        stored_skills = context.get("web_skills")
        skill_ids = [skill["id"] for skill in stored_skills if isinstance(skill, dict)
                     and isinstance(skill.get("id"), str) and PUBLIC_ID.fullmatch(skill["id"])] if isinstance(stored_skills, list) else []
        if skill_ids:
            message["skill_ids"] = skill_ids
        if "web_block_reply" in context:
            message["block_reply"] = context["web_block_reply"]
        if context.get("web_planning") is True:
            message["planning"] = True
        if radio_reply:
            message["reply_mode"] = "radio"
        elif voice_state == "requested":
            message["reply_mode"] = "audio"
        if voice_state and message["role"] == "assistant":
            message["voice_state"] = voice_state
        if activity_inbox is not None:
            self._project_activity(message, activity_inbox, activity_before, export_activity=export_activity,
                                   protection=protection)
        if details_inbox is not None:
            files = [_public_turn_file(file) for file in self.db.execute("""SELECT
                id,path,kind,previous_path,added,removed,diff IS NOT NULL,truncated
                FROM web_turn_files WHERE inbox_id=? ORDER BY path""", (details_inbox,))]
            if plan is not None or files:
                message["turn_details"] = {"plan": json.loads(plan) if plan is not None else None, "files": files}
            message["updated_at"] = max(message["updated_at"], details_updated)
        if message["role"] == "user" or voice_state == "ready" or blocks is not None:
            attachments = self.attachments.for_message(message["id"])
            if attachments:
                message["attachments"] = attachments
                if message["role"] == "user":
                    notes = context.get("voice_note_ids")
                    if notes:
                        message["voice_note_ids"] = notes
                elif voice_state == "ready":
                    # A síntese é acrescentada depois de toda mídia original, inclusive de outros áudios.
                    narration = attachments[-1]
                    if narration["media_type"].startswith("audio/"):
                        message["narration_attachment_id"] = narration["id"]
                        message["narration_excerpt"] = narration["name"].startswith("Trecho da resposta.")
        return message

    def position_input(self, inbox: str, *, steering_execution: str | None = None) -> None:
        """A posição pública segue o processamento, nunca a chegada à fila."""
        row = self.db.execute("""SELECT m.conversation_id,m.id,m.sequence FROM web_messages m
            JOIN inbox_items i ON i.id=m.inbox_id WHERE i.id=? AND m.role='user'
            AND json_type(i.turn_context,'$.web_resume') IS NULL""", (inbox,)).fetchone()
        if row is None:
            return
        conversation, identifier, sequence = row
        latest = self._sequence(conversation) - 1
        now = time.time()
        self.db.execute("UPDATE web_messages SET sequence=?,created_at=?,updated_at=MAX(updated_at,?) WHERE id=?",
                        (latest + 1 if sequence < latest else sequence, now, now, identifier))
        if steering_execution:
            source = self.db.execute("""SELECT m.inbox_id FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
                WHERE m.role='user' AND i.execution_id=?
                ORDER BY m.sequence LIMIT 1""", (steering_execution,)).fetchone()[0]
            boundary = self.db.execute("SELECT COALESCE(MAX(sequence),0) FROM web_activity WHERE inbox_id=?", (source,)).fetchone()[0]
            self.db.execute("UPDATE web_messages SET activity_start=? WHERE id=?", (boundary, identifier))
        else:
            self.db.execute("UPDATE web_messages SET activity_start=NULL WHERE id=?", (identifier,))

    def _project_activity(self, message: dict[str, Any], inbox: str, before: int | None, *,
                          export_activity: bool, protection: str) -> None:
        # Correções compartilham a execução, mas dividem o log no ponto de entrada.
        peers = self.db.execute("""SELECT m.inbox_id,m.id,m.activity_start FROM web_messages m
            JOIN inbox_items i ON i.id=m.inbox_id WHERE m.role='user' AND m.state!='removed'
            AND i.execution_id=(SELECT execution_id FROM inbox_items WHERE id=?) ORDER BY m.sequence""", (inbox,)).fetchall()
        # Históricos anteriores à marcação mantêm a projeção legada.
        peers = peers[:1] + [peer for peer in peers[1:] if peer[2] is not None]
        start, end = 0, MAX_CURSOR
        if len(peers) > 1 and any(peer[1] == message['id'] for peer in peers):
            index = next(index for index, peer in enumerate(peers) if peer[1] == message['id'])
            inbox = peers[0][0]
            start = peers[index][2] if index else 0
            end = peers[index + 1][2] if index + 1 < len(peers) else end
            if index:
                message['activity_start'] = start
        rows = self.db.execute("""SELECT sequence,text,updated_at,kind,CASE WHEN NOT ? THEN details END FROM web_activity
            WHERE inbox_id=? AND sequence<? AND sequence>? AND sequence<=? ORDER BY sequence DESC LIMIT ?""",
            (export_activity, inbox, MAX_CURSOR if before is None else before, start, end, ACTIVITY_PAGE + 1))
        comments = []
        remaining = ACTIVITY_PAGE_BYTES
        for sequence, text, at, kind, details in rows:
            entry = {"id": sequence, "kind": kind, "text": text, "updated_at": at}
            if "specialist" in message:
                entry["specialist"] = message["specialist"]
            if details:
                entry["details"] = interactions.activity_details(json.loads(details), protection)
            remaining -= len(json.dumps(entry, ensure_ascii=False).encode("utf-8")) + 1
            if len(comments) == ACTIVITY_PAGE or (comments and remaining < 0):
                message["activity_before"] = comments[-1]["id"]
                break
            comments.append(entry)
        if comments:
            message["activity"] = list(reversed(comments))
            message["updated_at"] = max(message["updated_at"], comments[0]["updated_at"])

    def message(self, owner: str, conversation: str, message: str, *, activity_before: int | None = None,
                export_activity: bool = False) -> dict[str, Any]:
        _validate_id(message)
        if activity_before is not None and (type(activity_before) is not int or not 1 <= activity_before <= MAX_CURSOR):
            raise WebConversationError("invalid_request", "Cursor de comentários inválido.")
        protection = interactions.current_protection(self.store)
        with self.store.lock:
            self._owned(owner, conversation)
            return self._message(conversation, message, activity_before, export_activity=export_activity, protection=protection)

    def turn_file(self, owner: str, conversation: str, message: str, file_id: str) -> dict[str, Any]:
        """Entrega o diff sob demanda usando o mesmo vínculo público da mensagem."""
        if not all(isinstance(value, str) and PUBLIC_ID.fullmatch(value) for value in (conversation, message, file_id)):
            raise WebConversationError("not_found", "Arquivo do turno não encontrado.")
        with self.store.lock:
            self._owned(owner, conversation)
            row = self.db.execute("""SELECT f.id,f.path,f.kind,f.previous_path,f.added,f.removed,
                    f.diff IS NOT NULL,f.truncated,f.diff
                FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
                JOIN web_turn_details d ON d.inbox_id=i.id AND d.execution_id IS i.execution_id
                JOIN web_turn_files f ON f.inbox_id=d.inbox_id
                WHERE m.conversation_id=? AND m.id=? AND m.role='user' AND f.id=?""",
                (conversation, message, file_id)).fetchone()
            if row is None:
                raise WebConversationError("not_found", "Arquivo do turno não encontrado.")
            result = _public_turn_file(row[:-1])
            if row[-1] is not None:
                result["diff"] = row[-1]
            return result

    def _context_usage(self, gateway_id: str, generation: int) -> dict[str, Any] | None:
        row = self.db.execute("""SELECT u.used_tokens,u.context_window,u.percent_used
            FROM web_context_usage u JOIN conversations c ON c.chat_id=u.gateway_id AND c.codex_thread_id=u.thread_id
            WHERE u.gateway_id=? AND u.generation=?""", (gateway_id, generation)).fetchone()
        return dict(zip(("used_tokens", "context_window", "percent_used"), row)) if row is not None else None

    def queue_revision(self, gateway_id: str, generation: int) -> str:
        """A revisão muda a cada nova parada, inclusive quando a fila já estava pausada."""
        row = self.db.execute("SELECT revision FROM web_queue_pauses WHERE gateway_id=? AND generation=?",
                              (gateway_id, generation)).fetchone()
        return row[0] if row else ""

    def update_specialist(self, execution: str, specialist: dict) -> None:
        """Registra o contrato efetivo antes da chamada, sem alterar a seleção admitida."""
        with self._write():
            row = self.db.execute("""SELECT id,turn_context FROM inbox_items
                WHERE execution_id=? AND origin='web' AND route!='steer' AND state='running'""",
                                  (execution,)).fetchone()
            if not row:
                raise WebConversationError("specialist_unavailable", "Execução indisponível.")
            context = json.loads(row[1])
            selected = context.get("specialist")
            if not selected:
                raise WebConversationError("specialist_unavailable", "A solicitação não possui um especialista.")
            context["specialist"] = _specialist_metadata(
                _specialist_selection(selected), specialist, selected.get("continue_from_message_id"))
            context.pop("specialist_error", None)
            self.db.execute("UPDATE inbox_items SET turn_context=? WHERE id=?",
                            (json.dumps(context, ensure_ascii=False), row[0]))
            self.db.execute("UPDATE web_messages SET updated_at=? WHERE inbox_id=? AND role='user'", (time.time(), row[0]))

    def mark_specialist_failure(self, execution: str, reason: str = "specialist_unavailable") -> bool:
        """Retém a entrada e pausa a fila apenas se a tentativa ainda não enviou qualquer RPC de input."""
        with self._write():
            row = self.db.execute("""SELECT i.id,i.chat_id,i.generation FROM inbox_items i
                JOIN conversations c ON c.chat_id=i.chat_id AND c.generation=i.generation
                JOIN execution_turns e ON e.execution_id=i.execution_id AND e.generation=i.generation
                WHERE i.execution_id=? AND i.state='running' AND i.origin='web' AND i.route='queue'
                  AND e.state='starting' AND e.turn_id IS NULL AND e.user_cancelled=0 AND e.web_stop_requested=0
                  AND (json_type(i.turn_context,'$.specialist')='object' OR ?='specialist_session_failure')
                  AND json_type(i.turn_context,'$.web_goal') IS NULL
                  AND NOT EXISTS (SELECT 1 FROM input_operations o WHERE o.execution_id=e.execution_id)""",
                                  (execution, reason)).fetchone()
            if not row:
                return False
            inbox, gateway_id, generation = row
            now = time.time()
            self.db.execute("""UPDATE execution_turns SET state='terminal',result='not_sent',delivery_state='suppressed',
                completed_at=? WHERE execution_id=?""", (now, execution))
            self.db.execute("""UPDATE inbox_items SET state='pending',execution_id=NULL,turn_context=
                json_set(turn_context,'$.specialist_error',?) WHERE id=?""", (reason, inbox))
            self.db.execute("""UPDATE web_delegation_roots SET state='answered'
                WHERE execution=? AND reply_inbox=? AND state='running'""", (execution, inbox))
            self.db.execute("""INSERT OR REPLACE INTO web_queue_pauses(gateway_id,generation,revision,execution_id)
                VALUES (?,?,?,?)""", (gateway_id, generation, secrets.token_urlsafe(18), execution))
            self.store._touch_web_queue_revision(inbox)
            return True

    def turn_control(self, gateway_id: str, generation: int) -> dict:
        """Projeta a execução da geração corrente sem expor a thread ou a época do Codex."""
        from ..specialists.delegation import waiting_control
        revision = self.queue_revision(gateway_id, generation)
        if waiting := waiting_control(self.db, gateway_id, generation):
            return {"queue_paused": True, "queue_revision": revision, "turn_control": waiting}
        row = self.db.execute("""SELECT e.execution_id,e.state,e.web_stop_requested OR e.web_interrupt_code IS NOT NULL,
                json_type(i.turn_context,'$.web_goal')='object' OR json_extract(i.turn_context,'$.web_goal_continuation')=1,
                EXISTS (SELECT 1 FROM gateway_checkpoints g WHERE g.key='web_goal:'||e.conversation_id
                    AND e.process_epoch=?
                    AND json_extract(g.value,'$.thread')=e.thread_id AND json_extract(g.value,'$.epoch')=e.process_epoch
                    AND json_extract(g.value,'$.generation')=e.generation),
                json_extract(i.turn_context,'$.specialist')
            FROM execution_turns e JOIN inbox_items i ON i.execution_id=e.execution_id
            WHERE e.conversation_id=? AND e.generation=? AND i.origin='web' AND i.route!='steer'
            AND i.chat_id=e.conversation_id AND i.generation=e.generation
            ORDER BY e.rowid DESC LIMIT 1""", (self._native_goal_epoch, gateway_id, generation)).fetchone()
        control = None
        if row:
            execution, state, interrupt, goal, goal_reserved, specialist = row
            # Uma meta nativa conserva a vaga também entre dois turnos automáticos.
            if state != "terminal" or (goal and goal_reserved):
                if state in ("uncertain", "reconciling"):
                    status = "uncertain"
                elif state == "interrupting" or interrupt:
                    status = "stopping"
                else:
                    status = "running"
                control = {"token": execution, "state": status, "kind": "goal" if goal else "turn"}
                if specialist:
                    control["specialist"] = json.loads(specialist)
                if status == "uncertain":
                    control["interrupt_requested"] = bool(interrupt)
        return {"queue_paused": bool(revision), "queue_revision": revision, "turn_control": control}

    def _composer_snapshot(self, conversation: str, gateway_id: str, generation: int) -> dict[str, Any]:
        pending = self.db.execute(f"""SELECT {_MESSAGE_COLUMNS},COUNT(*) OVER () {_MESSAGE_FROM}
            WHERE m.conversation_id=? AND i.generation=?
            AND (({_QUEUED_WEB_INPUT} AND i.route='queue') OR ({_STEERING_WEB_INPUT}))
            ORDER BY (i.route='steer'),i.global_sequence""", (conversation, generation))
        queued, count, remaining = [], 0, MAX_HISTORY_BYTES
        for row in pending:
            count = row[-1]
            message = self._project_message(row[:-1])
            remaining -= len(json.dumps(message, ensure_ascii=False).encode("utf-8")) + 1
            if queued and remaining < 0:
                break
            queued.append(message)
        latest = self.db.execute(f"""SELECT {_MESSAGE_PUBLIC_COLUMNS},json_extract(i.turn_context,'$.web_planning'),
            json_extract(i.turn_context,'$.specialist') {_MESSAGE_FROM}
            WHERE m.conversation_id=? AND i.generation=? AND {_WEB_USER_INPUT} AND m.state!='removed'
            ORDER BY CASE WHEN m.state NOT IN ('completed','failed')
                AND (i.state IN ('running','accepted','uncertain','uncertain_legacy')
                    OR e.state IN ('uncertain','reconciling')) THEN 0 ELSE 1 END,m.sequence DESC LIMIT 1""",
            (conversation, generation)).fetchone()
        status = _public_message(latest[:-2]) if latest else None
        if status is not None and latest[-2] == 1:
            status["planning"] = True
        if status is not None and latest[-1]:
            status["specialist"] = json.loads(latest[-1])
        return {
            **self.turn_control(gateway_id, generation),
            "queued_message": queued[0] if queued else None,
            "queued_messages": queued, "queued_count": count,
            "composer_status": {key: status[key] for key in ("id", "sequence", "state", "failure_code", "planning", "specialist") if key in status}
            if status else None,
        }

    def history(self, owner: str, conversation: str, *, after: int | None, before: int | None, limit: int,
                export_activity: bool = False) -> dict[str, Any]:
        """Entrega uma janela crescente. A exportação inclui a atividade pública já registrada."""
        if before is not None and (after is not None or before == 0):
            raise WebConversationError("invalid_request", "Cursor de histórico inválido.")
        position = before if before is not None else after
        _validate_page(0 if position is None else position, limit)
        order = "ASC" if after is not None else "DESC"
        if after is not None:
            boundary, parameters = "WHERE sequence>?", (after,)
        elif before is not None:
            boundary, parameters = "WHERE sequence<?", (before,)
        else:
            boundary, parameters = "", ()
        columns = _EXPORT_MESSAGE_COLUMNS if export_activity else _MESSAGE_COLUMNS
        history_query = f"""SELECT {columns} {_MESSAGE_FROM} WHERE m.conversation_id=? AND m.state!='removed'
            UNION ALL SELECT {_MODEL_CHANGE_COLUMNS} FROM web_model_changes WHERE conversation_id=?
            UNION ALL SELECT {interactions.COLUMNS} FROM web_specialist_interactions WHERE conversation_id=?"""
        sources = (conversation, conversation, conversation)
        protection = interactions.current_protection(self.store)
        with self.store.lock:
            owned = self._owned(owner, conversation)
            context_usage = self._context_usage(owned[-2], owned[-1])
            cursor = self.db.execute(f"""SELECT * FROM ({history_query})
                {boundary} ORDER BY sequence {order} LIMIT ?""", (*sources, *parameters, limit))
            messages, remaining = [], MAX_HISTORY_BYTES
            for row in cursor:
                message = self._project_message(row, export_activity=export_activity, protection=protection)
                remaining -= len(json.dumps(message, ensure_ascii=False).encode("utf-8")) + 1
                if messages and remaining < 0:
                    break
                messages.append(message)
            if after is None:
                messages.reverse()
            previous = None
            has_newer = False
            if messages:
                first, last = messages[0]["sequence"], messages[-1]["sequence"]
                if self.db.execute(f"SELECT 1 FROM ({history_query}) WHERE sequence<? LIMIT 1",
                                   (*sources, first)).fetchone():
                    previous = first
                if position is not None:
                    has_newer = self.db.execute(f"SELECT 1 FROM ({history_query}) WHERE sequence>? LIMIT 1",
                                                (*sources, last)).fetchone() is not None
            composer = {} if export_activity else self._composer_snapshot(conversation, owned[-2], owned[-1])
        return {"conversation": self._conversation(owned), "messages": messages, "context_usage": context_usage,
                "interaction_protection": protection,
                **composer, "next_cursor": messages[-1]["sequence"] if messages else after or 0,
                "previous_cursor": previous, "has_older": previous is not None, "has_newer": has_newer}

    def resume_target(self, owner: str, conversation: str, message: str, token: str) -> WebResumeTarget | None:
        """Vincula a retentativa ao aviso e à execução que o originou."""
        _validate_id(message)
        _validate_id(token)
        with self.store.lock:
            owned = self._owned(owner, conversation)
            self._check_writable(self._conversation(owned))
            row = self.db.execute(f"""SELECT i.id,i.chat_id,i.generation,e.thread_id,e.turn_id,e.process_epoch,
                (SELECT o.client_message_id FROM input_operations o WHERE o.execution_id=e.execution_id
                    AND o.inbox_id=i.id AND o.method='turn/start' AND o.state IN ('accepted','uncertain')
                    ORDER BY o.created_at DESC LIMIT 1),e.response_schema,i.turn_context,e.silent_completion,
                ({_UNSENT_WEB_TURN}),COALESCE(m.failure_code='empty_result',0)
                {_MESSAGE_FROM} WHERE m.conversation_id=? AND m.id=? AND e.execution_id=? AND {_RESUMABLE_WEB_TURN}""",
                (conversation, message, token)).fetchone()
            return WebResumeTarget(*row[:8], json.loads(row[8]), *map(bool, row[9:])) if row else None

    def requeue_web_turn(self, conversation: str, message: str, token: str, target: WebResumeTarget, turn: str | None) -> None:
        """Recoloca a entrada original na fila. O chamador revalida o aviso sob o lock."""
        with self._write():
            current = self.db.execute("SELECT codex_thread_id FROM conversations WHERE chat_id=? AND generation=?",
                                      (target.conversation, target.generation)).fetchone()
            if turn is not None and current != (target.thread,):
                raise WebConversationError("resume_unavailable", "A conversa original do Codex ficou indisponível.")
            if self.db.execute("""SELECT 1 FROM execution_turns other JOIN execution_turns previous ON previous.execution_id=?
                WHERE other.conversation_id=previous.conversation_id AND other.generation=previous.generation
                AND other.execution_id<>previous.execution_id AND
                    (other.state IN ('starting','active','interrupting','uncertain','reconciling')
                     OR (other.created_at>previous.created_at AND other.turn_id IS NOT NULL)) LIMIT 1""", (token,)).fetchone():
                raise WebConversationError("resume_superseded", "A conversa já tem outra execução.")
            if self.db.execute("""SELECT 1 FROM inbox_items WHERE chat_id=? AND id<>?
                AND state IN ('uncertain','uncertain_legacy') LIMIT 1""", (target.conversation, target.inbox)).fetchone():
                raise WebConversationError("resume_history_unavailable", "Há entradas pendentes de confirmação nesta conversa.")
            now = time.time()
            context = target.context
            if turn is not None:
                context = {**context, "web_resume": {"thread": target.thread, "turn": turn}}
            # Uma retomada explícita mantém o saldo original mesmo se o Gateway reiniciou.
            self.db.execute("""UPDATE web_delegation_roots SET state='answered',reply_inbox=?
                WHERE execution=? AND gateway_id=? AND generation=?""",
                (target.inbox, token, target.conversation, target.generation))
            self.db.execute("""UPDATE input_operations SET state='resolved',reason='web_resume',updated_at=?
                WHERE execution_id=? AND inbox_id=? AND state IN ('accepted','uncertain','dispatching')""",
                (now, token, target.inbox))
            self.db.execute("""UPDATE execution_turns SET result=CASE WHEN state='terminal' THEN result ELSE 'interrupted' END,
                state='terminal',delivery_state='done',completed_at=COALESCE(completed_at,?) WHERE execution_id=?""", (now, token))
            self.db.execute("""UPDATE inbox_items SET state='pending',execution_id=NULL,failure_reason=NULL,turn_context=?
                WHERE id=?""", (json.dumps(context, ensure_ascii=False), target.inbox))
            self.db.execute("UPDATE web_messages SET state='pending',failure_code=NULL,updated_at=? WHERE id=?", (now, message))
            self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))

    def _existing_receipt(self, conversation: str, client_message_id: str, fingerprint: str) -> dict | None:
        parameters = (conversation, client_message_id)
        prior = self.db.execute("""SELECT id,payload_hash FROM web_messages WHERE conversation_id=? AND client_message_id=?
            UNION ALL SELECT message_id,payload_hash FROM web_queue_receipts WHERE conversation_id=? AND client_message_id=?""",
            (*parameters, *parameters)).fetchone()
        if prior is None:
            return None
        if not hmac.compare_digest(prior[1], fingerprint):
            raise WebConversationError("idempotency_conflict", "A solicitação já foi usada para outro conteúdo.")
        return {**self._message(conversation, prior[0]), "client_message_id": client_message_id}

    def _append_to_queue(self, conversation: str, generation: int, client_message_id: str, fingerprint: str,
                         text: str, identifiers: list[str], submitted: dict[str, Any],
                         attachment_batch_limit: int, attachment_count_limit: int) -> dict[str, Any] | None:
        from .skills import MAX_SELECTED_SKILLS

        queued = self.db.execute(f"""SELECT m.id,m.updated_at,i.id,i.text,i.attachment_ids,i.turn_context,
            ({_QUEUED_WEB_INPUT} AND i.route='queue' AND {_MUTABLE_WEB_INPUT})
            FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
            WHERE m.conversation_id=? AND m.role='user' AND i.generation=? AND i.state='pending'
            ORDER BY m.sequence DESC LIMIT 1""",
            (conversation, generation)).fetchone()
        if queued is None or not queued[-1]:
            return None
        message, updated, inbox, old_text, old_attachments, raw_context, _ = queued
        context = json.loads(raw_context)
        if context.get("web_separate") or context.get("specialist") or context.get("specialist_prompt") or not self.store.learning.can_append(
                inbox, "web:" + conversation, generation, submitted):
            return None
        if any(context.get(key) != submitted.get(key) for key in
               ("web_execution", "web_project", "web_instructions", "web_planning", "web_radio_reply")):
            return None
        combined = "\n\n".join(part for part in (old_text, text) if part.strip())
        files = list(dict.fromkeys([*json.loads(old_attachments), *identifiers]))
        if len(combined) > MAX_TEXT or len(files) > attachment_count_limit:
            raise WebConversationError("queue_limit", "O texto ou a quantidade de anexos excede o limite da mensagem na fila.")

        voice_notes = set(context.get("voice_note_ids", ())).union(submitted.get("voice_note_ids", ()))
        ordered_notes = [identifier for identifier in files if identifier in voice_notes]
        self.attachments.validate_for_submission(conversation, generation, files, batch_bytes=attachment_batch_limit,
                                                 voice_notes=ordered_notes, pending_message=message)
        context["has_text"] = bool(combined)
        if ordered_notes:
            context["voice_note_ids"] = ordered_notes
        if selected_skills := submitted.get("web_skills"):
            selected = {(skill.get("id"), None if skill.get("id") else skill.get("name")): skill
                        for skill in (*context.get("web_skills", ()), *selected_skills)}
            if len(selected) > MAX_SELECTED_SKILLS:
                raise WebConversationError("queue_limit", "A quantidade de skills excede o limite da mensagem na fila.")
            context["web_skills"] = list(selected.values())
        if submitted.get("web_voice_reply"):
            context["web_voice_reply"] = True
        now = max(time.time(), math.nextafter(updated, math.inf))
        self.db.execute("UPDATE inbox_items SET text=?,attachment_ids=?,turn_context=? WHERE id=?",
                        (combined, json.dumps(files), json.dumps(context, ensure_ascii=False), inbox))
        voice_requested = context.get("web_voice_reply") or context.get("web_radio_reply")
        self.db.execute("UPDATE web_messages SET text=?,text_search=?,updated_at=?,voice_state=? WHERE id=?",
                        (combined, _search_key(combined), now, "requested" if voice_requested else None, message))
        self.attachments.attach(message, files)
        self.db.execute("INSERT INTO web_queue_receipts VALUES (?,?,?,?)", (conversation, client_message_id, message, fingerprint))
        self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
        return {**self._message(conversation, message), "client_message_id": client_message_id}

    def queue_action(self, owner: str, conversation: str, message: str, action: str, *, revision: float,
                     steering_available: Callable[[str], bool] | None = None) -> dict[str, Any]:
        """Altera somente um envio Web aguardando reserva e exige sua revisão observada."""
        _validate_id(message)
        if action not in ("edit", "discard", "steer") or type(revision) not in (int, float) or not 0 < revision <= sys.float_info.max:
            raise WebConversationError("invalid_request", "Ação ou revisão da fila inválida.")
        if action == "steer" and steering_available is not None:
            with self.store.lock:
                self._owned(owner, conversation)
            if not steering_available(conversation):
                raise WebConversationError("steer_unavailable", "A conversa não tem um turno ativo para orientar.")
        with self._write():
            owned = self._owned(owner, conversation)
            self._check_writable(self._conversation(owned))
            current = self._message(conversation, message)
            if current.get("queue_revision") != revision:
                raise WebConversationError("revision_conflict", "A mensagem na fila mudou. Consulte seu estado atual.", current=current)
            inbox, raw_context = self.db.execute("""SELECT i.id,i.turn_context FROM web_messages m
                JOIN inbox_items i ON i.id=m.inbox_id WHERE m.id=?""", (message,)).fetchone()
            now = max(time.time(), math.nextafter(float(revision), math.inf))
            if action == "steer":
                if self.queue_revision(owned[-2], owned[-1]):
                    raise WebConversationError("steer_unavailable", "A fila desta conversa está pausada.")
                target = self.db.execute(f"""SELECT e.execution_id, (SELECT i.turn_context
                    FROM inbox_items i JOIN web_messages m ON m.inbox_id=i.id
                    WHERE i.execution_id=e.execution_id AND i.generation=e.generation AND {_WEB_USER_INPUT}
                    ORDER BY m.sequence LIMIT 1) FROM execution_turns e
                    WHERE e.conversation_id=? AND e.generation=? AND e.state='active'
                    AND e.thread_id IS NOT NULL AND e.turn_id IS NOT NULL AND e.user_cancelled=0
                    ORDER BY e.created_at DESC LIMIT 1""", (owned[-2], owned[-1])).fetchone()
                if target is None or target[1] is None:
                    raise WebConversationError("steer_unavailable", "A conversa não tem um turno ativo para orientar.")
                context = json.loads(raw_context)
                target_context = json.loads(target[1])
                selection = _specialist_selection(context.get("specialist"))
                if selection != _specialist_selection(target_context.get("specialist")) or (
                        selection and selection.project_id and any(
                            context["web_project"].get(key) != target_context["web_project"].get(key)
                            for key in ("workspace", "specialists_folder"))):
                    raise WebConversationError("steer_specialist_conflict", "O turno atual tem outro destinatário ou trabalho.")
                if any((context.get(key) is True) != (target_context.get(key) is True)
                       for key in ("web_planning", "web_radio_reply")):
                    raise WebConversationError("steer_mode_conflict", "A mensagem está em outro modo e será mantida na fila.")
                context["web_steer_execution"] = target[0]
                self.db.execute("UPDATE inbox_items SET route='steer',turn_context=? WHERE id=?",
                                (json.dumps(context, ensure_ascii=False), inbox))
                self.db.execute("UPDATE web_messages SET updated_at=? WHERE id=?", (now, message))
            else:
                self.attachments.release_queue_message(message, discard=action == "discard", now=now)
                self.db.execute("""UPDATE web_delegation_roots SET state='cancelled'
                    WHERE reply_inbox=? AND state='answered'""", (inbox,))
                self.db.execute("UPDATE inbox_items SET state='cancelled',failure_reason='cancelled',attachment_ids='[]' WHERE id=?",
                                (inbox,))
                self.db.execute("UPDATE web_messages SET state='removed',failure_code=?,updated_at=? WHERE id=?",
                                (action, now, message))
            self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
            return self._message(conversation, message)

    def _specialist_origin(self, conversation: str, message: str, *, required: bool) -> _SpecialistSelection | None:
        """Uma continuação pertence à resposta pública do mesmo chat e à sua janela de contexto."""
        row = self.db.execute("""SELECT a.author, m.sequence, COALESCE(s.context_floor,0), b.clean
            FROM web_messages m JOIN web_conversations w ON w.id=m.conversation_id
            JOIN conversations c ON c.chat_id=w.gateway_id
            LEFT JOIN web_specialist_replies a ON a.message_id=m.id
            LEFT JOIN web_specialist_sessions s ON s.gateway_id=w.gateway_id
            LEFT JOIN learning_boundaries b ON b.chat=w.gateway_id AND b.generation=c.generation
            WHERE m.conversation_id=? AND m.id=? AND m.role='assistant' AND m.state='completed'
            AND m.intermediate=0 AND m.log_only=0""", (conversation, message)).fetchone()
        if row and row[0] and row[1] > row[2] and not row[3]:
            return _specialist_selection(json.loads(row[0]))
        if required or (row and row[0]):
            raise WebConversationError("continuation_unavailable", "A resposta não permite continuar com o especialista.")
        return None

    def submit(self, owner: str, conversation: str, client_message_id: str, text: str, *, limit: int,
               global_limit: int, resolve_options: ExecutionOptions | None, attachment_ids: list[str] | None,
               attachment_batch_limit: int, reply_mode: str = "text", voice_note_ids: list[str] | None = None,
               require_voice_session: Callable[[], None] | None = None,
               skill_ids: list[str] | None = None, resolve_skills: SkillSelection | None = None,
               suggest_title: bool = False, block_reply: dict | None = None,
               attachment_count_limit: int | None = None, planning: bool = False,
               planning_available: bool = True, specialist_id: str | None = None,
               work_id: str | None = None, specialist_project_id: str | None = None, continue_from_message_id: str | None = None,
               specialist_prompt: bool = False, resolve_specialist: SpecialistResolver | None = None) -> dict[str, Any]:
        from ..telegram_persistence import GatewayPersistenceError
        from .attachments import MAX_MESSAGE_ATTACHMENTS
        from .skills import validate_skill_ids

        attachment_count_limit = MAX_MESSAGE_ATTACHMENTS if attachment_count_limit is None else attachment_count_limit
        _validate_id(client_message_id)
        if not isinstance(text, str) or reply_mode not in REPLY_MODES or type(planning) is not bool:
            raise WebConversationError("invalid_request", "Mensagem inválida.")
        identifiers = [] if attachment_ids is None else attachment_ids
        if (not isinstance(identifiers, list) or len(identifiers) > attachment_count_limit or
                any(not isinstance(value, str) or PUBLIC_ID.fullmatch(value) is None for value in identifiers) or
                len(set(identifiers)) != len(identifiers)):
            raise WebConversationError("invalid_attachments", "Lista de anexos inválida.")
        notes = [] if voice_note_ids is None else voice_note_ids
        if (not isinstance(notes, list) or len(notes) > len(identifiers) or any(not isinstance(value, str) for value in notes)
                or notes != [identifier for identifier in identifiers if identifier in notes]):
            raise WebConversationError("invalid_attachments", "As notas de voz devem pertencer à mensagem e seguir a ordem de envio.")
        requested_skills = validate_skill_ids(skill_ids)
        if identifiers and len(text) <= MAX_TEXT and not text.strip():
            text = ""
        encoded_text = _validate_text(text, MAX_TEXT, "Mensagem") if text or not (identifiers or block_reply) else b""
        # A chave de texto das mensagens antigas permanece válida e não colide com lotes de anexos.
        payload = (b"\0" + json.dumps([text, identifiers], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                   if identifiers else encoded_text)
        if reply_mode == "audio":
            payload = b"\0voice\0" + payload
        elif reply_mode == "radio":
            payload = b"\0radio\0" + payload
        if require_voice_session is not None:
            # A sessão pode mudar na reconexão. A mesma nota continua com o mesmo recibo.
            payload = b"\0voice-session\0" + payload
        if notes:
            payload = b"\0voice-notes\0" + json.dumps(notes, separators=(",", ":")).encode("ascii") + b"\0" + payload
        if requested_skills:
            payload = b"\0skills\0" + json.dumps(requested_skills, separators=(",", ":")).encode("ascii") + b"\0" + payload
        if block_reply is not None:
            from ..execution_gateway.response import MAX_REPLY_BYTES

            if (text or notes or reply_mode == "audio" or requested_skills or not isinstance(block_reply, dict)
                    or set(block_reply) != {"message_id", "block_id", "value"}):
                raise WebConversationError("invalid_block_reply", "A ação deve responder a um único bloco.")
            _validate_id(block_reply["message_id"])
            _validate_id(block_reply["block_id"])
            encoded_reply = json.dumps(block_reply, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded_reply) > MAX_REPLY_BYTES:
                raise WebConversationError("invalid_block_reply", "A resposta do bloco ultrapassa o limite.")
            payload = b"\0block\0" + encoded_reply + b"\0" + payload
        if planning:
            payload = b"\0planning\0" + payload
        selection = None
        if specialist_id is not None or work_id is not None or specialist_project_id is not None:
            if not isinstance(specialist_id, str) or not _SPECIALIST_ID.fullmatch(specialist_id):
                raise WebConversationError("invalid_specialist", "Informe um especialista válido.")
            if work_id is not None and (not isinstance(work_id, str) or not _SPECIALIST_ID.fullmatch(work_id)):
                raise WebConversationError("invalid_specialist", "Identificador de trabalho inválido.")
            if specialist_project_id is not None and (not isinstance(specialist_project_id, str)
                                                       or not PUBLIC_ID.fullmatch(specialist_project_id)):
                raise WebConversationError("invalid_specialist", "Identificador do projeto do especialista inválido.")
            selection = _SpecialistSelection(specialist_id, work_id, specialist_project_id)
        if type(specialist_prompt) is not bool:
            raise WebConversationError("invalid_specialist", "Origem de prompt inválida.")
        if continue_from_message_id is not None:
            _validate_id(continue_from_message_id)
            if block_reply is not None and block_reply["message_id"] != continue_from_message_id:
                raise WebConversationError("invalid_specialist", "A continuação deve apontar para a mensagem do bloco.")
        if selection or continue_from_message_id or specialist_prompt:
            # Mantém os recibos globais anteriores ao catálogo por projeto.
            target = selection[:2] if selection and selection.project_id is None else selection
            identity = json.dumps([target, continue_from_message_id, specialist_prompt], separators=(",", ":")).encode("ascii")
            payload = b"\0specialist\0" + identity + b"\0" + payload
        fingerprint = hashlib.sha256(payload).hexdigest()
        selected_skills = []
        specialist = None
        source = continue_from_message_id or (block_reply["message_id"] if block_reply else None)
        selection_error = None
        specialist_project = None
        if resolve_skills is not None or selection or source:
            with self.store.lock:
                owned = self._owned(owner, conversation)
                if prior := self._existing_receipt(conversation, client_message_id, fingerprint):
                    return prior
                if source:
                    inherited = self._specialist_origin(conversation, source, required=continue_from_message_id is not None)
                    if selection and selection != inherited:
                        raise WebConversationError("invalid_specialist", "O destinatário diverge da resposta de origem.")
                    selection = inherited
                if selection and selection.project_id is not None:
                    specialist_project = self._project_snapshot(owner, dict(zip(_CATALOG_FIELDS, owned)))
                    _check_specialist_project(specialist_project, selection.project_id)
            try:
                if selection:
                    if resolve_specialist is None:
                        raise WebConversationError("specialist_unavailable", "Catálogo de especialistas indisponível.")
                    metadata = (resolve_specialist(selection.identifier, selection.work, specialist_project)
                                if specialist_project is not None else resolve_specialist(selection.identifier, selection.work))
                    specialist = _specialist_metadata(selection, metadata, source)
                if resolve_skills is not None:
                    selected_skills = resolve_skills()
            except WebConversationError as error:
                # Outra requisição pode obter a mesma seleção e concluir enquanto a consulta falha.
                selection_error = error
        with self._write():
            owned = self._owned(owner, conversation)
            auto_title, gateway_id, generation = owned[-3:]
            if prior := self._existing_receipt(conversation, client_message_id, fingerprint):
                return prior
            preferences = self._conversation(owned)
            self._check_writable(preferences)
            if planning and not planning_available:
                raise WebConversationError("planning_unavailable", "O modo Planejamento está indisponível neste Codex.")
            if block_reply is not None:
                source_blocks, source_block, text = self._block_reply(conversation, block_reply, identifiers)
            if requested_skills and resolve_skills is None:
                raise WebConversationError("skills_unavailable", "O catálogo de skills do Codex está indisponível.")
            if selection_error is not None:
                raise selection_error
            if specialist and source:
                self._specialist_origin(conversation, source, required=True)
            project = self._project_snapshot(owner, preferences)
            if specialist_project is not None and specialist_project != project:
                raise WebConversationError("project_context_changed", "O projeto foi alterado. Confira o especialista e reenvie.")
            if resolve_skills is not None and getattr(resolve_skills, "project", project) != project:
                raise WebConversationError("project_context_changed", "O projeto foi alterado. Confira a seleção de skills e reenvie.")
            resolve_options = self._resolve_with_defaults(resolve_options, preferences, project)
            model, effort, speed = (preferences[key] for key in ("model", "reasoning_effort", "service_tier"))
            context: dict[str, Any] = {"source_trust": "AUTHORIZED_USER", "has_text": bool(text),
                                       **self._execution_context(project, preferences)}
            if specialist:
                context["specialist"] = specialist
            if specialist_prompt:
                context["specialist_prompt"] = True
            if planning:
                context["web_planning"] = True
            if block_reply is not None:
                from ..specialists.delegation import link_decision
                link_decision(self.db, gateway_id, generation, block_reply, context)
                context["web_block_reply"] = {key: block_reply[key] for key in ("message_id", "block_id")}
            if selected_skills:
                context["web_skills"] = selected_skills
            if notes:
                context["voice_note_ids"] = notes
            if reply_mode == "audio":
                context["web_voice_reply"] = True
            elif reply_mode == "radio":
                # Só a opção de áudio pede concisão ao agente. O rádio adapta a narração após o turno.
                context["web_radio_reply"] = True
            if resolve_options is not None:
                if hasattr(resolve_options, "with_speed"):
                    actual_model, actual_effort, actual_speed = resolve_options.with_speed(model, effort, speed)
                else:
                    actual_model, actual_effort = resolve_options(model, effort)
                    actual_speed = ""
                context["web_execution"] = {"model": actual_model, "reasoning_effort": actual_effort,
                                            "show_activity": preferences["show_activity"]}
                if actual_speed:
                    context["web_execution"]["service_tier"] = actual_speed
                if preferences["reasoning_summary"] != "none":
                    context["web_execution"]["reasoning_summary"] = preferences["reasoning_summary"]
            elif model is not None or effort is not None or speed is not None:
                raise WebConversationError("service_unavailable", "Opções de execução indisponíveis.")
            if require_voice_session is not None:
                require_voice_session()
            if (require_voice_session is not None or specialist or specialist_prompt or self.queue_revision(gateway_id, generation)
                    or self.db.execute("""SELECT 1 FROM web_delegation_roots WHERE gateway_id=?
                        AND generation=? AND state IN ('waiting','answered')""", (gateway_id, generation)).fetchone()):
                context["web_separate"] = True
            elif block_reply is None:
                if appended := self._append_to_queue(conversation, generation, client_message_id, fingerprint, text, identifiers,
                                                     context, attachment_batch_limit, attachment_count_limit):
                    return appended
            self.attachments.validate_for_submission(conversation, generation, identifiers, batch_bytes=attachment_batch_limit,
                                                     voice_notes=notes)
            try:
                inbox = self.store._enqueue(gateway_id, generation, text, identifiers, context,
                                            source=f"{gateway_id}:{client_message_id}", route="queue", limit=limit,
                                            origin="web", global_limit=global_limit)
            except GatewayPersistenceError as error:
                raise WebConversationError("capacity_exceeded", str(error)) from error
            if inbox is None:
                raise WebConversationError("idempotency_conflict", "A solicitação já está associada a outra mensagem.")
            identifier, now = secrets.token_urlsafe(18), time.time()
            self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,client_message_id,
                payload_hash,text,text_search,state,created_at,updated_at,voice_state,radio_reply)
                VALUES (?,?,?,?,'user',?,?,?,?,'pending',?,?,?,?)""",
                (conversation, self._sequence(conversation), identifier, inbox, client_message_id, fingerprint,
                 text, _search_key(text), now, now, "requested" if reply_mode != "text" else None, reply_mode == "radio"))
            self.attachments.attach(identifier, identifiers)
            self.store.learning.admit(inbox, gateway_id, generation, "web", context)
            if block_reply is not None:
                source_block["answered"] = identifier
                if source_block["type"] == "grid":
                    source_block["accepted_changes"] = block_reply["value"]["changes"]
                self.db.execute("UPDATE web_messages SET blocks=?,updated_at=? WHERE conversation_id=? AND id=?",
                                (json.dumps(source_blocks, ensure_ascii=False), now, conversation, block_reply["message_id"]))
            if auto_title and not preferences.get("notification") and not self.db.execute(
                "SELECT 1 FROM web_messages WHERE conversation_id=? AND role='user' AND state!='removed' AND id<>? LIMIT 1",
                (conversation, identifier),
            ).fetchone():
                attachments = self.attachments.for_message(identifier) if not text else []
                if text:
                    first_line = next(line for line in text.splitlines() if line.strip())
                else:
                    initial = attachments[0]
                    first_line = "Mensagem de áudio" if initial["media_type"].startswith("audio/") else initial["name"]
                title = _short_text(first_line, MAX_AUTO_TITLE)
                self.db.execute("""UPDATE web_conversations SET title=?,title_search=?,updated_at=?,auto_title=?,revision=revision+1
                    WHERE id=?""", (title, _search_key(title), now, suggest_title, conversation))
            else:
                self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
            return self._message(conversation, identifier)

    def _block_reply(self, conversation, reply, attachments):
        from ..execution_gateway.response import interaction_text
        from .attachments import RASTER_FORMATS

        row = self.db.execute("""SELECT blocks FROM web_messages WHERE conversation_id=? AND id=?
            AND role='assistant' AND state='completed' AND intermediate=0 AND log_only=0""", (conversation, reply["message_id"])).fetchone()
        blocks = json.loads(row[0]) if row and row[0] else []
        block = next((value for value in blocks if value.get("id") == reply["block_id"]), None)
        if block is None:
            raise WebConversationError("not_found", "Bloco da conversa não encontrado.")
        if block.get("answered") and self.db.execute(
            "SELECT 1 FROM web_messages WHERE conversation_id=? AND id=? AND role='user' AND state!='removed'",
            (conversation, block["answered"]),
        ).fetchone():
            raise WebConversationError("block_already_answered", "Este bloco já foi respondido.")
        try:
            text = interaction_text(block, reply["value"], len(attachments))
            _validate_text(text, MAX_TEXT, "Resposta do bloco")
        except (ValueError, WebConversationError) as error:
            raise WebConversationError("invalid_block_reply", str(error)) from error
        if block["type"] == "image_edit":
            row = self.db.execute("SELECT media_type FROM web_attachments WHERE conversation_id=? AND id=?",
                                  (conversation, attachments[0])).fetchone()
            if not row or row[0] not in RASTER_FORMATS:
                raise WebConversationError("invalid_block_reply", "O anexo deve ser uma imagem.")
        return blocks, block, text

    def next_automatic_title(self, *, audio_inbox: str | None = None) -> tuple[str, str, str] | None:
        """Obtém a notificação publicada, o primeiro pedido ou os nomes de seus anexos."""
        if audio_inbox is None:
            ready = """(m.text<>'' OR i.state IN ('done','failed','cancelled','uncertain','uncertain_legacy')
                OR NOT EXISTS(SELECT 1 FROM web_attachments a WHERE a.message_id=m.id AND a.media_type LIKE 'audio/%'))"""
            parameters = ()
        else:
            ready = "c.notification=0 AND m.inbox_id=? AND m.text=''"
            parameters = (audio_inbox,)
        with self.store.lock:
            row = self.db.execute(f"""SELECT c.id,m.id,m.text FROM web_conversations c
                JOIN web_messages m ON m.id=({_AUTOMATIC_TITLE_SOURCE})
                JOIN inbox_items i ON i.id=m.inbox_id
                WHERE c.auto_title=1 AND {ready} ORDER BY c.created_at,c.id LIMIT 1""", parameters).fetchone()
            if row is None:
                return None
            conversation, message, text = row
            if not text:
                documents = [entry["name"] for entry in self.attachments.for_message(message)
                             if not entry["media_type"].startswith("audio/")]
                if documents:
                    text = "Arquivos anexados: " + ", ".join(documents)
            return conversation, message, text

    def finish_automatic_title(self, conversation: str, message: str, title: str | None) -> bool:
        """Consome a sugestão sem sobrescrever renomeações nem movimentar o catálogo."""
        with self._write():
            current = self.db.execute(f"""SELECT c.title FROM web_conversations c WHERE c.id=? AND c.auto_title=1
                AND ?=({_AUTOMATIC_TITLE_SOURCE})""", (conversation, message)).fetchone()
            if current is None:
                return False
            previous, = current
            effective = title or previous
            self.db.execute("""UPDATE web_conversations SET title=?,title_search=?,auto_title=0,revision=revision+?
                WHERE id=?""", (effective, _search_key(effective), effective != previous, conversation))
            return True

    def enqueue_goal(self, owner: str, conversation: str, request: dict, resolve_options, *, limit: int) -> None:
        """Admite a ação de meta na mesma fila da conversa Web e captura suas preferências."""
        with self._write():
            owned = self._owned(owner, conversation)
            _, gateway_id, generation = owned[-3:]
            preferences = self._conversation(owned)
            self._check_writable(preferences)
            if self.goal_pending(conversation):
                raise WebConversationError("goal_busy", "Já há uma alteração de meta aguardando execução.")
            project = self._project_snapshot(owner, preferences)
            context = {"source_trust": "AUTHORIZED_USER", "web_goal": {**request, "owner": owner},
                       **self._execution_context(project, preferences)}
            specialist = context["web_goal"].pop("specialist", None)
            if specialist:
                if "specialist_project_id" in specialist:
                    _check_specialist_project(project, specialist["specialist_project_id"])
                context["specialist"] = specialist
            resolve = self._resolve_with_defaults(resolve_options, preferences, project)
            if resolve is not None:
                model, effort, speed = (preferences[key] for key in ("model", "reasoning_effort", "service_tier"))
                if hasattr(resolve, "with_speed"):
                    model, effort, speed = resolve.with_speed(model, effort, speed)
                else:
                    model, effort = resolve(model, effort)
                context["web_execution"] = {"model": model, "reasoning_effort": effort, "show_activity": preferences["show_activity"],
                                            **({"service_tier": speed} if speed else {})}
                if preferences["reasoning_summary"] != "none":
                    context["web_execution"]["reasoning_summary"] = preferences["reasoning_summary"]
            text = "Retomar meta" if request["action"] == "resume" else "Meta: " + request["objective"]
            self._goal_input(conversation, gateway_id, generation, text, context, limit=limit)

    def goal_pending(self, conversation: str) -> bool:
        with self.store.lock:
            return self.db.execute("""SELECT 1 FROM web_conversations w JOIN conversations c ON c.chat_id=w.gateway_id
                JOIN inbox_items i ON i.chat_id=c.chat_id AND i.generation=c.generation
                WHERE w.id=? AND i.state IN ('pending','running') AND i.origin='web'
                AND json_type(i.turn_context,'$.web_goal')='object' LIMIT 1""", (conversation,)).fetchone() is not None

    def has_native_goal_history(self, gateway_id: str, generation: int) -> bool:
        with self.store.lock:
            return self.db.execute("""SELECT 1 FROM inbox_items WHERE chat_id=? AND generation=? AND origin='web'
                AND json_type(turn_context,'$.web_goal')='object' LIMIT 1""", (gateway_id, generation)).fetchone() is not None

    def reserve_native_goal(self, gateway_id: str, generation: int, thread: str, epoch: str) -> None:
        with self._write():
            if not self.db.execute("SELECT 1 FROM conversations WHERE chat_id=? AND generation=? AND codex_thread_id=?",
                                   (gateway_id, generation, thread)).fetchone():
                raise WebConversationError("goal_conflict", "A conversa mudou antes da ativação da meta.")
            self.db.execute("INSERT OR REPLACE INTO gateway_checkpoints VALUES (?,?)",
                            ("web_goal:" + gateway_id, json.dumps({"generation": generation, "thread": thread, "epoch": epoch})))
            self._native_goal_epoch = epoch

    def release_native_goal(self, gateway_id: str, thread: str, *, epoch: str | None = None) -> None:
        with self._write():
            self.db.execute("""DELETE FROM gateway_checkpoints WHERE key=? AND json_extract(value,'$.thread')=?
                AND (? IS NULL OR json_extract(value,'$.epoch')=?)""", ("web_goal:" + gateway_id, thread, epoch, epoch))

    def native_goal_turn(self, owner: str, conversation: str, generation: int, thread: str, epoch: str, turn: str,
                         timeout: float | None, *, execution_context: dict | None = None) -> tuple[str, str, str] | None:
        """Materializa uma continuação já iniciada pelo Codex, com a mesma identidade do Gateway."""
        with self._write():
            owned = self._owned(owner, conversation)
            gateway_id, current_generation = owned[-2:]
            self._check_writable(self._conversation(owned))
            if current_generation != generation or self._thread(gateway_id) != thread:
                return None
            if self.db.execute("""SELECT 1 FROM execution_turns WHERE conversation_id=? AND generation=?
                    AND process_epoch=? AND thread_id=? AND turn_id=?""", (gateway_id, generation, epoch, thread, turn)).fetchone():
                return None
            inbox = self._goal_input(conversation, gateway_id, generation, "Continuação da meta",
                                     {"source_trust": "AUTHORIZED_USER", "web_goal_continuation": True, **(execution_context or {})})
            execution = self.store.reserve(gateway_id, generation, inbox, timeout)
            self.store.bind(execution, epoch, thread, turn)
            operation = self.store.operation(inbox, execution, "thread/goal/continue", turn)
            self.store.operation_result(operation, "accepted")
            return inbox, execution, operation

    def _goal_input(self, conversation: str, gateway_id: str, generation: int, text: str, context: dict, *, limit: int = 50) -> str:
        if revision := self.queue_revision(gateway_id, generation):
            context["web_goal_pause"] = revision
        identifier = secrets.token_urlsafe(18)
        try:
            inbox = self.store._enqueue(gateway_id, generation, text, [], context,
                                        source=f"{gateway_id}:{identifier}", route="queue", limit=limit, origin="web")
        except GatewayPersistenceError as error:
            raise WebConversationError("capacity_exceeded", str(error)) from error
        if inbox is None:
            raise WebConversationError("goal_busy", "A solicitação de meta já foi admitida.")
        now = time.time()
        self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,client_message_id,payload_hash,
                text,text_search,state,created_at,updated_at) VALUES (?,?,?,?,'user',?,?,?,?,'pending',?,?)""",
            (conversation, self._sequence(conversation), identifier, inbox, identifier,
             hashlib.sha256(text.encode("utf-8")).hexdigest(), text, _search_key(text), now, now))
        self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
        return inbox

    def record_activity(self, execution_id: str, item_id: str, *, kind: str, text: str,
                        details: dict[str, Any] | None = None) -> bool:
        """Registra atividade visível do turno em ordem e atualiza o estado das operações."""
        if (not isinstance(item_id, str) or not 1 <= len(item_id) <= 512
                or kind not in ("commentary", "reasoning_summary", "execution") or not isinstance(text, str)):
            return False
        text = text.strip()
        if len(text) > MAX_ACTIVITY:
            text = text[: MAX_ACTIVITY - 1].rstrip() + "…"
        try:
            _validate_text(item_id, 512, "Item")
            _validate_text(text, MAX_ACTIVITY, "Atividade")
        except WebConversationError:
            return False
        with self._write():
            cursor = self.db.execute("""INSERT INTO web_activity(inbox_id,sequence,item_id,text,updated_at,kind,details)
                SELECT i.id,(SELECT COALESCE(MAX(sequence),0)+1 FROM web_activity WHERE inbox_id=i.id),:item,:text,:at,:kind,:details
                FROM execution_turns e
                JOIN inbox_items i ON i.execution_id=e.execution_id AND i.origin='web' AND i.state IN ('running','accepted')
                JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
                JOIN web_conversations w ON w.id=m.conversation_id
                JOIN conversations c ON c.chat_id=w.gateway_id AND c.chat_id=e.conversation_id
                WHERE e.execution_id=:execution AND e.state IN ('active','interrupting') AND e.turn_id IS NOT NULL
                    AND e.user_cancelled=0 AND c.generation=e.generation AND i.generation=e.generation
                    AND ((:kind='commentary' AND w.show_activity=1)
                        OR (:kind='reasoning_summary' AND w.reasoning_summary!='none')
                        OR (:kind='execution' AND w.show_execution=1))
                ON CONFLICT(inbox_id,item_id) DO UPDATE SET text=excluded.text,updated_at=excluded.updated_at,details=excluded.details
                    WHERE web_activity.kind='execution' AND excluded.kind='execution'
                        AND (web_activity.text!=excluded.text OR web_activity.details IS NOT excluded.details)""",
                {"item": item_id, "text": text, "at": time.time(), "kind": kind, "execution": execution_id,
                 "details": json.dumps(details, ensure_ascii=True) if details is not None else None})
            return cursor.rowcount != 0

    def _active_telemetry(self, inbox: str, execution: str) -> tuple[str, int, str, str | None] | None:
        return self.db.execute("""SELECT c.chat_id,c.generation,e.thread_id,c.codex_thread_id
            FROM execution_turns e
            JOIN inbox_items i ON i.execution_id=e.execution_id AND i.origin='web' AND i.state IN ('running','accepted')
            JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            JOIN web_conversations w ON w.id=m.conversation_id AND w.gateway_id=i.chat_id
            JOIN conversations c ON c.chat_id=w.gateway_id AND c.chat_id=e.conversation_id
            WHERE i.id=? AND e.execution_id=? AND e.state IN ('active','interrupting')
                AND e.turn_id IS NOT NULL AND e.thread_id IS NOT NULL AND e.user_cancelled=0
                AND c.generation=e.generation AND i.generation=e.generation""", (inbox, execution)).fetchone()

    def _touch_turn_details(self, inbox: str, execution: str) -> None:
        row = self.db.execute("SELECT execution_id FROM web_turn_details WHERE inbox_id=?", (inbox,)).fetchone()
        if row is not None and row[0] != execution:
            self.db.execute("DELETE FROM web_turn_files WHERE inbox_id=?", (inbox,))
            self.db.execute("DELETE FROM web_turn_details WHERE inbox_id=?", (inbox,))
        self.db.execute("""INSERT INTO web_turn_details(inbox_id,execution_id,updated_at) VALUES (?,?,?)
            ON CONFLICT(inbox_id) DO UPDATE SET updated_at=excluded.updated_at""", (inbox, execution, time.time()))

    def record_turn_plan(self, inbox_id: str, execution_id: str, plan: dict) -> bool:
        """Substitui o plano por um retrato público do turno Web vigente."""
        public = _turn_plan(plan)
        if public is None and (not isinstance(plan, dict) or plan.get("steps") != []):
            return False
        encoded = json.dumps(public, ensure_ascii=False) if public is not None else None
        with self._write():
            if self._active_telemetry(inbox_id, execution_id) is None:
                return False
            self._touch_turn_details(inbox_id, execution_id)
            self.db.execute("UPDATE web_turn_details SET plan=? WHERE inbox_id=?", (encoded, inbox_id))
            return True

    def record_turn_files(self, inbox_id: str, execution_id: str, files: list, *, replace_all: bool = False) -> bool:
        """Aplica arquivos de um item ou substitui o conjunto por um diff completo."""
        if not isinstance(files, list):
            return False
        incoming = {file[0]: file for value in files[:MAX_TURN_FILES] if (file := _turn_file(value)) is not None}
        if not incoming and (files or not replace_all):
            return False
        with self._write():
            if self._active_telemetry(inbox_id, execution_id) is None:
                return False
            self._touch_turn_details(inbox_id, execution_id)
            if replace_all:
                self.db.execute("DELETE FROM web_turn_files WHERE inbox_id=?", (inbox_id,))
            stored = {row[0] for row in self.db.execute("SELECT path FROM web_turn_files WHERE inbox_id=?", (inbox_id,))}
            rows = []
            for path, file in incoming.items():
                if path in stored or len(stored) < MAX_TURN_FILES:
                    stored.add(path)
                    rows.append((_turn_file_id(inbox_id, execution_id, path), inbox_id, *file))
            self.db.executemany("""INSERT INTO web_turn_files VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(inbox_id,path) DO UPDATE SET kind=excluded.kind,previous_path=excluded.previous_path,
                added=excluded.added,removed=excluded.removed,diff=excluded.diff,truncated=excluded.truncated""", rows)
            return True

    def record_context_usage(self, inbox_id: str, execution_id: str, usage: dict) -> bool:
        """Guarda a medição válida mais recente da thread Web atual."""
        if not isinstance(usage, dict):
            return False
        used = _telemetry_integer(usage.get("used_tokens"))
        if used is None:
            return False
        window = _telemetry_integer(usage.get("context_window"), 1)
        percent = _telemetry_integer(usage.get("percent_used")) if window is not None else None
        if percent is not None:
            percent = min(percent, 100)
        with self._write():
            active = self._active_telemetry(inbox_id, execution_id)
            if active is None or active[2] != active[3]:
                return False
            gateway_id, generation, thread, _ = active
            self.db.execute("""INSERT INTO web_context_usage(gateway_id,generation,thread_id,used_tokens,context_window,percent_used)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(gateway_id) DO UPDATE SET generation=excluded.generation,thread_id=excluded.thread_id,
                used_tokens=excluded.used_tokens,context_window=excluded.context_window,percent_used=excluded.percent_used""",
                (gateway_id, generation, thread, used, window, percent))
            return True

    def finish_steered_input(self, inbox: str, execution: str) -> None:
        """Reflete a resposta do turno em um direcionamento confirmado, inclusive após ACK tardio."""
        result = self.db.execute("""SELECT original.state,original.failure_code,original.updated_at
            FROM execution_turns e JOIN inbox_items initial ON initial.execution_id=e.execution_id
            JOIN web_messages original ON original.inbox_id=initial.id AND original.role='user'
            WHERE e.execution_id=? AND e.state='terminal' AND initial.origin='web' AND initial.route!='steer'
              AND original.state IN ('completed','failed') ORDER BY original.sequence LIMIT 1""", (execution,)).fetchone()
        if result is not None:
            self.db.execute("""UPDATE web_messages SET state=?,failure_code=?,updated_at=MAX(updated_at,?)
                WHERE inbox_id=? AND role='user' AND state IN ('pending','uncertain') AND EXISTS(
                    SELECT 1 FROM inbox_items WHERE id=? AND execution_id=? AND origin='web' AND route='steer'
                      AND state IN ('accepted','done'))""", (*result, inbox, inbox, execution))

    def finish(self, execution: str, *, state: str, text: str = "", failure_code: str = "",
               media_final: bool = False, response=None, recover_web_output: bool = False) -> None:
        """Materializa resposta Web na mesma transação da terminalidade do turno."""
        if state not in {"completed", "failed", "uncertain"}:
            raise ValueError("Estado de projeção Web inválido.")
        row = self.db.execute("""SELECT m.conversation_id,m.inbox_id,m.state,e.state,e.user_cancelled,c.generation,i.generation,
                m.voice_state,m.radio_reply,m.failure_code
            FROM execution_turns e JOIN inbox_items i ON i.execution_id=e.execution_id AND i.origin='web' AND i.route!='steer'
            JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            JOIN conversations c ON c.chat_id=e.conversation_id WHERE e.execution_id=? ORDER BY m.sequence LIMIT 1""",
            (execution,)).fetchone()
        if row is None:
            return
        (conversation, inbox, previous, ledger_state, cancelled, generation, submitted_generation,
         voice_state, radio_reply, previous_failure) = row
        if ledger_state != ("uncertain" if state == "uncertain" else "terminal"):
            return
        if cancelled or generation != submitted_generation:
            state, failure_code = "failed", "cancelled"
        publish = previous not in {"completed", "failed"} or (
            recover_web_output and state == "completed" and previous == "failed" and previous_failure != "cancelled"
        )
        if state == "completed" and media_final and publish:
            published = self.db.execute("""UPDATE web_messages SET intermediate=0,log_only=0,updated_at=?,
                radio_reply=?,voice_state=? WHERE id=(
                SELECT id FROM web_messages WHERE inbox_id=? AND intermediate=1 ORDER BY sequence DESC LIMIT 1)""",
                (time.time(), radio_reply, "pending" if radio_reply else None, inbox)).rowcount
            if not published:
                state, failure_code = "failed", "empty_result"
        elif state == "completed" and not text.strip() and response is None:
            state, failure_code = "failed", "empty_result"
        if publish:
            from ..specialists.delegation import finish_delegations, pending_decision

            if ledger_state == "terminal":
                interactions.close_pending(self, execution, failure_code == "cancelled")
            now = time.time()
            identifier, blocks = None, None
            if state == "completed" and not media_final:
                blocks = response.admit(self.db, conversation) if response is not None else None
                decision = pending_decision(self.db, execution)
                if decision and not any(b.get("type") == "question" for b in blocks or ()):
                    blocks = blocks or [{"id": secrets.token_urlsafe(18), "type": "text", "text": text}]
                    blocks.append({"id": secrets.token_urlsafe(18), "type": "question",
                                   "question": "Como deseja responder à solicitação do especialista acima?",
                                   "options": [], "multiple": False, "free_text": True})
                if blocks is not None:
                    from ..execution_gateway.response import response_text
                    from .outbound import add_attachment

                    text = response_text(blocks) or text
                identifier = secrets.token_urlsafe(18)
                public_text = text if len(text) <= MAX_REPLY else text[: MAX_REPLY - 1] + "…"
                wants_voice = radio_reply or (
                    voice_state == "requested" and not any(block["type"] in {"audio", "voice"} for block in blocks or [])
                )
                self.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,text,text_search,
                    state,created_at,updated_at,voice_state,radio_reply,blocks)
                    VALUES (?,?,?,?,'assistant',?,?,'completed',?,?,?,?,?)""",
                    (conversation, self._sequence(conversation), identifier, inbox, public_text, _search_key(public_text),
                     now, now, "pending" if wants_voice else None, radio_reply,
                     json.dumps(blocks, ensure_ascii=False) if blocks is not None else None))
                if blocks is not None:
                    attachments = (response.files[block["attachment_id"]] for block in blocks if "attachment_id" in block)
                    for position, file in enumerate(attachments):
                        add_attachment(self.db, conversation, generation, identifier, position, file, now)
            if state != "uncertain":
                finish_delegations(self.db, execution, message=identifier, blocks=blocks, cancelled=state != "completed")
            public_failure = failure_code if failure_code in PUBLIC_FAILURES else "outcome_unknown" if state == "uncertain" else "turn_failed"
            self.db.execute("UPDATE web_messages SET state=?,failure_code=?,updated_at=? WHERE inbox_id=? AND role='user'",
                            (state, None if state == "completed" else public_failure, now, inbox))
            self.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
        if ledger_state == "terminal" and state != "uncertain":
            for (steered,) in self.db.execute("""SELECT id FROM inbox_items WHERE execution_id=? AND origin='web'
                AND route='steer' AND state IN ('accepted','done')""", (execution,)).fetchall():
                self.finish_steered_input(steered, execution)
            self.db.execute("UPDATE execution_turns SET delivery_state='done' WHERE execution_id=?", (execution,))
