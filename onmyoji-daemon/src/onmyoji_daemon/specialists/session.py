"""Execução privada no App Server compartilhado, sem reenfileirar o trabalho no chat."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import secrets

from ..channel_instructions import specialist_tools_block
from ..codex_app_server import CodexProtocolError
from ..execution_gateway.runtime_limits import TurnDeadline
from ..web_conversations import interactions
from .manifest import SpecialistError
from .runtime import Participant, failure
from .transport import SERVER_NAME, configuration


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class DelegatedSession:
    def __init__(self, runtime, sender, call_id, arguments):
        self.runtime, self.sender, self.call_id = runtime, sender, call_id
        self.gateway = runtime.gateway
        self.db = self.gateway.database
        self.active = sender.active
        self.execution = self.active.execution_id
        self.client = self.gateway.app_server
        self.inputs = arguments["inputs"]
        self.target = _json([arguments[k] for k in ("source_id", "specialist_id", "work_id")])
        self.child = None
        self.browser_token = None

    def previous_result(self):
        """A identidade da entrega, e não o conteúdo do pedido, determina se é uma repetição."""
        with self.gateway.database_lock:
            row = self.db.execute("""SELECT target,inputs,response FROM web_delegation_calls
                WHERE call_id=?""", (self.call_id,)).fetchone()
        if row:
            if row[:2] != (self.target, _json(self.inputs)):
                raise SpecialistError("request_conflict", "Identificador já usado com outra entrada.")
            if not row[2]:
                raise SpecialistError("outcome_unknown", "A execução anterior ainda não foi confirmada.")
            return json.loads(row[2])

    def _prepare(self, prepared):
        target = prepared.specialist.metadata()
        if (target.get("specialist_project_id", "global"), target["specialist_id"]) in self.sender.path:
            raise SpecialistError("specialist_cycle", "O especialista já aguarda nesta cadeia.")
        settings = self.runtime.catalog.delegation_settings()
        with self.gateway.database_lock, self.db:
            row = self.db.execute("""SELECT root,max_depth,max_calls,used,state FROM web_delegation_roots
                WHERE execution=?""", (self.execution,)).fetchone()
            if not row:
                self.db.execute("""INSERT INTO web_delegation_roots
                    (root,gateway_id,generation,execution,max_depth,max_calls) VALUES (?,?,?,?,?,?)""",
                    (self.execution, self.active.conversation_id, self.active.generation, self.execution,
                     settings["max_depth"], settings["max_calls"]))
                row = self.execution, settings["max_depth"], settings["max_calls"], 0, "running"
            self.root, depth, maximum, used, state = row
            if state != "running":
                raise PermissionError
            if self.sender.depth >= depth:
                raise SpecialistError("specialist_depth", "O limite de níveis de delegação foi atingido.")
            last = self.db.execute("""SELECT delegation,status,thread,contract,call_id,turn,inputs FROM web_delegation_calls
                WHERE root=? AND parent=? AND target=? ORDER BY rowid DESC LIMIT 1""",
                (self.root, self.sender.delegation, self.target)).fetchone()
        pending = last and last[1] in ("continue", "needs_creator", "running", "uncertain")
        if used >= maximum and not (pending and last[1] in ("running", "uncertain")):
            raise SpecialistError("specialist_limit", "O pedido atingiu o limite de chamadas. Informe o progresso ao usuário.")
        delegation = last[0] if pending else secrets.token_urlsafe(24)
        self.child = Participant(self.active, target, self.sender.path, delegation, self.sender.depth + 1)
        if pending:
            self.child.previous_turn = last[5]
        self.prepared = prepared
        return last if pending else None

    def _configuration(self, token):
        gateway, active = self.gateway, self.active
        project = active.web_context.get("web_project")
        workspace = gateway._web_run_workspace(project)
        if workspace != (active.workspace or gateway.settings.project):
            raise SpecialistError("scope_changed", "O diretório do pedido mudou.")
        bundle = gateway.instructions.compose(identity=gateway.identity, identity_source=gateway.identity_source,
            telegram=False, web=True, project_instructions=(project or {}).get("instructions"),
            specialist=self.prepared.specialist).append(specialist_tools_block(private=True))
        model, effort = active.execution_preferences
        with self.runtime.lock:
            servers = deepcopy(self.runtime.public[active.thread_id])
        servers[SERVER_NAME] = configuration(gateway.settings.root, self.runtime.port, token)
        if "onmyoji" in servers:
            servers["onmyoji"]["env"].update(ONMYOJI_MEMORY_SESSION="isolated", ONMYOJI_MEMORY_PORT="0")
        if "onmyoji_browser" in servers:
            # A credencial do navegador do solicitante nunca segue para outra sessão.
            browser = gateway.browser
            env = servers["onmyoji_browser"]["env"]
            with browser.changed:
                grant = browser.tokens.get(env["ONMYOJI_BROWSER_CAPABILITY"])
                if grant:
                    self.browser_token = secrets.token_urlsafe(32)
                    browser.tokens[self.browser_token] = grant
                    env["ONMYOJI_BROWSER_CAPABILITY"] = self.browser_token
                else:
                    del servers["onmyoji_browser"]
        approval, sandbox, granted = active.specialist_policy
        params = {"cwd": str(workspace), "approvalPolicy": approval,
                  "sandbox": sandbox, "developerInstructions": bundle.isolated_text(),
                  "config": {"mcp_servers": servers, "thread_unload_delay_secs": 1,
                             "features": {"goals": False, "memories": False}}}
        policy = deepcopy(granted)
        if policy["type"] == "workspaceWrite":
            # O staging temporário de anexos do chat não integra a área privada.
            from ..execution_gateway.web_attachments import web_execution_staging
            staging = str(web_execution_staging(gateway.settings.project, active.execution_id))
            policy["writableRoots"] = [p for p in policy["writableRoots"] if p != staging]
            params["config"]["sandbox_workspace_write"] = {"writable_roots": policy["writableRoots"],
                                                            "network_access": False}
        if model:
            params["model"] = model
        if effort:
            params["config"]["model_reasoning_effort"] = effort
        self.policy = policy
        self.contract = sha256(_json([params["developerInstructions"], params["cwd"], policy, params["approvalPolicy"],
                                      sorted(servers), self.child.identity["revision"]]).encode()).hexdigest()
        return params

    def _open(self, params, last):
        if last and last[3] != self.contract:
            raise SpecialistError("scope_changed", "O pacote ou a autorização mudou. Confira a proposta antes de continuar.")
        if last and last[2]:
            try:
                self.gateway._unload_web_thread(self.client, last[2])
                resumed = self.client.request("thread/resume", {"threadId": last[2], **params})
                self.gateway._check_web_thread_workspace(resumed, self.active.workspace or self.gateway.settings.project)
                if resumed.get("thread", resumed).get("id") != last[2]:
                    raise SpecialistError("invalid_session", "A sessão retomada não é a da delegação.")
                return last[2]
            except CodexProtocolError as exc:
                if not self.gateway._thread_is_missing(exc):
                    raise
        started = self.client.request("thread/start", {**params, "serviceName": "onmyoji_specialist"})
        self.gateway._check_web_thread_workspace(started, self.active.workspace or self.gateway.settings.project)
        thread = started.get("thread", started).get("id")
        with self.gateway.database_lock, self.gateway.app_server_lock, self.runtime.lock, self.db:
            if (not isinstance(thread, str) or not thread or thread in self.gateway.app_turns
                    or thread in self.runtime.children or self.db.execute(
                        """SELECT 1 FROM conversations WHERE codex_thread_id=?
                           UNION ALL SELECT 1 FROM web_tool_predecessors WHERE thread_id=?""",
                        (thread, thread)).fetchone()):
                raise SpecialistError("invalid_session", "A sessão privada não pôde ser confirmada.")
            self.db.execute("INSERT OR IGNORE INTO web_tool_predecessors VALUES (?,?)",
                            (self.active.conversation_id, thread))
        if last:
            self._restore(thread)
        return thread

    def _restore(self, thread):
        """Recupera só rodadas confirmadas da própria delegação, sem repetir nenhuma delas."""
        with self.gateway.database_lock:
            records = self.db.execute("""SELECT inputs,response,status FROM web_delegation_calls
                WHERE root=? AND delegation=? ORDER BY rowid""", (self.root, self.child.delegation)).fetchall()
        items = []
        for inputs, response, status in records:
            if status not in ("continue", "needs_creator") or not response:
                raise SpecialistError("outcome_unknown", "O progresso da sessão não pôde ser verificado.")
            for role, kind, text in (("user", "input_text", inputs), ("assistant", "output_text", response)):
                items.append({"type": "message", "role": role, "content": [{"type": kind, "text": text}]})
        if not items:
            raise SpecialistError("outcome_unknown", "A sessão privada não tem progresso verificável.")
        self.client.request("thread/inject_items", {"threadId": thread, "items": items})

    def _event(self, phase, payload, status=""):
        schema = self.prepared.input_schema if phase == "request" else self.prepared.output_schema
        return interactions.record(self.gateway.store.web, self.execution, self.call_id,
            phase=phase, caller=self.sender.identity, specialist=self.child.identity, payload=payload,
            work_id=self.prepared.specialist.work_id, work_name=self.prepared.work["description"],
            schema=schema, status=status)

    def _admit(self):
        gateway, active = self.gateway, self.active
        self.runtime.check(self.sender)
        with gateway.database_lock, gateway.app_server_lock, self.db:
            if active.cancel_requested or active.completed.is_set() or active.deadline and active.deadline.remaining() <= 0:
                raise PermissionError
            if not self.db.execute("""UPDATE web_delegation_roots SET used=used+1
                    WHERE root=? AND execution=? AND state='running' AND used<max_calls""",
                    (self.root, self.execution)).rowcount:
                raise SpecialistError("specialist_limit", "Limite de chamadas atingido.")
            self.db.execute("""INSERT INTO web_delegation_calls
                (call_id,root,parent,delegation,target,inputs,status,thread,contract)
                VALUES (?,?,?,?,?,?,'running',?,?)""", (self.call_id, self.root, self.sender.delegation,
                self.child.delegation, self.target, _json(self.inputs), self.child.thread, self.contract))
            if not self._event("request", self.inputs):
                raise PermissionError
            # _await_turn já pode estar observando este mesmo objeto de relógio.
            clock = TurnDeadline(gateway.settings.turn_timeout)
            if active.deadline is None:
                active.deadline = clock
            else:
                active.deadline.duration = clock.duration
                active.deadline.start = clock.start
                active.deadline.wall_start = clock.wall_start
            self.db.execute("UPDATE execution_turns SET deadline=? WHERE execution_id=? AND state='active'",
                            (clock.timestamp, self.execution))

    def _run(self, params):
        child, active = self.child, self.active
        turn = {"threadId": child.thread, "input": [{"type": "text", "text": _json(self.inputs)}],
                "cwd": params["cwd"], "approvalPolicy": params["approvalPolicy"], "sandboxPolicy": self.policy,
                "serviceTierForTurn": getattr(active, "web_service_tier", "default"), "clientUserMessageId": self.call_id}
        model, effort = active.execution_preferences
        if model:
            turn["model"] = model
        if effort:
            turn["effort"] = effort
        try:
            result = self.client.request("turn/start", turn)
            identifier = result.get("turn", result).get("id")
        except CodexProtocolError as error:
            if error.kind in ("not_sent", "rejected"):
                raise SpecialistError("not_started", "O App Server recusou o início do trabalho.") from error
            identifier = child.turn or self.gateway._history_marker_turn(
                self.client, child.thread, self.call_id, "thread/read")
        if not identifier or child.turn and child.turn != identifier:
            raise SpecialistError("outcome_unknown", "O início da execução privada não foi confirmado.")
        child.turn = identifier
        with self.gateway.database_lock, self.db:
            self.db.execute("UPDATE web_delegation_calls SET turn=? WHERE call_id=?", (identifier, self.call_id))
        while not child.completed.wait(0.1):
            if (active.cancel_requested or active.suppressed or active.completed.is_set()
                    or self.sender.completed.is_set() or self.gateway.stop_event.is_set()
                    or self.gateway.app_server is not self.client or active.deadline.remaining() <= 0):
                grace = self.gateway.settings.interrupt_grace_seconds
                self.client.request("turn/interrupt", {"threadId": child.thread, "turnId": identifier}, timeout=grace)
                if not child.completed.wait(grace):
                    raise SpecialistError("outcome_unknown", "O encerramento privado não foi confirmado.")
                raise SpecialistError("turn_cancelled", "Pedido interrompido.")
        if child.status != "completed":
            raise SpecialistError("specialist_failed", "O especialista não concluiu o turno. Verifique os efeitos.")
        return self.prepared.validate_output(child.final)

    def _reconcile(self, last):
        """Consulta o turno original após uma interrupção sem reenviar o trabalho nem cobrar nova rodada."""
        _, _, thread, contract, call_id, turn, inputs = last
        if inputs != _json(self.inputs) or self.contract != contract:
            raise SpecialistError("outcome_unknown", "Confirme a execução anterior antes de alterar a entrada ou o pacote.")
        try:
            while True:
                self.runtime.check(self.sender)
                history = self.client.request("thread/read", {"threadId": thread, "includeTurns": True},
                                              timeout=5).get("thread", {})
                if history.get("id") != thread:
                    break
                found = next((t for t in history.get("turns", []) if (
                    t.get("id") == turn if turn else any(i.get("type") == "userMessage" and i.get("clientId") == call_id
                                                       for i in t.get("items", [])))), None)
                if not found:
                    break
                if found.get("status") == "completed":
                    output = self.prepared.validate_output(self.gateway._visible_final_item(found).get("text", ""))
                    with self.gateway.database_lock, self.db:
                        self.db.execute("UPDATE web_delegation_calls SET response=?,status=? WHERE call_id=?",
                                        (_json(output), output["result"]["status"], call_id))
                        interaction = self.db.execute("""SELECT execution_id FROM web_specialist_interactions
                            WHERE call_id=? AND phase='request'""", (call_id,)).fetchone()
                        if interaction:
                            interactions.record(self.gateway.store.web, interaction[0], call_id, phase="response",
                                caller=None, specialist=None, work_id=None, payload=output, schema=self.prepared.output_schema)
                    return output
                if found.get("status") != "inProgress" or (history.get("status") or {}).get("type") != "active":
                    break
                if self.active.completed.wait(0.5):
                    break
        except CodexProtocolError:
            pass
        raise SpecialistError("outcome_unknown", "Não foi possível confirmar o resultado. Verifique os efeitos antes de prosseguir.")

    def execute(self, prepared):
        last = self._prepare(prepared)
        token = secrets.token_urlsafe(32)
        try:
            params = self._configuration(token)
            if last and last[1] in ("running", "uncertain"):
                return self._reconcile(last)
            self.child.thread = self._open(params, last)
            with self.gateway.app_server_lock, self.runtime.lock:
                if self.child.thread in self.runtime.children or self.child.thread in self.gateway.app_turns:
                    raise SpecialistError("invalid_session", "A sessão pertence a outro participante ativo.")
                self.runtime.children[self.child.thread] = (token, self.child)
            self._admit()
            try:
                result = self._run(params)
                status = result["result"]["status"]
                payload = result
            except Exception as exc:
                if not isinstance(exc, SpecialistError):
                    exc = SpecialistError("outcome_unknown", "O resultado não foi confirmado. Verifique os efeitos antes de prosseguir.")
                result = failure(exc)
                status = "uncertain" if exc.code == "outcome_unknown" else exc.code
                payload = {"summary": str(exc), "result": {"status": "failed", **result}}
                if self.child.final:
                    payload["result"]["raw"] = self.child.final
            with self.gateway.database_lock, self.db:
                self.db.execute("UPDATE web_delegation_calls SET status=?,response=? WHERE call_id=?",
                                (status, _json(result), self.call_id))
                self._event("response", payload, status)
            return result
        finally:
            self.child.completed.set()
            with self.runtime.lock:
                if self.runtime.children.get(self.child.thread, (None,))[0] == token:
                    self.runtime.children.pop(self.child.thread)
                    self.runtime.changed.notify_all()
            if self.browser_token:
                with self.gateway.browser.changed:
                    self.gateway.browser.tokens.pop(self.browser_token, None)
