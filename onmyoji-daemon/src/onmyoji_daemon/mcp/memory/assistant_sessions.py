"""Diálogo de memória privado. O Gateway é o único responsável por validar e efetivar a decisão."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time

from ..reconciliation import McpReconciliation
from . import assistant_changes
from .conversation_context import ConversationContext, redact_context
from .extractor import safe_text
from .store import MemoryStore, MemoryStoreError

RETENTION = 30 * 86400
BUSY = ("queued", "processing")
MODES = {"chat": "Conversar com a memória", "teach": "Ensinar agora", "search": "Consultar memórias",
         "review": "Revisar memórias", "simulate": "Testar memória"}
ANALYSES = {"full": "Análise da conversa completa", "since": "Análise desde a última revisão",
            "selection": "Análise das mensagens selecionadas"}
ANALYZE = ("Analise as mensagens da conversa em ordem e proponha aprendizados reutilizáveis. "
           "Considere minhas preferências, decisões, correções e exceções. Compare com as memórias existentes, "
           "indique o escopo e a justificativa de cada proposta e tire dúvidas comigo antes de salvar.")
# A aprovação é uma mensagem inteira do operador, nunca um trecho escolhido pelo modelo.
CONFIRM = re.compile(r"(?:(?:sim[, ]+)?(?:pode |vamos )?(?:salvar|gravar|aplicar|aprovar)|"
                     r"(?:eu )?(?:aprovo|confirmo|salve|aplique|grave|aprovado|aprovada))"
                     r"(?: assim| (?:esta|essa|a) (?:versão|proposta|alteração|memória))?(?:,? por favor)?[.!]?", re.I)
REJECT = re.compile(r"(?:descarte|rejeite|rejeito|descartar|rejeitar)(?: (?:a|essa|esta) proposta)?[.!]?", re.I)
UNDO = re.compile(r"(?:desfaça|desfazer)(?: a última alteração)?[.!]?", re.I)
RULE_ID = re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b")


class DialogError(ValueError):
    def __init__(self, message, code="invalid_dialog", status=400):
        super().__init__(message)
        self.code, self.status = code, status


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS memory_dialogs (
        id TEXT PRIMARY KEY, principal TEXT NOT NULL, chat TEXT NOT NULL, generation INTEGER,
        project TEXT NOT NULL, epoch TEXT NOT NULL, linked INTEGER NOT NULL,
        revision INTEGER NOT NULL, status TEXT NOT NULL, updated REAL NOT NULL, body TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS memory_dialog_user ON memory_dialogs(principal,updated)")
    db.execute("CREATE INDEX IF NOT EXISTS memory_dialog_work ON memory_dialogs(status,updated)")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_dialog_requests (
        principal TEXT NOT NULL, client TEXT NOT NULL, signature TEXT NOT NULL, dialog TEXT NOT NULL,
        at REAL NOT NULL, PRIMARY KEY(principal,client))""")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_dialog_events (
        principal TEXT NOT NULL, event TEXT NOT NULL, at REAL NOT NULL, duration_ms INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_dialog_settings (
        principal TEXT PRIMARY KEY, model TEXT NOT NULL, revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_dialog_grants (
        principal TEXT PRIMARY KEY, telegram_owner TEXT NOT NULL, project TEXT NOT NULL)""")


def _require(condition, message="Solicitação de memória inválida."):
    if not condition:
        raise DialogError(message)


def _available(condition):
    if not condition:
        raise DialogError("Conversa de memória indisponível ou expirada.", "not_found", 404)


def _revision(value, expected):
    if type(value) is not int or value != expected:
        raise DialogError("A versão mudou. Consulte a versão atual antes de confirmar.", "revision_conflict", 409)


def _safe(value, limit=12000, *, known=()):
    _require(isinstance(value, str) and 0 < len(value.strip()) <= limit, f"Informe de 1 a {limit} caracteres.")
    checked = value
    for identifier in known:
        checked = checked.replace(identifier, "memória")
    _require(safe_text(checked), "Remova dados sensíveis ou instruções de alteração de permissões.")
    return value.strip()


def _identifier(value):
    _require(isinstance(value, str) and re.fullmatch(r"[\w-]{1,100}", value, re.ASCII))
    return value


def _message(dialog, role, text):
    dialog["messages"].append({"role": role, "text": text})


def _principal(owner, chat, topic):
    if chat is None:
        return "web:" + owner
    _available(owner.isdecimal() and chat in {owner, f"private:{owner}", f"private:{owner}:{topic}"})
    return f"telegram:{owner}:{chat}:{topic}"


class MemoryAssistant:
    """Persiste somente a sessão do canal autenticado. O trabalho interativo independe da inbox."""

    def __init__(self, learning):
        self.learning = learning
        self.db = learning.db
        self.gateway = learning.gateway
        self.root = learning.root
        self.queue = learning.queue
        self.wake = threading.Event()
        self.cancelled = threading.Event()
        self.active_dialog = None

    def start(self):
        with self.learning._write():
            self.db.execute("UPDATE memory_dialogs SET status='queued' WHERE status='processing'")
        threading.Thread(target=self._run, name="memory-assistant", daemon=True).start()

    def _run(self):
        cleanup = 0
        while not self.gateway.stop_event.is_set():
            self.wake.clear()
            try:
                if time.monotonic() >= cleanup:
                    with self.learning._write():
                        for table, field in (("memory_dialogs", "updated"), ("memory_dialog_events", "at"),
                                             ("memory_dialog_requests", "at")):
                            self.db.execute(f"DELETE FROM {table} WHERE {field}<?", (time.time() - RETENTION,))
                    cleanup = time.monotonic() + 3600
                with self.learning.lock:
                    waiting = self.db.execute("SELECT 1 FROM memory_dialogs WHERE status='queued' LIMIT 1").fetchone()
                if waiting:
                    with self.gateway.reserve_web_title(memory_dialog=True) as reserved:
                        if reserved and self.process():
                            continue
                self.wake.wait(1 if waiting else 15)
            except Exception:
                self.gateway._diagnostic("memory.failed", reason="dialog_unavailable")
                self.wake.wait(2)

    def _project(self, owner, identifier):
        if not identifier:
            return "Global"
        row = self.db.execute("SELECT name FROM web_projects WHERE id=? AND owner=?", (identifier, owner)).fetchone()
        _available(row)
        return row[0]

    def _validate(self, d):
        _available(d["epoch"] and d["epoch"] == self.queue.epoch() and d["updated"] >= time.time() - RETENTION)
        telegram = d["principal"].startswith("telegram:")
        project_owner = d["owner"]
        if telegram:
            _available(int(d["owner"]) in self.gateway.contacts.owners())
            if d["project"]:
                project_owner = self._grant_owner(d["owner"], d["project"])
        if d["chat"]:
            link = self.queue.binding(d["chat"])
            _available(link and link["generation"] == d["generation"] and (telegram or link["project"] == d["project"]))
            if d["chat"].startswith("web:"):
                _available(d["principal"] == "web:" + link["owner"])
            mode = self.queue.effective(d["chat"], link["project"])["mode"]
            _available(mode != "isolated" and (mode != "off" or not d["linked"]))
        d["project_name"] = self._project(project_owner, d["project"])
        if d.get("proposal"):
            source = self._proposal(d["owner"], d["proposal"])
            _revision(d["proposal_revision"], source["revision"])

    def _load(self, principal, identifier):
        row = self.db.execute("""SELECT body,revision,status,updated FROM memory_dialogs
            WHERE principal=? AND id=?""", (principal, _identifier(identifier))).fetchone()
        _available(row)
        d = dict(json.loads(row[0]), revision=row[1], status=row[2], updated=row[3])
        self._validate(d)
        return d

    def _save(self, d, *, advance=True):
        if advance:
            d.update(revision=d["revision"] + 1, updated=time.time())
        self.db.execute("""INSERT INTO memory_dialogs VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,status=excluded.status,
            updated=excluded.updated,body=excluded.body""",
            (d["id"], d["principal"], d["chat"], d["generation"], d["project"], d["epoch"], d["linked"],
             d["revision"], d["status"], d["updated"], json.dumps(d, ensure_ascii=False)))

    @staticmethod
    def _public(d):
        result = {k: d[k] for k in ("id", "title", "conversation", "project", "project_name", "mode", "status",
                                     "revision", "updated", "changes", "error", "progress")}
        if "analysis" in d:
            result["analysis"] = d["analysis"]
        # A resposta do proxy é limitada. A sessão conserva o histórico completo no Gateway.
        size = 0
        messages = []
        for message in reversed(d["messages"]):
            size += len(message["text"].encode("utf-8"))
            if messages and size > 512000:
                break
            messages.append(message)
        result.update(messages=messages[::-1], earlier_messages=len(d["messages"]) - len(messages))
        result.update(can_undo=bool(d.get("undo")) and not d["changes"] and d["status"] == "ready",
                      rules=d.get("result", {}).get("rules", []))
        return result

    def _settings(self, principal):
        row = self.db.execute("SELECT model,revision FROM memory_dialog_settings WHERE principal=?", (principal,)).fetchone()
        grant = self.db.execute("SELECT telegram_owner,project FROM memory_dialog_grants WHERE principal=?",
                                (principal,)).fetchone()
        return {"model": row[0] if row else "", "revision": row[1] if row else 0,
                "telegram_owner": grant[0] if grant else "", "telegram_project": grant[1] if grant else ""}

    def _grant_owner(self, owner, project):
        grant = self.db.execute("""SELECT principal FROM memory_dialog_grants
            WHERE telegram_owner=? AND project=?""", (owner, project)).fetchone()
        _available(grant)
        return grant[0][4:]

    def _configure(self, principal, owner, fields):
        model = fields.get("model")
        _require(isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9._/-]{0,100}", model))
        settings = self._settings(principal)
        _revision(fields.get("revision"), settings["revision"])
        if "telegram_owner" in fields or "telegram_project" in fields:
            recipient, project = fields.get("telegram_owner"), fields.get("telegram_project")
            _require(isinstance(recipient, str) and isinstance(project, str) and bool(recipient) == bool(project),
                     "Escolha o projeto e o proprietário do Telegram.")
            if recipient:
                _require(re.fullmatch(r"[1-9][0-9]{0,18}", recipient) and int(recipient) in self.gateway.contacts.owners(),
                         "Informe um proprietário do Telegram cadastrado na instância.")
                self._project(owner, _identifier(project))
            if (settings["telegram_owner"], settings["telegram_project"]) != (recipient, project):
                self.db.execute("DELETE FROM memory_dialog_grants WHERE principal=?", (principal,))
                self.db.execute("DELETE FROM memory_dialogs WHERE project=? AND principal LIKE 'telegram:%' AND project<>''",
                                (settings["telegram_project"],))
                if recipient:
                    self.db.execute("INSERT INTO memory_dialog_grants VALUES (?,?,?)", (principal, recipient, project))
        self.db.execute("INSERT OR REPLACE INTO memory_dialog_settings VALUES (?,?,?)",
                        (principal, model, fields["revision"] + 1))
        return self._settings(principal)

    def _list(self, owner, principal, fields, telegram):
        project, conversation = fields.get("project"), fields.get("conversation")
        _require(not (project and conversation))
        if project:
            _require(not telegram)
            self._project(owner, _identifier(project))
        if conversation:
            _require(not telegram)
            _available(self.learning._visible("web:" + _identifier(conversation), owner))
        if telegram:
            _available(int(owner) in self.gateway.contacts.owners())
            projects = [{"id": p, "name": name} for p, name in self.db.execute("""SELECT p.id,p.name
                FROM web_projects p JOIN memory_dialog_grants g ON g.project=p.id AND g.principal='web:'||p.owner
                WHERE g.telegram_owner=? ORDER BY p.name""", (owner,))]
        else:
            projects = [{"id": p, "name": name} for p, name in self.db.execute(
                "SELECT id,name FROM web_projects WHERE owner=? ORDER BY name", (owner,))]
        cutoff = time.time() - RETENTION
        sessions = []
        for (identifier,) in self.db.execute("""SELECT id FROM memory_dialogs WHERE principal=? AND updated>=?
                AND (? IS NULL OR chat=?) AND (? IS NULL OR project=?) ORDER BY updated DESC""",
                (principal, cutoff, conversation, "web:" + (conversation or ""), project, project)):
            try:
                d = self._load(principal, identifier)
            except DialogError:
                continue
            sessions.append({k: d[k] for k in ("id", "title", "updated", "status", "conversation", "project", "revision")})
        metrics = dict.fromkeys(("runs", "failures", "approved", "rejected", "average_ms"), 0)
        for event, count, average in self.db.execute("""SELECT event,COUNT(*),AVG(duration_ms)
                FROM memory_dialog_events WHERE principal=? AND at>=? GROUP BY event""", (principal, cutoff)):
            metrics[event] = count
            if event == "runs":
                metrics["average_ms"] = round(average)
        metrics["sessions"] = len(sessions)
        return {"sessions": sessions, "projects": projects, "metrics": metrics,
                "settings": self._settings(principal), "enabled": bool(self.queue.epoch())}

    def _proposal(self, owner, identifier):
        row = self.db.execute("""SELECT chat,generation,project,revision,body FROM learning_proposals
            WHERE id=? AND status='pending' AND epoch=?""", (_identifier(identifier), self.queue.epoch())).fetchone()
        _available(row and self.learning._visible(row[0], owner))
        link = self.queue.binding(row[0])
        _available(link["generation"] == row[1] and link["project"] == row[2]
                   and self.queue.effective(row[0], row[2])["mode"] in ("auto", "manual"))
        return {"chat": row[0], "project": row[2], "revision": row[3], "body": json.loads(row[4])}

    def _import(self, d, fields, source):
        item = source["body"]
        _revision(fields.get("proposal_revision"), source["revision"])
        _require(not item["auto"], "A sugestão já está sendo aplicada.")
        d.update(proposal=fields["proposal"], proposal_revision=source["revision"], evidence=item["quote"])
        if fields.get("edit") is not None:
            edit = fields["edit"]
            _require(isinstance(edit, dict) and edit.keys() == {"applies_when", "instruction", "keywords"}
                     and item["action"] in ("create", "revise"))
            item.update(edit)
        change = item
        if item["action"] == "merge":
            change = dict(item, target=item["keeper"], sources=[item["target"]])
        changes = assistant_changes.preview(self.root, d["project"], [change])
        if item["target"]:
            actual = {changes[0]["target"]: changes[0]["revision"], **changes[0]["source_revisions"]}
            if actual.get(item["target"]) != item["revision"] or (item.get("keeper") and
                    actual.get(item["keeper"]) != item["keeper_revision"]):
                raise DialogError("A regra mudou. Revise a memória atual.", "stale_revision", 409)
        d.update(changes=changes, status="proposed")
        _message(d, "assistant", "Sugestão para revisão. " + item["reason"])

    def _open(self, principal, owner, fields, telegram_chat):
        mode = fields.get("mode", "chat")
        _require(isinstance(mode, str) and mode in MODES)
        conversation = fields.get("conversation") or ""
        project = fields.get("project") or ""
        _require(not telegram_chat or not conversation)
        source = self._proposal(owner, fields["proposal"]) if fields.get("proposal") else None
        chat = telegram_chat or ("web:" + _identifier(conversation) if conversation else "")
        if source:
            _available(not chat or source["chat"] == chat)
            chat = source["chat"]
            conversation = chat[4:] if chat.startswith("web:") else ""
        binding = self.queue.binding(chat) if chat else None
        if chat:
            _available(binding and (telegram_chat or self.learning._visible(chat, owner)))
            if not telegram_chat:
                _available(not project or binding["project"] == project)
                project = binding["project"]
        if project:
            _identifier(project)
        selected = fields.get("message_ids", [])
        context = fields.get("context_text")
        _require(isinstance(selected, list) and (not context or telegram_chat))
        analysis = fields.get("analysis")
        if analysis is not None:
            _require(isinstance(analysis, str) and analysis in ANALYSES and bool(selected) == (analysis == "selection"))
            mode = "teach"
        if selected or analysis:
            _require(conversation and not telegram_chat and not source and not fields.get("rule"))
            selected = list(dict.fromkeys(_identifier(identifier) for identifier in selected))
        d = dict(id=secrets.token_urlsafe(18), principal=principal, owner=owner, chat=chat, project=project,
                 generation=binding["generation"] if binding else None, epoch=self.queue.epoch(), updated=time.time(),
                 conversation=conversation, title=MODES[mode], mode=mode, revision=0, status="ready",
                 error="", messages=[], changes=[], context=[], progress=None, linked=bool(selected or analysis or source or context))
        self._validate(d)
        if selected or analysis:
            history = ConversationContext(self.queue, chat, owner)
            try:
                snapshot = history.select(analysis or "selection", selected)
            except ValueError as exc:
                raise DialogError("Uma mensagem está indisponível. Atualize a seleção.", "selection_expired", 409) from exc
            if not snapshot:
                message = ("Não há mensagens novas desde a última análise." if analysis == "since"
                           else "Não há mensagens concluídas disponíveis para análise nesta conversa.")
                raise DialogError(message, "no_messages", 409)
            d["message_ids"], d["analysis"] = snapshot
        elif context:
            d["context"] = [{"role": "context", "text": _safe(context)}]
        if source:
            self._import(d, fields, source)
        if fields.get("rule"):
            from .assistant_model import read_rule

            rule = read_rule(self.root, project, _identifier(fields["rule"]))
            d["rule"] = rule["id"]
            d["title"] = rule["applies_when"][:85]
            _message(d, "assistant", rule["applies_when"] + "\n" + rule["instruction"])
        if analysis:
            self._enqueue(d, fields.get("text", ANALYZE), fields.get("voice", False))
            d["title"] = ANALYSES[analysis]
        elif fields.get("text") or (mode == "review" and not d["messages"]):
            text = fields.get("text") or "Revise as memórias deste escopo e identifique conflitos e duplicidades."
            self._enqueue(d, text, fields.get("voice", False))
        elif not d["messages"]:
            _message(d, "assistant", "O que deseja aprender com o trecho selecionado?" if d["context"] or selected else
                     {"teach": "O que deseja que eu lembre nas próximas solicitações?",
                      "search": "Que orientação você quer consultar?",
                      "simulate": "Descreva a situação em que deseja testar as memórias."}.get(
                          mode, "O que você deseja consultar, ensinar ou corrigir?"))
        return d

    def _operator_text(self, d, text):
        from .assistant_model import read_rule

        _require(isinstance(text, str) and 0 < len(text.strip()) <= 12000)
        ids = set(RULE_ID.findall(text))
        _require(len(ids) <= 24)
        for identifier in ids:
            read_rule(self.root, d["project"], identifier)
        if d["principal"].startswith("web:"):
            return redact_context(text.strip())
        return _safe(text, known=ids)

    def _enqueue(self, d, text, voice):
        if not getattr(self.gateway.settings, "app_server_enabled", True):
            raise DialogError("Ative o App Server do Codex para conversar com a memória.", "assistant_offline", 503)
        text = self._operator_text(d, text)
        d["references"] = list(dict.fromkeys(RULE_ID.findall(text) + d.get("references", [])))
        if not any(m["role"] == "user" for m in d["messages"]):
            d["title"] = text[:85]
        _message(d, "user", text)
        d.update(status="queued", error="", progress=None, voice=voice)

    def _event(self, principal, event, duration=None):
        self.db.execute("INSERT INTO memory_dialog_events VALUES (?,?,?,?)",
                        (principal, event, time.time(), duration))

    def _decide(self, d, action):
        undo = action == "undo"
        if undo:
            _require(d.get("undo") and d["status"] == "ready" and not d["changes"], "Não há alteração para desfazer.")
        else:
            _require(d["status"] == "proposed" and d["changes"], "Confira primeiro uma proposta válida.")
        receipt = f"dialog:{d['id']}:{d['revision']}:{action}"
        applied = action != "reject"
        if applied:
            with McpReconciliation(self.root).configuration_update():
                self._validate(d)
                if undo:
                    result = assistant_changes.undo(self.root, d["project"], receipt, d["result"])
                else:
                    result = assistant_changes.apply(self.root, d["project"], d["changes"], receipt, d["evidence"])
            d.update(undo=not undo, result=result)
            summary = ", ".join(f"{r['id']} · v{r['version']}" for r in result["rules"])
            _message(d, "assistant", ("Alteração desfeita. " if undo else "Alteração salva. ") + summary)
        else:
            _message(d, "assistant", "Proposta descartada.")
        if d.get("proposal"):
            self.db.execute("""UPDATE learning_proposals SET status=?,body=NULL,decided=?,rule_id=?,
                revision=revision+1 WHERE id=? AND revision=? AND status='pending'""",
                ("approved" if applied else "rejected", time.time(), result["rules"][0]["id"] if applied else None,
                 d.pop("proposal"), d.pop("proposal_revision")))
        self._event(d["principal"], "approved" if applied else "rejected")
        d.update(changes=[], error="", status="ready", progress=None)

    def _change(self, d, action, fields):
        _revision(fields.get("revision"), d["revision"])
        if action == "cancel":
            _require(d["status"] in BUSY, "Não há uma análise em andamento.")
            d.update(status="cancelled", error="", progress=None)
            if self.active_dialog == d["id"]:
                self.cancelled.set()
            return
        if d["status"] in BUSY:
            raise DialogError("Aguarde ou cancele a análise atual.", "dialog_busy", 409)
        if action == "retry":
            _require(d["status"] in ("failed", "cancelled"))
            d.update(status="queued", error="", progress=None)
            return
        if action == "send":
            text = fields.get("text")
            _require(isinstance(text, str) and len(text) <= 12000)
            normalized = " ".join(text.split())
            decision = next((verb for verb, pattern in (("approve", CONFIRM), ("reject", REJECT), ("undo", UNDO))
                             if pattern.fullmatch(normalized)), None)
            if decision:
                _require(not fields.get("voice"), "Confirme a proposta por escrito ou pelo botão.")
                if decision != "undo":
                    _require(d["status"] == "proposed" and len(d["changes"]) == 1,
                             "Indique qual proposta manter ou use o botão para decidir sobre o conjunto.")
                _message(d, "user", text)
                action = decision
            else:
                self._enqueue(d, text, fields.get("voice", False))
                return
        _require(action in ("approve", "reject", "undo") and not fields.get("voice"))
        self._decide(d, action)

    def control(self, owner, fields, *, telegram_chat=None, telegram_topic=""):
        """O canal autenticado estabelece a identidade. Entradas do modelo não chamam este método."""
        _require(isinstance(fields, dict) and isinstance(fields.get("action"), str))
        _require(isinstance(owner, str) and owner and type(fields.get("voice", False)) is bool)
        action = fields["action"]
        principal = _principal(owner, telegram_chat, telegram_topic)
        if telegram_chat:
            _available(int(owner) in self.gateway.contacts.owners())
            if action == "pending":
                with self.learning.lock:
                    link = self.queue.binding(telegram_chat)
                    _available(link and self.queue.effective(telegram_chat, "")["mode"] in ("auto", "manual"))
                    return self.learning.pending(owner, fields.get("offset", 0), telegram_chat)
        if action in ("list", "get"):
            with self.learning.lock:
                if action == "list":
                    return self._list(owner, principal, fields, telegram_chat)
                return self._public(self._load(principal, fields.get("id")))
        client = fields.get("client_id")
        _require(isinstance(client, str) and 8 <= len(client) <= 100)
        signature = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        with self.learning._write():
            prior = self.db.execute("""SELECT signature,dialog FROM memory_dialog_requests
                WHERE principal=? AND client=?""", (principal, client)).fetchone()
            if prior:
                _require(signature == prior[0], "O identificador já pertence a outro pedido.")
                if action == "delete":
                    return {"deleted": True}
                if action == "configure":
                    return self._settings(principal)
                return self._public(self._load(principal, prior[1]))
            if action == "configure":
                _require(not telegram_chat)
                identifier, response = "", self._configure(principal, owner, fields)
            else:
                try:
                    if action == "open":
                        d = self._open(principal, owner, fields, telegram_chat)
                    else:
                        d = self._load(principal, fields.get("id"))
                        if action != "delete":
                            self._change(d, action, fields)
                except (DialogError, MemoryStoreError):
                    raise
                except ValueError as exc:
                    raise DialogError(str(exc)) from exc
                identifier = d["id"]
                if action == "delete":
                    _revision(fields.get("revision"), d["revision"])
                    self.db.execute("DELETE FROM memory_dialogs WHERE id=?", (identifier,))
                    if self.active_dialog == identifier:
                        self.cancelled.set()
                    response = {"deleted": True}
                else:
                    self._save(d)
                    response = self._public(d)
                    if d["status"] == "queued":
                        self.wake.set()
            self.db.execute("INSERT INTO memory_dialog_requests VALUES (?,?,?,?,?)",
                            (principal, client, signature, identifier, time.time()))
            return response

    def process(self):
        """Executa um pedido fora do mutex. A revisão impede que uma resposta tardia reverta um cancelamento."""
        from .assistant_model import discuss

        with self.learning._write():
            row = self.db.execute("""SELECT principal,id FROM memory_dialogs
                WHERE status='queued' ORDER BY updated LIMIT 1""").fetchone()
            if not row:
                return False
            try:
                d = self._load(*row)
            except DialogError:
                self.db.execute("DELETE FROM memory_dialogs WHERE id=?", (row[1],))
                return True
            model = self._settings(row[0])["model"]
            d["status"] = "processing"
            self.active_dialog = d["id"]
            self.cancelled.clear()
            self._save(d, advance=False)

        def current(progress=None):
            if self.gateway.stop_event.is_set():
                return False
            try:
                active = self._load(*row)
            except DialogError:
                return False
            if active["revision"] != d["revision"] or active["status"] != "processing":
                return False
            if progress:
                active["progress"] = d["progress"] = progress
                if "analysis" in d:
                    active["analysis"] = d["analysis"]
                self._save(active, advance=False)
            return True

        def running(progress=None):
            with self.learning._write():
                return current(progress)

        started = time.monotonic()
        error = ""
        try:
            if d.get("message_ids") and not d.get("context_summary"):
                with self.learning.lock:
                    if not current():
                        return True
                    try:
                        history = ConversationContext(self.queue, d["chat"], d["owner"])
                        d["context"] = history.read(d["message_ids"])
                    except ValueError:
                        error = "O trecho selecionado mudou ou não está mais disponível. Faça uma nova seleção."
                masked = 0
                for message in d["context"]:
                    clean = redact_context(message["text"])
                    masked += clean != message["text"]
                    message["text"] = clean
                d["analysis"]["redacted"] = masked
            if not error:
                reply, changes = discuss(self.gateway, d, model, running)
        except MemoryStoreError as exc:
            error = str(exc)
        except Exception:
            error = "Não foi possível concluir a análise. Confira o modelo e o acesso ao Codex e tente novamente."
            if not self.cancelled.is_set() and not self.gateway.stop_event.is_set():
                self.gateway._diagnostic("memory.failed", reason="dialog_processing")
        finally:
            if d.get("message_ids"):
                d["context"] = []
            self.active_dialog = None
        with self.learning._write():
            if not current():
                if not self.gateway.stop_event.is_set():
                    self.db.execute("DELETE FROM memory_dialogs WHERE id=? AND revision=? AND status='processing'",
                                    (d["id"], d["revision"]))
                return True
            self._event(row[0], "runs", round((time.monotonic() - started) * 1000))
            if error:
                self._event(row[0], "failures")
                d.update(status="failed", error=error)
            else:
                analysis = d.get("analysis")
                if analysis and analysis["kind"] in ("full", "since") and not d.get("analysis_done"):
                    ConversationContext(self.queue, d["chat"], d["owner"]).complete(analysis["through"])
                    d["analysis_done"] = True
                if changes and changes != d["changes"]:
                    evidence = RULE_ID.sub("memória", d["messages"][-1]["text"])
                    if analysis and evidence == ANALYZE:
                        evidence = f"{ANALYSES[analysis['kind']]} · {analysis['total']} mensagens."
                    d["evidence"] = evidence[:500] if safe_text(evidence) else "Orientação revisada no diálogo de memória."
                _message(d, "assistant", reply)
                d.update(status="proposed" if changes else "ready", changes=changes)
            self._save(d)
        return True
