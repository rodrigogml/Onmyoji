"""Ciclo de vida do contexto Codex vinculado a uma conversa Telegram."""
from __future__ import annotations

from dataclasses import dataclass
import secrets
import sqlite3
import time
from typing import Any

from .codex_app_server import CodexProtocolError
from .codex_thread_lifecycle import apply_thread_lifecycle
from .state_layout import codex_home
from .telegram_commands import THREAD_LIFECYCLE_COMMANDS


_COMMAND_FOR = {action: command for command, action in THREAD_LIFECYCLE_COMMANDS.items()}
_PROMPTS = {
    "archive": "Arquivar o contexto Codex desta conversa? A fila fica fechada até você usar /desarquivar.",
    "unarchive": "Restaurar o contexto Codex desta conversa e voltar a receber solicitações?",
    "delete": "Excluir permanentemente o contexto Codex desta conversa? A próxima solicitação começa uma nova conversa.",
}
_RESULTS = {
    "archive": "Conversa arquivada. Use /desarquivar para retomá-la.",
    "unarchive": "Conversa restaurada. A próxima mensagem retoma o mesmo contexto.",
    "delete": "Contexto Codex excluído. A próxima solicitação começa uma nova conversa.",
}


def migrate_telegram_thread_lifecycle(database) -> None:
    """Guarda o estado da thread vinculada e o limite de uma operação por destino."""
    database.execute("""CREATE TABLE IF NOT EXISTS telegram_thread_lifecycle (
        conversation_id TEXT PRIMARY KEY, generation INTEGER NOT NULL, thread_id TEXT NOT NULL,
        archived INTEGER NOT NULL CHECK(archived IN (0,1)),
        operation TEXT CHECK(operation IN ('archive','unarchive','delete')),
        CHECK(archived=1 OR operation IS NOT NULL))""")
    database.execute("""CREATE TABLE IF NOT EXISTS telegram_thread_deletions (
        conversation_id TEXT NOT NULL, generation INTEGER NOT NULL, PRIMARY KEY(conversation_id,generation))""")
    database.execute("""CREATE TRIGGER IF NOT EXISTS redact_deleted_telegram_ingress
        AFTER UPDATE OF state ON ingress_updates
        WHEN NEW.state NOT IN ('received','preparing') AND NEW.payload!='{}' AND EXISTS (
            SELECT 1 FROM telegram_thread_deletions WHERE conversation_id=NEW.conversation_id AND generation=NEW.generation)
        BEGIN
            UPDATE ingress_updates SET payload='{}' WHERE source_key=NEW.source_key;
        END""")


class TelegramThreadLifecycleError(RuntimeError):
    """Condição impeditiva para uma alteração na conversa do Gateway."""


@dataclass(frozen=True)
class ThreadBinding:
    generation: int
    thread: str
    archived: bool
    operation: str | None


@dataclass(frozen=True)
class ThreadConfirmation:
    conversation: str
    sender: int
    message: int
    action: str
    binding: ThreadBinding
    expires: float


class TelegramThreadLifecycle:
    def _init_telegram_thread_lifecycle(self) -> None:
        self._thread_confirmations: dict[str, ThreadConfirmation] = {}
        self._thread_lifecycle_inflight: set[str] = set()

    def _telegram_thread_block(self, conversation: str) -> str:
        with self.database_lock:
            row = self.database.execute("""SELECT l.operation FROM telegram_thread_lifecycle l JOIN conversations c
                ON c.chat_id=l.conversation_id AND c.generation=l.generation WHERE c.chat_id=?""", (conversation,)).fetchone()
        if row is None:
            return ""
        if row[0]:
            return f"Há uma operação sem confirmação neste contexto Codex. Use {_COMMAND_FOR[row[0]]} para consultar e concluir."
        return "Esta conversa está arquivada. Use /desarquivar para retomá-la."

    def _telegram_thread_binding(self, conversation: str) -> ThreadBinding | None:
        row = self.database.execute("""SELECT c.generation,c.codex_thread_id,COALESCE(l.archived,0),l.operation
            FROM conversations c LEFT JOIN telegram_thread_lifecycle l
                ON l.conversation_id=c.chat_id AND l.generation=c.generation AND l.thread_id=c.codex_thread_id
            WHERE c.chat_id=?""", (conversation,)).fetchone()
        if row is None or not row[1]:
            return None
        return ThreadBinding(row[0], row[1], bool(row[2]), row[3])

    def _telegram_thread_busy(self, conversation: str, generation: int) -> bool:
        with self.app_server_lock:
            slot = self._slots.get(conversation)
            if slot and not slot.done.is_set():
                return True
            if any(turn.conversation_id == conversation and not turn.completed.is_set() for turn in self.app_turns.values()):
                return True
        if any(self.store.block_reasons(conversation).values()):
            return True
        source = getattr(self._input_local, "source", None) or ""
        return self.database.execute("""SELECT
            EXISTS(SELECT 1 FROM inbox_items WHERE chat_id=? AND generation=?
                   AND state IN ('pending','running','accepted','uncertain','uncertain_legacy'))
            OR EXISTS(SELECT 1 FROM ingress_updates WHERE conversation_id=? AND generation=? AND source_key!=?
                   AND state IN ('received','preparing'))
            OR EXISTS(SELECT 1 FROM gateway_deliveries WHERE conversation_id=? AND generation=?
                   AND state IN ('planned','retryable','sending'))
            OR EXISTS(SELECT 1 FROM related_work w JOIN execution_turns e ON e.execution_id=w.execution_id
                   WHERE e.conversation_id=? AND e.generation=?
                   AND (w.state IN ('running','pendingInit','unknown') OR
                        (w.result_version>w.delivered_version AND w.state NOT IN ('cancelled','consolidated','indeterminate'))))""",
            (conversation, generation, conversation, generation, source, conversation, generation, conversation, generation)).fetchone()[0] == 1

    def _telegram_thread_confirmation(self, conversation: str, action: str, sender: int) -> None:
        if not self.settings.app_server_enabled:
            self._ephemeral(conversation, "Esta operação requer o Codex App Server habilitado.")
            return
        with self.database_lock:
            binding = self._telegram_thread_binding(conversation)
        if binding is None:
            self._ephemeral(conversation, "Esta conversa ainda não tem contexto Codex vinculado.")
            return
        if binding.operation is not None and binding.operation != action:
            self._ephemeral(conversation, self._telegram_thread_block(conversation))
            return
        if reason := ({"archive": "Esta conversa já está arquivada."} if binding.archived
                      else {"unarchive": "Esta conversa já está ativa."}).get(action):
            if not binding.operation:
                self._ephemeral(conversation, reason)
                return
        token = secrets.token_urlsafe(12)
        keyboard = {"inline_keyboard": [[{"text": "Confirmar", "callback_data": f"th:{token}:confirm"},
                                          {"text": "Cancelar", "callback_data": f"th:{token}:cancel"}]]}
        address, topic = self._telegram_address(conversation)
        wording = _PROMPTS[action]
        if binding.operation is not None:
            wording = "O Codex não confirmou a operação anterior. Consultar o estado e concluir a operação se ainda for necessária?"
        wording += "\nAs mensagens e o tópico no Telegram serão preservados."
        sent = self.api.send(address, wording, reply_markup=keyboard, **topic)
        message_id = sent.get("message_id") if isinstance(sent, dict) else None
        if type(message_id) is not int:
            return
        now = time.monotonic()
        with self.control_state_lock:
            for prior, confirmation in list(self._thread_confirmations.items()):
                if confirmation.expires <= now or (confirmation.conversation, confirmation.sender) == (conversation, sender):
                    self._thread_confirmations.pop(prior)
            self._thread_confirmations[token] = ThreadConfirmation(conversation, sender, message_id, action, binding, now + 120)

    def _telegram_thread_callback(self, callback: dict[str, Any]) -> bool:
        parts = str(callback.get("data") or "").split(":")
        if parts[0] != "th":
            return False
        sender = callback.get("from") or {}
        sender_id = sender.get("id")
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        if (len(parts) != 3 or parts[2] not in {"confirm", "cancel"} or type(sender_id) is not int
                or sender.get("is_bot") is True or sender_id not in self.contacts.owners()
                or chat.get("type") not in {"private", "group", "supergroup"} or type(chat.get("id")) is not int
                or (chat["type"] == "private" and chat["id"] != sender_id)):
            return True
        with self.control_state_lock:
            entry = self._thread_confirmations.get(parts[1])
            if entry is None or entry.sender != sender_id or entry.message != message.get("message_id"):
                return True
            address, _topic = self._telegram_address(entry.conversation)
            incoming = self._conversation_id(chat, message)
            if chat["id"] != address or (incoming != entry.conversation and
                    ("message_thread_id" in message or "direct_messages_topic" in message)):
                return True
            self._thread_confirmations.pop(parts[1])
        try:
            self.api.answer_callback(str(callback["id"]))
        except (AttributeError, KeyError, OSError, RuntimeError):
            pass  # A confirmação continua vinculada ao token e à mensagem.
        if time.monotonic() >= entry.expires:
            self._ephemeral(entry.conversation, "Confirmação expirada. Envie o comando novamente.")
        elif parts[2] == "cancel":
            self._ephemeral(entry.conversation, "Operação cancelada.")
        else:
            self._apply_confirmed_telegram_thread_operation(entry)
        return True

    def _start_telegram_thread_operation(self, entry: ThreadConfirmation) -> None:
        scope, binding = entry.conversation, entry.binding
        with self.database_lock:
            with self.database:
                if (self._telegram_thread_binding(scope) != binding or scope in self._thread_lifecycle_inflight
                        or entry.sender not in self.contacts.owners()):
                    raise TelegramThreadLifecycleError("O contexto do comando mudou. Abra uma nova confirmação.")
                if self.database.execute("SELECT 1 FROM conversations WHERE codex_thread_id=? AND chat_id!=?", (binding.thread, scope)).fetchone():
                    raise TelegramThreadLifecycleError("Esse contexto Codex está vinculado a outro destino. Nenhuma alteração foi feita.")
                if self._telegram_thread_busy(scope, binding.generation):
                    raise TelegramThreadLifecycleError("Há trabalho pendente nesta conversa. Aguarde a fila e, em caso de incerteza, consulte /resolver.")
                self.database.execute("""INSERT INTO telegram_thread_lifecycle VALUES (?,?,?,?,?)
                    ON CONFLICT(conversation_id) DO UPDATE SET operation=excluded.operation""",
                    (scope, binding.generation, binding.thread, int(binding.archived), entry.action))
            self._thread_lifecycle_inflight.add(scope)

    def _apply_confirmed_telegram_thread_operation(self, entry: ThreadConfirmation) -> None:
        try:
            self._start_telegram_thread_operation(entry)
        except TelegramThreadLifecycleError as error:
            self._ephemeral(entry.conversation, str(error))
            return
        scope, binding, action = entry.conversation, entry.binding, entry.action
        try:
            client = self._app_client()
            missing = apply_thread_lifecycle(client, action, binding.thread, home=codex_home(self.settings.root))
            if action == "delete":
                self._new_conversation(scope, lifecycle_delete_thread=binding.thread)
            else:
                self._finish_telegram_thread_operation(entry, archived=binding.archived if missing else action == "archive")
        except CodexProtocolError as error:
            if binding.operation is None and not error.acceptance_unknown:
                self._finish_telegram_thread_operation(entry, archived=binding.archived)
                text = "O Codex recusou a operação. O vínculo anterior foi preservado."
                if error.rpc_code == -32601:
                    text = "Esta versão do Codex não oferece a operação solicitada. O vínculo anterior foi preservado."
            else:
                text = f"O Codex não confirmou a operação. Use {_COMMAND_FOR[action]} para verificar o mesmo contexto."
            self._ephemeral(scope, text)
            self._diagnostic("thread.lifecycle_unconfirmed", action=action, reason=error.kind)
        except (OSError, RuntimeError, ValueError, AttributeError, sqlite3.Error):
            self._ephemeral(scope, f"Não foi possível confirmar a operação. Use {_COMMAND_FOR[action]} para verificá-la.")
            self._diagnostic("thread.lifecycle_unconfirmed", action=action, reason="operational_failure")
        else:
            text = (_RESULTS[action] if not missing or action == "delete"
                    else "O Codex já não possui esse contexto. Use /excluir para limpar o vínculo local.")
            self._ephemeral(scope, text)
        finally:
            with self.database_lock:
                self._thread_lifecycle_inflight.discard(scope)

    def _finish_telegram_thread_operation(self, entry: ThreadConfirmation, *, archived: bool) -> None:
        keys = (entry.conversation, entry.binding.generation, entry.binding.thread, entry.action)
        with self.database_lock, self.database:
            if archived:
                sql = "UPDATE telegram_thread_lifecycle SET archived=1,operation=NULL WHERE conversation_id=? AND generation=? AND thread_id=? AND operation=?"
            else:
                sql = "DELETE FROM telegram_thread_lifecycle WHERE conversation_id=? AND generation=? AND thread_id=? AND operation=?"
            if self.database.execute(sql, keys).rowcount != 1:
                raise TelegramThreadLifecycleError("O vínculo do contexto mudou durante a operação.")

    def _redact_deleted_telegram_thread(self, conversation: str, generation: int) -> None:
        """Limpa o conteúdo desta geração, preservando as chaves e os recibos operacionais."""
        owner = (conversation, generation)
        self.database.execute("INSERT INTO telegram_thread_deletions VALUES (?,?)", owner)
        for table in ("conversation_messages", "bot_messages"):
            self.database.execute(f"DELETE FROM {table} WHERE chat_id=? AND generation=?", owner)
        self.database.execute("DELETE FROM telegram_external_messages WHERE conversation_id=? AND generation=?", owner)
        self.database.execute("""UPDATE inbox_items SET text='',attachment_ids='[]',turn_context='{}',structured_content='{}'
            WHERE chat_id=? AND generation=? AND state IN ('done','failed','cancelled')""", owner)
        self.database.execute("""UPDATE ingress_updates SET payload='{}' WHERE conversation_id=? AND generation=?
            AND state NOT IN ('received','preparing')""", owner)
        self.database.execute("""UPDATE execution_turns SET terminal_text=NULL,terminal_parts=NULL WHERE conversation_id=? AND generation=?
            AND state='terminal'""", owner)
        self.database.execute("""UPDATE related_work SET result_ref=NULL,result_hash=NULL WHERE execution_id IN (
            SELECT execution_id FROM execution_turns WHERE conversation_id=? AND generation=? AND state='terminal')""", owner)
        self.database.execute("""UPDATE gateway_deliveries SET payload=NULL WHERE conversation_id=? AND generation=?
            AND state NOT IN ('planned','retryable','sending')""", owner)
        self.database.execute("DELETE FROM telegram_thread_lifecycle WHERE conversation_id=? AND generation=?", owner)
