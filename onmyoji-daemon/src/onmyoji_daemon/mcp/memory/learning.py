"""Supervisor de aprendizado. O modelo produz sugestões e somente o serviço as publica."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import sqlite3
import threading
import time

from ..configuration import McpConfiguration
from ..reconciliation import McpReconciliation
from . import learning_metrics
from .consolidation import consolidate
from .extractor import INSTRUCTIONS, candidates, equivalent, extract, safe_text, validate_changes
from .learning_queue import SUSPENDED, records
from .store import MemoryStore, MemoryStoreError, normalize_text


class Learning:
    def __init__(self, gateway):
        self.gateway = gateway
        self.root = gateway.settings.root
        self.queue = gateway.store.learning
        self.queue.configuration = McpConfiguration(self.root)
        self.db = self.queue.db
        self.lock = gateway.store.lock
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self._run, name="memory-learning-worker", daemon=True)
        from .assistant_sessions import MemoryAssistant

        self.assistant = MemoryAssistant(self)

    @contextmanager
    def _write(self):
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            yield

    def _run(self):
        daily_check = index_check = 0
        while not self.gateway.stop_event.is_set():
            if time.monotonic() >= daily_check:
                daily_check = time.monotonic() + 300
                try:
                    consolidate(self)
                except Exception:
                    self.gateway._diagnostic("learning.failed", reason="consolidation_unavailable")
            if time.monotonic() >= index_check:
                index_check = time.monotonic() + 60
                try:
                    settings = self.queue.configuration.memory()
                    if settings.get("enabled") is True and settings.get("hybrid") is True:
                        from .vectors import refresh

                        refresh(MemoryStore(self.root, project=None))
                except Exception:
                    self.gateway._diagnostic("memory.failed", reason="vectors_unavailable")
            try:
                self.auto_apply()
                with self.gateway.reserve_web_title() as reserved:
                    if reserved and self.process():
                        continue
            except Exception:
                self.gateway._diagnostic("learning.failed", reason="worker_unavailable")
            self.wake.wait(15)
            self.wake.clear()

    def process(self):
        with self._write():
            job = self.queue.claim(time.time())
        if not job:
            return False
        start = time.monotonic()
        tokens = 0
        try:
            with self._write():
                turns = self.queue.read(job)
            rules = candidates(MemoryStore(self.root, project=job["project"]), turns)
            payload = {"project": bool(job["project"]), "turns": [
                dict(t, source=i) for i, t in enumerate(turns, 1)],
                "rules": [dict(r["instruction"], scope="project" if r["details"]["scope"] else "global")
                          for r in rules.values()]}
            with self.lock:
                if not self.queue.valid(job) or self.gateway.stop_event.is_set():
                    return False
            result = extract(self.gateway, payload) if turns else {"changes": []}
            if turns:
                tokens = (len(json.dumps([payload, result], ensure_ascii=False)) + len(INSTRUCTIONS) + 3) // 4
            selected = validate_changes(result, turns, rules, job["project"])
            with self._write():
                if self.gateway.stop_event.is_set() or not self.queue.valid(job):
                    return False
                selected = self._exclude_saved(selected)
                enforced = self.db.execute("SELECT MAX(requested) FROM learning_inputs WHERE lease=?",
                                           (job["lease"],)).fetchone()[0]
                for i, item in enumerate(selected):
                    key = hashlib.sha256(f"{job['batch']}:{i}".encode()).hexdigest()
                    item["auto"] = bool(item["auto"] and not job["manual"] and not job["review"] and not enforced)
                    self.db.execute("""INSERT OR IGNORE INTO learning_proposals
                        (id,chat,generation,project,epoch,batch,body,status,created)
                        VALUES (?,?,?,?,?,?,?,'pending',?)""",
                        (key, job["chat"], job["generation"], job["project"], job["epoch"],
                         job["batch"], json.dumps(item, ensure_ascii=False), time.time()))
                self.queue.finish(job, "completed", len(selected), int((time.monotonic() - start) * 1000), tokens)
        except Exception:
            with self._write():
                self.queue.finish(job, "failed", 0, int((time.monotonic() - start) * 1000), tokens)
            self.gateway._diagnostic("learning.failed", reason="extraction_unavailable")
        return True

    def _exclude_saved(self, selected):
        """Uma orientação pode ter sido ensinada em paralelo, depois da busca do extrator."""
        if not any(change["action"] == "create" for change in selected):
            return selected
        with MemoryStore(self.root, project=None).transaction() as db:
            result = []
            for change in selected:
                if change["action"] == "create":
                    saved = db.execute("""SELECT instruction FROM instructions WHERE active=1 AND scope=?
                        AND applies_when_normalized=?""",
                        (change["scope"], normalize_text(change["applies_when"]))).fetchone()
                    if saved and normalize_text(saved[0]) == normalize_text(change["instruction"]):
                        continue
                result.append(change)
            return result

    def _apply(self, proposal, item, *, automatic=False):
        """Recibo transacional permite recuperar uma queda entre as duas bases."""
        store = MemoryStore(self.root, project=None)
        with store.transaction(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS learning_receipts (
                proposal TEXT PRIMARY KEY, instruction TEXT NOT NULL)""")
            previous = db.execute("SELECT instruction FROM learning_receipts WHERE proposal=?", (proposal["id"],)).fetchone()
            if previous:
                return previous[0]
            if item["action"] != "create":
                expected = store.inspect(item["target"], db=db)
                if expected["revision"] != item["revision"] or not expected["details"]["active"]:
                    raise MemoryStoreError("A instrução foi alterada. Reavalie a sugestão.", code="stale_revision")
                if expected["details"]["scope"] != item["scope"]:
                    raise ValueError("invalid_scope")
            if item["scope"] not in ("", proposal["project"]):
                raise ValueError("invalid_scope")
            if not all(safe_text(t) for t in (item["applies_when"], item["instruction"], *item["keywords"])):
                raise ValueError("invalid_request")
            if automatic:
                if item["action"] != "create" or not item["auto"] or not item["scope"]:
                    return None
                for scope, condition, text in db.execute(
                        "SELECT scope,applies_when,instruction FROM instructions WHERE scope IN ('',?)", (item["scope"],)):
                    if (equivalent(condition, item["applies_when"]) or equivalent(text, item["instruction"])
                            or normalize_text(condition) == normalize_text(item["applies_when"])):
                        return None
            options = {"origin": "automatic" if automatic else "review", "evidence": item["quote"], "db": db}
            fields = (item["applies_when"], item["instruction"], item["keywords"])
            if item["action"] == "create":
                saved = store.learn(*fields, scope=item["scope"], **options)
            elif item["action"] == "revise":
                saved = store.revise(item["target"], *fields, expected_revision=item["revision"], **options)
            elif item["action"] == "merge":
                keeper = store.inspect(item["keeper"], db=db)
                if (keeper["revision"] != item["keeper_revision"] or not keeper["details"]["active"]
                        or keeper["details"]["scope"] != item["scope"] or item["target"] == item["keeper"]):
                    raise MemoryStoreError("A outra instrução mudou. Confira as duas versões.", code="stale_revision")
                options.update(origin="consolidation", evidence="União de regras equivalentes aprovada pelo operador.")
                saved = store.revise(item["keeper"], *fields, expected_revision=item["keeper_revision"], **options)
                store.revoke(item["target"], expected_revision=item["revision"], **options)
            elif item["action"] == "revoke":
                saved = store.revoke(item["target"], expected_revision=item["revision"], **options)
            else:
                raise ValueError("invalid_request")
            identifier = saved["instruction"]["id"]
            db.execute("INSERT INTO learning_receipts VALUES (?,?)", (proposal["id"], identifier))
            return identifier

    def _visible(self, chat, owner):
        info = self.queue.binding(chat)
        return info and (info["owner"] == owner or (info["owner"] is None and not chat.startswith("web:")))

    def decide(self, owner, identifier, revision, decision, *, edit=None, automatic=False):
        with self._write():
            rows = records(self.db.execute("SELECT * FROM learning_proposals WHERE id=? AND status='pending'", (identifier,)))
            if not rows:
                raise ValueError("not_found")
            change = rows[0]
            chat = change["chat"]
            link = self.queue.binding(chat)
            if (not link or link["generation"] != change["generation"] or link["project"] != change["project"]
                    or not automatic and not self._visible(chat, owner)):
                raise ValueError("not_found")
            policy = self.queue.effective(chat, change["project"])
            if self.queue.epoch() != change["epoch"] or policy["mode"] in SUSPENDED:
                raise ValueError("learning_disabled")
            if type(revision) is not int or revision != change["revision"]:
                raise ValueError("revision_conflict")
            item = json.loads(change["body"])
            rule = None
            if decision == "approve":
                if automatic and (policy["mode"] != "auto" or policy["review"] or not item["auto"]):
                    return False
                if edit is not None:
                    if (not isinstance(edit, dict) or edit.keys() != {"applies_when", "instruction", "keywords"}
                            or item["action"] not in ("create", "revise") or automatic):
                        raise ValueError("invalid_request")
                    item["applies_when"], item["instruction"], item["keywords"] = MemoryStore.fields(**edit)
                with McpReconciliation(self.root).configuration_update():
                    if self.queue.epoch() != change["epoch"]:
                        raise ValueError("learning_disabled")
                    rule = self._apply(change, item, automatic=automatic)
                if not rule:
                    return False
            elif decision != "reject" or automatic:
                raise ValueError("invalid_request")
            self.db.execute("""UPDATE learning_proposals SET status=?,body=NULL,decided=?,rule_id=?,revision=revision+1
                WHERE id=?""", ("automatic" if automatic else "approved" if rule else "rejected", time.time(), rule, identifier))
            return True

    def auto_apply(self):
        with self.lock:
            rows = self.db.execute("""SELECT id,revision FROM learning_proposals
                WHERE status='pending' AND json_extract(body,'$.auto')=1 ORDER BY created LIMIT 20""").fetchall()
        for identifier, revision in rows:
            if self.gateway.stop_event.is_set():
                return
            try:
                if self.decide(None, identifier, revision, "approve", automatic=True):
                    continue
            except (MemoryStoreError, ValueError, sqlite3.Error, OSError):
                pass
            with self._write():
                self.db.execute("""UPDATE learning_proposals SET body=json_set(body,'$.auto',json('false'))
                    WHERE id=? AND status='pending' AND revision=?""", (identifier, revision))

    def pending(self, owner, offset, chat=None):
        if type(offset) is not int or not 0 <= offset <= 2**31:
            raise ValueError("invalid_request")
        epoch = self.queue.epoch()
        if not epoch:
            return {"items": [], "total": 0}
        rows = records(self.db.execute("""SELECT p.id,p.revision,p.body,p.created,p.project,w.title,
                COALESCE(g.name,'') AS project_name,COUNT(*) OVER() AS total
            FROM learning_proposals p JOIN conversations c ON c.chat_id=p.chat AND c.generation=p.generation
            LEFT JOIN web_conversations w ON w.gateway_id=p.chat
            LEFT JOIN web_projects g ON g.id=p.project AND g.owner=w.owner
            WHERE p.status='pending' AND p.epoch=? AND (w.owner=? OR p.chat NOT LIKE 'web:%')
            AND (? IS NULL OR p.chat=?)
            ORDER BY p.created,p.id LIMIT 20 OFFSET ?""", (epoch, owner, chat, chat, offset)))
        store = MemoryStore(self.root, project=None)
        for row in rows:
            body = json.loads(row.pop("body"))
            row["title"] = row["title"] or "Telegram privado"
            row["change"] = body
            row["current"] = None
            if body["target"]:
                try:
                    current = store.inspect(body["target"])
                except MemoryStoreError:
                    row["stale"] = True
                else:
                    row["current"] = current["instruction"]
                    row["stale"] = current["revision"] != body["revision"]
            if body["action"] == "merge":
                try:
                    kept = store.inspect(body["keeper"])
                except MemoryStoreError:
                    row["stale"] = True
                else:
                    row["keeper"] = kept["instruction"]
                    row["stale"] = row.get("stale") or kept["revision"] != body["keeper_revision"]
        return {"items": rows, "total": rows[0]["total"] if rows else 0}

    def control(self, owner, fields):
        """Operações locais autenticadas pelo portal, separadas do protocolo do agente."""
        action = fields.get("action")
        conversation, project = fields.get("conversation"), fields.get("project")
        if conversation is not None and project is not None:
            raise ValueError("invalid_request")
        if action in ("approve", "reject"):
            if project is not None or conversation is not None or not isinstance(fields.get("id"), str):
                raise ValueError("invalid_request")
            self.decide(owner, fields["id"], fields.get("revision"), action, edit=fields.get("edit"))
            return {"saved": True}
        reading = action in ("options", "draft", "settings", "pending", "metrics", "messages")
        with self.lock if reading else self._write():
            if conversation is not None:
                if not isinstance(conversation, str) or not conversation:
                    raise ValueError("invalid_request")
                chat = "web:" + conversation
                if not self._visible(chat, owner):
                    raise ValueError("not_found")
                if action == "pending":
                    return self.pending(owner, fields.get("offset", 0), chat)
                if action == "messages":
                    from .conversation_context import ConversationContext

                    return ConversationContext(self.queue, chat, owner).page(fields.get("before"))
                if action == "save":
                    self.queue.update("chat:" + chat, {"mode": fields.get("mode")}, fields.get("revision"))
                elif action == "analyze":
                    self.queue.request(chat, fields.get("selected", []))
                elif action != "options":
                    raise ValueError("invalid_request")
                if not reading:
                    self.wake.set()
                options = self.queue.options(chat)
                if options["enabled"] and options["mode"] not in SUSPENDED:
                    from .assistant_sessions import RETENTION
                    from .conversation_context import ConversationContext

                    options["analysis"] = ConversationContext(self.queue, chat, owner).stats(time.time() - RETENTION)
                return options
            if project is not None and (not isinstance(project, str) or not self.db.execute(
                    "SELECT 1 FROM web_projects WHERE id=? AND owner=?", (project, owner)).fetchone()):
                raise ValueError("not_found")
            if action == "draft":
                return {**self.queue.effective("", project), "enabled": bool(self.queue.epoch()), "history": []}
            if action == "pending":
                return self.pending(owner, fields.get("offset", 0))
            if action == "metrics":
                return learning_metrics.report(self, owner)
            if action == "retry":
                return learning_metrics.retry(self, owner, fields.get("batch"))
            key = "project:" + project if project else "*"
            if action == "save":
                self.queue.update(key, fields.get("settings"), fields.get("revision"))
                self.wake.set()
            elif action != "settings":
                raise ValueError("invalid_request")
            projects = [{"id": p, "name": name, **self.queue.policy("project:" + p)} for p, name in self.db.execute(
                "SELECT id,name FROM web_projects WHERE owner=? ORDER BY name", (owner,))]
            return {"settings": self.queue.policy("*"), "enabled": bool(self.queue.epoch()), "projects": projects}
