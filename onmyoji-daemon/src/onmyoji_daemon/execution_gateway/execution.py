"""Coordenação de entradas, turnos e gerações do Gateway de Conversas.

O dispatcher recebe steering sem adquirir a reserva de outra conversa. A espera
de um turno pertence ao executor, nunca ao polling nem ao leitor do protocolo.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import threading
import time
from typing import Any

from ..agent_notification.monitor import FULL_TURN
from ..codex_app_server import CodexAppServer, CodexProtocolError
from ..codex_capabilities import CapabilitySet
from ..codex_execution import CodexExecutionError, CodexLaunch, CodexMaintenanceError
from ..instructions import TelegramTurnContext
from ..mcp.reconciliation import mcp_reconciliation_pending
from ..rpc import RpcError
from ..telegram_delivery import DeliveryOwner, DeliverySuppressed, DeliveryUncertain, DeliveryQueueFull
from ..telegram_formatting import plain_text
from ..telegram_persistence import GatewayPersistenceError
from ..telegram_process import ProcessRecoveryError, record_process, recover_process, mark_stopped
from ..telegram_thread_lifecycle import TelegramThreadLifecycleError
from ..telegram_commands import CONTROL_COMMANDS, REGISTERED_COMMANDS
from .mcp_activity import mcp_activity_details
from .media_policy import channel_audio, validate_telegram_media
from .recovery import ExecutionRecovery
from .runtime_limits import begin_turn
from .turn_telemetry import TurnTelemetry, normalize_context_usage, normalize_file_changes, normalize_plan, normalize_turn_diff
from .web_attachments import remove_web_execution_staging, stage_web_attachment, web_execution_staging
from .web_goals import WebGoalExecution, _NATIVE_GOAL_METHODS
from .web_planning_questions import WebPlanningQuestions


_WEB_TELEMETRY_METHODS = frozenset({"turn/plan/updated", "turn/diff/updated", "thread/tokenUsage/updated"})
_APP_NOTIFICATION_METHODS = frozenset({
    "account/login/completed", "account/updated", "turn/started", "turn/completed", "item/started", "item/completed", "skills/changed",
    "serverRequest/resolved",
}) | _WEB_TELEMETRY_METHODS | _NATIVE_GOAL_METHODS
_WEB_EXECUTION_ITEMS = {
    "commandExecution": "Comando",
    "mcpToolCall": "Ferramenta MCP",
    "dynamicToolCall": "Ferramenta",
    "fileChange": "Alteração de arquivos",
    "webSearch": "Pesquisa na web",
    "collabAgentToolCall": "Delegação",
    "collabToolCall": "Delegação",
}
_WEB_EXECUTION_STATUSES = {"completed": "Concluído", "failed": "Falhou", "declined": "Recusado", "interrupted": "Interrompido"}


class ExecutionGateway(WebGoalExecution, WebPlanningQuestions, ExecutionRecovery):
    """Máquina de estados integrada ao Gateway, com contratos de canal existentes."""

    def _start_execution_state(self) -> None:
        self.store.acquire_lease(self.settings.state_dir / "gateway-writer.lock")
        self.store.recover()
        self._cleanup_web_attachment_staging()
        self.offset = self.store.checkpoint(str(self.bot_id or "unknown"))
        self.capabilities = CapabilitySet.from_instance(self.settings.root, self.settings.executable, self.settings.project)
        self.related_work.recover()
        self._restore_terminal_outputs()
        with self.database_lock:
            queued = [str(row[0]) for row in self.database.execute("SELECT DISTINCT chat_id FROM inbox_items WHERE state IN ('pending','uncertain','uncertain_legacy')")]
        for conversation in queued:
            self._wake_worker(conversation)
        threading.Thread(target=self._ingress_watch, daemon=True).start()
        threading.Thread(target=self._delivery_watch, daemon=True).start()
        threading.Thread(target=self._work_watch, daemon=True).start()

    def _poll(self) -> None:
        assert self.api
        reconnecting = False
        while not self.stop_event.is_set():
            try:
                updates = self.api.call("getUpdates", {"offset": self.offset, "timeout": self.settings.poll_timeout, "allowed_updates": ["message", "edited_message", "callback_query"]}) or []
                if reconnecting:
                    self._request_command_sync()
                    reconnecting = False
                for update in sorted(updates, key=lambda value: value.get("update_id", 0) if isinstance(value, dict) else 0):
                    # Só avançamos sobre cada update efetivamente recebido e persistido.
                    self._receive_update(update)
                    self.offset = self.store.checkpoint(str(self.bot_id or "unknown"))
            except Exception:
                reconnecting = True
                self._record_error("Falha ao receber updates do Telegram; consumo será retomado pelo checkpoint persistido.")
                self.stop_event.wait(3)

    def _receive_update(self, update: dict[str, Any]) -> None:
        if not isinstance(update, dict):
            return
        message = update.get("message") or update.get("edited_message") or (update.get("callback_query") or {}).get("message") or {}
        chat = message.get("chat") or {}
        conversation = None
        if isinstance(chat.get("id"), int):
            conversation = self._conversation_id(chat, message)
        generation = self._generation(conversation) if conversation else None
        text = str(message.get("text") or "").strip()
        is_message = bool(update.get("message") or update.get("edited_message"))
        session = self.totp_sessions.get(conversation)
        prompt = self.store.private_prompt(conversation) if conversation else None
        if prompt and prompt.get("generation") != generation:
            prompt = None
        command = text.split(maxsplit=1)[0].split("@", 1)[0].casefold() if text else ""
        if is_message and command in {"/login", "/config"} and type(message.get("date")) is int:
            # A data do Telegram possui resolução de 1 segundo: útil como
            # aproximação da latência externa, não para microbenchmark.
            age = time.time() - message["date"]
            if 0 <= age <= 600:
                self._diagnostic("menu.inbound_age", stage=command[1:], duration_ms=int(age * 1000))
        protected_password = (session and session.get("phase") == "password") or prompt
        controls = REGISTERED_COMMANDS
        private_control = ("totp_password" if protected_password and command not in controls else "pair_pin" if command == "/pair" else None) if is_message else None
        token = session.get("token") if session else None
        token_hash = hashlib.sha256(token.encode()).hexdigest() if isinstance(token, str) else prompt.get("token_hash") if prompt else None
        persisted = {"update_id": update.get("update_id"), "private_control": private_control, "private_control_token_hash": token_hash} if private_control else update
        if private_control:
            with self.workers_lock:
                source, inserted = self.store.ingest(str(self.bot_id or "unknown"), persisted, conversation, generation)
                if inserted:
                    self._private_updates[source] = update
        elif is_message and command == "/totp" and (message.get("from") or {}).get("id") in self.contacts.owners():
            old_session = None
            with self.workers_lock, self.database_lock, self.control_state_lock:
                source, inserted = self.store.ingest(str(self.bot_id or "unknown"), persisted, conversation, generation)
                if inserted:
                    intent = secrets.token_urlsafe(8)
                    if self.store.record_private_prompt(conversation, generation, intent, time.time() + 180):
                        self._totp_intents[source] = intent
                        old_session = self.totp_sessions.pop(conversation, None)
                    else:
                        self.store.ingress_state(source, "cancelled")
            if old_session:
                try:
                    self.deliveries.submit(conversation, lambda: self._delete_totp_messages(conversation, old_session))
                except DeliveryQueueFull:
                    self._diagnostic("cleanup.deferred", reason="delivery_queue_full")
        else:
            self.store.ingest(str(self.bot_id or "unknown"), persisted, conversation, generation)
        self._pump_ingress()

    @staticmethod
    def _ingress_control(update: dict[str, Any]) -> bool:
        message = update.get("message") or update.get("edited_message") or {}
        text = str(message.get("text") or message.get("caption") or "")
        command = text.split(maxsplit=1)[0].split("@", 1)[0].casefold() if text else ""
        return bool(update.get("private_control")) or bool(update.get("callback_query")) or command in CONTROL_COMMANDS

    def _ingress_watch(self) -> None:
        ticks = 0
        while not self.stop_event.wait(0.1):
            self._pump_ingress()
            ticks += 1
            if ticks % 600 == 0:
                self.store.purge()

    def _delivery_watch(self) -> None:
        while not self.stop_event.wait(1):
            self._restore_terminal_outputs()

    def _work_watch(self) -> None:
        while not self.stop_event.wait(1):
            self.related_work.tick(enabled=self.settings.post_turn_results)
            self._cleanup_web_attachment_staging()
            with self.database_lock:
                conversations = [row[0] for row in self.database.execute("SELECT DISTINCT e.conversation_id FROM execution_turns e LEFT JOIN input_operations o ON o.execution_id=e.execution_id WHERE e.state IN ('uncertain','reconciling') OR o.state='uncertain' LIMIT 16")]
            for conversation in conversations:
                self._reconcile_conversation(conversation)
                if not self.store.blocked(conversation):
                    self._wake_worker(conversation)
            if self.app_server and not self.app_server.running():
                with self.app_server_lock:
                    executions = list(self._uncertain_permits)
                for execution in executions:
                    self._release_uncertain_permit(execution)

    def _pump_ingress(self) -> None:
        for row in self.store.ingress_pending():
            source, payload, conversation, generation = row
            try:
                update = json.loads(payload)
            except (ValueError, TypeError):
                self.store.ingress_state(source, "failed")
                continue
            control = self._ingress_control(update)
            message = update.get("message") or update.get("edited_message") or {}
            command = str(message.get("text") or "").split(maxsplit=1)
            command = command[0].split("@", 1)[0].casefold() if command else ""
            protected = update.get("private_control") == "totp_password" or command == "/totp" or str((update.get("callback_query") or {}).get("data") or "").startswith("totp:")
            lane = "protected:" + str(conversation) if protected else "control:" + source if control else "input:" + str(conversation)
            semaphore = self._control_limit if control else self._preparation_limit
            with self.workers_lock:
                if lane in self._ingress_workers or not semaphore.acquire(blocking=False):
                    continue
                self._ingress_workers.add(lane)
                if not self.store.ingress_claim(source):
                    self._ingress_workers.discard(lane)
                    semaphore.release()
                    continue
                if update.get("private_control"):
                    update = self._private_updates.pop(source, None)
                    if update is None:
                        self.store.ingress_state(source, "cancelled")
                        self._ingress_workers.discard(lane)
                        semaphore.release()
                        continue
            threading.Thread(target=self._prepare_ingress, args=(row, update, lane, semaphore), daemon=True).start()

    def _prepare_ingress(self, row: tuple[Any, ...], update: dict[str, Any], lane: str, semaphore: Any) -> None:
        source, payload, conversation, generation = row
        self._input_local.source, self._input_local.generation, self._input_local.route = source, generation, "auto"
        with self.workers_lock:
            intent = self._totp_intents.pop(source, None)
        self._input_local.totp_intent_token = intent
        started = time.monotonic()
        callback_data = str((update.get("callback_query") or {}).get("data") or "")
        message = update.get("message") or update.get("edited_message") or {}
        text = str(message.get("text") or "").strip()
        control = text.split(maxsplit=1)[0].split("@", 1)[0].casefold() if text else ""
        menu_stage = ("callback" if callback_data.startswith(("cfg:", "lg:", "ag:"))
                      else control[1:] if control in {"/config", "/login"} else "")
        try:
            if conversation and generation != self._generation(conversation):
                if json.loads(payload).get("private_control"):
                    message = update.get("message") or update.get("edited_message") or {}
                    self._delete_received_command(int((message.get("chat") or {}).get("id") or 0), message)
                self.store.ingress_state(source, "cancelled")
                return
            metadata = json.loads(payload)
            private_control = metadata.get("private_control")
            if private_control == "totp_password":
                message = update.get("message") or update.get("edited_message") or {}
                sender = message.get("from") or {}
                session = self.totp_sessions.get(conversation)
                token = session.get("token") if session else None
                captured_hash = metadata.get("private_control_token_hash")
                token_matches = isinstance(token, str) and hashlib.sha256(token.encode()).hexdigest() == captured_hash
                if sender.get("id") in self.contacts.owners() and session and session.get("phase") == "password" and token_matches:
                    self._totp_password(conversation, message, expected_token=token)
                else:
                    self._delete_received_command(int((message.get("chat") or {}).get("id") or sender.get("id") or 0), message)
                    if isinstance(captured_hash, str) and self.store.close_private_prompt(conversation, generation, captured_hash) and sender.get("id") in self.contacts.owners():
                        self._ephemeral(conversation, "O desafio protegido da sessão anterior foi encerrado. Use /totp para iniciar outro.")
            else:
                self._update(update)
            self.store.ingress_state(source, "done")
        except Exception as error:
            # Pode ter havido um controle/envio; não reproduzir após restart.
            self.store.ingress_state(source, "uncertain")
            self._diagnostic("input.uncertain", reason="preparation_interrupted", stage="ingress", code=type(error).__name__)
        finally:
            if menu_stage:
                self._diagnostic("menu.dispatch", stage=menu_stage, duration_ms=int((time.monotonic() - started) * 1000))
            if intent:
                with self.control_state_lock:
                    live = self.totp_sessions.get(conversation)
                if not live or live.get("token") != intent:
                    self.store.clear_private_prompt(conversation, generation, intent)
            self._input_local.source = self._input_local.generation = None
            self._input_local.route = "auto"
            self._input_local.totp_intent_token = None
            with self.workers_lock:
                self._ingress_workers.discard(lane)
            semaphore.release()

    def _recovery_control(self, conversation: str, argument: str) -> None:
        self._reconcile_conversation(conversation)
        self._restore_terminal_outputs()
        if argument == "descartar":
            with self.app_server_lock:
                active = [active for active in self.app_turns.values() if active.conversation_id == conversation and not active.completed.is_set()]
            if active:
                self._ephemeral(conversation, "Há turno ainda ativo. Cancele e aguarde a confirmação antes de resolver incertezas.")
                return
            with self.database_lock:
                unresolved = self.database.execute("SELECT thread_id,process_epoch,execution_id FROM execution_turns WHERE conversation_id=? AND state IN ('uncertain','reconciling')", (conversation,)).fetchall()
            client = self.app_server
            if client and client.running():
                epoch = str(getattr(client, "process_epoch", ""))
                for thread, expected_epoch, execution in unresolved:
                    if expected_epoch != epoch or not thread:
                        continue
                    try:
                        response = client.request("thread/read", {"threadId": thread, "includeTurns": True})
                        turns = response.get("thread", {}).get("turns", [])
                        turn = turns[-1] if turns else None
                        if not isinstance(turn, dict) or turn.get("status") not in {"completed", "interrupted", "failed"}:
                            if isinstance(turn, dict) and isinstance(turn.get("id"), str):
                                client.request("turn/interrupt", {"threadId": thread, "turnId": turn["id"]})
                            self._ephemeral(conversation, "Solicitei interrupção, mas o término ainda não foi confirmado. Confira /resolver novamente antes de descartar.")
                            return
                    except Exception:
                        self._ephemeral(conversation, "Não foi possível confirmar o encerramento da execução. Ela continua bloqueada para evitar sobreposição de efeitos.")
                        return
            self.store.resolve(conversation, discard=True)
            for _thread, _epoch, execution in unresolved:
                self._release_uncertain_permit(execution)
            self._wake_worker(conversation)
            remaining = self.store.blocked(conversation)
            message = "Solicitações incertas encerradas localmente. Isso não desfaz envios ou ações externas."
            message += "\nAinda há pendências:\n" + self._recovery_status_text(conversation) if remaining else " A conversa está liberada para novas solicitações."
            self._ephemeral(conversation, message, seconds=30)
            return
        self._ephemeral(conversation, self._recovery_status_text(conversation), seconds=30)

    def _enqueue_related_result(self, conversation: str, generation: int, execution: str, work: str, attempt: int, result: dict[str, Any], key: str) -> None:
        """Aceita apenas dados de filho cujo pai/geração ainda autorizam entrega."""
        with self.database_lock, self.database:
            row = self.database.execute("SELECT e.state,e.result,c.generation,e.user_cancelled FROM execution_turns e JOIN conversations c ON c.chat_id=e.conversation_id WHERE e.execution_id=? AND e.conversation_id=? AND e.generation=?", (execution, conversation, generation)).fetchone()
            if not row or row != ("terminal", "completed", generation, 0):
                raise DeliverySuppressed("Resultado de trabalho cancelado ou de geração antiga.")
            payload = {"provenance": "onmyoji_runtime_result", "work_id": work, "attempt": attempt, "parent_execution_id": execution, "result": result, "authority": "data_only"}
            self.store.enqueue(conversation, generation, json.dumps(payload, ensure_ascii=False), [], {"source_trust": "SYSTEM_EVENT", "conversation_kind": self._conversation_kind(conversation), "system_result": payload}, source=key, route="result", limit=self.settings.max_pending_items)
        self._wake_worker(conversation)

    def _wake_worker(self, conversation: str) -> None:
        from .scheduler import wake
        wake(self, str(conversation))

    def _enqueue_turn(self, chat_id: Any, text: str, attachments: list[dict[str, Any]], turn_context: dict[str, Any] | None = None, structured_content: dict[str, Any] | None = None) -> None:
        conversation = str(chat_id)
        generation = getattr(self._input_local, "generation", None)
        generation = self._generation(conversation) if generation is None else generation
        if generation != self._generation(conversation):
            raise RuntimeError("A conversa foi reiniciada durante o recebimento; envie novamente na nova conversa.")
        context = dict(turn_context or {})
        source = getattr(self._input_local, "source", None)
        route = getattr(self._input_local, "route", "auto")
        structured = self._structured_location_content(structured_content or {})
        inbox = self.store.enqueue(conversation, generation, text, [item["id"] for item in attachments], context, structured_content=structured, source=source, route=route, limit=self.settings.max_pending_items)
        if inbox is None:
            return
        self._diagnostic("input.persisted", generation=generation, input_id=inbox, route=route)
        with self.workers_changed:
            self.workers_changed.notify_all()
        if self.store.next_input(conversation, self._generation(conversation)):
            self._wake_worker(conversation)

    def _worker(self, chat_id: Any) -> None:
        """Despacha FIFO e mantém despertar atômico com a saída do worker."""
        conversation = str(chat_id)
        try:
            while not self.stop_event.is_set():
                with self.app_server_lock:
                    slot = self._slots.get(conversation)
                    if slot and slot.done.is_set():
                        self._slots.pop(conversation, None); slot = None
                if self.store.blocked(conversation):
                    self._reconcile_conversation(conversation)
                    if self.store.blocked(conversation):
                        return
                generation = self._generation(conversation)
                item = self.store.next_input(conversation, generation)
                if not slot and item:
                    with self._login_lock:
                        if self._login_session is None:
                            from ..telegram import ConversationExecution
                            with self.database_lock:
                                generation = self._generation(conversation)
                                item = self.store.next_input(conversation, generation)
                                if not item:
                                    continue
                                identifier = self.store.reserve(conversation, generation, item["id"], self.settings.turn_timeout)
                            slot = ConversationExecution(identifier, conversation, generation, item)
                            with self.app_server_lock:
                                self._slots[conversation] = slot
                            threading.Thread(target=self._execute_inbox, args=(slot,), daemon=True).start()
                            continue
                if slot and slot.inbox.get("origin") == "web":
                    if correction := self.store.next_web_steer_input(conversation, generation):
                        self._steer_input(slot, correction)
                elif slot and item and slot.active and self._can_steer(slot, item):
                    self._steer_input(slot, item)
                    continue
                with self.workers_changed:
                    # O enqueue só decide criar worker sob este mesmo mutex.
                    # Reconsultar dentro dele fecha a corrida fila vazia/saída.
                    if not slot and self.store.next_input(conversation, self._generation(conversation)) is None:
                        return
                    self.workers_changed.wait(timeout=0.1)
        except GatewayPersistenceError:
            self._diagnostic("input.dispatch_deferred", reason="state_changed")
        finally:
            with self.workers_changed:
                self.workers.discard(conversation)
                # Falha inesperada não pode deixar uma inbox pronta sem dono.
                if not self.stop_event.is_set() and not self.store.blocked(conversation) and self.store.next_input(conversation, self._generation(conversation)) and conversation not in self._slots:
                    self.workers.add(conversation)
                    threading.Thread(target=self._worker, args=(conversation,), daemon=True).start()

    def _load_input(self, conversation: str, item: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        wanted = json.loads(item["attachment_ids"])
        if item.get("origin") == "web":
            if not isinstance(wanted, list) or any(not isinstance(identifier, str) for identifier in wanted):
                raise GatewayPersistenceError("As referências dos anexos Web são inválidas.")
            slot = getattr(self._execution_local, "slot", None)
            generation = slot.generation if slot else self._generation(conversation)
            context = json.loads(item["turn_context"])
            if not isinstance(context, dict):
                raise GatewayPersistenceError("O contexto Web persistido é inválido.")
            voice = {"web_voice_reply": True} if context.get("web_voice_reply") is True else {}
            web = {key: context[key] for key in ("web_goal", "web_skills", "web_project", "web_instructions", "web_resume", "specialist")
                   if key in context}
            if context.get("web_planning") is True:
                web["web_planning"] = True
            attachments = self.store.web_turn_attachments(conversation, generation, item["id"], wanted) if wanted else []
            notes = context.get("voice_note_ids", [])
            if (not isinstance(notes, list) or notes != [entry["id"] for entry in attachments
                                                        if entry["mime_type"].startswith("audio/") and entry["id"] in notes]):
                raise GatewayPersistenceError("As notas de voz do turno Web são inválidas.")
            for entry in attachments:
                if entry["id"] in notes:
                    entry["voice_note"] = True
            if "web_execution" not in context:
                return attachments, {**voice, **web}  # Entradas já admitidas antes da preferência por conversa.
            options = context["web_execution"]
            if (not isinstance(options, dict) or not isinstance(options.get("model"), str)
                    or not isinstance(options.get("reasoning_effort"), str) or type(options.get("show_activity")) is not bool):
                raise GatewayPersistenceError("As preferências de execução Web persistidas são inválidas.")
            return attachments, {"web_execution": options, **voice, **web}
        available = {entry["id"]: entry for entry in self._attachment_rows(conversation, 50)}
        if not isinstance(wanted, list) or any(identifier not in available for identifier in wanted):
            raise RuntimeError("Um anexo desta solicitação não está mais disponível; não é seguro omiti-lo.")
        context = json.loads(item["turn_context"])
        return [available[identifier] for identifier in wanted], context if isinstance(context, dict) else {}

    def _load_structured_input(self, item: dict[str, Any]) -> dict[str, Any]:
        """Revalida geodados persistidos antes de compor start ou steering."""
        return self._structured_location_content(item.get("structured_content") or {})

    def _execute_inbox(self, slot: Any) -> None:
        self._execution_local.slot = slot
        web = slot.inbox.get("origin") == "web"
        try:
            attachments, context = self._load_input(slot.conversation_id, slot.inbox)
            if slot.inbox.get("notification"):
                self._notification_destination(context["notification"])
            if slot.generation != self._generation(slot.conversation_id):
                self.store.fail_input(slot.inbox["id"], "generation_reset")
                self.store.terminal(slot.identifier, "cancelled")
                return
            if web:
                if json.loads(slot.inbox.get("structured_content") or "{}") != {}:
                    raise GatewayPersistenceError("A entrada estruturada Web persistida é inválida.")
                structured = {}
            else:
                structured = self._load_structured_input(slot.inbox)
            if web and "specialist" in context:
                from ..specialists import SpecialistError

                try:
                    invocation = self._resolve_web_specialist(context["specialist"], context.get("web_project"))
                except SpecialistError:
                    if "web_goal" in context:
                        from ..web_conversations.repository import WebConversationError

                        self._record_goal_error(slot.conversation_id.removeprefix("web:"), WebConversationError(
                            "goal_specialist_changed", "O especialista da meta não está disponível. Verifique o catálogo ou recrie a meta."))
                    self._diagnostic("specialist.unavailable", conversation=slot.conversation_id)
                    if "web_goal" not in context and self.store.web.mark_specialist_failure(slot.identifier):
                        return
                    raise
                context["specialist"].update(invocation.metadata())
                self.store.web.update_specialist(slot.identifier, context["specialist"])
                context["specialist_invocation"] = invocation
            if web and "web_goal" in context:
                if not isinstance(context["web_goal"], dict) or context["web_goal"].get("action") not in ("start", "resume"):
                    raise GatewayPersistenceError("A solicitação de meta persistida é inválida.")
                self._execute_web_goal(slot, context)
                return
            if structured:
                self._turn(slot.conversation_id, slot.inbox["text"], attachments, context, structured)
            else:
                self._turn(slot.conversation_id, slot.inbox["text"], attachments, context)
        except Exception as error:
            reason = error.code if slot.inbox.get("notification") and isinstance(error, RpcError) else "preparation_failed"
            self.store.fail_input(slot.inbox["id"], reason)
            self.store.terminal(slot.identifier, "not_started" if web or slot.inbox.get("notification") else "failed")
            self._record_error("Não foi possível preparar a solicitação.")
            if self.api and not web and not slot.inbox.get("notification") and slot.generation == self._generation(slot.conversation_id):
                self._ephemeral(slot.conversation_id, "Não foi possível preparar a solicitação ou seus anexos. Envie novamente após conferir os arquivos.")
        finally:
            if getattr(slot, "budget_reserved", False):
                slot.budget_reserved = False
                self.work.release()
            with self.database_lock, self.database:
                if web and slot.cancel_requested:
                    self.database.execute("""UPDATE execution_turns SET user_cancelled=1
                        WHERE execution_id=? AND web_stop_requested=1 AND state!='terminal'
                        AND NOT EXISTS (SELECT 1 FROM input_operations WHERE execution_id=?)""",
                        (slot.identifier, slot.identifier))
                if self.stop_event.is_set():
                    self.database.execute("UPDATE inbox_items SET state='pending',execution_id=NULL WHERE execution_id=? AND state='running' AND EXISTS (SELECT 1 FROM execution_turns e JOIN conversations c ON c.chat_id=e.conversation_id WHERE e.execution_id=? AND e.user_cancelled=0 AND e.generation=c.generation AND NOT EXISTS (SELECT 1 FROM input_operations o WHERE o.execution_id=e.execution_id))", (slot.identifier, slot.identifier))
                    self.database.execute("UPDATE execution_turns SET state='terminal',result='not_sent',completed_at=? WHERE execution_id=? AND user_cancelled=0 AND NOT EXISTS (SELECT 1 FROM input_operations WHERE execution_id=?)", (time.time(), slot.identifier, slot.identifier))
                self.database.execute("UPDATE execution_turns SET state='terminal',result='not_started',completed_at=? WHERE execution_id=? AND state IN ('starting','active') AND NOT EXISTS (SELECT 1 FROM input_operations WHERE execution_id=?)", (time.time(), slot.identifier, slot.identifier))
                self.database.execute("UPDATE inbox_items SET state='failed',failure_reason='not_started' WHERE execution_id=? AND state='running' AND EXISTS (SELECT 1 FROM execution_turns WHERE execution_id=? AND state='terminal')", (slot.identifier, slot.identifier))
            slot.done.set()
            self._execution_local.slot = None
            if web and (titles := getattr(getattr(self, "_web_conversations", None), "titles", None)) is not None:
                titles.wake.set()
            self._wake_worker(slot.conversation_id)

    def _can_steer(self, slot: Any, item: dict[str, Any]) -> bool:
        active = slot.active
        if item.get("origin", "telegram") != "telegram" or getattr(active, "channel_type", "telegram") != "telegram":
            return False
        if not active or active.completed.is_set() or not active.turn_id or active.cancel_requested or active.suppressed or slot.generation != self._generation(slot.conversation_id):
            return False
        if item["route"] == "queue":
            return False
        if item["route"] == "result":
            return False
        if item["route"] != "steer" and self.settings.busy_input_policy != "steer":
            return False
        try:
            attachments, context = self._load_input(slot.conversation_id, item)
        except Exception:
            self.store.fail_input(item["id"], "attachment_missing")
            return False
        if context.get("source_trust") != "OWNER" or self._conversation_kind(slot.conversation_id) != "private":
            return False
        if not self.capabilities.supports("steering"):
            return False
        if attachments and not all(self.capabilities.input_supported(item["kind"]) for item in attachments):
            return False
        # Modelo/esforço mudados são uma barreira de próximo turno.
        return self._execution_preferences(slot.conversation_id) == getattr(active, "execution_preferences", self._execution_preferences(slot.conversation_id))

    def _web_steer_target(self, slot: Any) -> tuple[Any, Any] | None:
        if self.stop_event.is_set() or slot.done.is_set() or slot.cancel_requested or slot.inbox.get("origin") != "web":
            return None
        with self.app_server_lock:
            active, client = slot.active, self.app_server
            if (self._slots.get(slot.conversation_id) is not slot or not active or not active.turn_id
                    or active.origin != "web" or active.channel_type != "web" or active.source_trust != "WEB_OPERATOR"
                    or active.conversation_id != slot.conversation_id or active.generation != slot.generation
                    or active.execution_id != slot.identifier or self.app_turns.get(active.thread_id) is not active
                    or active.completed.is_set() or active.cancel_requested or active.suppressed
                    or client is None or getattr(client, "process_epoch", "legacy") != active.process_epoch):
                return None
        if slot.generation != self._generation(slot.conversation_id) or not self.capabilities.input_supported("text"):
            return None
        return active, client

    def web_steering_available(self, conversation: str) -> bool:
        """Confere se a instância tem um turno Web apto a receber correções explícitas."""
        with self.app_server_lock:
            slot = self._slots.get("web:" + conversation)
        return slot is not None and self._web_steer_target(slot) is not None

    def web_planning_available(self) -> bool:
        """Descobre o modo sem bloquear as consultas de histórico do navegador."""
        if not self.settings.app_server_enabled or self.stop_event.is_set():
            return False
        with self.app_server_lock:
            client = self.app_server
            epoch = getattr(client, "process_epoch", None)
            cached = getattr(self, "_web_planning_capability", None)
            if cached and cached[:2] == (client, epoch) and time.monotonic() < cached[2]:
                return cached[3]
            if not getattr(self, "_web_planning_probe_running", False):
                self._web_planning_probe_running = True
                threading.Thread(target=self._probe_web_planning_async, daemon=True).start()
        return False

    def _probe_web_planning_async(self) -> None:
        try:
            with self.app_server_lock:
                client = self.app_server
            if client is None or not client.running():
                try:
                    client = self._app_client()
                except (CodexProtocolError, ProcessRecoveryError):
                    with self.app_server_lock:
                        client = self.app_server
                        self._web_planning_capability = (
                            client, getattr(client, "process_epoch", None), time.monotonic() + 10, False)
                    return
            self._probe_web_planning(client)
        finally:
            with self.app_server_lock:
                self._web_planning_probe_running = False

    def _probe_web_planning(self, client: CodexAppServer) -> bool:
        epoch = getattr(client, "process_epoch", None)
        with self.app_server_lock:
            cached = getattr(self, "_web_planning_capability", None)
            if cached and cached[:2] == (client, epoch) and time.monotonic() < cached[2]:
                return cached[3]
        if not epoch:
            return False
        supported = False
        expires = float("inf")
        try:
            data = client.request("collaborationMode/list", {}, timeout=3, process_epoch=epoch).get("data")
            if isinstance(data, list):
                supported = {"plan", "default"}.issubset(
                    preset.get("mode") for preset in data
                    if isinstance(preset, dict) and isinstance(preset.get("mode"), str))
            else:
                expires = time.monotonic() + 30
        except CodexProtocolError as error:
            if error.rpc_code != -32601:
                expires = time.monotonic() + 30
        with self.app_server_lock:
            if client is not self.app_server or epoch != getattr(client, "process_epoch", None):
                return False
            self._web_planning_capability = (client, epoch, expires, supported)
        return supported

    def _remember_web_collaboration(self, thread: str, result: dict) -> None:
        mode = result.get("collaborationMode")
        mode = mode if isinstance(mode, dict) else {}
        thread_record = result.get("thread")
        thread_record = thread_record if isinstance(thread_record, dict) else {}
        self._execution_local.web_collaboration = (
            thread, mode.get("mode"), result.get("model") or thread_record.get("model"),
            result.get("reasoningEffort") or thread_record.get("reasoningEffort"),
        )

    def _web_collaboration(self, thread: str, planning: bool, model: str | None, effort: str | None) -> dict | None:
        local_thread, mode, effective_model, effective_effort = getattr(
            self._execution_local, "web_collaboration", (None, None, None, None))
        if local_thread != thread:
            mode, effective_model, effective_effort = None, None, None
        if not planning and mode != "plan":
            return None
        model = model or effective_model
        if not isinstance(model, str) or not model:
            raise CodexProtocolError("O Codex não confirmou o modelo do modo de colaboração.", kind="not_sent")
        return {"mode": "plan" if planning else "default", "settings": {
            "model": model, "reasoning_effort": effort or effective_effort, "developer_instructions": None,
        }}

    def _steer_input(self, slot: Any, item: dict[str, Any]) -> None:
        web = item.get("origin") == "web"
        conversation, generation = slot.conversation_id, slot.generation
        if web:
            if item.get("route") != "steer":
                return
            target = self._web_steer_target(slot)
            if target is None:
                self.store.requeue_web_steer(item, conversation, generation)
                return
            active, client = target
        else:
            active = slot.active
        operation = None
        requesting = False
        try:
            if self.stop_event.is_set() or slot.cancel_requested or active.cancel_requested:
                return
            attachments, context = self._load_input(conversation, item)
            if web:
                options = context.get("web_execution", {})
                preferences = (options.get("model", self.settings.model), options.get("reasoning_effort", self.settings.effort))
                if "specialist" in context:
                    from ..specialists import SpecialistError
                    try:
                        invocation = self._resolve_web_specialist(context["specialist"], context.get("web_project"))
                        context["specialist"].update(invocation.metadata())
                    except SpecialistError:
                        self.store.requeue_web_steer(item, conversation, generation)
                        return
                selected = context.get("specialist", {})
                current = getattr(active, "web_context", {}).get("specialist", {})
                if (any(selected.get(key) != current.get(key) for key in ("specialist_id", "specialist_project_id", "work_id", "revision"))
                        or selected.get("continue_from_message_id")
                        or preferences != getattr(active, "execution_preferences", None)
                        or (options.get("service_tier") or "default") != getattr(active, "web_service_tier", "default")
                        or (context.get("web_planning") is True) != active.web_planning
                        or any(context.get(key) != getattr(active, "web_context", {}).get(key)
                               for key in ("web_project", "web_instructions"))
                        or any(key in context for key in ("web_goal", "web_voice_reply", "web_skills"))
                        or json.loads(item.get("structured_content") or "{}") != {}):
                    self.store.requeue_web_steer(item, conversation, generation)
                    return
                operation = self.store.claim_web_steer(item, conversation, generation, slot.identifier,
                                                       active.thread_id, active.turn_id, active.process_epoch)
                if operation is None:
                    self.store.requeue_web_steer(item, conversation, generation)
                    return
                inputs = [{"type": "text", "text": item["text"] or "O operador enviou anexos sem mensagem textual."},
                          *self._serialize_attachments(active, attachments, steering=True, inbox=item["id"])]
            else:
                structured = self._load_structured_input(item)
                inputs = self._serialize_input(active, item["text"], attachments, context, structured, inbox=item["id"])
                if self.stop_event.is_set() or slot.cancel_requested or active.cancel_requested:
                    return
                operation = self.store.operation(item["id"], slot.identifier, "turn/steer", active.turn_id)
            if (self.stop_event.is_set() or slot.cancel_requested or active.cancel_requested or active.suppressed
                    or generation != self._generation(conversation)
                    or (web and (active.completed.is_set() or self.app_server is not client
                                 or getattr(client, "process_epoch", "legacy") != active.process_epoch))):
                self.store.operation_result(operation, "not_sent", "generation_reset")
                return
            params = {"threadId": active.thread_id, "expectedTurnId": active.turn_id, "input": inputs, "clientUserMessageId": item["id"]}
            requesting = True
            result = self._request_input_operation(client if web else self.app_server, operation, "turn/steer", params)
            if result.get("turnId") != active.turn_id:
                raise CodexProtocolError("Confirmação de steering divergente.", kind="uncertain")
            self.store.operation_result(operation, "accepted")
            if not web:
                with self.database_lock, self.database:
                    self.database.execute("UPDATE inbox_items SET execution_id=? WHERE id=?", (slot.identifier, item["id"]))
            self._diagnostic("input.accepted", input_id=item["id"], route="steer", generation=generation)
        except Exception as error:
            if operation is None:
                if web:
                    self.store.requeue_web_steer(item, conversation, generation)
                else:
                    self.store.fail_input(item["id"], "preparation_failed")
                    if self.api and generation == self._generation(conversation):
                        self._ephemeral(conversation, "Não foi possível preparar a nova mensagem ou seus anexos. Ela não foi enviada ao turno ativo.")
                return
            kind = "not_sent" if web and not requesting else getattr(error, "kind", "uncertain")
            with self.database_lock:
                observed = self.database.execute("SELECT state FROM input_operations WHERE operation_id=?", (operation,)).fetchone()
            if observed and observed[0] == "accepted":
                self._diagnostic("input.accepted", input_id=item["id"], route="steer", reason="event_confirmed")
                return
            if observed and observed[0] in {"rejected", "not_sent", "resolved"}:
                return
            if kind == "not_sent":
                self.store.operation_result(operation, "not_sent", "transport_not_sent")
            elif kind == "rejected":
                self.store.operation_result(operation, "rejected", "steer_rejected")
                # Toda recusa usa fila após terminalidade; não martelar mesmo turno.
                if not web:
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE inbox_items SET route='queue' WHERE id=?", (item["id"],))
                self._diagnostic("input.routed", input_id=item["id"], route="queue", reason="steer_rejected")
            else:
                self.store.operation_result(operation, "uncertain", "steer_ack_missing")
                self._diagnostic("input.uncertain", input_id=item["id"], route="steer")
                if self.api and not web:
                    self._ephemeral(conversation, "A confirmação da nova mensagem se perdeu. Vou reconciliar o histórico; ela não será reenviada automaticamente.")

    def _owner(self, active: Any) -> DeliveryOwner:
        return DeliveryOwner(active.conversation_id, active.generation, active.execution_id, active.thread_id, active.turn_id)

    def _delivery_authorized(self, owner: DeliveryOwner, kind: str) -> bool:
        if not owner.execution or kind in {"terminal", "receipt"}:
            return True
        with self.database_lock:
            row = self.database.execute("SELECT user_cancelled,state FROM execution_turns WHERE execution_id=? AND conversation_id=? AND generation=?", (owner.execution, owner.conversation, owner.generation)).fetchone()
        if not row:
            return True  # Chamadas internas legadas sem reserva persistida.
        return not row[0] and (kind not in {"additional", "media", "menu", "sticker"} or row[1] == "active")

    def _visible_text(self, active: Any, key: str, kind: str, item: str, text: str, event: dict[str, Any] | None) -> None:
        owner = self._owner(active)
        values = dict(active.telegram_topic_values)
        keys = self.deliveries.plan_text(owner, key, kind, item, active.chat_id, text, **values)
        def send() -> None:
            if active.cancel_requested or kind == "thought" and not self._conversation_settings(active.conversation_id)["share_thoughts"]:
                with self.database_lock, self.database:
                    self.database.executemany("UPDATE gateway_deliveries SET state='suppressed',reason='thoughts_disabled' WHERE delivery_key=? AND state='planned'", [(value,) for value in keys])
                return
            sent = self.deliveries.text(owner, key, kind, item, self.api, active.chat_id, text, **values)
            if kind == "thought":
                with active.cleanup_lock:
                    active.thought_ids.extend(message["message_id"] for message in sent if isinstance(message.get("message_id"), int))
        if event is None:
            send()
            return
        try:
            future = self.deliveries.submit(active.conversation_id, send)
        except DeliveryQueueFull:
            active.progress_failed = True
            with self.database_lock, self.database:
                self.database.executemany("UPDATE gateway_deliveries SET state='failed',reason='delivery_queue_full' WHERE delivery_key=? AND state='planned'", [(value,) for value in keys])
            self._diagnostic("delivery.queue_full", generation=active.generation, kind=kind, reason="not_admitted")
            return
        with active.cleanup_lock:
            active.output_futures.append(future)

    def _settle_visible(self, active: Any) -> None:
        with active.cleanup_lock:
            futures = list(active.output_futures)
        for future in futures:
            try:
                future.result()
            except DeliverySuppressed:
                pass
            except Exception:
                active.progress_failed = True
                self._diagnostic("delivery.uncertain", generation=active.generation, kind="progress")

    def _restore_pending_visible(self, active: Any) -> None:
        with self.database_lock:
            rows = self.database.execute("SELECT delivery_key,kind,item_id,part,payload FROM gateway_deliveries WHERE execution_id=? AND kind IN ('thought','partial') AND state IN ('planned','retryable') ORDER BY created_at,part", (active.execution_id,)).fetchall()
        for key, kind, item, part, raw in rows:
            if kind == "thought" and not self._conversation_settings(active.conversation_id)["share_thoughts"]:
                self.store.delivery_result(key, "suppressed", reason="thoughts_disabled")
                continue
            payload = json.loads(raw)
            # Mensagens pendentes de versões antigas também devem permitir cópia.
            send_values = {name: value for name, value in payload["values"].items() if name != "protect_content"}
            try:
                self.deliveries.effect(self._owner(active), key, kind, item, payload, lambda: self.api.send(payload["chat_id"], payload["text"], **send_values), part=part)
            except DeliveryUncertain:
                active.progress_failed = True

    def _terminal_answer(self, active: Any) -> str | None:
        if active.suppressed or active.status == "completed" and (active.sticker_only_sent or active.silent_completion):
            return None
        if getattr(active, "origin", "telegram") == "web":
            return (getattr(active, "recovered_answer", active.final_text) or None) if active.status == "completed" and not active.user_cancelled else None
        if active.user_cancelled:
            return "O turno foi cancelado. As mensagens ainda na fila foram preservadas. Efeitos externos já iniciados podem exigir conferência."
        if hasattr(active, "recovered_answer"):
            return active.recovered_answer
        if active.status == "completed":
            if getattr(active, "origin", "telegram") == "event":
                return active.final_text or None
            return active.final_text or "O agente concluiu o turno sem uma resposta textual."
        if active.final_text:
            return "Resposta parcial; o turno foi interrompido ou falhou.\n\n" + active.final_text
        if active.status == "interrupted":
            return "O turno foi cancelado. As mensagens ainda na fila foram preservadas."
        return self._public_turn_error(active.failure_detail)

    def _save_turn_output(self, active, result, delete, web_failure_code=None, *, recover_gateway_stop=False):
        """Valida a resposta final de um turno explícito e confirma sua projeção."""
        from .response import parse_response

        blocks = None
        if (active.response_schema and active.final_text and not active.suppressed and not active.user_cancelled
                and result != "completed_silent" and not active.sticker_only_sent):
            active.final_text, parsed = parse_response(active.final_text)
            if result == "completed":
                blocks = parsed
        answer = self._terminal_answer(active)
        native_plan = (active.web_plan.strip() if result in {"completed", "completed_silent"}
                       and not active.suppressed and not active.user_cancelled and active.channel_type == "web" else "")
        if native_plan:
            result = "completed"
            active.silent_completion = False
            if blocks is None:
                blocks = [{"type": "text", "text": answer}] if answer and answer.strip() != native_plan else []
            blocks = [{"type": "markdown", "text": native_plan}, *(block for block in blocks
                       if block.get("type") not in {"text", "markdown"} or block["text"].strip() != native_plan)]
        if blocks is not None:
            if active.channel_type == "web":
                from ..web_conversations.outbound import prepare_final_response

                with prepare_final_response(self, active, blocks) as (response, projection):
                    self.store.save_terminal_output(active.execution_id, result, projection or answer, active.final_item_id,
                                                    active.reply_mode, delete, web_response=response,
                                                    recover_gateway_stop=recover_gateway_stop, web_native_plan=bool(native_plan))
                return
            from .telegram_response import telegram_parts

            active.terminal_parts = telegram_parts(self, active, blocks)
            if active.reply_mode == "audio" and all("text" in part and "question" not in part for part in active.terminal_parts):
                active.terminal_parts = None
        self.store.save_terminal_output(active.execution_id, result, answer, active.final_item_id, active.reply_mode,
                                        delete, web_failure_code=web_failure_code, telegram_parts=active.terminal_parts,
                                        recover_gateway_stop=recover_gateway_stop)

    def _deliver_terminal(self, active: Any, answer: str, mode: str) -> None:
        """Entrega resultado persistido sem reiniciar geração do modelo."""
        def cancelled() -> bool:
            if active.user_cancelled:
                return True
            with self.database_lock:
                row = self.database.execute("SELECT user_cancelled FROM execution_turns WHERE execution_id=?", (active.execution_id,)).fetchone()
            if row and row[0]:
                active.user_cancelled = True
            return active.user_cancelled

        if cancelled():
            answer, mode = self._terminal_answer(active), "text"
        address, topic = active.chat_id, active.telegram_topic_values
        if active.terminal_parts and not active.user_cancelled:
            from .telegram_response import deliver_telegram_parts

            try:
                deliver_telegram_parts(self, active, active.terminal_parts)
            except DeliverySuppressed:
                if not cancelled() or active.generation != self._generation(active.conversation_id):
                    raise
            else:
                active.terminal_announced = True
        if mode == "audio" and not active.terminal_announced and not active.user_cancelled:
            output = self._outbox(active.conversation_id, active.execution_id) / ("resposta." + self.settings.voice_format)
            self.store.retain(str(output.parent), active.execution_id)
            try:
                if not output.is_file():
                    self._tts(plain_text(answer), output)
                validate_telegram_media(self.settings, output, "voice")
            except Exception:
                answer = ("Não consegui gerar a resposta em áudio.\n\n" + answer) if self.settings.voice_fallback_to_text else "Não consegui gerar a resposta em áudio. Altere o modo para texto."
            else:
                if cancelled():
                    answer, mode = self._terminal_answer(active), "text"
                else:
                    try:
                        self.deliveries.effect(self._owner(active), f"{active.execution_id}:final:voice", "final", active.final_item_id, {"path": str(output), "chat_id": address, "values": topic}, lambda: self.api.send_file("sendVoice", address, output, "voice", **topic))
                    except DeliverySuppressed:
                        if not cancelled() or active.generation != self._generation(active.conversation_id):
                            raise
                        answer, mode = self._terminal_answer(active), "text"
                    else:
                        active.terminal_announced = True
        if not active.terminal_announced:
            item_id, kind = active.final_item_id, "final"
            if cancelled():
                answer, item_id, kind = self._terminal_answer(active), "cancelled_notice", "terminal"
                with self.database_lock, self.database:
                    self.database.execute("UPDATE gateway_deliveries SET state='suppressed',reason='user_cancelled' WHERE execution_id=? AND kind='final' AND state IN ('planned','retryable')", (active.execution_id,))
            try:
                sent = self.deliveries.text(self._owner(active), f"{active.execution_id}:final:{item_id}", kind, item_id, self.api, address, answer, **topic)
            except DeliverySuppressed:
                if kind != "final" or not cancelled() or active.generation != self._generation(active.conversation_id):
                    raise
                answer, item_id = self._terminal_answer(active), "cancelled_notice"
                with self.database_lock, self.database:
                    self.database.execute("UPDATE gateway_deliveries SET state='suppressed',reason='user_cancelled' WHERE execution_id=? AND kind='final' AND state IN ('planned','retryable')", (active.execution_id,))
                sent = self.deliveries.text(self._owner(active), f"{active.execution_id}:final:{item_id}", "terminal", item_id, self.api, address, answer, **topic)
            with self.database_lock, self.database:
                for message in sent:
                    self.database.execute("INSERT OR IGNORE INTO bot_messages VALUES (?,?,?,?)", (active.conversation_id, active.generation, message["message_id"], time.time()))
            active.terminal_announced = True
        with self.database_lock, self.database:
            self.database.execute("UPDATE execution_turns SET delivery_state='sent' WHERE execution_id=?", (active.execution_id,))

    def _restore_terminal_outputs(self) -> None:
        if not self.api or not self._recovery_delivery_lock.acquire(blocking=False):
            return
        try:
            with self.database_lock:
                rows = self.database.execute("SELECT execution_id,conversation_id,generation,thread_id,turn_id,process_epoch,terminal_text,final_item_id,reply_mode,delete_thoughts,delivery_state,user_cancelled,terminal_parts FROM execution_turns WHERE state='terminal' AND terminal_text IS NOT NULL AND delivery_state IN ('pending','sent') AND NOT EXISTS (SELECT 1 FROM inbox_items i WHERE i.execution_id=execution_turns.execution_id AND i.origin IN ('event','web')) ORDER BY completed_at LIMIT 32").fetchall()
            for execution, conversation, generation, thread, turn, epoch, text, item, mode, delete, delivery_state, user_cancelled, parts in rows:
                with self.app_server_lock:
                    if any(slot.identifier == execution and not slot.done.is_set() for slot in self._slots.values()):
                        continue
                from ..telegram import AppServerTurn
                address, topic = self._telegram_address(conversation)
                active = AppServerTurn(address, thread or "", threading.Event(), turn_id=turn, conversation_id=conversation, generation=generation, process_epoch=epoch or "", execution_id=execution, final_item_id=item or "final", telegram_topic_values=topic, delete_on_finish=bool(delete), user_cancelled=bool(user_cancelled), terminal_parts=json.loads(parts) if parts else None)
                active.completed.set()
                if generation != self._generation(conversation):
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE execution_turns SET delivery_state='suppressed' WHERE execution_id=?", (execution,))
                    continue
                try:
                    if active.user_cancelled:
                        with self.database_lock, self.database:
                            self.database.execute("UPDATE gateway_deliveries SET state='suppressed',reason='user_cancelled' WHERE execution_id=? AND kind IN ('thought','partial') AND state IN ('planned','retryable')", (execution,))
                    else:
                        self._restore_pending_visible(active)
                    if delivery_state != "sent":
                        self._deliver_terminal(active, text, mode or "text")
                    else:
                        active.terminal_announced = True
                    self._finish_resources(active)
                except DeliveryUncertain:
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE execution_turns SET delivery_state='uncertain' WHERE execution_id=?", (execution,))
                except DeliverySuppressed:
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE execution_turns SET delivery_state='suppressed' WHERE execution_id=?", (execution,))
                except Exception:
                    self._diagnostic("delivery.restore_failed", execution_id=execution, reason="restore_failed")
        finally:
            self._recovery_delivery_lock.release()

    def _serialize_input(self, active: Any, text: str, attachments: list[dict[str, Any]], turn_context: dict[str, Any] | None = None, structured_content: dict[str, Any] | None = None,
                         *, inbox: str | None = None) -> list[dict[str, Any]]:
        context = TelegramTurnContext.from_value(turn_context)
        try:
            content = json.loads(text) if context.is_context_snapshot else text
        except (ValueError, TypeError):
            content = text
        structured = self._structured_location_content(structured_content or {})
        envelope = {"telegram_turn": {"provenance": {"conversation_kind": context.conversation_kind, "source_trust": context.source_trust, "contains_untrusted_context": context.contains_untrusted_context}, "content": content if content or structured else "O usuário enviou anexos sem mensagem textual.", **structured}}
        return [{"type": "text", "text": json.dumps(envelope, ensure_ascii=False, allow_nan=False)},
                *self._serialize_attachments(active, attachments, inbox=inbox)]

    def _serialize_attachments(self, active: Any, attachments: list[dict[str, Any]], *, steering: bool = False,
                               inbox: str | None = None) -> list[dict[str, Any]]:
        web = getattr(active, "channel_type", "telegram") == "web"
        inputs: list[dict[str, Any]] = []
        audio_received = False
        transcripts: list[str] = []
        voice_notes: list[str] = []
        audio_policy = channel_audio(self.settings, "web" if web else "telegram")
        if web and attachments:
            directory = web_execution_staging(self.settings.project, active.execution_id)
            self.store.retain(str(directory), active.execution_id)
        for attachment in attachments:
            if active.generation != self._generation(active.conversation_id):
                raise DeliverySuppressed("Geração do anexo encerrada.")
            if web:
                path, mime, image = stage_web_attachment(self.settings.root, self.settings.project, active.execution_id, attachment)
                note = attachment.get("voice_note") is True
                label = "web_voice_note" if note else "web_attachment"
                if mime.startswith("audio/"):
                    kind = "voice" if note else "audio"
                else:
                    kind = "photo" if image else "document"
            else:
                label = "telegram_attachment"
                path = self._stage_attachment(active.conversation_id, attachment, active)
                self.store.retain(str(path), active.execution_id)
                kind, mime = attachment["kind"], attachment.get("mime_type")
            if steering and not self.capabilities.input_supported(kind):
                raise CodexProtocolError("O formato anexado não é aceito durante um turno.", kind="not_sent")
            data = {"id": attachment["id"], "kind": kind, "name": attachment["name"], "mime_type": mime, "local_path": str(path)}
            if (kind == "voice" and audio_policy.transcribe_voice) or (kind == "audio" and audio_policy.transcribe_audio):
                transcription = attachment.get("transcription")
                if not isinstance(transcription, dict):
                    transcription = (self._voice_transcription(path, active.conversation_id, channel="web") if web
                                     else self._voice_transcription(path, active.conversation_id))
                data["transcription"] = transcription
                audio_received = web
                transcript = transcription.get("text")
                if transcription.get("status") == "available" and isinstance(transcript, str) and transcript.strip():
                    if web:
                        transcripts.append(transcript.strip())
                    if kind == "voice":
                        voice_notes.append(transcript.strip())
            if kind == "photo":
                inputs.append({"type": "localImage", "path": str(path)})
            inputs.append({"type": "text", "text": json.dumps({label: data}, ensure_ascii=False)})
        if voice_notes and (queue := getattr(self.store, "learning", None)) is not None:
            queue.accept_voice(inbox or getattr(active, "inbox_id", None), active.conversation_id,
                               active.generation, voice_notes)
        if not steering and audio_received and active.inbox_id and (titles := getattr(getattr(self, "_web_conversations", None), "titles", None)) is not None:
            titles.accept_audio(active.inbox_id, transcripts)
        return inputs

    def _app_turn(self, chat_id: Any, text: str, attachments: list[dict[str, Any]] | None = None, turn_context: dict[str, Any] | None = None, structured_content: dict[str, Any] | None = None) -> tuple[str | None, str]:
        from ..telegram import AppServerTurn
        from .response import VERSION, output_schema
        conversation = str(chat_id)
        slot = getattr(self._execution_local, "slot", None)
        web = bool(slot and slot.inbox.get("origin") == "web")
        generation = slot.generation if slot else self._generation(conversation)
        if self.stop_event.is_set() or slot and (slot.cancel_requested or generation != self._generation(conversation)):
            raise CodexProtocolError("Solicitação cancelada antes de iniciar geração.", kind="not_sent")
        self._execution_local.failure_stage = "app_server"
        client = self._app_client()
        notification = None if web else (turn_context or {}).get("notification")
        planning = web and (turn_context or {}).get("web_planning") is True
        if planning and not self._probe_web_planning(client):
            self.store.fail_input(slot.inbox["id"], "planning_unavailable")
            self.store.terminal(slot.identifier, "not_started")
            self.store.finish_web_execution(slot.identifier, state="failed", failure_code="planning_unavailable")
            raise CodexProtocolError("O Codex está sem suporte ao modo Planejamento.", kind="not_sent")
        self._execution_local.failure_stage = "thread"
        options = (turn_context or {}).get("web_execution", {}) if web else {}
        web_context = {key: turn_context[key] for key in ("web_project", "web_instructions", "web_resume", "specialist")
                       if web and key in (turn_context or {})}
        project = web_context.get("web_project")
        resume = web_context.get("web_resume")
        workspace = self._web_run_workspace(project) if project is not None else self.settings.project
        if web:
            preferences = (options.get("model", self.settings.model), options.get("reasoning_effort", self.settings.effort))
            context_args = {"project": project, "instructions": web_context.get("web_instructions"),
                            "execution_id": slot.identifier} if web_context else {}
            if "specialist" in web_context:
                context_args["specialist"] = turn_context["specialist_invocation"]
                context_args["continuation"] = web_context["specialist"].get("continue_from_message_id")
            if resume:
                context_args["resume_thread"] = resume["thread"]
            try:
                epoch = getattr(client, "process_epoch", None)
                try:
                    thread = self._app_web_thread(conversation, client, generation, preferences[0], **context_args)
                except CodexProtocolError as error:
                    if (error.kind != "transport_lost" or self.stop_event.is_set() or slot.cancel_requested
                            or generation != self._generation(conversation)
                            or client.running() and getattr(client, "process_epoch", None) == epoch):
                        raise
                    # A preparação da thread ainda não enviou a mensagem ao Codex.
                    self._diagnostic("thread.prepare_retry", reason=error.kind, execution_id=slot.identifier)
                    client = self._app_client()
                    if slot.cancel_requested or generation != self._generation(conversation):
                        raise DeliverySuppressed("A conversa mudou durante a recuperação do App Server.")
                    thread = self._app_web_thread(conversation, client, generation, preferences[0], **context_args)
            except DeliverySuppressed:
                raise
            except Exception:
                if ("specialist" in web_context or getattr(self._execution_local, "history_ceiling", None) is not None):
                    self.store.web.mark_specialist_failure(slot.identifier, "specialist_session_failure")
                raise
            if getattr(self._execution_local, "history_ceiling", None) is not None:
                web_context["history_ceiling"] = self._execution_local.history_ceiling
        else:
            thread = self._app_thread(chat_id, client, turn_context)
            preferences = self._execution_preferences(chat_id)
        managed = notification and notification.get("monitor_account")
        restricted_event = managed and notification.get("turn_access") != FULL_TURN
        if managed:
            options = notification["execution"]
            preferences = (options["model"], options["reasoning_effort"])
        email = notification and (managed or notification["response_channel"]["type"] == "email")
        address, topic = (0, {}) if web or email else self._telegram_address(conversation)
        reply_mode = "text" if web or email else self._channel_state(chat_id)["reply_mode"]
        active = AppServerTurn(
            address, thread, threading.Event(),
            reply_mode="text" if email else reply_mode,
            telegram_topic_values=topic, conversation_id=conversation,
            source_trust="WEB_OPERATOR" if web else TelegramTurnContext.from_value(turn_context).source_trust,
            generation=generation, process_epoch=str(getattr(client, "process_epoch", "legacy")),
            origin="web" if web else "event" if notification else "telegram",
            channel_type="web" if web else "email" if email else "telegram",
            workspace=workspace, web_context=web_context, web_planning=planning,
            browser_event_allowed=bool(notification and not restricted_event),
        )
        active.execution_preferences = preferences
        if web or not notification:
            active.response_schema = VERSION
        if slot:
            active.execution_id, active.inbox_id = slot.identifier, slot.inbox["id"]
            slot.active = active
            self.store.bind(active.execution_id, active.process_epoch, thread)
            with self.database_lock, self.database:
                self.database.execute("UPDATE execution_turns SET resource_revision=?,response_schema=? WHERE execution_id=?",
                    (getattr(self._execution_local, "thread_contract", None) if not email else None, active.response_schema, active.execution_id))
        self._execution_local.active = active
        with self.app_server_lock:
            self.app_turns[thread] = active
        try:
            system_result = None if web else (turn_context or {}).get("system_result")
            external, external_ids = ("", []) if system_result or email or web else self._pending_external(conversation)
            inputs = []
            if web:
                skills = []
                if (turn_context or {}).get("web_skills"):
                    from ..web_conversations.skills import selected_skill_inputs

                    try:
                        text, skills = selected_skill_inputs(self, client, text, turn_context)
                    except CodexProtocolError as error:
                        if error.kind == "not_sent":
                            self.store.fail_input(active.inbox_id, "input_not_sent")
                            self.store.terminal(active.execution_id, "not_started")
                            self.store.finish_web_execution(active.execution_id, state="failed", failure_code="input_not_sent")
                        raise
                inputs = [{"type": "text", "text": text or "O operador enviou anexos sem mensagem textual."},
                          *skills, *self._serialize_attachments(active, attachments or [])]
                if origin := web_context.get("specialist", {}).get("continue_from_message_id"):
                    inputs.insert(0, {"type": "text", "text": (
                        f"Continuação da resposta {origin}. Confira a solicitação original e essa resposta no "
                        "histórico antes de agir. Se necessário, consulte web_gateway.read_history. "
                        "Confirme novamente se a ação ou o alcance da autorização mudou.")})
                if resume:
                    inputs.insert(0, {"type": "text", "text": (
                        "O operador solicitou a retomada desta execução após a interrupção do Gateway. "
                        "Continue o pedido original abaixo usando o histórico desta conversa. Preserve o progresso "
                        "já confirmado. Antes de repetir qualquer ação com efeito externo, verifique se ela já ocorreu. "
                        "Se o efeito continuar incerto, informe a incerteza e prossiga com o que puder concluir."
                    )})
                if (turn_context or {}).get("web_voice_reply"):
                    inputs.append({"type": "text", "text": "Selecionei a resposta em áudio. O Gateway fará a síntese "
                                   "do texto final. Quando o pedido permitir, use frases naturais e responda em até "
                                   f"{channel_audio(self.settings, 'web').voice_max_text} caracteres."})
            elif not system_result:
                turn_attachments = [*(attachments or []), *self._external_attachment_rows(conversation, external_ids)]
                inputs = [{"type": "text", "text": text}] if email else self._serialize_input(active, text, turn_attachments, turn_context, structured_content) if structured_content else self._serialize_input(active, text, turn_attachments, turn_context)
            if external:
                inputs[0]["text"] = external + "\n\n" + inputs[0]["text"]
            model, effort = active.execution_preferences
            policy = (self._app_sandbox_policy(workspace, execution_id=active.execution_id) if project is not None
                      else self._app_sandbox_policy())
            if restricted_event:
                policy = {"type": "readOnly", "networkAccess": False}
            params = {"threadId": thread, "input": inputs, "cwd": str(workspace), "approvalPolicy": "never" if restricted_event else self.settings.approval,
                      "sandboxPolicy": policy}
            if web:
                active.specialist_policy = (params["approvalPolicy"], self.settings.sandbox, policy)
            if web and (collaboration := self._web_collaboration(thread, planning, model, effort)) is not None:
                params["collaborationMode"] = collaboration
            if active.response_schema:
                media = web or self.settings.agent_outbound_media and active.source_trust in {"OWNER", "AUTHORIZED_USER"}
                params["outputSchema"] = output_schema(web=web, media=media)
            if effort:
                params["effort"] = effort
            if web:
                params["summary"] = options.get("reasoning_summary", "none")
            service_tier = options.get("service_tier") if web or managed else self._conversation_service_tier(conversation)
            params["serviceTierForTurn"] = service_tier or "default"
            if web:
                active.web_service_tier = params["serviceTierForTurn"]
            if system_result:
                if not self.settings.post_turn_results or not self.capabilities.supports("post_turn"):
                    raise CodexProtocolError("Continuação de resultado não está disponível.", kind="not_sent")
                params["toolOutput"] = {"name": "onmyoji_related_work", "namespace": None, "output": json.dumps(system_result, ensure_ascii=False)}
            if model:
                params["model"] = model
            if self.stop_event.is_set() or slot and slot.cancel_requested or generation != self._generation(conversation):
                active.suppressed = True
                raise CodexProtocolError("Solicitação encerrada antes de iniciar geração.", kind="not_sent")
            if slot:
                params["clientUserMessageId"] = slot.identifier if resume else slot.inbox["id"]
                active.operation_id = self.store.operation(slot.inbox["id"], slot.identifier, "turn/start", None,
                                                           marker=params["clientUserMessageId"])
            if self.stop_event.is_set() or slot and slot.cancel_requested or generation != self._generation(conversation):
                if active.operation_id:
                    self.store.operation_result(active.operation_id, "not_sent", "generation_reset")
                active.suppressed = True
                raise CodexProtocolError("Conversa reiniciada antes do início.", kind="not_sent")
            self._execution_local.failure_stage = "turn_start"
            result = self._request_input_operation(client, active.operation_id, "turn/start", params)
            turn = result.get("turn", result)
            identifier = str(turn.get("id") or "") if isinstance(turn, dict) else ""
            if not identifier or (active.turn_id and identifier != active.turn_id):
                raise CodexProtocolError("Confirmação de início divergente.", kind="uncertain")
            active.turn_id = identifier
            if active.operation_id:
                self.store.operation_result(active.operation_id, "accepted")
                self.store.bind(active.execution_id, active.process_epoch, thread, identifier)
            with self.workers_changed:
                self.workers_changed.notify_all()
            self._execution_local.failure_stage = "turn_execution"
            self._await_turn(active, client)
            if active.status == "completed" and not web and not managed:
                self._mark_external(conversation, external_ids)
                self._schedule_context_compaction(conversation, thread, client)
            if slot:
                self.store.terminal(slot.identifier, "completed_silent" if active.status == "completed" and active.silent_completion else active.status)
            if active.suppressed:
                return None, active.reply_mode
            if active.sticker_only_sent and active.status == "completed":
                active.terminal_announced = True
                return None, active.reply_mode
            if active.status in {"completed", "interrupted", "failed"}:
                return self._terminal_answer(active), active.reply_mode
            raise CodexProtocolError(active.failure_detail or "O turno terminou sem sucesso.")
        except Exception as error:
            if getattr(error, "kind", "") == "transport_lost" or callable(getattr(client, "running", None)) and not client.running():
                drain = getattr(client, "wait_events", None)
                if callable(drain):
                    drain(active.process_epoch, timeout=self.settings.interrupt_grace_seconds)
            if slot and not active.operation_id:
                active.status = "failed"
                active.completed.set()
                self.store.terminal(slot.identifier, "not_started")
            if active.operation_id:
                with self.database_lock:
                    row = self.database.execute("SELECT state FROM input_operations WHERE operation_id=?", (active.operation_id,)).fetchone()
                if row and row[0] == "dispatching":
                    kind = getattr(error, "kind", "uncertain")
                    self.store.operation_result(active.operation_id, "rejected" if kind == "rejected" else "not_sent" if kind == "not_sent" else "uncertain", "start_" + (kind if kind in {"rejected", "not_sent"} else "ack_missing"))
                    if kind in {"rejected", "not_sent"} or active.suppressed:
                        active.status = "failed"
                        active.completed.set()
                        self.store.fail_input(active.inbox_id, "start_rejected")
                        self.store.terminal(active.execution_id, "not_started")
                with self.database_lock:
                    row = self.database.execute("SELECT state FROM input_operations WHERE operation_id=?", (active.operation_id,)).fetchone()
                if row and row[0] in {"rejected", "not_sent"}:
                    active.status = "failed"
                    active.completed.set()
                    self.store.fail_input(active.inbox_id, "start_rejected")
                    self.store.terminal(active.execution_id, "not_started")
                    if getattr(error, "kind", None) == row[0]:
                        raise
                    raise CodexProtocolError("O Codex não iniciou esta solicitação.", kind=row[0]) from error
                if slot and not active.completed.is_set():
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE execution_turns SET state='uncertain',result='terminality_missing' WHERE execution_id=? AND state IN ('starting','active','interrupting')", (slot.identifier,))
                elif row and row[0] == "accepted" and active.completed.is_set() and active.status in {"completed", "interrupted", "failed"}:
                    self.store.terminal(slot.identifier, "completed_silent" if active.status == "completed" and active.silent_completion else active.status)
                    return self._terminal_answer(active), active.reply_mode
            if slot and active.completed.is_set():
                self.store.terminal(slot.identifier, "completed_silent" if active.status == "completed" and active.silent_completion else active.status)
            raise
        finally:
            if web and getattr(active, "specialist_sender", None):
                runtime = self._web_conversations.server.delegations
                runtime.drain(active)
            with self.app_server_lock:
                # O leitor continua correlacionando eventos depois de um timeout.
                # Uma conclusão tardia pode encerrar a reserva sem repetir input.
                active.detached = not active.completed.is_set()
                if not active.detached and self.app_turns.get(thread) is active:
                    self.app_turns.pop(thread, None)
                self.last_app_activity = time.monotonic()
            # Entrega/cleanup pertencem ao fechamento em _turn_serial.
            # Chamada direta mantém registro de recursos até esse fechamento explícito.

    def _await_turn(self, active: Any, client: CodexAppServer) -> None:
        """Serializa a decisão de interromper com ampliações do prazo e pedidos de parada."""
        clock = begin_turn(self, active)
        while not active.completed.is_set():
            with self.app_server_lock:
                if active.completed.is_set():
                    return
                remaining = clock.remaining()
                if active.cancel_requested or remaining <= 0:
                    timed_out = not active.cancel_requested
                    active.cancel_requested = True
                    dispatch = not active.interrupt_started
                    active.interrupt_started = True
                    grace = self.settings.interrupt_grace_seconds
                    break
            # A conclusão acorda a espera imediatamente. STOP também precisa funcionar sem prazo.
            if active.completed.wait(min(0.1, remaining)):
                return
            if callable(getattr(client, "running", None)) and not client.running():
                raise CodexProtocolError("O App Server encerrou durante o turno.", kind="transport_lost")
        else:
            return
        deadline = time.monotonic() + grace
        if dispatch and not active.completed.is_set():
            if timed_out and active.origin == "web":
                self._record_web_interrupt(active.execution_id, "turn_timed_out")
            client.request("turn/interrupt", {"threadId": active.thread_id, "turnId": active.turn_id}, timeout=grace)
        if not active.completed.wait(max(0.0, deadline - time.monotonic())):
            raise CodexProtocolError("Interrupção sem terminalidade confirmada.", kind="uncertain")

    def _app_notification(self, method: str, params: dict[str, Any]) -> None:
        self._app_event(method, params, None)

    def _schedule_context_compaction(self, conversation: str, thread: str, client: CodexAppServer) -> None:
        """Agenda compactação nativa após progresso suficiente sem atrasar a resposta.

        A compactação é uma operação interna do App Server; uma recusa não
        invalida o turno que já foi concluído. O contador é persistido para que
        reinicializações não causem compactações repetidas da mesma janela.
        """
        interval = self.settings.context_compaction_message_interval
        if not interval:
            return
        with self.database_lock:
            row = self.database.execute("SELECT (SELECT COUNT(*) FROM conversation_messages WHERE chat_id=? AND generation=conversations.generation), context_compaction_message_count FROM conversations WHERE chat_id=?", (conversation, conversation)).fetchone()
        if not row:
            return
        count, compacted = int(row[0]), int(row[1] or 0)
        if count - compacted < interval:
            return
        try:
            client.request("thread/compact/start", {"threadId": thread}, timeout=min(30, self.settings.interrupt_grace_seconds + 15))
        except CodexProtocolError as error:
            self._diagnostic("context.compaction_failed", conversation=conversation, reason=error.kind)
            return
        with self.database_lock, self.database:
            self.database.execute("UPDATE conversations SET context_compaction_message_count=?, updated_at=? WHERE chat_id=? AND codex_thread_id=?", (count, time.time(), conversation, thread))
        self._diagnostic("context.compaction_scheduled", conversation=conversation, messages=count)

    def _correlate(self, params: dict[str, Any], event: dict[str, Any] | None = None, *, bind_web: bool = True) -> Any:
        thread = params.get("threadId")
        if not isinstance(thread, str):
            return None
        with self.app_server_lock:
            active = self.app_turns.get(thread)
        if not active:
            return None
        turn = params.get("turnId")
        if not turn and isinstance(params.get("turn"), dict):
            turn = params["turn"].get("id")
        if event:
            if str(event.get("process_epoch")) != active.process_epoch or not isinstance(turn, str):
                return None
        if turn and turn == getattr(active, "web_context", {}).get("web_resume", {}).get("turn"):
            return None
        if turn and active.turn_id and turn != active.turn_id:
            return None
        if turn and not active.turn_id:
            if not bind_web and getattr(active, "channel_type", "telegram") == "web":
                return None
            active.turn_id = turn
            if active.inbox_id:
                self.store.bind(active.execution_id, active.process_epoch, active.thread_id, turn)
                begin_turn(self, active)
        # A correlação também admite terminalidade antiga para drenar recursos.
        # Cada consumidor valida a geração antes de produzir efeitos no canal.
        return active

    def _app_event(self, method: str, params: dict[str, Any], event: dict[str, Any] | None) -> None:
        runtime = getattr(getattr(getattr(self, "_web_conversations", None), "server", None), "delegations", None)
        if runtime and runtime.event(method, params, event):
            return
        if method == "serverRequest/resolved":
            self._resolve_web_planning_questions(params, event)
            return
        if method == "skills/changed":
            if event and event.get("process_epoch") == getattr(self.app_server, "process_epoch", None) and self.app_server is not None:
                from ..web_conversations.skills import web_skill_catalog

                web_skill_catalog(self).invalidate()
            return
        if method == "account/updated" or (method == "account/login/completed" and params.get("success") is True):
            epoch = (event or {}).get("process_epoch")
            web = getattr(self, "_web_conversations", None)
            invalidate = getattr(web, "invalidate_options", None)
            if epoch is None or epoch == getattr(self.app_server, "process_epoch", None):
                self._monitor_options.invalidate()
            if callable(invalidate) and (epoch is None or epoch == getattr(self.app_server, "process_epoch", None)):
                invalidate()
            if method == "account/updated":
                return
        if method == "account/login/completed":
            self._login_event(method, params, event)
            return
        if method == "transport/late_response":
            self._late_input_response(params, event)
            return
        if method == "transport/lost":
            self._login_event(method, params, event)
            epoch = str((event or {}).get("process_epoch"))
            self.related_work.process_lost(epoch)
            with self.app_server_lock:
                active_turns = [active for active in self.app_turns.values() if active.process_epoch == epoch]
            for active in active_turns:
                if active.completed.is_set() and active.status in {"completed", "failed", "interrupted"}:
                    continue
                active.status = "lost"
                active.failure_detail = "process_lost"
                if active.inbox_id:
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE execution_turns SET state='uncertain',result='process_lost' WHERE execution_id=? AND state!='terminal'", (active.execution_id,))
                self._invalidate_menus(active)
                with self.app_server_lock:
                    active.completed.set()
                    if getattr(active, "detached", False) and self.app_turns.get(active.thread_id) is active:
                        self.app_turns.pop(active.thread_id, None)
                self._diagnostic("transport.lost", execution_id=active.execution_id, reason=params.get("cause") or params.get("reason") or "process_lost")
            with self.app_server_lock:
                uncertain = [execution for execution, owner_epoch in self._uncertain_permits.items() if owner_epoch == epoch]
            for execution in uncertain:
                self._release_uncertain_permit(execution)
            return
        if method not in _APP_NOTIFICATION_METHODS:
            return
        if method in _NATIVE_GOAL_METHODS:
            self._native_web_goal_event(method, params, event)
            return
        if method == "turn/started" and self._native_web_goal_event(method, params, event):
            return
        if event and isinstance(params.get("threadId"), str):
            goal = self._goal_by_thread(params["threadId"], event.get("process_epoch"))
            if goal and goal.active.turn_id is None:
                return
        item = params.get("item") if method in {"item/started", "item/completed"} else None
        telemetry_file = method == "item/completed" and isinstance(item, dict) and item.get("type") == "fileChange"
        if method in _WEB_TELEMETRY_METHODS:
            self._record_web_telemetry(method, params, event, item)
            return
        active = self._correlate(params, event, bind_web=not telemetry_file and method != "item/started")
        if not active:
            return
        web = getattr(active, "channel_type", "telegram") == "web"
        if telemetry_file and web:
            self._record_web_telemetry(method, params, event, item)
        if method == "turn/started":
            return
        if method == "turn/completed":
            if active.completed.is_set() and active.status in {"completed", "interrupted", "failed"}:
                return
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else params
            active.status = str(turn.get("status") or "completed")
            if active.status != "completed":
                active.failure_detail = self._turn_failure_detail(turn)
            if active.status == "completed" and active.web_planning:
                plan = self._visible_plan_item(turn).get("text", "")
                if plan:
                    active.web_plan = plan
            if active.status == "completed" and not active.suppressed and not active.final_text:
                item = self._visible_final_item(turn)
                active.final_text = item.get("text", "")
                if item.get("id"):
                    active.final_item_id = str(item["id"])
            if active.inbox_id:
                web = getattr(active, "channel_type", "telegram") == "web"
                if web:
                    delete = False
                else:
                    delete = active.delete_on_finish if active.delete_on_finish is not None else self._conversation_settings(active.conversation_id)["delete_thoughts"]
                result = "completed_silent" if active.status == "completed" and active.silent_completion else active.status
                web_failure_code = self._web_turn_failure_code(turn) if web else None
                self._save_turn_output(active, result, delete, web_failure_code)
                if active.status == "completed" and active.sticker_only_sent and getattr(active, "origin", "telegram") == "event":
                    with self.database_lock, self.database:
                        self.database.execute("UPDATE notification_receipts SET delivery_state='confirmed' WHERE inbox_id=?", (active.inbox_id,))
            self._invalidate_menus(active)
            if active.suppressed:
                active.terminal_announced = True
            with self.app_server_lock:
                active.completed.set()
                detached = getattr(active, "detached", False)
                if detached and self.app_turns.get(active.thread_id) is active:
                    self.app_turns.pop(active.thread_id, None)
            if detached and active.staging_goal:
                self.store.web.release_native_goal(active.conversation_id, active.thread_id, epoch=active.process_epoch)
            self._release_uncertain_permit(active.execution_id)
            if detached:
                self._wake_worker(active.conversation_id)
            return
        if active.completed.is_set() or active.suppressed or active.generation != self._generation(active.conversation_id):
            return
        if not isinstance(item, dict):
            return
        if method == "item/started":
            if web and event and params.get("turnId") == active.turn_id:
                self._record_web_activity(active, item, started=True)
            return
        if method != "item/completed":
            return
        if item.get("type") == "userMessage" and self.capabilities.supports("input_reconciliation") and isinstance(item.get("clientId"), str):
            with self.database_lock:
                operations = self.database.execute("SELECT operation_id FROM input_operations WHERE execution_id=? AND client_message_id=? AND state IN ('dispatching','uncertain')", (active.execution_id, item["clientId"])).fetchall()
            for operation, in operations:
                self.store.operation_result(operation, "accepted", "event_confirmed")
            return
        item_type, identifier = item.get("type"), str(item.get("id") or "")
        if web and active.web_planning and item_type == "plan":
            plan = item.get("text")
            if not active.cancel_requested and isinstance(plan, str) and plan.strip():
                active.web_plan = plan
            return
        if web and not (item_type == "agentMessage" and item.get("phase") in {None, "final_answer"}):
            if event and params.get("turnId") == active.turn_id:
                self._record_web_activity(active, item)
            return
        if item_type in {"collabAgentToolCall", "collabToolCall"}:
            self._observe_work(active, item)
            return
        if item_type == "reasoning":
            fragments = item.get("summary")
            text = "\n".join(fragment for fragment in fragments if isinstance(fragment, str)) if isinstance(fragments, list) else ""
        else:
            text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            return
        if item_type == "agentMessage" and item.get("phase") in {None, "final_answer"}:
            identifier = identifier or "legacy-final"
            active.final_items[identifier] = text
            active.final_item_id, active.final_text = identifier, text
            return
        if getattr(active, "channel_type", "telegram") == "email":
            return
        if item_type == "agentMessage" and item.get("phase") == "partial_answer":
            if self.api:
                self._visible_text(active, f"{active.execution_id}:partial:{identifier}", "partial", identifier, text, event)
            return
        if item_type not in {"reasoning", "agentMessage"} or item_type == "agentMessage" and item.get("phase") != "commentary":
            return
        normalized = " ".join(text.split())
        # Compatibilidade sem item ID usa texto; itens identificados não se confundem.
        key = identifier or hashlib.sha256(normalized.encode()).hexdigest()
        if key in active.seen_thoughts:
            return
        active.seen_thoughts.add(key)
        if not self._conversation_settings(active.conversation_id)["share_thoughts"] or not self.api:
            return
        try:
            self._visible_text(active, f"{active.execution_id}:thought:{key}", "thought", key, "💭 " + text, event)
        except (DeliveryUncertain, DeliverySuppressed):
            self._diagnostic("delivery.uncertain", generation=active.generation, kind="thought")

    def _record_web_telemetry(self, method: str, params: dict, event: dict | None, item: dict | None) -> None:
        thread, turn = params.get("threadId"), params.get("turnId")
        sequence = event.get("sequence") if event else None
        if not isinstance(thread, str) or not isinstance(turn, str) or not turn or type(sequence) is not int or sequence <= 0:
            return
        with self.app_server_lock:
            active = self.app_turns.get(thread)
        if (active is None or getattr(active, "channel_type", "telegram") != "web" or not active.inbox_id
                or active.turn_id != turn or active.process_epoch != event.get("process_epoch")):
            return

        workspace, instance = getattr(active, "workspace", None) or self.settings.project, self.settings.root
        if method == "turn/plan/updated":
            payload = normalize_plan(params)
        elif method == "thread/tokenUsage/updated":
            payload = normalize_context_usage(params)
        elif method == "turn/diff/updated":
            payload = normalize_turn_diff(params.get("diff"), workspace, instance)
        else:
            identifier = item.get("id") if item else None
            if not isinstance(identifier, str) or not 0 < len(identifier) <= 256:
                return
            payload = normalize_file_changes(item, workspace, instance) or None
        if payload is None:
            return

        try:
            with self.store.lock:
                with self.app_server_lock:
                    if (self.app_turns.get(thread) is not active or active.cancel_requested or active.suppressed
                            or active.completed.is_set() or self.stop_event.is_set()
                            or getattr(self.app_server, "process_epoch", active.process_epoch) != active.process_epoch):
                        return
                if active.generation != self._generation(active.conversation_id):
                    return
                telemetry = getattr(active, "web_telemetry", None)
                if telemetry is None:
                    telemetry = active.web_telemetry = TurnTelemetry()
                if telemetry.sequence >= sequence:
                    return
                inbox, execution = active.inbox_id, active.execution_id
                repository = self.store.web
                if method == "turn/plan/updated":
                    repository.record_turn_plan(inbox, execution, payload)
                elif method == "turn/diff/updated":
                    files, complete = payload
                    repository.record_turn_files(inbox, execution, telemetry.files_from_aggregate(files, complete), replace_all=complete)
                elif method == "item/completed":
                    files = telemetry.files_from_item(identifier, payload)
                    if files:
                        repository.record_turn_files(inbox, execution, files)
                else:
                    repository.record_context_usage(inbox, execution, payload)
                telemetry.sequence = sequence
        except sqlite3.Error:
            self._diagnostic("web.turn_telemetry_unavailable", execution_id=active.execution_id)

    def _record_web_activity(self, active: Any, item: dict[str, Any], *, started: bool = False) -> None:
        identifier, item_type = item.get("id"), item.get("type")
        if not active.inbox_id or active.cancel_requested or not isinstance(identifier, str) or not 1 <= len(identifier) <= 256:
            return
        if not isinstance(item_type, str):
            return
        details = None
        if item_type in _WEB_EXECUTION_ITEMS:
            status = item.get("status")
            label = _WEB_EXECUTION_STATUSES.get(status, "Concluído") if isinstance(status, str) else "Concluído"
            title = _WEB_EXECUTION_ITEMS[item_type]
            if item_type == "mcpToolCall":
                details = mcp_activity_details(item, started=started)
                if details:
                    title = details["tool"]
            kind, text = "execution", f"{title} · {'Em execução' if started else label}"
        elif started:
            return
        elif item_type == "agentMessage" and item.get("phase") == "commentary":
            kind, text = "commentary", item.get("text")
        elif item_type == "reasoning":
            summary = item.get("summary")
            kind = "reasoning_summary"
            text = "\n".join(part for part in summary if isinstance(part, str)) if isinstance(summary, list) else ""
        else:
            return
        try:
            self.store.web_record_activity(active.execution_id, identifier, kind=kind, text=text, details=details)
        except sqlite3.Error:
            self._diagnostic("web.activity_unavailable", execution_id=active.execution_id)

    def _observe_work(self, active: Any, item: dict[str, Any]) -> None:
        sender = item.get("senderThreadId")
        if sender != active.thread_id:
            return
        receivers = item.get("receiverThreadIds", [])
        if not isinstance(receivers, list):
            receivers = [item.get("receiverThreadId") or item.get("newThreadId")]
        states = item.get("agentsStates") or {}
        for child in receivers:
            if not isinstance(child, str) or not child or child == active.thread_id:
                continue
            value = states.get(child, {}) if isinstance(states, dict) else {}
            status = value.get("status", "unknown") if isinstance(value, dict) else "unknown"
            if isinstance(status, dict):
                status = next(iter(status), "unknown")
            status = status if status in {"pendingInit", "running", "completed", "errored", "interrupted", "shutdown", "notFound"} else "unknown"
            if active.cancel_requested:
                status = "cancelled"
            work = hashlib.sha256(f"{active.execution_id}:{child}".encode()).hexdigest()
            with self.database_lock, self.database:
                self.database.execute("INSERT INTO related_work(work_id,execution_id,parent_thread_id,child_thread_id,state,updated_at) VALUES (?,?,?,?,?,?) ON CONFLICT(work_id) DO UPDATE SET state=excluded.state,updated_at=excluded.updated_at", (work, active.execution_id, sender, child, status, time.time()))
            self._diagnostic("work.observed", execution_id=active.execution_id, state=status)

    def _tool_active(self, params: dict[str, Any]) -> Any:
        context = getattr(self._tool_local, "event", None)
        active = self._correlate(params, context)
        if not active or getattr(active, "channel_type", "telegram") != "telegram" or active.suppressed or active.cancel_requested or active.completed.is_set() or active.generation != self._generation(active.conversation_id):
            raise RuntimeError("Ferramenta sem turno ativo ou pertencente a contexto encerrado.")
        return active

    def _gateway_tool_active(self, params: dict[str, Any]) -> Any:
        context = getattr(self._tool_local, "event", None)
        active = self._correlate(params, context)
        if not active or getattr(active, "origin", "telegram") != "event" or active.suppressed or active.cancel_requested or active.completed.is_set() or active.generation != self._generation(active.conversation_id):
            raise RuntimeError("Controle geral sem evento ativo ou pertencente a contexto encerrado.")
        return active

    def _web_tool_active(self, params: dict[str, Any]) -> Any:
        event = getattr(self._tool_local, "event", None)
        active = self._correlate(params, event) if event else None
        if (not active or active.channel_type != "web" or active.origin != "web"
                or active.source_trust != "WEB_OPERATOR" or active.suppressed or active.cancel_requested
                or active.completed.is_set() or active.generation != self._generation(active.conversation_id)):
            raise RuntimeError("Ferramenta Web sem turno autorizado e ativo.")
        return active

    def _app_request_event(self, method: str, params: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
        self._tool_local.event = event
        active = None
        try:
            if method == "item/tool/requestUserInput":
                return self._request_web_planning_questions(self._web_tool_active(params), params, event)
            namespace = params.get("namespace")
            if namespace == "web_gateway":
                from ..web_conversations.outbound import handle_web_outbound

                if method != "item/tool/call":
                    raise RuntimeError("Ferramenta do gateway não autorizada.")
                active = self._web_tool_active(params)
            else:
                active = self._gateway_tool_active(params) if namespace == "onmyoji_gateway" else self._tool_active(params)
            with active.cleanup_lock:
                active.tool_count += 1
            if namespace == "web_gateway":
                return handle_web_outbound(self, active, params.get("tool"), params.get("arguments"))
            return self._app_server_request(method, params)
        finally:
            if active:
                with active.cleanup_lock:
                    active.tool_count -= 1
                if active.terminal_announced:
                    self._finish_resources(active)
            self._tool_local.event = None

    def _tool_effect(self, active: Any, kind: str, payload: dict[str, Any], send: Any) -> dict[str, Any]:
        if active.cancel_requested or active.suppressed:
            raise DeliverySuppressed("O turno foi cancelado antes deste envio.")
        event = getattr(self._tool_local, "event", None) or {}
        request = event.get("rpc_id", event.get("request_id"))
        key = f"rpc:{active.process_epoch}:{request}" if request is not None else f"local:{secrets.token_urlsafe(18)}"
        try:
            return self.deliveries.effect(self._owner(active), key + ":" + kind, kind, str(request or "local"), payload, send)
        except DeliveryUncertain:
            active.delivery_failed = True
            raise

    def _invalidate_menus(self, active: Any) -> None:
        with self.menu_lock:
            sessions = [session for session in self.menu_sessions.values() if session.execution_id == active.execution_id]
            for session in sessions:
                session.invalidated = True
        for session in sessions:
            session.completed.set()

    def _cleanup_thoughts(self, active: Any) -> None:
        delete = active.delete_on_finish if active.delete_on_finish is not None else self._conversation_settings(active.conversation_id)["delete_thoughts"]
        if delete and self.api and active.terminal_announced:
            self.deliveries.cleanup(self._owner(active), self.api, active.chat_id)

    def _finish_resources(self, active: Any) -> None:
        if not active.completed.is_set():
            return
        with active.cleanup_lock:
            if active.tool_count or any(not future.done() for future in active.output_futures):
                return
        self._cleanup_thoughts(active)
        for resource in self.store.release_resources(active.execution_id):
            path = Path(resource)
            if getattr(active, "channel_type", "telegram") == "web":
                remove_web_execution_staging(self.settings.project, active.execution_id, resource)
            elif path.is_relative_to(self.staging_root / "outbox"):
                if active.terminal_announced and not active.delivery_failed:
                    shutil.rmtree(path, ignore_errors=True)
            elif path.is_relative_to(self.staging_root):
                shutil.rmtree(path.parent, ignore_errors=True)
        if active.outbox and not active.delivery_failed:
            shutil.rmtree(active.outbox, ignore_errors=True)
        for conversation, generation in list(self._generation_cleanup):
            if conversation == active.conversation_id and generation == active.generation:
                self._remove_attachments(conversation, generation)
                self._generation_cleanup.discard((conversation, generation))
        if active.terminal_announced:
            with self.database_lock, self.database:
                pending = self.database.execute("SELECT 1 FROM gateway_deliveries WHERE execution_id=? AND cleanup_state='pending' LIMIT 1", (active.execution_id,)).fetchone()
                if not pending:
                    self.database.execute("UPDATE execution_turns SET delivery_state='done' WHERE execution_id=? AND delivery_state='sent'", (active.execution_id,))

    def _cleanup_web_attachment_staging(self, execution: str | None = None) -> None:
        with self.database_lock:
            rows = self.database.execute("""SELECT r.consumer,r.resource FROM resource_references r
                JOIN execution_turns e ON e.execution_id=r.consumer
                WHERE r.state='retained' AND e.state='terminal' AND e.conversation_id LIKE 'web:%'
                  AND (? IS NULL OR e.execution_id=?) LIMIT 32""", (execution, execution)).fetchall()
        for consumer, resource in rows:
            if remove_web_execution_staging(self.settings.project, consumer, resource):
                with self.database_lock, self.database:
                    self.database.execute("UPDATE resource_references SET state='released' WHERE consumer=? AND resource=?",
                                          (consumer, resource))

    def _turn_serial(self, chat_id: Any, text: str, attachments: list[dict[str, Any]], turn_context: dict[str, Any] | None = None, structured_content: dict[str, Any] | None = None) -> None:
        conversation = str(chat_id)
        slot = getattr(self._execution_local, "slot", None)
        web = bool(slot and slot.inbox.get("origin") == "web")
        notification = None if web else (turn_context or {}).get("notification")
        email = notification and (notification.get("monitor_account") or notification["response_channel"]["type"] == "email")
        address, topic = (0, {}) if email or web else self._telegram_address(conversation)
        if slot and getattr(slot, "budget_reserved", False):
            slot.budget_reserved = False
        else:
            while not self.work.acquire(timeout=0.1):
                if self.stop_event.is_set() or slot and (slot.cancel_requested or slot.generation != self._generation(conversation)):
                    return
        if self.stop_event.is_set() or slot and (slot.cancel_requested or slot.generation != self._generation(conversation)):
            self.work.release()
            return
        typing_stop = threading.Event()
        def renew() -> None:
            while not typing_stop.is_set():
                try:
                    if self.api and not email:
                        self.api.typing(address, **topic)
                except Exception:
                    pass
                typing_stop.wait(4)
        thread = None if web else threading.Thread(target=renew, daemon=True)
        if thread:
            thread.start()
        active = None
        permit_released = False
        try:
            if not self.settings.app_server_enabled:
                raise RuntimeError("O Gateway de execução exige App Server.")
            answer, mode = self._app_turn(chat_id, text, attachments, turn_context, structured_content) if structured_content else self._app_turn(chat_id, text, attachments, turn_context)
            active = getattr(self._execution_local, "active", None)
            self.work.release(); permit_released = True
            if web:
                return  # O ledger projeta a resposta para o canal Web.
            if notification:
                self._notification_sync()
                return
            if active:
                self._settle_visible(active)
            if active and active.suppressed:
                return
            if answer and self.api:
                if active is None:
                    # Compatibilidade com adaptadores/fakes que substituem _app_turn.
                    self._send_agent_text(address, answer, **topic)
                    return
                self._deliver_terminal(active, answer, mode)
        except DeliverySuppressed:
            pass
        except DeliveryUncertain:
            if active:
                active.delivery_failed = True
            self._diagnostic("delivery.uncertain", generation=active.generation if active else self._generation(conversation), kind="final")
        except Exception as error:
            active = active or getattr(self._execution_local, "active", None)
            self._record_error(error)
            reason = error.reason if isinstance(error, ProcessRecoveryError) else error.kind if isinstance(error, CodexProtocolError) else "operational_failure"
            self._diagnostic("turn.failed", stage=getattr(self._execution_local, "failure_stage", "preparation"), reason=reason, code=type(error).__name__, execution_id=active.execution_id if active else "unreserved", method=getattr(error, "method", "unknown"))
            if self.api and not web and not notification and (not active or not active.suppressed):
                message = self._public_turn_error(error)
                if active and self.store.blocked(conversation):
                    message = self._recovery_error_text(conversation, error)
                try:
                    if active:
                        self.deliveries.text(self._owner(active), f"{active.execution_id}:terminal-notice", "terminal", "notice", self.api, address, message, **topic)
                        active.terminal_announced = True
                    else:
                        self._send_agent_text(address, message, **topic)
                except Exception:
                    if active:
                        active.delivery_failed = True
        finally:
            active = active or getattr(self._execution_local, "active", None)
            if active:
                if web:
                    self._cleanup_web_attachment_staging(active.execution_id)
                else:
                    self._settle_visible(active)
                    self._finish_resources(active)
            self._execution_local.active = None
            self._execution_local.failure_stage = "preparation"
            if thread:
                typing_stop.set()
                thread.join(timeout=1)
            if not permit_released:
                with self.app_server_lock:
                    if active and not active.completed.is_set() and self.app_server and self.app_server.running():
                        self._uncertain_permits[active.execution_id] = active.process_epoch
                    else:
                        self.work.release()

    def _release_uncertain_permit(self, execution: str) -> None:
        with self.app_server_lock:
            retained = self._uncertain_permits.pop(execution, None)
        if retained is not None:
            self.work.release()

    def _codex_switch_pending(self, client: CodexAppServer | None) -> bool:
        """Mantém novos turnos na fila até a troca do processo em uso."""
        opened = getattr(client, "launch_executable", None)
        if not opened or not client.running():
            return False
        try:
            launch = CodexLaunch.from_system(self.settings.root)
            return opened != getattr(launch, "executable", opened)
        except CodexExecutionError:
            return False

    @contextmanager
    def codex_permission_change(self) -> Iterator[None]:
        """Publica políticas entre turnos sem interromper reservas nem autorizações."""
        busy = "Aguarde as execuções e operações do Codex terminarem para salvar as permissões."
        with self.store.lock:
            if self._codex_update_pending.is_set() or not self._login_lock.acquire(blocking=False):
                raise CodexMaintenanceError("configuration_busy", busy)
            try:
                if self._login_session is not None or not self._client_start_lock.acquire(blocking=False):
                    raise CodexMaintenanceError("configuration_busy", busy)
                try:
                    with self.app_server_lock:
                        client = self.app_server
                        active = self.app_turns or any(not slot.done.is_set() for slot in self._slots.values())
                    if active or self._has_uncertain_runtime() or self.related_work.has_pending(str(getattr(client, "process_epoch", ""))):
                        raise CodexMaintenanceError("configuration_busy", busy)
                    yield
                finally:
                    self._client_start_lock.release()
            finally:
                self._login_lock.release()

    def apply_codex_permissions(self, sandbox: str, approval: str) -> None:
        """Aplica ao Gateway residente as permissões publicadas na instância."""
        self.settings = replace(self.settings, sandbox=sandbox, approval=approval)

    @contextmanager
    def reserve_web_title(self, *, memory_dialog: bool = False) -> Iterator[bool]:
        """Reserva separadamente títulos e diálogos, ambos incompatíveis com troca de conta ou executável."""
        active = self._memory_dialog_active if memory_dialog else self._web_title_active
        reserved = False
        with self.store.lock:
            if not self._codex_update_pending.is_set() and self._login_lock.acquire(blocking=False):
                try:
                    if not (self._login_session or active.is_set() or self.stop_event.is_set()):
                        active.set()
                        reserved = True
                finally:
                    self._login_lock.release()
        try:
            yield reserved
        finally:
            if reserved:
                active.clear()

    @contextmanager
    def codex_binary_maintenance(self, cancelled: Callable[[], bool], *, timeout: float) -> Iterator[None]:
        """Reserva a troca até concluir os turnos e comprovar o término do processo.

        O chamador deve sair deste contexto somente depois de validar a instalação
        ou concluir sua recuperação. O Gateway reabre o binário na próxima chamada.
        """
        with self.store.lock:
            if self._codex_update_pending.is_set():
                raise CodexMaintenanceError("codex_update_busy", "Já existe uma atualização do Codex em andamento.")
            self._codex_update_pending.set()
        try:
            deadline = time.monotonic() + timeout
            while True:
                if cancelled() or self.stop_event.is_set():
                    raise CodexMaintenanceError("codex_update_cancelled", "A atualização do Codex foi cancelada.")
                if self._begin_codex_binary_maintenance():
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CodexMaintenanceError(
                        "codex_update_timeout", "O Codex ainda possui execuções ou operações aguardando conclusão.",
                    )
                self.stop_event.wait(min(0.1, remaining))
            self._stop_codex_for_maintenance()
            if cancelled() or self.stop_event.is_set():
                raise CodexMaintenanceError("codex_update_cancelled", "A atualização do Codex foi cancelada.")
            yield
        finally:
            with self.store.lock:
                self._codex_update_mutating.clear()
                self._codex_update_pending.clear()
            with self.workers_changed:
                self.workers_changed.notify_all()

    def _begin_codex_binary_maintenance(self) -> bool:
        with self.store.lock:
            if self._web_title_active.is_set() or self._memory_dialog_active.is_set() or not self._login_lock.acquire(blocking=False):
                return False
            try:
                if self._login_session is not None or not self._client_start_lock.acquire(blocking=False):
                    return False
                try:
                    with self.app_server_lock:
                        client = self.app_server
                        if self.app_turns or any(not slot.done.is_set() for slot in self._slots.values()):
                            return False
                    if self._has_uncertain_runtime() or self.related_work.has_pending(str(getattr(client, "process_epoch", ""))):
                        return False
                    if client is not None and not client.retire_if_idle():
                        return False
                    self._codex_update_mutating.set()
                    return True
                finally:
                    self._client_start_lock.release()
            finally:
                self._login_lock.release()

    def _stop_codex_for_maintenance(self) -> None:
        client = self.app_server
        executable = getattr(client, "launch_executable", None)
        if not executable:
            try:
                executable = CodexLaunch.from_system(self.settings.root).executable
            except CodexExecutionError:
                executable = self.settings.executable
        try:
            if client is not None:
                process = client.process
                client.stop()
                if process is not None and process.poll() is None:
                    raise ProcessRecoveryError("process_still_running")
                mark_stopped(self.store, str(client.process_epoch or ""))
            recover_process(self.store, self.settings.root, executable)
        except (OSError, ProcessRecoveryError) as error:
            raise CodexMaintenanceError(
                "codex_stop_unconfirmed", "Não foi possível confirmar que o processo anterior do Codex encerrou.",
            ) from error
        finally:
            with self.app_server_lock:
                self.app_server = None
                self._recorded_process_epoch = None

    def _app_client(self) -> CodexAppServer:
        with self._client_start_lock:
            if self.stop_event.is_set():
                raise CodexProtocolError("O Gateway de execução está encerrando.", kind="not_sent")
            if self._codex_update_mutating.is_set():
                raise CodexProtocolError("O Codex está sendo atualizado.", kind="not_sent")
            existing = self.app_server
            if not existing or not existing.running():
                executable = getattr(existing, "launch_executable", None) or self.settings.executable
                recovered = recover_process(self.store, self.settings.root, executable)
                if recovered.process_epoch and recovered.action in {"gone", "terminated", "identity_mismatch"}:
                    drain = getattr(existing, "wait_events", None) if existing else None
                    if callable(drain):
                        drain(recovered.process_epoch, timeout=self.settings.interrupt_grace_seconds)
                    self._app_event("transport/lost", {}, {"process_epoch": recovered.process_epoch})
            with self.app_server_lock:
                own = getattr(self._execution_local, "slot", None)
                safe = not self.app_turns and not any(slot is not own and not slot.done.is_set() for slot in self._slots.values())
                client = self.app_server
            safe = safe and not self._login_pending() and not self.related_work.has_pending(str(getattr(client, "process_epoch", ""))) and not self._has_uncertain_runtime()
            if safe:
                try:
                    launch = CodexLaunch.from_system(self.settings.root)
                    changed = launch.synchronize_shikigami_skills()
                    if hasattr(launch, "synchronize_shikigami_agents"):
                        changed = bool(launch.synchronize_shikigami_agents()) or changed
                except CodexExecutionError as error:
                    raise CodexProtocolError(str(error)) from error
                opened = getattr(client, "launch_executable", None)
                executable_changed = bool(opened and opened != getattr(launch, "executable", opened))
                if client and client.running() and not getattr(client, "busy", False) and (executable_changed or changed or mcp_reconciliation_pending(self.settings.root)):
                    client.stop()
                    self._mark_process_stopped(str(getattr(client, "process_epoch", "")))
                    recover_process(self.store, self.settings.root, opened or self.settings.executable)
                    self._diagnostic("app_server.restarted", reason="executable_changed" if executable_changed else "resources_changed")
            if not client:
                client = CodexAppServer(self.settings, notification_methods=_APP_NOTIFICATION_METHODS)
                self.app_server = client
            client.notification_handler = self._app_notification
            client.request_handler = self._app_server_request
            client.event_handler = self._app_event
            client.request_event_handler = self._app_request_event
            client.start()
            if self.stop_event.is_set():
                client.stop()
                raise CodexProtocolError("O Gateway de execução está encerrando.", kind="not_sent")
            epoch = str(getattr(client, "process_epoch", "legacy"))
            executable = getattr(client, "launch_executable", None) or self.settings.executable
            if epoch != self._recorded_process_epoch:
                try:
                    record_process(self.store, self.settings.root, executable, client)
                except ProcessRecoveryError:
                    client.stop()
                    raise
                self._recorded_process_epoch = epoch
            self.capabilities = CapabilitySet.from_instance(self.settings.root, executable, self.settings.project)
            self.last_app_activity = time.monotonic()
            return client

    def _app_server_idle_watch(self) -> None:
        while not self.stop_event.wait(5):
            if self._codex_update_pending.is_set():
                continue
            if not self._client_start_lock.acquire(blocking=False):
                continue
            try:
                with self.app_server_lock:
                    safe = not self.app_turns and not any(not slot.done.is_set() for slot in self._slots.values())
                    client = self.app_server
                if client and client.running() and safe and not getattr(client, "busy", False) and not self._login_pending() and not self._has_uncertain_runtime() and not self.related_work.has_pending(str(getattr(client, "process_epoch", ""))) and (self._codex_switch_pending(client) or mcp_reconciliation_pending(self.settings.root) or time.monotonic() - self.last_app_activity >= self.settings.app_server_idle_seconds):
                    client.stop(); self._mark_process_stopped(str(getattr(client, "process_epoch", ""))); self.last_app_activity = time.monotonic()
            finally:
                self._client_start_lock.release()

    def _has_uncertain_runtime(self) -> bool:
        with self.database_lock:
            return bool(self.database.execute("SELECT 1 FROM execution_turns WHERE state IN ('uncertain','reconciling') LIMIT 1").fetchone())

    def _new_conversation(self, chat_id: Any, *, lifecycle_delete_thread: str | None = None) -> bool:
        """Reinicia a geração e informa se havia uma thread Codex vinculada.

        A referência anterior é consultada no mesmo bloqueio que a descarta.
        A próxima mensagem que exigir processamento cria a nova thread.
        """
        conversation = str(chat_id)
        self._ensure_conversation(conversation)
        with self.database_lock:
            row = self.database.execute("SELECT generation,codex_thread_id FROM conversations WHERE chat_id=?", (conversation,)).fetchone()
            generation, had_thread = int(row[0]), bool(row[1])
            if lifecycle_delete_thread is None:
                if blocked := self._telegram_thread_block(conversation):
                    raise TelegramThreadLifecycleError(blocked)
            elif (row[1] != lifecycle_delete_thread or not self.database.execute("""SELECT 1 FROM telegram_thread_lifecycle
                    WHERE conversation_id=? AND generation=? AND thread_id=? AND operation='delete'""",
                    (conversation, generation, lifecycle_delete_thread)).fetchone()):
                raise TelegramThreadLifecycleError("O contexto da exclusão mudou durante a operação.")
            with self.app_server_lock:
                old = [active for active in self.app_turns.values() if active.conversation_id == conversation and active.generation == generation]
            for active in old:
                active.delete_on_finish = self._conversation_settings(conversation)["delete_thoughts"]
                active.suppressed = True
            with self.database:
                self.store.reset(conversation, generation, getattr(self._input_local, "source", None))
                if lifecycle_delete_thread is not None:
                    self._redact_deleted_telegram_thread(conversation, generation)
                else:
                    self.database.execute("DELETE FROM telegram_external_messages WHERE conversation_id=?", (conversation,))
                self.database.execute("""UPDATE conversations SET generation=generation+1,codex_thread_id=NULL,
                    instruction_baseline_hash=NULL,owner_model=NULL,owner_effort=NULL,context_compaction_message_count=0,
                    initial_model=?,initial_effort=?,initial_service_tier=?,share_thoughts=?,delete_thoughts=?,updated_at=? WHERE chat_id=?""",
                    (self.settings.model, self.settings.effort, self.settings.service_tier,
                     self.settings.default_share_thoughts, self.settings.default_delete_thoughts,
                     time.time(), conversation))
        if old or conversation in self._slots:
            self._generation_cleanup.add((conversation, generation))
        else:
            self._remove_attachments(conversation, generation)
        with self.database_lock:
            discarded_sources = [row[0] for row in self.database.execute("SELECT source_key FROM ingress_updates WHERE conversation_id=? AND generation=? AND state='cancelled'", (conversation, generation))]
        with self.workers_lock:
            discarded_private = []
            for source in discarded_sources:
                private = self._private_updates.pop(source, None)
                self._totp_intents.pop(source, None)
                if private:
                    discarded_private.append(private)
        for private in discarded_private:
            message = private.get("message") or private.get("edited_message") or {}
            self._delete_received_command(int((message.get("chat") or {}).get("id") or 0), message)
        with self.control_state_lock:
            old_totp = self.totp_sessions.get(conversation)
            if old_totp and old_totp.get("generation", generation) == generation:
                self.totp_sessions.pop(conversation, None)
            else:
                old_totp = None
            identify = self.channel_identify_sessions.get(conversation)
            if identify and identify.get("generation", generation) == generation:
                self.channel_identify_sessions.pop(conversation, None)
        self._delete_totp_messages(conversation, old_totp)
        with self.config_lock:
            for token, session in list(self.config_sessions.items()):
                if str(session.get("chat_id")) == conversation and session.get("generation", generation) == generation:
                    self.config_sessions.pop(token, None)
        for active in old:
            self._invalidate_menus(active)
            self._interrupt(active)
        self._diagnostic("thread.reset", generation=generation + 1, reason="delete_command" if lifecycle_delete_thread is not None else "new_command")
        with self.workers_changed:
            self.workers_changed.notify_all()
        if self.store.next_input(conversation, self._generation(conversation)):
            self._wake_worker(conversation)
        return had_thread

    def _record_web_interrupt(self, execution: str, failure_code: str) -> None:
        try:
            self.store.record_web_interrupt(execution, failure_code)
        except sqlite3.Error as error:
            with suppress(OSError):
                self._diagnostic("web.interrupt_diagnosis_unavailable", execution_id=execution, code=type(error).__name__)

    def _interrupt(self, active: Any, *, web_failure_code: str | None = None) -> None:
        with self.app_server_lock:
            active.cancel_requested = True
            client = self.app_server
            dispatch = (active.turn_id and client and not active.completed.is_set()
                        and not active.interrupt_started)
            if dispatch:
                active.interrupt_started = True
        self._invalidate_menus(active)
        if not dispatch:
            return
        def invoke() -> None:
            try:
                if client is not self.app_server or not client.running() or str(getattr(client, "process_epoch", active.process_epoch)) != active.process_epoch:
                    return
                if web_failure_code and getattr(active, "channel_type", "telegram") == "web":
                    self._record_web_interrupt(active.execution_id, web_failure_code)
                client.request("turn/interrupt", {"threadId": active.thread_id, "turnId": active.turn_id}, timeout=min(5, self.settings.interrupt_grace_seconds))
            except Exception:
                self._diagnostic("turn.interrupt_uncertain", execution_id=active.execution_id)
        threading.Thread(target=invoke, daemon=True).start()

    def _cancel_conversation(self, conversation: str) -> bool:
        with self.app_server_lock:
            slot = self._slots.get(conversation)
            active = slot.active if slot else next((active for active in self.app_turns.values() if active.conversation_id == conversation), None)
            if slot:
                slot.cancel_requested = True
        cancelled_pending = False
        with self.database_lock, self.database:
            generation = self._generation(conversation)
            if not slot and not active:
                pending = self.store.next_input(conversation, generation)
                if pending and pending.get("origin") == "telegram" and pending.get("route") != "result":
                    self.database.execute("UPDATE inbox_items SET state='cancelled' WHERE id=? AND state='pending'", (pending["id"],))
                    cancelled_pending = True
            deferred_parents = {row[0] for row in self.database.execute("SELECT DISTINCT e.execution_id FROM execution_turns e JOIN related_work w ON w.execution_id=e.execution_id WHERE e.conversation_id=? AND e.generation=? AND w.result_version>w.delivered_version AND w.state NOT IN ('cancelled','consolidated','indeterminate')", (conversation, generation))}
            pending_results = self.database.execute("SELECT id,turn_context FROM inbox_items WHERE chat_id=? AND generation=? AND route='result' AND state='pending'", (conversation, generation)).fetchall()
            for _identifier, raw in pending_results:
                context = json.loads(raw)
                parent = context.get("system_result", {}).get("parent_execution_id")
                if isinstance(parent, str):
                    deferred_parents.add(parent)
            if slot:
                self.database.execute("UPDATE execution_turns SET user_cancelled=1 WHERE execution_id=?", (slot.identifier,))
            self.database.execute("UPDATE execution_turns SET user_cancelled=1 WHERE conversation_id=? AND generation=? AND (state IN ('starting','active','uncertain','reconciling','interrupting') OR EXISTS (SELECT 1 FROM related_work w WHERE w.execution_id=execution_turns.execution_id AND w.state IN ('running','pendingInit','unknown')))", (conversation, generation))
            for parent in deferred_parents:
                self.database.execute("UPDATE execution_turns SET user_cancelled=1 WHERE execution_id=? AND conversation_id=? AND generation=?", (parent, conversation, generation))
            children = self.database.execute("SELECT w.child_thread_id,e.process_epoch FROM related_work w JOIN execution_turns e ON e.execution_id=w.execution_id WHERE e.conversation_id=? AND e.generation=? AND e.user_cancelled=1 AND w.state IN ('running','pendingInit','unknown')", (conversation, generation)).fetchall()
            self.database.execute("UPDATE related_work SET state='cancelled' WHERE execution_id IN (SELECT execution_id FROM execution_turns WHERE conversation_id=? AND user_cancelled=1)", (conversation,))
            self.database.execute("UPDATE related_work_continuations SET state='suppressed' WHERE work_id IN (SELECT work_id FROM related_work WHERE state='cancelled') AND state!='enqueued'")
            parents = {row[0] for row in self.database.execute("SELECT execution_id FROM execution_turns WHERE conversation_id=? AND generation=? AND user_cancelled=1", (conversation, generation))}
            for identifier, raw in pending_results:
                context = json.loads(raw)
                if context.get("system_result", {}).get("parent_execution_id") in parents:
                    self.database.execute("UPDATE inbox_items SET state='cancelled' WHERE id=?", (identifier,))
        client = self.app_server
        if children and client:
            def interrupt_children() -> None:
                for child, epoch in children:
                    if client is not self.app_server or not client.running() or str(getattr(client, "process_epoch", "")) != epoch:
                        continue
                    try:
                        data = client.request("thread/read", {"threadId": child, "includeTurns": True}, timeout=5)
                        turns = data.get("thread", {}).get("turns", [])
                        if turns and turns[-1].get("status") == "inProgress":
                            client.request("turn/interrupt", {"threadId": child, "turnId": turns[-1]["id"]}, timeout=5)
                    except Exception:
                        self._diagnostic("work.interrupt_uncertain", reason="child_interrupt_unconfirmed")
            threading.Thread(target=interrupt_children, daemon=True).start()
        if active:
            active.user_cancelled = True
            self._interrupt(active)
            return True
        return cancelled_pending or slot is not None or bool(children) or bool(deferred_parents)

    def _stop_web_conversations(self) -> None:
        web = getattr(self, "_web_conversations", None)
        if web is not None:
            self._web_conversations = None
            web.close()

    def _shutdown_execution(self) -> None:
        """Drena por prazo finito e conserva fronteiras sem confirmação.

        O lease de escritor permanece até o SO encerrar o Gateway: HTTP,
        preparadores ou callbacks ainda podem terminar depois deste método.
        ``release_lease`` explícito exige drenagem controlada do chamador.
        """
        self._stop_notification_http()
        self.stop_event.set()
        self._stop_web_conversations()
        with self.app_server_lock:
            for slot in self._slots.values():
                slot.cancel_requested = True
            active_turns = list(self.app_turns.values())
        for active in active_turns:
            self._interrupt(active, web_failure_code="gateway_stopped")
        deadline = time.monotonic() + self.settings.interrupt_grace_seconds
        for active in active_turns:
            active.completed.wait(max(0.0, deadline - time.monotonic()))
        if self.app_server:
            epoch = str(getattr(self.app_server, "process_epoch", ""))
            self.app_server.stop()
            self._mark_process_stopped(epoch)
            self.related_work.process_lost(epoch)
            self._app_event("transport/lost", {}, {"process_epoch": epoch})
        with self.workers_changed:
            self.workers_changed.notify_all()

    def _mark_process_stopped(self, epoch: str) -> None:
        try:
            mark_stopped(self.store, epoch)
        except ProcessRecoveryError as error:
            self._diagnostic("process.stop_unconfirmed", reason=error.reason)
        self._recorded_process_epoch = None
