"""Persistência do atendimento e das fronteiras incertas do Gateway de Conversas.

Uma confirmação local não torna RPC ou envio externo idempotente. Operações
possivelmente enviadas permanecem incertas até reconciliação ou decisão explícita.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
import re
import tomllib
from typing import Any, Callable

from .execution_gateway.execution_policy import publish_configuration
from .telegram_thread_lifecycle import migrate_telegram_thread_lifecycle
from .telegram_user_schema import migrate_telegram_users
from .web_conversations.attachments import DEFAULT_ATTACHMENT_BATCH, migrate_web_attachments
from .web_conversations.projects import (
    WebProjectRepository, migrate_project_icon_collection, migrate_project_icons, migrate_project_options,
    migrate_project_specialists, migrate_web_projects,
)
from .web_conversations.repository import (
    OMITTED, ExecutionOptions, SkillSelection, WebConversationRepository, migrate_web_catalog, migrate_web_conversations,
    migrate_web_activity, migrate_web_execution_preferences, migrate_web_fork_boundaries, migrate_web_lifecycle,
    migrate_web_model_changes, migrate_web_output_preferences, migrate_web_queue_receipts, migrate_web_turn_details,
    migrate_web_event_origins, migrate_web_read_state, migrate_web_specialists, migrate_web_unread_since, SpecialistResolver,
)


SCHEMA_VERSION = 47

# Uma ação explícita de meta tem sua própria retomada e não consome a fila pausada.
_QUEUE_READY = """NOT EXISTS (
    SELECT 1 FROM web_queue_pauses p WHERE p.gateway_id=i.chat_id AND p.generation=i.generation
    AND NOT EXISTS (SELECT 1 FROM web_delegation_roots d WHERE d.reply_inbox=i.id AND d.state='answered'
                    AND json_type(i.turn_context,'$.specialist_error') IS NULL
                    AND json_type(i.turn_context,'$.web_resume') IS NULL)
    AND NOT (i.origin='web' AND json_extract(i.turn_context,'$.web_goal_pause') IS p.revision
        AND (json_type(i.turn_context,'$.web_goal') IS 'object'
             OR json_type(i.turn_context,'$.web_goal_continuation') IS 'true'))
) AND NOT EXISTS (
    SELECT 1 FROM web_delegation_roots d WHERE d.gateway_id=i.chat_id AND d.generation=i.generation
    AND d.state IN ('waiting','answered') AND d.reply_inbox IS NOT i.id
)"""
NONTERMINAL = ("starting", "active", "interrupting", "reconciling", "uncertain")
CONFIRMED_TERMINAL = ("completed", "completed_silent", "failed", "interrupted")


class GatewayPersistenceError(RuntimeError):
    """Estado incompatível ou conflito de posse impede novo atendimento."""


def protect_legacy_gateway(root: Path, configuration: Path) -> None:
    """Eleva o contrato de configuração antes de introduzir o banco novo.

    O Gateway antigo exige schema 1 e assim recusa startup em vez de ignorar
    os registros de incerteza. A atualização substitui somente a versão
    e preserva o conteúdo restante, sem manter cópias da configuração.
    """
    try:
        text = configuration.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return
    version = tomllib.loads(text).get("schema_version")
    if version == 2:
        return
    if version != 1 or configuration.is_symlink():
        raise GatewayPersistenceError("Configuração incompatível para migração do Gateway.")
    pattern = r'''(?m)^([ \t]*(?:schema_version|"schema_version"|'schema_version')[ \t]*=[ \t]*)1(?=[ \t]*(?:#|\r?$))'''
    updated, count = re.subn(pattern, lambda match: match[1] + "2", text, count=1)
    if count != 1:
        raise GatewayPersistenceError("Não foi possível preservar a configuração ao atualizar seu esquema.")
    publish_configuration(root, configuration, updated)


class GatewayStore:
    """Usa o banco e o mutex do Gateway; métodos nunca fazem I/O externo.

    Migrações preservam a inbox legada e não recolocam execução incerta na fila.
    O lease de processo é adquirido somente na abertura operacional do serviço.
    """

    def __init__(self, database: sqlite3.Connection, lock: threading.RLock):
        self.db, self.lock = database, lock
        self._lease: Any = None
        self.migrate()
        self.projects = WebProjectRepository(self)
        self.project_settings = None
        self.queue_limits = None
        self.web = WebConversationRepository(self)
        from .mcp.memory.learning_queue import LearningQueue

        self.learning = LearningQueue(self)

    @staticmethod
    def validate_schema(database: sqlite3.Connection) -> None:
        """Recusa downgrade por consulta, antes de qualquer DDL do Gateway."""
        exists = database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gateway_schema_migrations'").fetchone()
        if exists:
            version = database.execute("SELECT COALESCE(MAX(version),0) FROM gateway_schema_migrations").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise GatewayPersistenceError("Esquema do Gateway mais novo que esta versão; não iniciar downgrade.")

    def migrate(self) -> None:
        self.validate_schema(self.db)
        with self.lock, self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS gateway_schema_migrations(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)")
            version = self.db.execute("SELECT COALESCE(MAX(version),0) FROM gateway_schema_migrations").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise GatewayPersistenceError("Esquema do Gateway mais novo que esta versão; não iniciar downgrade.")
            if version == SCHEMA_VERSION:
                return
            database_path = self.db.execute("PRAGMA database_list").fetchone()[2]
            if database_path and (version > 0 or self.db.execute("SELECT COUNT(*) FROM inbox_items").fetchone()[0]):
                backup = Path(database_path).with_name(f"gateway-before-delegation-v{version}.sqlite3")
                if not backup.exists():
                    self.backup(backup)
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            if version == 0:
                self._migrate_ledger()
            if version <= 1:
                self._migrate_terminal_outputs()
            if version <= 2:
                self._migrate_structured_content()
            if version <= 3:
                self._migrate_multiorigin()
            if version <= 4:
                migrate_telegram_users(self.db)
            if version <= 5:
                self._migrate_operation_rpcs()
            if version <= 6:
                migrate_web_conversations(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (7,?)", (time.time(),))
            if version <= 7:
                migrate_web_catalog(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (8,?)", (time.time(),))
            if version <= 8:
                migrate_web_execution_preferences(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (9,?)", (time.time(),))
            if version <= 9:
                migrate_web_lifecycle(self.db)
                migrate_telegram_thread_lifecycle(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (10,?)", (time.time(),))
            if version <= 10:
                migrate_web_attachments(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (11,?)", (time.time(),))
            if version <= 11:
                migrate_web_activity(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (12,?)", (time.time(),))
            if version <= 12:
                if "voice_state" not in {row[1] for row in self.db.execute("PRAGMA table_info(web_messages)")}:
                    self.db.execute("""ALTER TABLE web_messages ADD COLUMN voice_state TEXT CHECK(
                        voice_state IS NULL OR (role='user' AND voice_state='requested') OR
                        (role='assistant' AND voice_state IN ('pending','ready','unavailable')))""")
                self.db.execute("""CREATE INDEX IF NOT EXISTS web_voice_pending ON web_messages(created_at,id)
                    WHERE voice_state='pending'""")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (13,?)", (time.time(),))
            if version <= 13:
                migrate_web_fork_boundaries(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (14,?)", (time.time(),))
            if version <= 14:
                migrate_web_model_changes(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (15,?)", (time.time(),))
            if version <= 15:
                columns = {row[1] for row in self.db.execute("PRAGMA table_info(conversations)")}
                if columns:
                    for name in ("initial_model", "initial_effort"):
                        if name not in columns:
                            self.db.execute(f"ALTER TABLE conversations ADD COLUMN {name} TEXT")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (16,?)", (time.time(),))
            if version <= 16:
                columns = {row[1] for row in self.db.execute("PRAGMA table_info(web_conversations)")}
                if "service_tier" not in columns:
                    self.db.execute("ALTER TABLE web_conversations ADD COLUMN service_tier TEXT")
                columns = {row[1] for row in self.db.execute("PRAGMA table_info(conversations)")}
                if columns and "initial_service_tier" not in columns:
                    self.db.execute("ALTER TABLE conversations ADD COLUMN initial_service_tier TEXT")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (17,?)", (time.time(),))
            if version <= 17:
                migrate_web_turn_details(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (18,?)", (time.time(),))
            if version <= 18:
                from .web_conversations.outbound import migrate_web_outbound

                migrate_web_outbound(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (19,?)", (time.time(),))
            if version <= 19:
                migrate_web_output_preferences(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (20,?)", (time.time(),))
            if version <= 20:
                columns = {row[1] for row in self.db.execute("PRAGMA table_info(execution_turns)")}
                if "web_interrupt_code" not in columns:
                    self.db.execute("""ALTER TABLE execution_turns ADD COLUMN web_interrupt_code TEXT
                        CHECK(web_interrupt_code IN ('turn_timed_out','gateway_stopped'))""")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (21,?)", (time.time(),))

            if version <= 21:
                from .web_conversations.outbound import migrate_web_work_log

                migrate_web_work_log(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (22,?)", (time.time(),))

            if version <= 22:
                migrate_web_queue_receipts(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (23,?)", (time.time(),))

            if version <= 23:
                if "activity_start" not in {row[1] for row in self.db.execute("PRAGMA table_info(web_messages)")}:
                    self.db.execute("ALTER TABLE web_messages ADD COLUMN activity_start INTEGER")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (24,?)", (time.time(),))

            if version <= 24:
                migrate_web_projects(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (25,?)", (time.time(),))

            if version <= 25:
                migrate_project_options(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (26,?)", (time.time(),))

            if version <= 26:
                columns = {row[1] for row in self.db.execute("PRAGMA table_info(execution_turns)")}
                if "response_schema" not in columns:
                    self.db.execute("ALTER TABLE execution_turns ADD COLUMN response_schema INTEGER")
                if "terminal_parts" not in columns:
                    self.db.execute("ALTER TABLE execution_turns ADD COLUMN terminal_parts TEXT")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (27,?)", (time.time(),))

            if version <= 27:
                migrate_project_icons(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (28,?)", (time.time(),))

            if version <= 28:
                migrate_project_icon_collection(self.db, max_icon=28)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (29,?)", (time.time(),))

            if version <= 29:
                if "details" not in {row[1] for row in self.db.execute("PRAGMA table_info(web_activity)")}:
                    self.db.execute("ALTER TABLE web_activity ADD COLUMN details TEXT")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (30,?)", (time.time(),))

            if version <= 30:
                migrate_project_icon_collection(self.db, max_icon=29)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (31,?)", (time.time(),))

            if version <= 31:
                migrate_project_icon_collection(self.db, max_icon=30)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (32,?)", (time.time(),))

            if version <= 32:
                if "notification" not in {row[1] for row in self.db.execute("PRAGMA table_info(web_conversations)")}:
                    self.db.execute("ALTER TABLE web_conversations ADD COLUMN notification INTEGER NOT NULL DEFAULT 0")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (33,?)", (time.time(),))

            if version <= 33:
                migrate_web_event_origins(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (34,?)", (time.time(),))

            if version <= 34:
                migrate_web_read_state(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (35,?)", (time.time(),))

            if version <= 35:
                if "web_stop_requested" not in {column[1] for column in self.db.execute("PRAGMA table_info(execution_turns)")}:
                    self.db.execute("ALTER TABLE execution_turns ADD COLUMN web_stop_requested INTEGER NOT NULL DEFAULT 0")
                self.db.execute("""CREATE TABLE IF NOT EXISTS web_queue_pauses(
                    gateway_id TEXT PRIMARY KEY REFERENCES web_conversations(gateway_id) ON DELETE CASCADE,
                    generation INTEGER NOT NULL, revision TEXT NOT NULL, execution_id TEXT NOT NULL)""")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (36,?)", (time.time(),))

            if version <= 36:
                from .mcp.memory.learning_queue import migrate as migrate_learning

                migrate_learning(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (37,?)", (time.time(),))

            if version <= 37:
                migrate_project_icon_collection(self.db, max_icon=31)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (38,?)", (time.time(),))

            if version <= 38:
                from .mcp.memory.assistant_sessions import migrate as migrate_memory_dialogs

                # Algumas instalações v38 já criaram os diálogos ao iniciar com uma base nova.
                migrate_memory_dialogs(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (39,?)", (time.time(),))

            if version <= 39:
                migrate_web_specialists(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (40,?)", (time.time(),))

            if version <= 40:
                migrate_project_icon_collection(self.db, max_icon=206)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (41,?)", (time.time(),))

            if version <= 41:
                migrate_project_specialists(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (42,?)", (time.time(),))

            if version <= 42:
                migrate_project_icon_collection(self.db, max_icon=207)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (43,?)", (time.time(),))

            if version <= 43:
                from .specialists.delegation import migrate_web_delegations
                from .web_conversations.interactions import migrate_web_interactions

                migrate_web_interactions(self.db)
                migrate_web_delegations(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (44,?)", (time.time(),))

            if version <= 44:
                migrate_web_unread_since(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (45,?)", (time.time(),))

            if version <= 45:
                from .web_conversations.notification_store import migrate_notifications

                migrate_notifications(self.db)
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (46,?)", (time.time(),))

            if version <= 46:
                if "radio_reply" not in {row[1] for row in self.db.execute("PRAGMA table_info(web_messages)")}:
                    self.db.execute("""ALTER TABLE web_messages ADD COLUMN radio_reply INTEGER NOT NULL DEFAULT 0
                        CHECK(radio_reply IN (0,1))""")
                self.db.execute("INSERT INTO gateway_schema_migrations VALUES (47,?)", (time.time(),))

    def _migrate_ledger(self) -> None:
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(inbox_items)")}
        for name, definition in (("source_key", "TEXT"), ("sequence", "INTEGER"), ("route", "TEXT NOT NULL DEFAULT 'auto'"), ("execution_id", "TEXT"), ("failure_reason", "TEXT")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE inbox_items ADD COLUMN {name} {definition}")
        self.db.execute("UPDATE inbox_items SET sequence=rowid WHERE sequence IS NULL")
        self.db.execute("UPDATE inbox_items SET state='uncertain_legacy', failure_reason='legacy_running' WHERE state='running'")
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS inbox_source ON inbox_items(source_key) WHERE source_key IS NOT NULL")
        self.db.execute("CREATE INDEX IF NOT EXISTS inbox_sequence ON inbox_items(chat_id,generation,state,sequence)")
        statements = (
            "CREATE TABLE ingress_updates(source_key TEXT PRIMARY KEY, bot_scope TEXT NOT NULL, update_id INTEGER, conversation_id TEXT, generation INTEGER, payload TEXT, state TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)",
            "CREATE TABLE gateway_checkpoints(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
            "CREATE TABLE execution_turns(execution_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, generation INTEGER NOT NULL, process_epoch TEXT, thread_id TEXT, turn_id TEXT, state TEXT NOT NULL, result TEXT, resource_revision TEXT, created_at REAL NOT NULL, deadline REAL, completed_at REAL)",
            "CREATE UNIQUE INDEX execution_conversation_active ON execution_turns(conversation_id) WHERE state IN ('starting','active','interrupting','reconciling','uncertain')",
            "CREATE UNIQUE INDEX execution_runtime_id ON execution_turns(process_epoch,thread_id,turn_id) WHERE turn_id IS NOT NULL",
            "CREATE TABLE input_operations(operation_id TEXT PRIMARY KEY, inbox_id TEXT NOT NULL, execution_id TEXT NOT NULL, method TEXT NOT NULL, expected_turn_id TEXT, client_message_id TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)",
            "CREATE UNIQUE INDEX input_operation_accepted ON input_operations(inbox_id) WHERE state IN ('dispatching','accepted','uncertain')",
            "CREATE TABLE related_work(work_id TEXT PRIMARY KEY, execution_id TEXT NOT NULL, parent_thread_id TEXT NOT NULL, child_thread_id TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL, result_hash TEXT, result_ref TEXT, result_version INTEGER NOT NULL DEFAULT 0, delivered_version INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL, UNIQUE(execution_id,child_thread_id,attempt))",
            "CREATE TABLE gateway_deliveries(delivery_key TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, generation INTEGER NOT NULL, execution_id TEXT, thread_id TEXT, turn_id TEXT, kind TEXT NOT NULL, item_id TEXT, part INTEGER NOT NULL DEFAULT 0, payload TEXT, state TEXT NOT NULL, telegram_message_id INTEGER, attempts INTEGER NOT NULL DEFAULT 0, reason TEXT, cleanup_state TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)",
            "CREATE INDEX deliveries_owner ON gateway_deliveries(conversation_id,generation,execution_id,state)",
            "CREATE TABLE resource_references(resource TEXT NOT NULL, consumer TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(resource,consumer))",
        )
        for statement in statements:
            self.db.execute(statement)
        self.db.execute("INSERT INTO gateway_schema_migrations VALUES (?,?)", (1, time.time()))

    def _migrate_operation_rpcs(self) -> None:
        """Preserva a identidade de RPC mesmo depois do timeout do chamador."""
        self.db.execute("CREATE TABLE input_operation_rpcs(operation_id TEXT PRIMARY KEY, process_epoch TEXT NOT NULL, rpc_id TEXT NOT NULL, UNIQUE(process_epoch,rpc_id))")
        self.db.execute("INSERT INTO gateway_schema_migrations VALUES (6,?)", (time.time(),))

    def _migrate_multiorigin(self) -> None:
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(inbox_items)")}
        for name, definition in (("origin", "TEXT NOT NULL DEFAULT 'telegram'"), ("priority", "INTEGER NOT NULL DEFAULT 0"), ("global_sequence", "INTEGER")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE inbox_items ADD COLUMN {name} {definition}")
        ordered = self.db.execute("SELECT id FROM inbox_items ORDER BY created_at,sequence,id").fetchall()
        for index, (identifier,) in enumerate(ordered, 1):
            self.db.execute("UPDATE inbox_items SET global_sequence=? WHERE id=? AND global_sequence IS NULL", (index, identifier))
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS inbox_global_sequence ON inbox_items(global_sequence)")
        self.db.execute("CREATE TABLE IF NOT EXISTS notification_receipts(inbox_id TEXT PRIMARY KEY,event_id TEXT NOT NULL,received_at TEXT NOT NULL,envelope TEXT NOT NULL,execution_state TEXT,delivery_state TEXT NOT NULL DEFAULT 'not_attempted',reason TEXT,incident_state TEXT NOT NULL DEFAULT 'pending')")
        self.db.execute("CREATE TABLE IF NOT EXISTS notification_log_journal(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT NOT NULL,payload TEXT NOT NULL,flushed INTEGER NOT NULL DEFAULT 0)")
        self.db.execute("INSERT OR IGNORE INTO gateway_schema_migrations VALUES (4,?)", (time.time(),))

    def candidates(self) -> list[str]:
        with self.lock:
            return list(dict.fromkeys(row[0] for row in self.db.execute(f"""SELECT i.chat_id FROM inbox_items i
                WHERE i.state='pending' AND {_QUEUE_READY}
                AND (i.origin!='event' OR NOT EXISTS (SELECT 1 FROM notification_log_journal WHERE flushed=0))
                ORDER BY i.priority,i.global_sequence""")))

    def _migrate_terminal_outputs(self) -> None:
        attachment_columns = {row[1] for row in self.db.execute("PRAGMA table_info(conversation_attachments)")}
        if attachment_columns and "transcription" not in attachment_columns:
            self.db.execute("ALTER TABLE conversation_attachments ADD COLUMN transcription TEXT")
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(execution_turns)")}
        for name, definition in (("terminal_text", "TEXT"), ("final_item_id", "TEXT"), ("reply_mode", "TEXT"), ("delete_thoughts", "INTEGER"), ("delivery_state", "TEXT"), ("user_cancelled", "INTEGER NOT NULL DEFAULT 0"), ("silent_completion", "INTEGER NOT NULL DEFAULT 0")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE execution_turns ADD COLUMN {name} {definition}")
        self.db.execute("CREATE TABLE IF NOT EXISTS related_work_monitor(work_id TEXT PRIMARY KEY, deadline REAL NOT NULL, poll_after REAL NOT NULL, last_process_epoch TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS related_work_continuations(continuation_key TEXT PRIMARY KEY,work_id TEXT NOT NULL,attempt INTEGER NOT NULL,result_version INTEGER NOT NULL,state TEXT NOT NULL,enqueue_attempts INTEGER NOT NULL DEFAULT 0,updated_at REAL NOT NULL)")
        self.db.execute("INSERT OR IGNORE INTO gateway_schema_migrations VALUES (?,?)", (2, time.time()))

    def _migrate_structured_content(self) -> None:
        """Preserva localização da inbox e recusa leitores anteriores ao contrato."""
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(inbox_items)")}
        if "structured_content" not in columns:
            self.db.execute("ALTER TABLE inbox_items ADD COLUMN structured_content TEXT NOT NULL DEFAULT '{}'")
        self.db.execute("INSERT OR IGNORE INTO gateway_schema_migrations VALUES (?,?)", (3, time.time()))

    def recover(self) -> None:
        """Converte fronteiras interrompidas em incerteza, sem reenviar conteúdo."""
        with self.lock, self.db:
            # A operação é persistida antes de escrever no transporte. Sem ela,
            # a reserva interrompida não pode ter iniciado geração.
            # bind() associa a thread antes de preparar o input e já usa active.
            # A fronteira de envio é input_operations, não o nome desse estado.
            # Inclui falsos positivos deixados por versões anteriores, mas não
            # transforma cancelamentos ou uma geração antiga em trabalho novo.
            unsent = """SELECT e.execution_id FROM execution_turns e
                WHERE (e.state IN ('starting','active') OR e.state='uncertain' AND e.result='gateway_restarted')
                AND NOT EXISTS (SELECT 1 FROM input_operations o WHERE o.execution_id=e.execution_id)"""
            self.db.execute(f"""UPDATE execution_turns SET user_cancelled=1
                WHERE web_stop_requested=1 AND execution_id IN ({unsent})""")
            self.db.execute(f"""UPDATE inbox_items SET state='cancelled',failure_reason='recovery_cancelled'
                WHERE state IN ('running','uncertain') AND execution_id IN ({unsent})
                AND NOT EXISTS (SELECT 1 FROM execution_turns e JOIN conversations c ON c.chat_id=e.conversation_id
                    WHERE e.execution_id=inbox_items.execution_id AND e.user_cancelled=0 AND e.generation=c.generation)""")
            self.db.execute(f"""UPDATE inbox_items SET state='pending',execution_id=NULL,failure_reason=NULL
                WHERE state IN ('running','uncertain') AND execution_id IN ({unsent})""")
            self.db.execute(f"""UPDATE execution_turns SET state='terminal',
                result=CASE WHEN user_cancelled=0 AND EXISTS (SELECT 1 FROM conversations c WHERE c.chat_id=execution_turns.conversation_id AND c.generation=execution_turns.generation) THEN 'not_sent' ELSE 'cancelled' END,
                completed_at=? WHERE execution_id IN ({unsent})""", (time.time(),))
            self.db.execute("UPDATE input_operations SET state='uncertain', reason='gateway_restarted', updated_at=? WHERE state='dispatching'", (time.time(),))
            self.db.execute("UPDATE execution_turns SET state='uncertain', result='gateway_restarted' WHERE state IN ('starting','active','interrupting','reconciling')")
            self.db.execute("UPDATE inbox_items SET state='uncertain', failure_reason='gateway_restarted' WHERE state='running'")
            self.db.execute("UPDATE gateway_deliveries SET state='uncertain', reason='gateway_restarted' WHERE state='sending'")
            self.db.execute("UPDATE notification_receipts SET delivery_state='uncertain',reason='gateway_restarted' WHERE delivery_state='sending'")
            self.db.execute("UPDATE ingress_updates SET state='uncertain', updated_at=? WHERE state='preparing'", (time.time(),))
            for source, payload in self.db.execute("SELECT source_key,payload FROM ingress_updates WHERE state='uncertain'").fetchall():
                try:
                    value = json.loads(payload) if isinstance(payload, str) else None
                except ValueError:
                    value = None
                if isinstance(value, dict) and value.get("private_control"):
                    self.db.execute("UPDATE ingress_updates SET state='cancelled' WHERE source_key=?", (source,))
            # A inbox comprova que a preparação já entregou seu conteúdo ao
            # ledger. Recuperar esse handoff não repete preparação nem envio;
            # toda decisão de execução continua nos estados da própria inbox.
            self.db.execute("""UPDATE ingress_updates SET state='done',updated_at=?
                WHERE state='uncertain' AND EXISTS (SELECT 1 FROM inbox_items i
                    WHERE i.source_key=ingress_updates.source_key
                    AND i.chat_id=ingress_updates.conversation_id
                    AND i.generation=ingress_updates.generation)""", (time.time(),))

    def acquire_lease(self, path: Path) -> None:
        """Recusa outro escritor operacional, inclusive no mesmo processo."""
        if self._lease is not None:
            return
        self._lease = self.open_lease(path)

    @staticmethod
    def open_lease(path: Path) -> Any:
        """Reserva a instância antes de mutar configuração ou abrir migrações."""
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a+b")
        try:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                if not path.stat().st_size:
                    stream.write(b"0"); stream.flush(); stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            stream.close()
            raise GatewayPersistenceError("Outro Gateway possui o banco desta instância.") from error
        return stream

    def backup(self, path: Path) -> None:
        """Cria snapshot SQLite consistente e privado, sem sobrescrever arquivo."""
        path = Path(path)
        if path.is_symlink() or path.exists():
            raise GatewayPersistenceError("Destino de backup deve ser novo e não pode ser link.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb"):
            pass
        target = sqlite3.connect(path)
        try:
            with self.lock:
                self.db.backup(target)
        finally:
            target.close()

    def summary(self) -> dict[str, int]:
        """Retorna somente contagens operacionais, nunca conteúdo de conversas."""
        queries = {
            "pending_inputs": "SELECT COUNT(*) FROM inbox_items WHERE state='pending'",
            "uncertain_inputs": "SELECT COUNT(*) FROM inbox_items WHERE state IN ('uncertain','uncertain_legacy')",
            "active_turns": "SELECT COUNT(*) FROM execution_turns WHERE state IN ('starting','active','interrupting')",
            "uncertain_turns": "SELECT COUNT(*) FROM execution_turns WHERE state IN ('uncertain','reconciling')",
            "uncertain_deliveries": "SELECT COUNT(*) FROM gateway_deliveries WHERE state='uncertain'",
            "pending_cleanup": "SELECT COUNT(*) FROM gateway_deliveries WHERE cleanup_state='pending'",
            "pending_preparation": "SELECT COUNT(*) FROM ingress_updates WHERE state IN ('received','preparing')",
        }
        with self.lock:
            return {name: self.db.execute(query).fetchone()[0] for name, query in queries.items()}

    def release_lease(self) -> None:
        if self._lease is not None:
            self._lease.close(); self._lease = None

    def checkpoint(self, scope: str) -> int:
        with self.lock:
            row = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", ("offset:" + scope,)).fetchone()
        return int(row[0]) if row else 0

    def record_private_prompt(self, conversation: str, generation: int, token: str, expires_at: float, message_id: int | None = None) -> bool:
        """Persiste só metadados do desafio; atualização de ID exige o mesmo nonce."""
        if not isinstance(token, str) or not token:
            raise GatewayPersistenceError("Desafio protegido exige identidade local.")
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        key = "private_prompt:" + conversation
        with self.lock, self.db:
            row = self.db.execute("SELECT generation FROM conversations WHERE chat_id=?", (conversation,)).fetchone()
            if not row or row[0] != generation:
                return False
            existing = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", (key,)).fetchone()
            value = json.loads(existing[0]) if existing else None
            if message_id is not None and (not isinstance(value, dict) or value.get("generation") != generation or value.get("token_hash") != token_hash):
                return False
            self.db.execute("INSERT OR REPLACE INTO gateway_checkpoints VALUES (?,?)", (key, json.dumps({"generation": generation, "token_hash": token_hash, "expires_at": expires_at, "message_id": message_id})))
        return True

    def private_prompt(self, conversation: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", ("private_prompt:" + conversation,)).fetchone()
        try:
            value = json.loads(row[0]) if row else None
            if isinstance(value, dict) and isinstance(value.get("expires_at"), (int, float)) and value["expires_at"] > time.time():
                return value
        except (TypeError, ValueError):
            pass
        return None

    def clear_private_prompt(self, conversation: str, generation: int, token: str) -> bool:
        return self.close_private_prompt(conversation, generation, hashlib.sha256(token.encode()).hexdigest())

    def close_private_prompt(self, conversation: str, generation: int, token_hash: str) -> bool:
        """Fecha desafio por identidade já persistida, inclusive após perda de RAM."""
        key = "private_prompt:" + conversation
        with self.lock, self.db:
            row = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", (key,)).fetchone()
            value = json.loads(row[0]) if row else None
            if not isinstance(value, dict) or value.get("generation") != generation or value.get("token_hash") != token_hash:
                return False
            self.db.execute("DELETE FROM gateway_checkpoints WHERE key=?", (key,))
        return True

    def ingest(self, scope: str, update: dict[str, Any], conversation: str | None, generation: int | None) -> tuple[str, bool]:
        update_id = update.get("update_id")
        stable = isinstance(update_id, int) and not isinstance(update_id, bool)
        source = hashlib.sha256(f"{scope}:{update_id}".encode()).hexdigest() if stable else secrets.token_hex(20)
        now = time.time()
        with self.lock, self.db:
            if self.db.execute("SELECT COUNT(*) FROM ingress_updates WHERE state IN ('received','preparing')").fetchone()[0] >= 1024 and not self.db.execute("SELECT 1 FROM ingress_updates WHERE source_key=?", (source,)).fetchone():
                raise GatewayPersistenceError("Recepção temporariamente saturada; o update não foi confirmado.")
            if len(json.dumps(update, ensure_ascii=False).encode("utf-8")) > 512 * 1024:
                raise GatewayPersistenceError("Update excede o limite de recepção.")
            deleted = bool(self.db.execute("SELECT 1 FROM telegram_thread_deletions WHERE conversation_id=? AND generation=?",
                                           (conversation, generation)).fetchone())
            payload, state = ("{}", "cancelled") if deleted else (json.dumps(update, ensure_ascii=False), "received")
            cursor = self.db.execute("INSERT OR IGNORE INTO ingress_updates VALUES (?,?,?,?,?,?,?,?,?)", (source, scope, update_id if stable else None, conversation, generation, payload, state, now, now))
            if stable:
                value = max(self.checkpoint(scope), update_id + 1)
                self.db.execute("INSERT OR REPLACE INTO gateway_checkpoints VALUES (?,?)", ("offset:" + scope, str(value)))
        return source, bool(cursor.rowcount) and not deleted

    def ingress_state(self, source: str, state: str) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE ingress_updates SET state=?, updated_at=? WHERE source_key=?", (state, time.time(), source))

    def ingress_claim(self, source: str) -> bool:
        with self.lock, self.db:
            cursor = self.db.execute("UPDATE ingress_updates SET state='preparing',updated_at=? WHERE source_key=? AND state='received'", (time.time(), source))
        return bool(cursor.rowcount)

    def ingress_pending(self, conversation: str | None = None) -> list[tuple[Any, ...]]:
        where = "state='received'" + (" AND conversation_id=?" if conversation is not None else "")
        with self.lock:
            return self.db.execute(f"SELECT source_key,payload,conversation_id,generation FROM ingress_updates WHERE {where} ORDER BY rowid", (conversation,) if conversation is not None else ()).fetchall()

    def enqueue(self, conversation: str, generation: int, text: str, attachments: list[str], context: dict[str, Any], *, structured_content: dict[str, Any] | None = None, source: str | None = None, route: str = "auto", limit: int = 50, origin: str = "telegram", receipt: dict | None = None, global_limit: int = 1024) -> str | None:
        with self.lock, self.db:
            return self._enqueue(conversation, generation, text, attachments, context, structured_content=structured_content,
                                 source=source, route=route, limit=limit, origin=origin, receipt=receipt, global_limit=global_limit)

    def _enqueue(self, conversation: str, generation: int, text: str, attachments: list[str], context: dict[str, Any], *, structured_content: dict[str, Any] | None = None, source: str | None = None, route: str = "auto", limit: int = 50, origin: str = "telegram", receipt: dict | None = None, global_limit: int = 1024) -> str | None:
        """Admite a entrada sob o mutex e na transação aberta pelo chamador."""
        if source and self.db.execute("SELECT 1 FROM inbox_items WHERE source_key=?", (source,)).fetchone():
            return None
        if origin != "web" and self.db.execute("""SELECT 1 FROM telegram_thread_lifecycle WHERE conversation_id=? AND generation=?
                UNION ALL SELECT 1 FROM telegram_thread_deletions WHERE conversation_id=? AND generation=?""",
                (conversation, generation, conversation, generation)).fetchone():
            raise GatewayPersistenceError("A conversa Telegram está arquivada ou com uma operação de contexto pendente.")
        # O Codex informa turnos de uma meta já admitida depois de iniciá-los.
        # Mesmo com redução de capacidade, registre o turno para poder interrompê-lo.
        continuing = (origin == "web" and context.get("web_goal_continuation") is True
                      and self.db.execute("""SELECT 1 FROM gateway_checkpoints
                          WHERE key=? AND json_extract(value,'$.generation')=?""",
                          ("web_goal:" + conversation, generation)).fetchone())
        decision = origin == "web" and context.get("web_delegation")
        if decision and not self.db.execute("""SELECT 1 FROM web_delegation_roots WHERE root=?
                AND gateway_id=? AND generation=? AND state='waiting'""", (decision, conversation, generation)).fetchone():
            raise GatewayPersistenceError("A espera pela decisão foi encerrada.")
        if not continuing and not decision:
            if self.queue_limits is not None:
                limit, global_limit = self.queue_limits()
            count = self.db.execute("SELECT COUNT(*) FROM inbox_items WHERE chat_id=? AND generation=? AND state IN ('pending','running','accepted','uncertain','uncertain_legacy')", (conversation, generation)).fetchone()[0]
            if count >= limit:
                raise GatewayPersistenceError("A fila desta conversa atingiu o limite configurado.")
            total = self.db.execute("SELECT COUNT(*) FROM inbox_items WHERE state IN ('pending','running','accepted','uncertain','uncertain_legacy')").fetchone()[0]
            if total >= global_limit:
                raise GatewayPersistenceError("A fila global atingiu o limite configurado.")
        sequence = self.db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM inbox_items WHERE chat_id=?", (conversation,)).fetchone()[0]
        identifier = secrets.token_urlsafe(18)
        if decision:
            self.db.execute("UPDATE web_delegation_roots SET state='answered',reply_inbox=? WHERE root=?",
                            (identifier, decision))
        self.db.execute("INSERT INTO inbox_items(id,chat_id,generation,text,attachment_ids,turn_context,structured_content,state,created_at,source_key,sequence,route) VALUES (?,?,?,?,?,?,?,'pending',?,?,?,?)", (identifier, conversation, generation, text, json.dumps(attachments), json.dumps(context, ensure_ascii=False), json.dumps(structured_content or {}, ensure_ascii=False, allow_nan=False), time.time(), source, sequence, route))
        previous = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key='global_sequence'").fetchone()
        maximum = self.db.execute("SELECT COALESCE(MAX(global_sequence),0) FROM inbox_items").fetchone()[0]
        global_sequence = max(int(previous[0]) if previous else 0, maximum) + 1
        self.db.execute("INSERT OR REPLACE INTO gateway_checkpoints VALUES ('global_sequence',?)", (str(global_sequence),))
        priority = 0 if origin in {"telegram", "web"} else 1
        self.db.execute("UPDATE inbox_items SET origin=?,priority=?,global_sequence=? WHERE id=?", (origin, priority, global_sequence, identifier))
        if origin == "telegram" and not receipt and not (source or "").startswith("telegram-response:"):
            self.learning.admit(identifier, conversation, generation, origin, context)
        if receipt:
            self.db.execute("INSERT INTO notification_receipts(inbox_id,event_id,received_at,envelope) VALUES (?,?,?,?)", (identifier, receipt["event_id"], receipt["received_at"], json.dumps(receipt["envelope"], ensure_ascii=False)))
            logged = receipt
            if receipt["envelope"].get("monitor_account"):
                logged = {key: value for key, value in receipt.items() if key != "envelope"}
                logged["account"] = receipt["envelope"]["monitor_account"]
            self.db.execute("INSERT INTO notification_log_journal(at,payload) VALUES (?,?)", (receipt["received_at"], json.dumps({"stage": "received", **logged}, ensure_ascii=False)))
        return identifier

    def capture_conversation_defaults(self, model: str, effort: str, service_tier: str = "") -> None:
        """Fixa os padrões das conversas anteriores antes de publicar novos valores."""
        with self.lock, self.db:
            self.db.execute(
                """UPDATE conversations SET initial_effort=CASE WHEN initial_model IS NULL THEN ? ELSE initial_effort END,
                    initial_model=COALESCE(initial_model,?),initial_service_tier=COALESCE(initial_service_tier,?)
                    WHERE initial_model IS NULL OR initial_service_tier IS NULL""",
                (effort, model, service_tier),
            )

    def web_create(self, owner: str, title: str | None = None,
                   *, defaults: tuple[str, str] | tuple[str, str, str] | None = None,
                   show_activity: bool = False, reasoning_summary: str = "none", show_execution: bool = False,
                   client_creation_id: str | None = None, project_id: str | None = None) -> dict[str, Any]:
        return self.web.create(owner, title, defaults=defaults, show_activity=show_activity,
                               reasoning_summary=reasoning_summary, show_execution=show_execution,
                               client_creation_id=client_creation_id, project_id=project_id)

    def web_list(self, owner: str, *, limit: int = 50) -> list[dict[str, Any]]:
        return self.web_catalog(owner, limit=limit)["conversations"]

    def web_catalog(self, owner: str, *, q: str = "", cursor: str | None = None, limit: int = 50,
                    archived: bool = False, project: str | None = None, pinned: bool = False,
                    project_archived: bool = False, event_type: str | None = None,
                    specialist_id: str | None = None, specialist_project_id: str | None = None,
                    has_specialist: bool | None = None) -> dict[str, Any]:
        return self.web.catalog(owner, q=q, cursor=cursor, limit=limit, archived=archived, project=project,
                                pinned=pinned, project_archived=project_archived, event_type=event_type,
                                specialist_id=specialist_id, specialist_project_id=specialist_project_id,
                                has_specialist=has_specialist)

    def web_update_preferences(self, owner: str, conversation: str, *, revision: int,
                               title: str | None = None, pinned: bool | None = None, model: object = OMITTED,
                               reasoning_effort: object = OMITTED, show_activity: object = OMITTED,
                               archived: object = OMITTED, service_tier: object = OMITTED,
                               reasoning_summary: object = OMITTED, show_execution: object = OMITTED,
                               instructions: object = OMITTED,
                               resolve_options: ExecutionOptions | None = None) -> dict[str, Any]:
        return self.web.update_preferences(owner, conversation, revision=revision, title=title, pinned=pinned, model=model,
                                           reasoning_effort=reasoning_effort, show_activity=show_activity, archived=archived,
                                           service_tier=service_tier, resolve_options=resolve_options,
                                           reasoning_summary=reasoning_summary, show_execution=show_execution,
                                           instructions=instructions)

    def web_delete(self, owner: str, conversation: str, *, revision: int) -> None:
        self.web.delete(owner, conversation, revision=revision)

    def web_history(self, owner: str, conversation: str, *, after: int | None = None, before: int | None = None,
                    limit: int = 50) -> dict[str, Any]:
        return self.web.history(owner, conversation, after=after, before=before, limit=limit)

    def web_message(self, owner: str, conversation: str, message: str, *, activity_before: int | None = None) -> dict[str, Any]:
        return self.web.message(owner, conversation, message, activity_before=activity_before)

    def web_submit(self, owner: str, conversation: str, client_message_id: str, text: str, *, limit: int = 50,
                   global_limit: int = 1024, resolve_options: ExecutionOptions | None = None,
                   attachment_ids: list[str] | None = None, attachment_batch_limit: int = DEFAULT_ATTACHMENT_BATCH,
                   reply_mode: str = "text", voice_note_ids: list[str] | None = None,
                   require_voice_session: Callable[[], None] | None = None,
                   skill_ids: list[str] | None = None, resolve_skills: SkillSelection | None = None,
                   suggest_title: bool = False, block_reply: dict | None = None,
                   attachment_count_limit: int | None = None, planning: bool = False,
                   planning_available: bool = True, specialist_id: str | None = None, specialist_project_id: str | None = None,
                   work_id: str | None = None, continue_from_message_id: str | None = None,
                   specialist_prompt: bool = False, resolve_specialist: SpecialistResolver | None = None) -> dict[str, Any]:
        return self.web.submit(owner, conversation, client_message_id, text, limit=limit, global_limit=global_limit,
                               resolve_options=resolve_options, attachment_ids=attachment_ids,
                               attachment_batch_limit=attachment_batch_limit, reply_mode=reply_mode, voice_note_ids=voice_note_ids,
                                require_voice_session=require_voice_session,
                               skill_ids=skill_ids, resolve_skills=resolve_skills, suggest_title=suggest_title,
                               block_reply=block_reply, attachment_count_limit=attachment_count_limit,
                               planning=planning, planning_available=planning_available, specialist_id=specialist_id,
                               specialist_project_id=specialist_project_id, work_id=work_id,
                               continue_from_message_id=continue_from_message_id,
                               specialist_prompt=specialist_prompt, resolve_specialist=resolve_specialist)

    def web_turn_attachments(self, conversation: str, generation: int, inbox: str,
                             attachment_ids: list[str]) -> list[dict[str, Any]]:
        return self.web.attachments.for_turn(conversation, generation, inbox, attachment_ids)

    def web_record_activity(self, execution_id: str, item_id: str, *, kind: str, text: str,
                            details: dict[str, Any] | None = None) -> bool:
        return self.web.record_activity(execution_id, item_id, kind=kind, text=text, details=details)

    def finish_web_execution(self, execution_id: str, *, state: str, text: str = "", failure_code: str = "") -> None:
        with self.lock, self.db:
            self.web.finish(execution_id, state=state, text=text, failure_code=failure_code)

    def next_input(self, conversation: str, generation: int) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(f"""SELECT id,text,attachment_ids,turn_context,route,sequence,structured_content,origin
                FROM inbox_items i WHERE chat_id=? AND generation=? AND state='pending' AND {_QUEUE_READY}
                ORDER BY priority,(route='result'),global_sequence LIMIT 1""", (conversation, generation)).fetchone()
        value = dict(zip(("id", "text", "attachment_ids", "turn_context", "route", "sequence", "structured_content", "origin"), row)) if row else None
        if value and value["origin"] == "event":
            value["notification"] = True
        return value

    def next_web_steer_input(self, conversation: str, generation: int) -> dict[str, Any] | None:
        """Uma correção explícita não depende de chegar à cabeça da fila comum."""
        with self.lock:
            row = self.db.execute("""SELECT i.id,i.text,i.attachment_ids,i.turn_context,i.route,i.sequence,i.structured_content,i.origin,m.updated_at
                FROM inbox_items i JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
                WHERE i.chat_id=? AND i.generation=? AND i.origin='web' AND i.route='steer'
                AND i.state='pending' AND i.execution_id IS NULL ORDER BY i.priority,i.global_sequence LIMIT 1""",
                (conversation, generation)).fetchone()
        fields = ("id", "text", "attachment_ids", "turn_context", "route", "sequence", "structured_content", "origin", "queue_revision")
        return dict(zip(fields, row)) if row else None

    def _same_pending_web_steer(self, item: dict[str, Any], conversation: str, generation: int) -> bool:
        row = self.db.execute("""SELECT i.text,i.attachment_ids,i.turn_context,i.sequence,i.structured_content,m.updated_at
            FROM inbox_items i JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            JOIN web_conversations w ON w.id=m.conversation_id AND w.gateway_id=i.chat_id
            JOIN conversations c ON c.chat_id=i.chat_id AND c.generation=i.generation
            WHERE i.id=? AND i.chat_id=? AND i.generation=? AND i.state='pending' AND i.execution_id IS NULL
            AND i.origin='web' AND i.route='steer' AND w.archived=0 AND NOT EXISTS(
                SELECT 1 FROM input_operations o WHERE o.inbox_id=i.id AND o.state IN ('dispatching','accepted','uncertain'))""",
            (item["id"], conversation, generation)).fetchone()
        fields = ("text", "attachment_ids", "turn_context", "sequence", "structured_content", "queue_revision")
        return row == tuple(item[key] for key in fields)

    def _touch_web_queue_revision(self, inbox: str) -> None:
        self.db.execute("UPDATE web_messages SET updated_at=MAX(updated_at+0.000001,?) WHERE inbox_id=? AND role='user'",
                        (time.time(), inbox))

    def requeue_web_steer(self, item: dict[str, Any], conversation: str, generation: int) -> bool:
        """Preserva o input para o próximo turno quando o alvo desaparece antes da RPC."""
        with self.lock, self.db:
            if not self._same_pending_web_steer(item, conversation, generation):
                return False
            self.db.execute("UPDATE inbox_items SET route='queue' WHERE id=?", (item["id"],))
            self._touch_web_queue_revision(item["id"])
            return True

    def claim_web_steer(self, item: dict[str, Any], conversation: str, generation: int,
                        execution: str, thread: str, turn: str, epoch: str) -> str | None:
        """Trava a revisão e grava o journal antes de compor ou transmitir uma correção Web."""
        with self.lock, self.db:
            if not self._same_pending_web_steer(item, conversation, generation):
                return None
            context = json.loads(item["turn_context"])
            if not isinstance(context, dict) or context.get("web_steer_execution") != execution:
                return None
            binding = self.db.execute("""SELECT 1 FROM execution_turns e
                JOIN input_operations o ON o.execution_id=e.execution_id AND o.method='turn/start' AND o.state='accepted'
                JOIN inbox_items i ON i.id=o.inbox_id AND i.execution_id=e.execution_id AND i.origin='web'
                JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
                JOIN web_conversations w ON w.id=m.conversation_id AND w.gateway_id=i.chat_id AND w.archived=0
                WHERE e.execution_id=? AND e.conversation_id=? AND i.chat_id=e.conversation_id
                AND e.generation=? AND i.generation=e.generation AND e.thread_id=? AND e.turn_id=?
                AND e.process_epoch=? AND e.state='active' AND e.user_cancelled=0""",
                (execution, conversation, generation, thread, turn, epoch)).fetchone()
            if binding is None:
                return None
            self.db.execute("UPDATE inbox_items SET state='running' WHERE id=?", (item["id"],))
            self.web.position_input(item["id"], steering_execution=execution)
            return self.operation(item["id"], execution, "turn/steer", turn)

    def block_reasons(self, conversation: str) -> dict[str, int]:
        """Expõe as pendências reais, sem confundir entrega com execução incerta.

        As contagens são por categoria e podem descrever a mesma solicitação.
        Entregas incertas são informativas: seu replay é proibido, mas elas não
        bloqueiam sozinhas o próximo turno, como no contrato anterior.
        """
        queries = {
            "uncertain_executions": "SELECT COUNT(*) FROM execution_turns WHERE conversation_id=? AND state='uncertain'",
            "reconciling_executions": "SELECT COUNT(*) FROM execution_turns WHERE conversation_id=? AND state='reconciling'",
            "uncertain_inputs": "SELECT COUNT(*) FROM inbox_items WHERE chat_id=? AND state IN ('uncertain','uncertain_legacy')",
            "uncertain_ingress": "SELECT COUNT(*) FROM ingress_updates WHERE conversation_id=? AND state='uncertain'",
            "pending_deliveries": "SELECT COUNT(*) FROM execution_turns WHERE conversation_id=? AND state='terminal' AND delivery_state IN ('pending','sending','sent')",
            "pending_receipts": "SELECT COUNT(*) FROM notification_receipts n JOIN inbox_items i ON i.id=n.inbox_id JOIN execution_turns e ON e.execution_id=i.execution_id WHERE i.chat_id=? AND n.execution_state IS NULL AND e.state='terminal'",
            "uncertain_deliveries": "SELECT COUNT(*) FROM gateway_deliveries WHERE conversation_id=? AND state='uncertain'",
        }
        with self.lock:
            return {name: count for name, query in queries.items() if (count := int(self.db.execute(query, (conversation,)).fetchone()[0]))}

    def blocked(self, conversation: str) -> bool:
        return any(name != "uncertain_deliveries" for name in self.block_reasons(conversation))

    def reserve(self, conversation: str, generation: int, inbox: str, timeout: float | None) -> str:
        identifier = secrets.token_urlsafe(18)
        with self.lock, self.db:
            row = self.db.execute(f"""SELECT 1 FROM inbox_items i JOIN conversations c ON c.chat_id=i.chat_id
                WHERE i.id=? AND i.chat_id=? AND i.generation=? AND c.generation=? AND i.state='pending'
                AND {_QUEUE_READY}""", (inbox, conversation, generation, generation)).fetchone()
            if not row:
                raise GatewayPersistenceError("Entrada não está pronta na geração vigente.")
            now = time.time()
            self.db.execute("INSERT INTO execution_turns(execution_id,conversation_id,generation,state,created_at,deadline) VALUES (?,?,?,'starting',?,?)",
                            (identifier, conversation, generation, now, now + timeout if timeout is not None else None))
            self.db.execute("""UPDATE inbox_items SET state='running',execution_id=?,
                route=CASE WHEN origin='web' AND route='steer' THEN 'queue' ELSE route END WHERE id=? AND state='pending'""", (identifier, inbox))
            self.db.execute("""UPDATE web_delegation_roots SET execution=?,state='running'
                            WHERE reply_inbox=? AND state='answered'""", (identifier, inbox))
            self.web.position_input(inbox)
        return identifier

    def bind(self, execution: str, epoch: str, thread: str, turn: str | None = None) -> None:
        with self.lock, self.db:
            row = self.db.execute("SELECT state,process_epoch,thread_id,turn_id FROM execution_turns WHERE execution_id=?", (execution,)).fetchone()
            if not row or row[0] not in {"starting", "active", "uncertain", "reconciling", "interrupting"}:
                return
            if any(existing is not None and incoming is not None and existing != incoming for existing, incoming in zip(row[1:], (epoch, thread, turn))):
                raise GatewayPersistenceError("A execução já possui outra identidade de processo, thread ou turno.")
            # Progresso tardio pode confirmar a identidade após perder o ACK,
            # mas não resolve sozinho a operação nem reabre estados terminais.
            self.db.execute("""UPDATE execution_turns SET process_epoch=COALESCE(process_epoch,?),
                thread_id=COALESCE(thread_id,?),turn_id=COALESCE(turn_id,?),
                state=CASE WHEN state='starting' THEN 'active' ELSE state END
                WHERE execution_id=?""", (epoch, thread, turn, execution))

    def operation(self, inbox: str, execution: str, method: str, turn: str | None, *, marker: str | None = None) -> str:
        identifier = secrets.token_urlsafe(18)
        with self.lock, self.db:
            row = self.db.execute("SELECT 1 FROM inbox_items i JOIN conversations c ON c.chat_id=i.chat_id WHERE i.id=? AND i.generation=c.generation AND i.state IN ('pending','running')", (inbox,)).fetchone()
            if not row:
                raise GatewayPersistenceError("Entrada já aceita, cancelada ou de geração antiga.")
            self.db.execute("INSERT INTO input_operations VALUES (?,?,?,?,?,?,'dispatching',NULL,?,?)", (identifier, inbox, execution, method, turn, marker or inbox, time.time(), time.time()))
        return identifier

    @staticmethod
    def _rpc_key(process_epoch: str, rpc_id: int | str) -> str:
        if not isinstance(process_epoch, str) or not process_epoch or type(rpc_id) not in {int, str} or isinstance(rpc_id, str) and not rpc_id:
            raise GatewayPersistenceError("Identidade de RPC inválida.")
        return json.dumps(rpc_id, ensure_ascii=True, separators=(",", ":"))

    def record_operation_rpc(self, operation_id: str, process_epoch: str, rpc_id: int | str) -> None:
        """Associa a RPC antes de escrevê-la, sem permitir troca de dono."""
        key = self._rpc_key(process_epoch, rpc_id)
        with self.lock, self.db:
            row = self.db.execute("""SELECT o.state,e.process_epoch,i.state,e.result,e.user_cancelled,e.generation,c.generation,
                e.state,o.method,i.origin
                FROM input_operations o JOIN execution_turns e ON e.execution_id=o.execution_id
                JOIN inbox_items i ON i.id=o.inbox_id JOIN conversations c ON c.chat_id=e.conversation_id
                WHERE o.operation_id=?""", (operation_id,)).fetchone()
            if not row or row[0] not in {"dispatching", "uncertain"} or row[1] != process_epoch or row[2] in {"cancelled", "failed"} or row[3] == "owner_discarded" or row[4] or row[5] != row[6]:
                raise GatewayPersistenceError("Operação não está disponível para esta RPC.")
            if row[8:] == ("turn/steer", "web") and row[7] != "active":
                raise GatewayPersistenceError("O turno Web já não está ativo para receber a correção.")
            existing = self.db.execute("SELECT process_epoch,rpc_id FROM input_operation_rpcs WHERE operation_id=?", (operation_id,)).fetchone()
            if existing:
                if existing != (process_epoch, key):
                    raise GatewayPersistenceError("A operação já possui outra identidade de RPC.")
                return
            if self.db.execute("SELECT 1 FROM input_operation_rpcs WHERE process_epoch=? AND rpc_id=?", (process_epoch, key)).fetchone():
                raise GatewayPersistenceError("A RPC já pertence a outra operação.")
            self.db.execute("INSERT INTO input_operation_rpcs VALUES (?,?,?)", (operation_id, process_epoch, key))

    def operation_for_rpc(self, process_epoch: str, rpc_id: int | str) -> dict[str, Any] | None:
        """Localiza o dono persistido pelo epoch e pelo tipo/valor do ID RPC.

        Retorna também tombstones: o chamador pode diagnosticar uma resposta
        tardia já resolvida, mas operation_result nunca ressuscita seu input.
        """
        key = self._rpc_key(process_epoch, rpc_id)
        with self.lock:
            row = self.db.execute("""SELECT o.operation_id,o.inbox_id,o.execution_id,o.method,o.expected_turn_id,o.state,
                e.conversation_id,e.generation,r.process_epoch,e.thread_id,e.turn_id,e.state,e.result,e.user_cancelled
                FROM input_operation_rpcs r JOIN input_operations o ON o.operation_id=r.operation_id
                JOIN execution_turns e ON e.execution_id=o.execution_id
                WHERE r.process_epoch=? AND r.rpc_id=? AND e.process_epoch=r.process_epoch""", (process_epoch, key)).fetchone()
        names = ("operation_id", "inbox_id", "execution_id", "method", "expected_turn_id", "state", "conversation_id", "generation", "process_epoch", "thread_id", "turn_id", "execution_state", "result", "user_cancelled")
        return dict(zip(names, row)) if row else None

    def operation_result(self, operation: str, state: str, reason: str | None = None) -> None:
        if state not in {"accepted", "rejected", "not_sent", "uncertain"}:
            raise GatewayPersistenceError("Resultado de input inválido.")
        with self.lock, self.db:
            row = self.db.execute("""SELECT o.inbox_id,o.execution_id,o.state,o.method,
                e.state,e.result,e.turn_id,i.state,i.origin,e.user_cancelled,e.generation,c.generation,e.web_stop_requested
                FROM input_operations o
                JOIN execution_turns e ON e.execution_id=o.execution_id JOIN inbox_items i ON i.id=o.inbox_id
                JOIN conversations c ON c.chat_id=e.conversation_id
                WHERE o.operation_id=?""", (operation,)).fetchone()
            if not row:
                raise GatewayPersistenceError("Operação de input desconhecida.")
            if row[2] in {"rejected", "not_sent", "resolved"} or row[7] in {"cancelled", "failed"} or row[5] == "owner_discarded":
                return
            if row[2] == "accepted" and state != "accepted":
                return
            confirmed = row[4] == "terminal" and row[5] in CONFIRMED_TERMINAL and bool(row[6])
            if row[3] == "turn/start" and confirmed:
                state, reason = "accepted", "terminal_confirmed"
            self.db.execute("UPDATE input_operations SET state=?,reason=?,updated_at=? WHERE operation_id=?", (state, reason, time.time(), operation))
            inbox_state = {"accepted": "accepted", "rejected": "pending", "not_sent": "pending", "uncertain": "uncertain"}[state]
            if state == "accepted" and row[4] == "terminal":
                inbox_state = "done"
            if row[3] == "turn/steer" and row[8] == "web" and state in {"rejected", "not_sent"}:
                # O STOP Web cancela só o turno. Uma orientação comprovadamente não enviada continua na fila.
                inbox_state = "cancelled" if (row[9] and not row[12]) or row[10] != row[11] else "pending"
                self.db.execute("""UPDATE inbox_items SET state=?,failure_reason=?,execution_id=NULL,route='queue'
                    WHERE id=? AND state!='cancelled'""", (inbox_state, reason, row[0]))
                self._touch_web_queue_revision(row[0])
            else:
                self.db.execute("UPDATE inbox_items SET state=?,failure_reason=?,execution_id=? WHERE id=? AND state!='cancelled'", (inbox_state, reason, row[1], row[0]))
            if state == "accepted":
                if row[3] == "turn/steer" and row[8] == "web" and row[4] == "terminal":
                    self.web.finish_steered_input(row[0], row[1])
                self.db.execute("UPDATE ingress_updates SET state='done',updated_at=? WHERE source_key=(SELECT source_key FROM inbox_items WHERE id=?) AND state='uncertain'", (time.time(), row[0]))
                if row[4] == "terminal":
                    self.learning.complete(row[1])
            if state == "uncertain" and not confirmed:
                self.db.execute("UPDATE execution_turns SET state='uncertain',result=? WHERE execution_id=? AND state!='terminal'", (reason or "input_unknown", row[1]))

    def terminal(self, execution: str, result: str) -> None:
        with self.lock, self.db:
            self.db.execute("""UPDATE execution_turns SET state='terminal',result=?,completed_at=?,
                user_cancelled=CASE WHEN web_stop_requested=1 AND ? IN ('interrupted','not_started','not_sent')
                    THEN 1 ELSE user_cancelled END
                WHERE execution_id=? AND state NOT IN ('uncertain','terminal')""", (result, time.time(), result, execution))
            self.db.execute("UPDATE inbox_items SET state='done' WHERE execution_id=? AND state='accepted'", (execution,))

    def record_web_interrupt(self, execution: str, failure_code: str) -> None:
        """Registra a causa da primeira interrupção local de um turno Web já iniciado."""
        with self.lock, self.db:
            self.db.execute("""UPDATE execution_turns SET web_interrupt_code=?
                WHERE execution_id=? AND turn_id IS NOT NULL AND state!='terminal'
                AND web_interrupt_code IS NULL AND user_cancelled=0""", (failure_code, execution))

    def save_terminal_output(
        self, execution: str, result: str, text: str | None, item: str, mode: str, delete_thoughts: bool,
        *, web_failure_code: str | None = None, web_response=None, telegram_parts: list[dict] | None = None,
        recover_web_output: bool = False, web_native_plan: bool = False,
    ) -> None:
        """Persiste terminalidade e conteúdo antes de liberar a espera do turno.

        A entrega pode ser planejada depois de um crash sem voltar a executar
        o modelo. Para falhas Web, pode persistir um código público do protocolo.
        Incerteza de input adicional permanece na operação/inbox.
        """
        with self.lock, self.db:
            previous = self.db.execute("""SELECT e.state,e.result,e.turn_id,e.delivery_state,
                EXISTS(SELECT 1 FROM inbox_items i WHERE i.execution_id=e.execution_id AND i.origin='web'),
                e.silent_completion,e.web_interrupt_code,e.web_stop_requested
                FROM execution_turns e WHERE e.execution_id=?""", (execution,)).fetchone()
            if previous and previous[0] == "terminal" and previous[1] == "owner_discarded":
                return
            if previous and previous[4] and previous[5] and result == "completed" and not web_native_plan:
                result, text = "completed_silent", None
            correction = (recover_web_output and previous and previous[4]
                          and previous[1] in {"interrupted", "failed"} and result in {"completed", "completed_silent"})
            if (previous and previous[0] == "terminal" and previous[1] in CONFIRMED_TERMINAL and previous[2]
                    and previous[3] is not None and not correction):
                # Um callback repetido ou um histórico incompleto não pode
                # substituir a resposta já confirmada e sua chave de entrega.
                result = previous[1]
            else:
                parts = json.dumps(telegram_parts, ensure_ascii=False) if telegram_parts is not None else None
                self.db.execute("""UPDATE execution_turns SET state='terminal',result=?,terminal_text=?,terminal_parts=?,
                    final_item_id=?,reply_mode=?,delete_thoughts=?,delivery_state=CASE WHEN delivery_state IN
                    ('sent','done','uncertain','suppressed') THEN delivery_state ELSE ? END,
                    silent_completion=CASE WHEN ? THEN 0 ELSE silent_completion END,completed_at=? WHERE execution_id=?""",
                    (result, text, parts, item, mode, int(delete_thoughts),
                     "pending" if text is not None else "suppressed", web_native_plan, time.time(), execution))
            if previous and previous[2] and result in CONFIRMED_TERMINAL:
                # O término correlacionado comprova o início deste turno, mas
                # não a aceitação de uma entrada adicional enviada por steer.
                self.db.execute("""UPDATE input_operations SET state='accepted',reason='terminal_confirmed',updated_at=?
                    WHERE execution_id=? AND method='turn/start' AND state IN ('dispatching','uncertain')
                    AND inbox_id IN (SELECT id FROM inbox_items WHERE state NOT IN ('cancelled','failed'))""", (time.time(), execution))
                self.db.execute("""UPDATE inbox_items SET state='accepted',failure_reason=NULL WHERE execution_id=?
                    AND state IN ('running','uncertain') AND id IN
                    (SELECT inbox_id FROM input_operations WHERE execution_id=? AND method='turn/start' AND state='accepted')""", (execution, execution))
                self.db.execute("""UPDATE ingress_updates SET state='done',updated_at=? WHERE state='uncertain'
                    AND source_key IN (SELECT i.source_key FROM inbox_items i JOIN input_operations o ON o.inbox_id=i.id
                        WHERE o.execution_id=? AND o.method='turn/start' AND o.state='accepted')""", (time.time(), execution))
            self.db.execute("UPDATE inbox_items SET state='done' WHERE execution_id=? AND state='accepted'", (execution,))
            if previous and previous[4]:
                if result in {"completed", "completed_silent"}:
                    self.web.finish(execution, state="completed", text=text or "", media_final=result == "completed_silent",
                                    response=web_response, recover_web_output=bool(correction))
                else:
                    if previous[7] and result in ("interrupted", "not_started", "not_sent"):
                        failure = "cancelled"
                        self.db.execute("UPDATE execution_turns SET user_cancelled=1 WHERE execution_id=?", (execution,))
                    elif result == "interrupted":
                        failure = previous[6] or ("gateway_stopped" if previous[1] == "gateway_restarted" else "turn_interrupted")
                    elif result in ("not_started", "not_sent", "rejected"):
                        failure = "input_not_sent"
                    else:
                        failure = web_failure_code or "turn_failed"
                    self.web.finish(execution, state="failed", failure_code=failure)

            if result in {"completed", "completed_silent"}:
                self.learning.complete(execution)

    def fail_input(self, inbox: str, reason: str) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE inbox_items SET state='failed',failure_reason=? WHERE id=? AND state IN ('pending','running')", (reason, inbox))

    def delivery_plan(self, key: str, conversation: str, generation: int, execution: str | None, thread: str | None, turn: str | None, kind: str, item: str, payload: dict[str, Any], part: int = 0) -> str:
        with self.lock, self.db:
            existing = self.db.execute("SELECT conversation_id,generation,execution_id,thread_id,turn_id,kind,item_id,part,payload,state FROM gateway_deliveries WHERE delivery_key=?", (key,)).fetchone()
            if existing:
                owner = (conversation, generation, execution, thread, turn, kind, item, part)
                if existing[:8] != owner or existing[8] is not None and json.loads(existing[8]) != payload:
                    raise GatewayPersistenceError("Chave de entrega já pertence a outro dono ou conteúdo.")
                return existing[9]
            self.db.execute("INSERT OR IGNORE INTO gateway_deliveries(delivery_key,conversation_id,generation,execution_id,thread_id,turn_id,kind,item_id,part,payload,state,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'planned',?,?)", (key, conversation, generation, execution, thread, turn, kind, item, part, json.dumps(payload, ensure_ascii=False), time.time(), time.time()))
            return str(self.db.execute("SELECT state FROM gateway_deliveries WHERE delivery_key=?", (key,)).fetchone()[0])

    def delivery_claim(self, key: str) -> bool:
        with self.lock, self.db:
            cursor = self.db.execute("UPDATE gateway_deliveries SET state='sending',attempts=attempts+1,updated_at=? WHERE delivery_key=? AND state IN ('planned','retryable')", (time.time(), key))
        return bool(cursor.rowcount)

    def delivery_result(self, key: str, state: str, message_id: int | None = None, reason: str | None = None) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE gateway_deliveries SET state=?,telegram_message_id=COALESCE(?,telegram_message_id),reason=?,updated_at=? WHERE delivery_key=?", (state, message_id, reason, time.time(), key))

    def retain(self, resource: str, consumer: str) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO resource_references VALUES (?,?,'retained')", (resource, consumer))

    def release_resources(self, consumer: str) -> list[str]:
        with self.lock, self.db:
            resources = [row[0] for row in self.db.execute("SELECT resource FROM resource_references WHERE consumer=?", (consumer,))]
            self.db.execute("UPDATE resource_references SET state='released' WHERE consumer=?", (consumer,))
            return [resource for resource in resources if not self.db.execute("SELECT 1 FROM resource_references WHERE resource=? AND state='retained'", (resource,)).fetchone()]

    def reset(self, conversation: str, generation: int, source: str | None = None) -> None:
        """Invalida fila e entregas sem declarar trabalho antigo concluído."""
        with self.lock, self.db:
            self.learning.discard(conversation, delete=True)
            key = "private_prompt:" + conversation
            prompt = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", (key,)).fetchone()
            if prompt and json.loads(prompt[0]).get("generation") == generation:
                self.db.execute("DELETE FROM gateway_checkpoints WHERE key=?", (key,))
            self.db.execute("UPDATE inbox_items SET state='cancelled' WHERE chat_id=? AND generation=? AND state IN ('pending','running','accepted')", (conversation, generation))
            self.db.execute("UPDATE gateway_deliveries SET state='suppressed',reason='generation_reset' WHERE conversation_id=? AND generation=? AND state IN ('planned','retryable')", (conversation, generation))
            self.db.execute("UPDATE ingress_updates SET state='cancelled' WHERE conversation_id=? AND generation=? AND state='received'", (conversation, generation))
            if source:
                self.db.execute("UPDATE ingress_updates SET state='done',updated_at=? WHERE source_key=?", (time.time(), source))

    def resolve(self, conversation: str, *, discard: bool) -> None:
        """Registra decisão explícita, sem repetir geração nem apagar efeito externo.

        A opção suportada é descartar a solicitação incerta. Repetição deve ser
        uma nova mensagem após reconciliação dos efeitos pelo responsável.
        """
        if not discard:
            raise GatewayPersistenceError("Reconcilie efeitos externos e envie uma nova solicitação; não há retry cego.")
        with self.lock, self.db:
            self.db.execute("UPDATE execution_turns SET state='terminal',result='owner_discarded',completed_at=? WHERE conversation_id=? AND state IN ('uncertain','reconciling')", (time.time(), conversation))
            self.db.execute("""UPDATE inbox_items SET state='cancelled' WHERE chat_id=? AND
                (state IN ('uncertain','uncertain_legacy') OR state IN ('running','accepted') AND execution_id IN
                    (SELECT execution_id FROM execution_turns WHERE conversation_id=? AND result='owner_discarded')
                 OR state='pending' AND id IN (SELECT o.inbox_id FROM input_operations o JOIN execution_turns e ON e.execution_id=o.execution_id
                    WHERE e.conversation_id=? AND e.result='owner_discarded' AND o.state IN ('dispatching','uncertain')))""", (conversation, conversation, conversation))
            self.db.execute("""UPDATE input_operations SET state='resolved',reason='owner_discarded' WHERE
                execution_id IN (SELECT execution_id FROM execution_turns WHERE conversation_id=?) AND
                (state='uncertain' OR state='dispatching' AND execution_id IN
                    (SELECT execution_id FROM execution_turns WHERE conversation_id=? AND result='owner_discarded'))""", (conversation, conversation))
            self.db.execute("UPDATE ingress_updates SET state='cancelled' WHERE conversation_id=? AND state='uncertain'", (conversation,))

    def purge(self, now: float | None = None) -> dict[str, int]:
        """Expurga conteúdo encerrado após sete dias e conserva tombstones.

        Chaves de replay e todas as incertezas permanecem. O estado não usa
        logs para armazenar payloads e não remove recursos ainda referenciados.
        """
        cutoff = (time.time() if now is None else now) - 7 * 86400
        with self.lock, self.db:
            self.learning.purge(cutoff)
            ingress = self.db.execute("UPDATE ingress_updates SET payload=NULL WHERE state IN ('done','failed','cancelled') AND created_at<? AND payload IS NOT NULL", (cutoff,)).rowcount
            inbox = self.db.execute("UPDATE inbox_items SET text='',turn_context='{}',attachment_ids='[]',structured_content='{}' WHERE state IN ('done','failed','cancelled') AND created_at<? AND (text!='' OR structured_content!='{}')", (cutoff,)).rowcount
            self.db.execute("UPDATE gateway_deliveries SET payload=NULL WHERE state IN ('sent','suppressed','failed') AND updated_at<? AND COALESCE(cleanup_state,'done')='done'", (cutoff,))
            self.db.execute("UPDATE execution_turns SET terminal_text=NULL,terminal_parts=NULL WHERE state='terminal' AND delivery_state IN ('done','suppressed') AND completed_at<?", (cutoff,))
        return {"ingress": ingress, "inbox": inbox}
