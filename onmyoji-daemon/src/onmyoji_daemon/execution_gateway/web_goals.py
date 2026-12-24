"""Admissão de metas nativas do Codex no Gateway de conversas Web."""
from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time

from ..codex_app_server import CodexProtocolError
from ..telegram_delivery import DeliverySuppressed
from ..web_conversations.goals import goal_binding, goal_revision, save_goal_binding
from ..web_conversations.participant_history import scope, transfer
from ..web_conversations.repository import WebConversationError
from .runtime_limits import TurnDeadline, begin_turn


_NATIVE_GOAL_METHODS = frozenset({"thread/goal/updated", "thread/goal/cleared"})
_GOAL_STATUSES = ("active", "paused", "blocked", "usageLimited", "budgetLimited", "complete")


def _goal_cursor(web, gateway_id, ceiling):
    # Uma mensagem enfileirada antes da resposta final pode ter sequência menor que a dela.
    queued = web.db.execute("""SELECT m.sequence FROM web_messages m JOIN web_conversations w
        ON w.id=m.conversation_id WHERE w.gateway_id=? AND m.sequence<=? AND m.state IN ('pending','uncertain')""",
        (gateway_id, ceiling)).fetchall()
    return {"cursor": ceiling, "queued": [row[0] for row in queued]}


@dataclass
class _GoalRun:
    owner: str
    conversation: str
    slot: object
    client: object
    epoch: str
    thread: str
    active: object
    changed: threading.Event = field(default_factory=threading.Event)
    control: threading.Lock = field(default_factory=threading.Lock)
    goal: dict | None = None
    status: str = "starting"
    closing: bool = False
    project_changed: threading.Event = field(default_factory=threading.Event)
    resume_project: bool = False


def _read_goal(client, epoch: str, thread: str, *, timeout: float = 8) -> dict | None:
    result = client.request("thread/goal/get", {"threadId": thread}, timeout=timeout, process_epoch=epoch)
    if not isinstance(result, dict) or "goal" not in result:
        raise CodexProtocolError("O App Server não confirmou a meta da conversa.")
    goal = result["goal"]
    if goal is not None and (not isinstance(goal, dict) or goal.get("threadId") != thread or goal.get("status") not in _GOAL_STATUSES):
        raise CodexProtocolError("O App Server retornou uma meta incompatível com a conversa.")
    return goal


def _mutation_fields(action: str, objective: str | None, goal: dict | None, expected: str | None, confirm: bool) -> dict:
    if goal_revision(goal) != expected:
        raise WebConversationError("goal_conflict", "A meta mudou. Atualize a conversa antes de tentar de novo.")
    if action == "start" and goal is not None and not confirm:
        raise WebConversationError("goal_conflict", "Confirme a substituição da meta atual.")
    if action != "start" and goal is None:
        raise WebConversationError("goal_missing", "Esta conversa não tem uma meta configurada.")
    if action == "start":
        return {"objective": objective, "status": "active"}
    if action == "edit":
        return {"objective": objective}
    if action == "pause":
        return {"status": "paused"}
    if action == "resume":
        if goal["status"] not in ("paused", "blocked", "usageLimited"):
            raise WebConversationError("goal_conflict", "A meta não está em um estado que possa ser retomado.")
        return {"status": "active"}
    return {}


class WebGoalExecution:
    def _goal_runs(self) -> dict[str, _GoalRun]:
        return self.__dict__.setdefault("_native_web_goals", {})

    def web_project_changed(self, project_id: str) -> None:
        """Solicita a troca de contexto entre turnos de metas ativas do projeto."""
        with self.app_server_lock:
            for run in self._goal_runs().values():
                if run.active.web_context.get("web_project", {}).get("id") == project_id and not run.closing:
                    run.project_changed.set()
                    run.changed.set()

    def web_goal_pending(self, conversation: str) -> bool:
        return self.store.web.goal_pending(conversation)

    def web_goal_error(self, conversation: str) -> dict | None:
        with self.app_server_lock:
            return self.__dict__.get("_native_web_goal_errors", {}).get(conversation)

    def _record_goal_error(self, conversation: str, failure: WebConversationError | None) -> None:
        with self.app_server_lock:
            errors = self.__dict__.setdefault("_native_web_goal_errors", {})
            if failure is None:
                errors.pop(conversation, None)
            else:
                if len(errors) >= 128:
                    errors.pop(next(iter(errors)))
                errors[conversation] = {"code": failure.code, "message": str(failure)}

    def web_goal_admit(self, owner: str, conversation: str, action: str, objective: str | None,
                       expected_revision: str | None, confirm: bool, *, resolve_options=None, specialist=None,
                       expected_project=None) -> dict:
        if action not in ("start", "edit", "pause", "resume", "clear"):
            raise WebConversationError("invalid_request", "Ação de meta inválida.")
        if action in ("start", "edit"):
            objective = objective.strip() if isinstance(objective, str) else ""
            if not 1 <= len(objective) <= 4000:
                raise WebConversationError("invalid_request", "Informe uma meta de até 4.000 caracteres.")
        repository = self.store.web
        with self.store.lock:
            owned = repository._owned(owner, conversation)
            repository._check_writable(repository._conversation(owned))
            gateway_id, generation = owned[-2:]
            current = repository._thread(gateway_id)
            binding = goal_binding(repository, gateway_id, generation)
            thread = binding["thread"] if binding else current
            if any(value and repository._shared_thread(gateway_id, value) for value in {thread, current}):
                raise WebConversationError("goal_unavailable", "A thread do Codex pertence a mais de uma conversa.")
            with self.app_server_lock:
                run = self._goal_runs().get(gateway_id)
            if self.web_goal_pending(conversation):
                raise WebConversationError("goal_busy", "Já há uma alteração de meta aguardando execução.")
            if action in ("start", "resume"):
                if run is not None:
                    raise WebConversationError("goal_busy", "Aguarde a pausa da meta e o encerramento do turno atual.")
                if action == "resume" and binding and binding.get("syncing"):
                    raise WebConversationError("goal_specialist_changed", "Recrie a meta após uma sincronização sem confirmação.")
                request = {"action": action, "objective": objective, "expected": expected_revision, "confirm": confirm}
                if action == "resume":
                    specialist = binding and binding.get("specialist")
                if specialist:
                    request["specialist"] = specialist
                if expected_project is not None and repository.conversation_project(owner, conversation) != expected_project:
                    raise WebConversationError("project_context_changed", "O projeto mudou. Confira o especialista da meta.")
                repository.enqueue_goal(owner, conversation, request, resolve_options, limit=self.settings.max_pending_items)
                self._record_goal_error(conversation, None)
                queued = True
            else:
                queued = False
        if queued:
            self._wake_worker(gateway_id)
            return {"pending": True}
        if not thread:
            raise WebConversationError("goal_missing", "Esta conversa ainda não tem uma meta.")
        result = self._change_web_goal(gateway_id, generation, thread, action, objective, expected_revision, confirm, run)
        if binding and binding.get("specialist") and result["goal"]:
            result["specialist"] = binding["specialist"]
        return result

    def _change_web_goal(self, gateway_id: str, generation: int, thread: str, action: str, objective: str | None,
                         expected: str | None, confirm: bool, run: _GoalRun | None) -> dict:
        if run is not None and (run.slot.generation != generation or run.thread != thread):
            raise WebConversationError("goal_conflict", "A conversa mudou antes da alteração da meta.")
        client = run.client if run else self._app_client()
        epoch = run.epoch if run else getattr(client, "process_epoch", None)
        if not epoch:
            raise WebConversationError("goal_unavailable", "O processo Codex da conversa não está disponível.")
        lock = run.control if run else self._client_start_lock
        try:
            with lock:
                if run is not None:
                    with self.app_server_lock:
                        if run.closing or self._goal_runs().get(gateway_id) is not run:
                            raise WebConversationError("goal_conflict", "A execução da meta mudou. Atualize a conversa.")
                goal = _read_goal(client, epoch, thread)
                fields = _mutation_fields(action, objective, goal, expected, confirm)
                if action == "edit" and run is None and goal["status"] == "active":
                    raise WebConversationError("goal_busy", "Pause a meta anterior antes de editá-la.")
                if action == "edit" and run is None:
                    fields["status"] = "paused"
                with self.store.lock:
                    binding = goal_binding(self.store.web, gateway_id, generation)
                    target = binding["thread"] if binding else self.store.web._thread(gateway_id)
                    if (self._generation(gateway_id) != generation or target != thread
                            or binding and binding.get("syncing") and action == "edit"):
                        raise WebConversationError("goal_conflict", "A conversa mudou antes da alteração da meta.")
                if action == "clear":
                    client.request("thread/goal/clear", {"threadId": thread, "origin": "user"}, timeout=8, process_epoch=epoch)
                    with self.store.web._write():
                        if binding and binding == goal_binding(self.store.web, gateway_id, generation):
                            save_goal_binding(self.store.web, gateway_id, None)
                    updated = None
                else:
                    response = client.request("thread/goal/set", {"threadId": thread, "origin": "user", **fields}, timeout=8, process_epoch=epoch)
                    updated = response.get("goal")
                    if not isinstance(updated, dict) or updated.get("threadId") != thread or updated.get("status") not in _GOAL_STATUSES:
                        raise CodexProtocolError("O App Server não confirmou a alteração da meta.")
                if run is not None:
                    with self.app_server_lock:
                        run.goal = updated
                        run.status = updated["status"] if updated else "cleared"
                        if action in ("pause", "clear"):
                            run.project_changed.clear()
                            run.resume_project = False
                        run.changed.set()
                elif updated is None or updated["status"] != "active":
                    self.store.web.release_native_goal(gateway_id, thread)
                self._record_goal_error(gateway_id.removeprefix("web:"), None)
                return {"pending": False, "goal": updated}
        except CodexProtocolError as error:
            raise WebConversationError("goal_unavailable", "Não foi possível confirmar a alteração da meta no Codex.") from error

    def _pause_saved_web_goal(self, client, conversation: str, generation: int, thread: str) -> None:
        """Impede que uma retomada comum reative uma meta de um processo anterior."""
        web = self.store.web
        with self.store.lock:
            binding = goal_binding(web, conversation, generation)
        if binding and binding["thread"] != thread:
            return
        if not binding and not web.has_native_goal_history(conversation, generation):
            return
        epoch = client.process_epoch
        try:
            goal = _read_goal(client, epoch, thread)
        except CodexProtocolError as error:
            if error.rpc_code != -32601 and not (error.kind == "rejected" and "goals feature is disabled" in str(error).casefold()):
                raise
            goal = None
        if goal and goal["status"] == "active":
            result = client.request("thread/goal/set", {"threadId": thread, "origin": "automatic", "status": "paused"},
                                    timeout=8, process_epoch=epoch)
            if result.get("goal", {}).get("status") != "paused":
                raise CodexProtocolError("A pausa da meta anterior não foi confirmada.")
        if goal:
            with web._write():
                current = web.db.execute("""SELECT c.instruction_baseline_hash,b.clean FROM conversations c
                    LEFT JOIN learning_boundaries b ON b.chat=c.chat_id AND b.generation=c.generation
                    WHERE c.chat_id=? AND c.generation=? AND c.codex_thread_id=?""",
                    (conversation, generation, thread)).fetchone()
                if current and binding == goal_binding(web, conversation, generation):
                    floor, last = scope(web.db, conversation)
                    # A primeira troca de participante também protege metas anteriores à migração.
                    binding = binding or {"generation": generation, "thread": thread, "contract": None if current[1] else current[0],
                                          "floor": floor, "specialist": None}
                    save_goal_binding(web, conversation, {**binding, **_goal_cursor(web, conversation, last)})
        web.release_native_goal(conversation, thread)

    def _catch_up_goal(self, client, conversation, binding, ceiling):
        """Entrega o intervalo público ausente uma vez. Uma RPC incerta impede nova injeção."""
        web = self.store.web
        generation = binding["generation"]
        with web._write():
            if (goal_binding(web, conversation, generation) != binding or binding.get("syncing")
                    or scope(web.db, conversation)[0] != binding["floor"]):
                raise WebConversationError("goal_specialist_changed", "O contexto da meta mudou. Recrie a meta para continuar.")
            items = transfer(web, conversation, after=binding["cursor"], queued=binding.get("queued", ()))
            advanced = {**binding, **_goal_cursor(web, conversation, ceiling)}
            if not items:
                save_goal_binding(web, conversation, advanced)
                return
            pending = {**binding, "syncing": True}
            save_goal_binding(web, conversation, pending)
        try:
            client.request("thread/inject_items", {"threadId": binding["thread"], "items": items},
                           process_epoch=client.process_epoch)
        except CodexProtocolError as error:
            if error.kind not in ("rejected", "not_sent"):
                raise WebConversationError("goal_specialist_changed",
                                           "A sincronização da meta ficou sem confirmação. Recrie a meta para continuar.") from error
            with web._write():
                if goal_binding(web, conversation, generation) == pending:
                    save_goal_binding(web, conversation, binding)
            raise
        with web._write():
            if goal_binding(web, conversation, generation) != pending:
                raise WebConversationError("goal_conflict", "A meta mudou durante a sincronização.")
            save_goal_binding(web, conversation, advanced)

    def _prepare_web_goal_mode(self, client, conversation: str, generation: int, thread: str, enabled: bool) -> None:
        """Muda a configuração apenas após a descarga confirmada da thread afetada."""
        epoch = getattr(client, "process_epoch", None)
        known_epoch, modes = getattr(self, "_web_goal_thread_modes", (None, {}))
        previous = modes.get(thread) if epoch == known_epoch else None
        if previous == enabled or (previous is None and not enabled and not self.store.web.has_native_goal_history(conversation, generation)):
            return
        try:
            self._unload_web_thread(client, thread)
        except CodexProtocolError as error:
            if not enabled and error.rpc_code == -32601:
                return
            raise

    def _unload_web_thread(self, client, thread: str) -> None:
        """Aguarda a descarga para que a retomada aplique um novo contexto."""
        epoch = getattr(client, "process_epoch", None)
        result = client.request("thread/unsubscribe", {"threadId": thread}, timeout=5, process_epoch=epoch)
        status = result.get("status")
        if status == "notLoaded":
            return
        if status not in ("unsubscribed", "notSubscribed"):
            raise CodexProtocolError("O Codex não confirmou a desassociação da thread.", kind="not_sent")
        deadline = time.monotonic() + 8
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            cursor = None
            seen = set()
            for _ in range(16):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                params = {"limit": 100, **({"cursor": cursor} if cursor else {})}
                loaded = client.request("thread/loaded/list", params, timeout=min(remaining, 2), process_epoch=epoch)
                identifiers = loaded.get("data")
                if not isinstance(identifiers, list):
                    raise CodexProtocolError("O Codex não informou as threads carregadas.", kind="not_sent")
                if thread in identifiers:
                    break
                cursor = loaded.get("nextCursor")
                if cursor is None:
                    return
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    raise CodexProtocolError("O Codex informou uma página inválida de threads carregadas.", kind="not_sent")
                seen.add(cursor)
            self.stop_event.wait(0.1)
        raise CodexProtocolError("O Codex ainda não liberou a thread para mudar o contexto.", kind="not_sent")

    def _remember_web_goal_mode(self, client, thread: str, enabled: bool) -> None:
        epoch = getattr(client, "process_epoch", None)
        with self.app_server_lock:
            known_epoch, modes = getattr(self, "_web_goal_thread_modes", (None, {}))
            if known_epoch != epoch or len(modes) >= 1024:
                modes = {}
            modes[thread] = enabled
            self._web_goal_thread_modes = (epoch, modes)

    def _goal_active_turn(self, run: _GoalRun, inbox: str, execution: str):
        from ..telegram import AppServerTurn

        previous = run.active
        active = AppServerTurn(0, run.thread, threading.Event(), conversation_id=run.slot.conversation_id,
                             generation=run.slot.generation, process_epoch=run.epoch, origin="web",
                             channel_type="web", source_trust="WEB_OPERATOR",
                             execution_id=execution, inbox_id=inbox,
                             workspace=previous.workspace if previous else None,
                             web_context=previous.web_context if previous else {}, staging_goal=run.slot.identifier)
        if previous:
            active.specialist_policy = previous.specialist_policy
            active.execution_preferences = previous.execution_preferences
            active.web_service_tier = previous.web_service_tier
        return active

    def _goal_by_thread(self, thread: str, epoch: str) -> _GoalRun | None:
        with self.app_server_lock:
            return next((run for run in self._goal_runs().values() if run.thread == thread and run.epoch == epoch), None)

    def _native_web_goal_event(self, method: str, params: dict, event: dict | None) -> bool:
        if not event or not isinstance(thread := params.get("threadId"), str):
            return False
        run = self._goal_by_thread(thread, event.get("process_epoch"))
        if run is None:
            return False
        with self.store.lock:
            if run.slot.generation != self._generation(run.slot.conversation_id) or self.store.web._thread(run.slot.conversation_id) != thread:
                return True
            if method in _NATIVE_GOAL_METHODS:
                goal = params.get("goal")
                if method == "thread/goal/updated" and (not isinstance(goal, dict) or goal.get("threadId") != thread or goal.get("status") not in _GOAL_STATUSES):
                    return True
                with self.app_server_lock:
                    run.goal = goal
                    run.status = goal["status"] if goal else "cleared"
                    run.changed.set()
                return True
            turn = params.get("turn")
            turn_id = turn.get("id") if isinstance(turn, dict) else None
            if not isinstance(turn_id, str) or not turn_id or run.active.turn_id == turn_id:
                return True
            active = run.active
            if active.turn_id and not active.completed.is_set():
                return True
            if active.turn_id:
                continuation = self.store.web.native_goal_turn(run.owner, run.conversation, run.slot.generation, thread,
                                                              run.epoch, turn_id, self.settings.turn_timeout,
                                                              execution_context=active.web_context)
                if continuation is None:
                    return True
                inbox, execution, operation = continuation
                active = self._goal_active_turn(run, inbox, execution)
                active.operation_id = operation
            else:
                self.store.bind(active.execution_id, run.epoch, thread, turn_id)
                self.store.operation_result(active.operation_id, "accepted")
            active.turn_id = turn_id
            if run.slot.cancel_requested:
                active.cancel_requested = True
                with self.store.db:
                    self.store.db.execute("UPDATE execution_turns SET web_stop_requested=1 WHERE execution_id=?",
                                          (active.execution_id,))
            # O prazo de ativação da meta termina quando o Codex anuncia o turno.
            active.deadline = TurnDeadline(self.settings.turn_timeout)
            begin_turn(self, active)
            with self.app_server_lock:
                run.active = run.slot.active = active
                self.app_turns[thread] = active
                run.changed.set()
        return True

    def _execute_web_goal(self, slot, context: dict) -> None:
        request = context["web_goal"]
        conversation = slot.conversation_id.removeprefix("web:")
        if getattr(slot, "budget_reserved", False):
            slot.budget_reserved = False
        else:
            while not self.work.acquire(timeout=0.1):
                if self.stop_event.is_set() or slot.cancel_requested or slot.generation != self._generation(slot.conversation_id):
                    return
        run = None
        pending_rpc = False
        try:
            if self.stop_event.is_set() or slot.cancel_requested or slot.generation != self._generation(slot.conversation_id):
                return
            client = self._app_client()
            epoch = getattr(client, "process_epoch", None)
            if not epoch:
                raise CodexProtocolError("O Codex não confirmou a identidade do processo.", kind="not_sent")
            gateway_id = slot.conversation_id
            web = self.store.web
            resuming = request["action"] == "resume"
            with self.store.lock:
                web._owned(request["owner"], conversation)
                binding = goal_binding(web, gateway_id, slot.generation)
                previous = binding["thread"] if binding else web._thread(gateway_id)
            old_goal = _read_goal(client, epoch, previous) if previous else None
            fields = _mutation_fields(request["action"], request["objective"], old_goal, request["expected"], request["confirm"])
            if old_goal and old_goal["status"] == "active":
                raise WebConversationError("goal_busy", "Pause a meta anterior antes de substituí-la.")
            if resuming and (binding and binding.get("specialist")) != context.get("specialist"):
                raise WebConversationError("goal_specialist_changed", "O especialista mudou. Recrie a meta para usar a versão atual.")
            options = context.get("web_execution", {})
            web_context = {key: context[key] for key in ("web_project", "web_instructions", "specialist") if key in context}
            project = web_context.get("web_project")
            context_args = {"project": project, "instructions": web_context.get("web_instructions"),
                            "execution_id": slot.identifier} if web_context else {}
            if "specialist" in web_context:
                context_args["specialist"] = context["specialist_invocation"]
            if resuming and binding:
                context_args["goal_binding"] = binding
            thread = self._app_web_thread(gateway_id, client, slot.generation, options.get("model", self.settings.model),
                                          goal_options=options, **context_args)
            if resuming and previous != thread:
                raise WebConversationError("goal_conflict", "A thread da meta mudou. Atualize a conversa e tente de novo.")
            if getattr(self._execution_local, "history_ceiling", None) is not None:
                web_context["history_ceiling"] = self._execution_local.history_ceiling
            mode = self._web_collaboration(thread, False, options.get("model", self.settings.model),
                                           options.get("reasoning_effort", self.settings.effort))
            if mode is not None:
                if slot.cancel_requested or self.stop_event.is_set() or slot.generation != self._generation(gateway_id):
                    raise CodexProtocolError("A conversa mudou antes da ativação.", kind="not_sent")
                client.request("thread/settings/update", {"threadId": thread, "collaborationMode": mode},
                               timeout=8, process_epoch=epoch)
            run = _GoalRun(request["owner"], conversation, slot, client, epoch, thread, None)
            active = run.active = slot.active = self._goal_active_turn(run, slot.inbox["id"], slot.identifier)
            active.workspace = self._web_run_workspace(project) if project else None
            active.web_context = web_context
            active.specialist_policy = (self.settings.approval, self.settings.sandbox,
                                       self._app_sandbox_policy(active.workspace or self.settings.project))
            active.execution_preferences = (options.get("model", self.settings.model),
                                            options.get("reasoning_effort", self.settings.effort))
            active.web_service_tier = options.get("service_tier") or "default"
            self._execution_local.active = active
            self.store.bind(active.execution_id, epoch, thread)
            active.operation_id = self.store.operation(active.inbox_id, active.execution_id, "thread/goal/set", None)
            self.store.web.reserve_native_goal(gateway_id, slot.generation, thread, epoch)
            with self.app_server_lock:
                self._goal_runs()[gateway_id] = run
                self.app_turns[thread] = active
            if slot.cancel_requested or self.stop_event.is_set() or slot.generation != self._generation(gateway_id):
                raise CodexProtocolError("A conversa mudou antes da ativação.", kind="not_sent")
            with web._write():
                prior_binding = goal_binding(web, gateway_id, slot.generation)
                floor, last = scope(web.db, gateway_id)
                target = {"generation": slot.generation, "thread": thread, "specialist": web_context.get("specialist"),
                          "contract": self._execution_local.thread_contract, "floor": floor, **_goal_cursor(web, gateway_id, last)}
                if old_goal and previous != thread and prior_binding:
                    target["replaces"] = {key: value for key, value in prior_binding.items() if key != "replaces"}
                save_goal_binding(web, gateway_id, target)
            try:
                pending_rpc = True
                response = client.request("thread/goal/set", {"threadId": thread, "origin": "user", **fields}, timeout=8, process_epoch=epoch)
                goal = response.get("goal")
                if not isinstance(goal, dict) or goal.get("threadId") != thread or goal.get("status") not in _GOAL_STATUSES:
                    raise CodexProtocolError("O Codex não confirmou a ativação da meta.")
                self.store.operation_result(active.operation_id, "accepted")
                with self.app_server_lock:
                    if run.status == "starting":
                        run.goal, run.status = goal, goal["status"]
            except CodexProtocolError as error:
                pending_rpc = error.kind not in ("rejected", "not_sent")
                if not pending_rpc:
                    with web._write():
                        if goal_binding(web, gateway_id, slot.generation) == target:
                            save_goal_binding(web, gateway_id, prior_binding)
                    raise
                self._record_goal_error(conversation, WebConversationError("goal_uncertain", "A ativação da meta não foi confirmada."))
            else:
                if old_goal and previous != thread:
                    # A substituição é explícita e a meta antiga já estava inativa.
                    with web._write():
                        if goal_binding(web, gateway_id, slot.generation) == target:
                            target.pop("replaces", None)
                            save_goal_binding(web, gateway_id, target)
                    try:
                        client.request("thread/goal/clear", {"threadId": previous, "origin": "user"}, timeout=8, process_epoch=epoch)
                    except CodexProtocolError:
                        self._record_goal_error(conversation, WebConversationError(
                            "goal_uncertain", "A nova meta está registrada. A remoção da anterior, inativa, ficou sem confirmação."))
            self._wait_for_web_goal(run, pause_now=pending_rpc and run.status == "starting")
        except (WebConversationError, CodexProtocolError, DeliverySuppressed) as error:
            failure = error if isinstance(error, WebConversationError) else WebConversationError("goal_unavailable", "Não foi possível iniciar a meta no Codex.")
            self._record_goal_error(conversation, failure)
            if run is not None and pending_rpc:
                self._wait_for_web_goal(run, pause_now=True)
        finally:
            retained = False
            if run is not None:
                with run.control, self.app_server_lock:
                    run.closing = True
                    if self._goal_runs().get(slot.conversation_id) is run:
                        self._goal_runs().pop(slot.conversation_id, None)
                    if self.app_turns.get(run.thread) is run.active:
                        if pending_rpc and run.active.turn_id and not run.active.completed.is_set() and run.client.running():
                            run.active.detached = True
                            self._uncertain_permits[run.active.execution_id] = run.epoch
                            retained = True
                        else:
                            self.app_turns.pop(run.thread, None)
                if not pending_rpc or (run.status not in ("starting", "active")
                                       and (not run.active.turn_id or run.active.completed.is_set())):
                    self.store.web.release_native_goal(slot.conversation_id, run.thread, epoch=run.epoch)
            active = run.active if run else None
            if active is None or not active.completed.is_set():
                execution, inbox = (active.execution_id, active.inbox_id) if active else (slot.identifier, slot.inbox["id"])
                if active and active.turn_id and pending_rpc:
                    self._mark_web_goal_uncertain(active)
                else:
                    if active and active.operation_id and not pending_rpc:
                        self.store.operation_result(active.operation_id, "not_sent")
                    self.store.fail_input(inbox, "not_started")
                    self.store.save_terminal_output(execution, "not_started", None, "", "text", False)
            self._execution_local.active = None
            if not retained:
                self.work.release()
            if (run is not None and run.resume_project and run.status == "paused"
                    and not slot.cancel_requested and not self.stop_event.is_set()
                    and slot.generation == self._generation(slot.conversation_id)):
                self._resume_project_goal(run)

    def _resume_project_goal(self, run: _GoalRun) -> None:
        """Admite a continuação pelo Gateway com as configurações atuais do projeto."""
        from ..web_conversations.service import _ExecutionOptions

        web_service = getattr(self, "_web_conversations", None)
        options = web_service.server.options if web_service is not None else _ExecutionOptions(self)
        try:
            options.resolve_for(lambda resolve: self.web_goal_admit(
                run.owner, run.conversation, "resume", None, goal_revision(run.goal), False, resolve_options=resolve))
        except WebConversationError as error:
            self._record_goal_error(run.conversation, error)

    def _mark_web_goal_uncertain(self, active) -> None:
        with self.store.lock, self.store.db:
            self.store.db.execute("""UPDATE execution_turns SET state='uncertain',result='goal_outcome_unknown'
                WHERE execution_id=? AND state!='terminal'""", (active.execution_id,))
            self.store.finish_web_execution(active.execution_id, state="uncertain")

    def _wait_for_web_goal(self, run: _GoalRun, *, pause_now: bool) -> None:
        stopping_until = None
        previous = None
        while run.client.running():
            with self.app_server_lock:
                active = run.active
                finished = active.completed.is_set()
                if active.deadline is None or finished and previous is not active:
                    active.deadline = TurnDeadline(self.settings.turn_timeout)
                if finished:
                    previous = active
            if run.status not in ("starting", "active") and (not active.turn_id or finished):
                if stopping_until is not None and time.monotonic() >= stopping_until:
                    return
                drain = getattr(run.client, "wait_events", None)
                timeout = 0.4 if stopping_until is None else max(0.01, min(0.4, stopping_until - time.monotonic()))
                if not callable(drain) or drain(run.epoch, timeout=timeout):
                    with run.control, self.app_server_lock:
                        if run.active is active and run.status not in ("starting", "active"):
                            run.closing = True
                            return
                continue
            generation_lost = run.slot.generation != self._generation(run.slot.conversation_id)
            if self.stop_event.is_set():
                self._pause_native_web_goal(run)
                return
            if run.project_changed.is_set() and run.status == "active" and not run.slot.cancel_requested and not generation_lost:
                run.project_changed.clear()
                run.resume_project = self._pause_native_web_goal(run)
                if run.status == "active" and not run.resume_project:
                    run.project_changed.set()
            with self.app_server_lock:
                if run.active is not active:
                    continue
                expired = active.deadline.remaining() <= 0
                initiating = stopping_until is None and (pause_now or run.slot.cancel_requested or generation_lost or expired)
                if initiating:
                    stopping_until = time.monotonic() + self.settings.interrupt_grace_seconds
                    run.resume_project = False
                dispatch = (stopping_until is not None and active.turn_id and not active.completed.is_set()
                            and not active.interrupt_started)
                if dispatch:
                    active.interrupt_started = active.cancel_requested = True
            if initiating:
                if expired and not run.slot.cancel_requested and not finished:
                    self._record_web_interrupt(active.execution_id, "turn_timed_out")
                if run.status in ("starting", "active"):
                    self._pause_native_web_goal(run, deadline=stopping_until)
            if dispatch and not active.completed.is_set():
                try:
                    run.client.request("turn/interrupt", {"threadId": run.thread, "turnId": active.turn_id},
                                       timeout=max(0.01, min(5, stopping_until - time.monotonic())), process_epoch=run.epoch)
                except CodexProtocolError:
                    pass
            with self.app_server_lock:
                # Uma continuação pode ter começado dentro da RPC de pausa ou interrupção.
                if run.active is not active:
                    continue
            remaining = 0.1 if stopping_until is None else stopping_until - time.monotonic()
            if remaining <= 0:
                return
            run.changed.wait(min(0.1, remaining))
            run.changed.clear()

    def _pause_native_web_goal(self, run: _GoalRun, *, deadline: float | None = None) -> bool:
        def budget(calls: int) -> float:
            if deadline is None:
                return 8
            return max(0.01, min(8, (deadline - time.monotonic()) / calls))

        try:
            with run.control:
                goal = _read_goal(run.client, run.epoch, run.thread, timeout=budget(3))
                paused = bool(goal and goal["status"] == "active")
                if paused:
                    response = run.client.request("thread/goal/set", {"threadId": run.thread, "origin": "automatic", "status": "paused"},
                                                  timeout=budget(2), process_epoch=run.epoch)
                    goal = response.get("goal")
                    if not isinstance(goal, dict) or goal.get("status") != "paused":
                        return False
                with self.app_server_lock:
                    run.goal = goal
                    run.status = goal["status"] if goal else "cleared"
                    run.changed.set()
                return paused
        except CodexProtocolError:
            self._record_goal_error(run.conversation, WebConversationError("goal_uncertain", "A pausa da meta não foi confirmada."))
            return False
