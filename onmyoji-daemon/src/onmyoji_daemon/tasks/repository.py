"""Estado transacional das tarefas, independente do histórico do agendador."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
import sqlite3
import threading
from uuid import UUID, uuid4

from . import TasksError
from .calendar import civil_date, civil_time, following, instant, recurrence, zone


INBOX = "inbox"
ACTIVE = ("pending", "running", "uncertain")
DEFAULTS = {"description": "", "instructions": "", "acceptance": "", "requires_validation": False,
            "responsible": "user", "priority": 4, "folder": INBOX, "tags": [], "project": None,
            "date": None, "time": None, "recurrence": None}
IDENTIFIER = re.compile(r"[a-f0-9]{32}")
SCHEMA = """
CREATE TABLE folders(id TEXT PRIMARY KEY, parent TEXT REFERENCES folders(id), name TEXT NOT NULL,
    name_key TEXT NOT NULL, UNIQUE(parent, name_key));
INSERT INTO folders VALUES ('inbox',NULL,'Inbox','inbox');
CREATE TABLE tags(id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE);
CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1), timezone TEXT, default_time TEXT NOT NULL);
INSERT INTO settings VALUES (1,NULL,'06:00');
CREATE TABLE tasks(id TEXT PRIMARY KEY, owner TEXT NOT NULL, client_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL, revision INTEGER NOT NULL, cycle INTEGER NOT NULL,
    folder TEXT NOT NULL REFERENCES folders(id), body TEXT NOT NULL, closed_at TEXT,
    schedule_key TEXT, dispatch_at TEXT, UNIQUE(owner,client_id));
CREATE TABLE task_tags(task TEXT NOT NULL REFERENCES tasks(id), tag TEXT NOT NULL REFERENCES tags(id),
    PRIMARY KEY(task,tag));
CREATE TABLE attempts(id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id), cycle INTEGER NOT NULL,
    snapshot TEXT NOT NULL, token TEXT NOT NULL UNIQUE, state TEXT NOT NULL, started_at TEXT NOT NULL,
    conversation TEXT, result TEXT, reason TEXT, waiting_reason TEXT, proposed_summary TEXT);
CREATE INDEX attempts_task ON attempts(task, cycle, started_at);
CREATE UNIQUE INDEX attempts_conversation ON attempts(conversation) WHERE conversation IS NOT NULL;
CREATE UNIQUE INDEX attempts_active ON attempts(task) WHERE state IN ('pending','running','uncertain');
CREATE TABLE completions(id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id), cycle INTEGER NOT NULL,
    completed_at TEXT NOT NULL, summary TEXT NOT NULL, UNIQUE(task,cycle));
PRAGMA user_version=1;
"""


def identifier(value):
    if not isinstance(value, str) or IDENTIFIER.fullmatch(value) is None:
        raise TasksError("Identificador inválido.", "invalid_request")
    return value


def text(value, label, limit, *, required=False):
    if not isinstance(value, str) or "\0" in value or len(value.strip()) > limit or required and not value.strip():
        raise TasksError(f"Informe {label} com até {limit} caracteres.", "invalid_request")
    return value.strip()


def folder_parts(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise TasksError("Informe um caminho de pasta válido.", "invalid_folder")
    names = [text(name, "um nome de pasta", 100, required=True) for name in value]
    if any(name in {".", ".."} or "/" in name or "\\" in name for name in names):
        raise TasksError("Informe um caminho de pasta válido.", "invalid_folder")
    return names


class TaskRepository:
    """Persiste baixas por ciclo e a intenção de disparo na mesma transação."""

    def __init__(self, path, clock=None):
        if path.resolve() != path.absolute():
            raise ValueError("Caminho do banco de Tarefas inválido.")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            self.db.executescript("BEGIN IMMEDIATE;" + SCHEMA + "COMMIT;")
        elif version != 1:
            self.db.close()
            raise ValueError("Versão do banco de Tarefas incompatível.")

    def close(self):
        with self.lock:
            self.db.close()

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield

    def settings(self):
        row = self.db.execute("SELECT timezone,default_time FROM settings WHERE id=1").fetchone()
        return {"timezone": row["timezone"] or "UTC", "configured": row["timezone"] is not None,
                "default_time": row["default_time"]}

    def set_settings(self, fields):
        if not fields or fields.keys() - {"timezone", "default_time", "initialize"}:
            raise TasksError("Configuração inválida.", "invalid_request")
        with self.transaction():
            current = self.settings()
            if fields.get("initialize") is True and current["configured"]:
                return current
            timezone_name = fields.get("timezone", current["timezone"])
            default_time = fields.get("default_time", current["default_time"])
            zone(timezone_name)
            civil_time(default_time)
            self.db.execute("UPDATE settings SET timezone=?,default_time=? WHERE id=1", (timezone_name, default_time))
            settings = self.settings()
            for row in self.db.execute("SELECT * FROM tasks WHERE dispatch_at>?", (self.clock().isoformat(),)).fetchall():
                body = json.loads(row["body"])
                if timezone_name != current["timezone"] or not body["time"] and default_time != current["default_time"]:
                    self._set_dispatch(row["id"], body, settings, reject_missing=False)
            return settings

    def today(self):
        return self.clock().astimezone(zone(self.settings()["timezone"])).date()

    def folders(self):
        return [dict(row) for row in self.db.execute("SELECT id,parent,name FROM folders ORDER BY name_key,id")]

    def tags(self):
        return [dict(row) for row in self.db.execute("SELECT id,name FROM tags ORDER BY name_key,id")]

    def create_folder(self, name, parent=None):
        name = text(name, "um nome de pasta", 100, required=True)
        if "\\" in name or name.casefold() == "inbox" and parent is None:
            raise TasksError("Escolha outro nome para a pasta.", "invalid_folder")
        with self.transaction():
            if parent is not None and not self.db.execute("SELECT 1 FROM folders WHERE id=?", (parent,)).fetchone():
                raise TasksError("Pasta superior não encontrada.", "not_found")
            if self.db.execute("SELECT 1 FROM folders WHERE parent IS ? AND name_key=?", (parent, name.casefold())).fetchone():
                raise TasksError("Já existe uma pasta com esse nome.", "conflict")
            return self._insert_folder(name, parent)

    def _insert_folder(self, name, parent):
        item = {"id": uuid4().hex, "parent": parent, "name": name}
        self.db.execute("INSERT INTO folders VALUES (?,?,?,?)", (*item.values(), name.casefold()))
        return item

    def _ensure_folder_path(self, parts):
        parent = None
        for name in folder_parts(parts):
            row = self.db.execute("SELECT id FROM folders WHERE parent IS ? AND name_key=?",
                                  (parent, name.casefold())).fetchone()
            parent = row["id"] if row else self._insert_folder(name, parent)["id"]
        return parent

    def delete_folder(self, folder):
        if folder == INBOX:
            raise TasksError("A Inbox é protegida.", "protected_folder")
        identifier(folder)
        with self.transaction():
            if not self.db.execute("SELECT 1 FROM folders WHERE id=?", (folder,)).fetchone():
                raise TasksError("Pasta não encontrada.", "not_found")
            tree = """WITH RECURSIVE tree(id) AS (SELECT ? UNION ALL
                SELECT f.id FROM folders f JOIN tree t ON f.parent=t.id)"""
            self.db.execute(tree + " UPDATE tasks SET folder=?,revision=revision+1 WHERE folder IN tree", (folder, INBOX))
            self.db.execute(tree + " DELETE FROM folders WHERE id IN tree", (folder,))

    def create_tag(self, name):
        name = text(name, "um nome de tag", 100, required=True)
        with self.transaction():
            current = self.db.execute("SELECT id,name FROM tags WHERE name_key=?", (name.casefold(),)).fetchone()
            if current:
                return dict(current)
            item = {"id": uuid4().hex, "name": name}
            self.db.execute("INSERT INTO tags VALUES (?,?,?)", (*item.values(), name.casefold()))
            return item

    def _row(self, owner, task):
        identifier(task)
        row = self.db.execute("SELECT * FROM tasks WHERE id=? AND owner=?", (task, owner)).fetchone()
        if row is None:
            raise TasksError("Tarefa não encontrada.", "not_found")
        return row

    def _attempt(self, task, cycle=None):
        return self.db.execute("""SELECT * FROM attempts WHERE task=? AND (? IS NULL OR cycle=?)
            ORDER BY started_at DESC,rowid DESC LIMIT 1""", (task, cycle, cycle)).fetchone()

    def _active(self, task):
        return self.db.execute("SELECT 1 FROM attempts WHERE task=? AND state IN ('pending','running','uncertain')",
                               (task,)).fetchone() is not None

    def _public(self, row, *, detail=False):
        item = json.loads(row["body"])
        item.update(id=row["id"], revision=row["revision"], folder=row["folder"], closed_at=row["closed_at"],
                    tags=[tag[0] for tag in self.db.execute("SELECT tag FROM task_tags WHERE task=? ORDER BY tag", (row["id"],))])
        attempt = self._attempt(row["id"], row["cycle"])
        waiting = attempt and attempt["state"] == "finished" and attempt["proposed_summary"]
        state = attempt["state"] if attempt else "scheduled" if row["dispatch_at"] else "open"
        if state == "finished" and (attempt["proposed_summary"] or attempt["waiting_reason"]):
            state = "waiting"
        if attempt and state in {"failed", "finished"} and row["dispatch_at"]:
            state = "scheduled"
        item.update(execution_state=state, validation_pending=bool(waiting),
                    can_run=not row["closed_at"] and item["responsible"] == "agent"
                    and not self._active(row["id"]) and (state == "failed" or state == "open"
                    and (not item["date"] or civil_date(item["date"]) <= self.today())))
        if detail:
            item["attempts"] = [dict(a) for a in self.db.execute(
                """SELECT id,CASE WHEN state='finished' AND (waiting_reason IS NOT NULL OR proposed_summary IS NOT NULL)
                   THEN 'waiting' ELSE state END AS state,started_at,conversation,result,
                   COALESCE(reason,waiting_reason) AS reason,proposed_summary FROM attempts
                   WHERE task=? ORDER BY started_at DESC,rowid DESC""", (row["id"],))]
            item["completions"] = [dict(c) for c in self.db.execute(
                "SELECT completed_at,summary FROM completions WHERE task=? ORDER BY cycle DESC", (row["id"],))]
        return item

    def get(self, owner, task):
        with self.lock:
            return self._public(self._row(owner, task), detail=True)

    def catalogue(self, owner):
        with self.lock:
            items = [self._public(row) for row in self.db.execute("SELECT * FROM tasks WHERE owner=?", (owner,))]
            for item in items:
                for key in ("description", "instructions", "acceptance"):
                    del item[key]
            return {"items": items, "folders": self.folders(), "tags": self.tags(), "settings": self.settings(),
                    "today": self.today().isoformat()}

    def _fields(self, fields, current):
        if fields.keys() - (DEFAULTS.keys() | {"title"}):
            raise TasksError("Campos de tarefa inválidos.", "invalid_request")
        item = {**DEFAULTS, **current, **fields}
        item["title"] = text(item.get("title"), "um título", 240, required=True)
        for key, label, limit in (("description", "uma descrição", 6000),
                                  ("instructions", "as instruções", 6000), ("acceptance", "as regras de aceite", 6000)):
            item[key] = text(item[key], label, limit)
        if (item["responsible"] not in ("user", "agent") or type(item["priority"]) is not int
                or item["priority"] not in range(1, 5) or type(item["requires_validation"]) is not bool):
            raise TasksError("Responsável, prioridade ou validação inválida.", "invalid_request")
        if item["project"] is not None and (not isinstance(item["project"], str)
                or re.fullmatch(r"[A-Za-z0-9_-]{16,64}", item["project"]) is None):
            raise TasksError("Projeto inválido.", "invalid_request")
        if not isinstance(item["folder"], str) or not self.db.execute("SELECT 1 FROM folders WHERE id=?", (item["folder"],)).fetchone():
            raise TasksError("Selecione uma pasta existente.", "not_found")
        if not isinstance(item["tags"], list) or len(item["tags"]) > 100:
            raise TasksError("Selecione tags válidas.", "invalid_request")
        for tag in item["tags"]:
            if not self.db.execute("SELECT 1 FROM tags WHERE id=?", (identifier(tag),)).fetchone():
                raise TasksError("Tag não encontrada.", "not_found")
        item["tags"] = sorted(set(item["tags"]))
        if item["date"] is not None:
            civil_date(item["date"])
        if item["time"] is not None:
            civil_time(item["time"])
        item["recurrence"] = recurrence(item["recurrence"])
        if item["date"] is None and (item["recurrence"] is not None or item["time"] is not None):
            raise TasksError("Informe a data ou remova a hora e a recorrência.", "invalid_date")
        return item

    def _store_tags(self, task, tags):
        self.db.execute("DELETE FROM task_tags WHERE task=?", (task,))
        self.db.executemany("INSERT INTO task_tags VALUES (?,?)", ((task, tag) for tag in tags))

    def _set_dispatch(self, task, body, settings=None, *, reject_missing=True):
        candidate = None
        if body["responsible"] == "agent" and body["date"]:
            current = settings or self.settings()
            candidate = instant(civil_date(body["date"]), civil_time(body["time"] or current["default_time"]),
                                zone(current["timezone"]))
            if candidate is None and reject_missing:
                raise TasksError("Esse horário não existe nessa data e fuso. Escolha outro horário.", "invalid_time")
        armed = candidate is not None and candidate > self.clock()
        self.db.execute("UPDATE tasks SET schedule_key=?,dispatch_at=? WHERE id=?",
                        (uuid4().hex if armed else None, candidate.isoformat() if armed else None, task))

    def create(self, owner, client_id, fields):
        identifier(client_id)
        fingerprint = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        with self.transaction():
            prior = self.db.execute("SELECT * FROM tasks WHERE owner=? AND client_id=?", (owner, client_id)).fetchone()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise TasksError("A solicitação já criou outra tarefa.", "conflict")
                return self._public(prior)
            if "folder_path" in fields:
                fields = dict(fields)
                fields["folder"] = self._ensure_folder_path(fields.pop("folder_path"))
            body = self._fields(fields, {})
            task = uuid4().hex
            folder, tags = body.pop("folder"), body.pop("tags")
            self.db.execute("""INSERT INTO tasks(id,owner,client_id,fingerprint,revision,cycle,folder,body)
                            VALUES (?,?,?,?,1,1,?,?)""", (task, owner, client_id, fingerprint, folder, json.dumps(body)))
            self._store_tags(task, tags)
            self._set_dispatch(task, body)
            return self._public(self._row(owner, task))

    def update(self, owner, task, revision, fields):
        with self.transaction():
            row = self._row(owner, task)
            if type(revision) is not int or row["revision"] != revision:
                raise TasksError("A tarefa mudou. Atualize antes de salvar.", "revision_conflict")
            current = json.loads(row["body"])
            tags = [tag[0] for tag in self.db.execute("SELECT tag FROM task_tags WHERE task=?", (task,))]
            body = self._fields(fields, {**current, "folder": row["folder"], "tags": tags})
            folder, tags = body.pop("folder"), body.pop("tags")
            changed_time = any(body[key] != current[key] for key in ("date", "time", "responsible"))
            self.db.execute("UPDATE tasks SET body=?,folder=?,revision=revision+1 WHERE id=?", (json.dumps(body), folder, task))
            self._store_tags(task, tags)
            if changed_time and not row["closed_at"]:
                latest = self._attempt(task, row["cycle"])
                if latest is None or latest["state"] == "failed":
                    self._set_dispatch(task, body)
            return self._public(self._row(owner, task), detail=True)

    def schedules(self):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT id,schedule_key,dispatch_at FROM tasks WHERE dispatch_at IS NOT NULL")]

    def pending(self):
        with self.lock:
            return [dict(row) for row in self.db.execute("""SELECT a.*,t.owner FROM attempts a JOIN tasks t ON t.id=a.task
                WHERE a.state IN ('pending','running','uncertain') OR (a.state='finished' AND t.closed_at IS NULL
                AND t.cycle=a.cycle AND (a.waiting_reason IS NOT NULL OR a.proposed_summary IS NOT NULL))
                ORDER BY a.started_at""")]

    def reserve(self, owner, task, key, *, scheduled=False):
        identifier(key)
        if UUID(key).version != 4:
            raise TasksError("Informe um identificador de execução UUIDv4.", "invalid_request")
        with self.transaction():
            prior = self.db.execute("SELECT a.task,t.owner FROM attempts a JOIN tasks t ON t.id=a.task WHERE a.id=?", (key,)).fetchone()
            if prior:
                if prior["task"] != task or not scheduled and prior["owner"] != owner:
                    raise TasksError("Identificador de execução em uso.", "conflict")
                return {"attempt_id": key}
            if scheduled:
                row = self.db.execute("SELECT * FROM tasks WHERE id=? AND schedule_key=?", (identifier(task), key)).fetchone()
                if row is None or row["dispatch_at"] > self.clock().isoformat():
                    return {"discarded": True}
            else:
                row = self._row(owner, task)
                if not self._public(row)["can_run"]:
                    raise TasksError("A tarefa não pode ser executada neste estado.", "execution_blocked")
            if self._active(task):
                raise TasksError("A tarefa tem uma execução pendente.", "execution_blocked")
            snapshot = json.loads(row["body"])
            self.db.execute("""INSERT INTO attempts(id,task,cycle,snapshot,token,state,started_at)
                VALUES (?,?,?,?,?,'pending',?)""", (key, task, row["cycle"], row["body"], secrets.token_urlsafe(32),
                                                        self.clock().isoformat()))
            self.db.execute("UPDATE tasks SET schedule_key=NULL,dispatch_at=NULL WHERE id=?", (task,))
            return {"attempt_id": key, "title": snapshot["title"]}

    def observe(self, attempt, state, *, conversation=None, result=None, reason=None):
        with self.transaction():
            self.db.execute("""UPDATE attempts SET state=?,conversation=COALESCE(?,conversation),
                result=COALESCE(?,result),reason=? WHERE id=? AND (state IN ('pending','running','uncertain')
                OR state='finished' AND (waiting_reason IS NOT NULL OR proposed_summary IS NOT NULL))""",
                (state, conversation, result, reason, attempt))

    def resolve(self, owner, task, attempt, outcome, reason):
        if outcome not in ("failed", "finished"):
            raise TasksError("Informe o resultado verificado.", "invalid_request")
        reason = text(reason, "o motivo da reconciliação", 300, required=True)
        with self.transaction():
            self._row(owner, task)
            changed = self.db.execute("UPDATE attempts SET state=?,reason=? WHERE id=? AND task=? AND state='uncertain'",
                                      (outcome, reason, identifier(attempt), task)).rowcount
            if not changed:
                raise TasksError("A execução já foi reconciliada ou não está incerta.", "conflict")

    def _complete(self, row, request_id, summary):
        now = self.clock()
        body = json.loads(row["body"])
        rule = body["recurrence"]
        self.db.execute("INSERT INTO completions VALUES (?,?,?,?,?)",
                        (request_id, row["id"], row["cycle"], now.isoformat(), summary))
        self.db.execute("""UPDATE tasks SET revision=revision+1,schedule_key=NULL,dispatch_at=NULL WHERE id=?""", (row["id"],))
        if rule:
            settings = self.settings()
            tz = zone(settings["timezone"])
            hour = civil_time(body["time"] or settings["default_time"]) if body["time"] or body["responsible"] == "agent" else None
            day, next_time = following(rule, civil_date(body["date"]), hour, now.astimezone(tz), tz)
            if day is not None:
                body["date"] = day.isoformat()
                if next_time is not None:
                    body["time"] = next_time
                self.db.execute("UPDATE tasks SET body=?,cycle=cycle+1 WHERE id=?", (json.dumps(body), row["id"]))
                self._set_dispatch(row["id"], body, settings)
                return
        self.db.execute("UPDATE tasks SET closed_at=? WHERE id=?", (now.isoformat(), row["id"]))

    def complete_user(self, owner, task, request_id, summary=None):
        identifier(request_id)
        with self.transaction():
            row = self._row(owner, task)
            prior = self.db.execute("SELECT task FROM completions WHERE id=?", (request_id,)).fetchone()
            if prior:
                if prior["task"] != task:
                    raise TasksError("Identificador de conclusão em uso.", "conflict")
                return self._public(row, detail=True)
            if row["closed_at"]:
                raise TasksError("A tarefa já está concluída.", "conflict")
            if self._active(task):
                raise TasksError("Resolva a execução atual antes de dar baixa.", "execution_blocked")
            body = json.loads(row["body"])
            attempt = self._attempt(task, row["cycle"])
            if body["responsible"] == "agent" and body["requires_validation"]:
                if not attempt or not attempt["proposed_summary"]:
                    raise TasksError("Aguarde a solicitação de validação do agente.", "validation_required")
                summary = attempt["proposed_summary"]
                self.db.execute("UPDATE attempts SET state='finished',waiting_reason=NULL,proposed_summary=NULL WHERE id=?", (attempt["id"],))
            summary = "Concluída pelo usuário." if summary is None else text(summary, "um resumo", 300, required=True)
            self._complete(row, request_id, summary)
            return self._public(self._row(owner, task), detail=True)

    def reopen(self, owner, task):
        with self.transaction():
            row = self._row(owner, task)
            if row["closed_at"]:
                self.db.execute("UPDATE tasks SET closed_at=NULL,cycle=cycle+1,revision=revision+1 WHERE id=?", (task,))
                self._set_dispatch(task, json.loads(row["body"]), reject_missing=False)
            return self._public(self._row(owner, task), detail=True)

    def agent_action(self, token, *, summary=None, reason=None):
        if not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
            raise TasksError("Execução inválida.", "invalid_execution")
        with self.transaction():
            attempt = self.db.execute("SELECT * FROM attempts WHERE token=?", (token,)).fetchone()
            if not attempt:
                raise TasksError("Execução inválida.", "invalid_execution")
            row = self.db.execute("SELECT * FROM tasks WHERE id=?", (attempt["task"],)).fetchone()
            completed = self.db.execute("SELECT 1 FROM completions WHERE task=? AND cycle=?", (row["id"], attempt["cycle"])).fetchone()
            if completed:
                return {"state": "completed"}
            if row["cycle"] != attempt["cycle"] or self._attempt(row["id"], row["cycle"])["id"] != attempt["id"]:
                raise TasksError("A execução deixou de ser a tentativa atual.", "invalid_execution")
            if not attempt["conversation"] or attempt["state"] not in ("pending", "running", "finished"):
                raise TasksError("A execução não está disponível para esta ação.", "invalid_execution")
            if summary is None:
                reason = text(reason, "o motivo da espera", 300, required=True)
                if not attempt["proposed_summary"]:
                    self.db.execute("UPDATE attempts SET waiting_reason=? WHERE id=?", (reason, attempt["id"]))
                return {"state": "waiting"}
            summary = text(summary, "um resumo", 300, required=True)
            if json.loads(attempt["snapshot"])["requires_validation"] or json.loads(row["body"])["requires_validation"]:
                self.db.execute("UPDATE attempts SET waiting_reason=NULL,proposed_summary=COALESCE(proposed_summary,?) WHERE id=?",
                                (summary, attempt["id"]))
                return {"state": "waiting", "validation_required": True}
            self._complete(row, attempt["id"], summary)
            return {"state": "completed"}
