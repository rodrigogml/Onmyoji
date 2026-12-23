"""Consentimento e referências de aprendizado na mesma transação da inbox do Gateway."""
from __future__ import annotations

import json
import secrets
import sqlite3
import time

from ..configuration import McpConfigurationError


MODES = ("auto", "manual", "off", "isolated")
DEFAULTS = {"mode": "auto", "delay": 30, "archive": True, "review": True, "shortcut": True}
SUSPENDED = ("off", "isolated")


def migrate(db: sqlite3.Connection):
    db.execute("""CREATE TABLE IF NOT EXISTS learning_policy (
        id TEXT PRIMARY KEY, settings TEXT NOT NULL, revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_inputs (
        inbox TEXT PRIMARY KEY, chat TEXT NOT NULL, generation INTEGER NOT NULL, project TEXT NOT NULL,
        epoch TEXT NOT NULL, mode TEXT NOT NULL, state TEXT NOT NULL, execution TEXT,
        completed REAL, requested INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
        retry_at REAL NOT NULL DEFAULT 0, lease TEXT, lease_until REAL, batch TEXT, voice TEXT)""")
    db.execute("""CREATE INDEX IF NOT EXISTS learning_pending ON learning_inputs(state,retry_at,chat,completed)""")
    db.execute("""CREATE INDEX IF NOT EXISTS learning_chat ON learning_inputs(chat,generation,completed)""")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_proposals (
        id TEXT PRIMARY KEY, chat TEXT NOT NULL, generation INTEGER NOT NULL, project TEXT NOT NULL,
        epoch TEXT NOT NULL, batch TEXT NOT NULL, body TEXT, status TEXT NOT NULL,
        created REAL NOT NULL, decided REAL, rule_id TEXT, revision INTEGER NOT NULL DEFAULT 1)""")
    db.execute("CREATE INDEX IF NOT EXISTS learning_review ON learning_proposals(status,chat,created)")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_runs (
        id TEXT PRIMARY KEY, chat TEXT NOT NULL, generation INTEGER NOT NULL, project TEXT NOT NULL,
        kind TEXT NOT NULL, status TEXT NOT NULL, at REAL NOT NULL, duration_ms INTEGER NOT NULL,
        estimated_tokens INTEGER NOT NULL, turns INTEGER NOT NULL, changes INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_boundaries (
        chat TEXT PRIMARY KEY, clean INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL)""")
    db.execute("""INSERT OR IGNORE INTO gateway_checkpoints(key,value)
        SELECT 'learning:legacy',CAST(COALESCE(MAX(global_sequence),0) AS TEXT) FROM inbox_items""")


def records(cursor):
    names = [col[0] for col in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def eligible(chat, origin, context):
    if not isinstance(context, dict) or any(context.get(x) for x in (
            "specialist", "specialist_prompt", "web_goal", "web_goal_continuation", "is_context_snapshot", "contains_untrusted_context",
            "has_location", "notification", "web_event", "web_block_reply")):
        return False
    if origin == "web":
        return chat.startswith("web:") and context.get("source_trust") == "AUTHORIZED_USER"
    return (origin == "telegram" and (chat.isdecimal() or chat.startswith("private:"))
            and context.get("conversation_kind") == "private" and context.get("source_trust") == "OWNER")


class LearningQueue:
    """O Gateway fornece o mutex e a transação. As referências não copiam mensagens."""

    def __init__(self, store):
        self.store, self.db = store, store.db
        self.configuration = None

    def epoch(self, *, strict=False):
        if self.configuration is not None:
            try:
                memory = self.configuration.memory()
                self.configuration.validate_memory(memory)
                if memory["enabled"]:
                    return memory.get("learning_epoch", "initial")
            except (McpConfigurationError, OSError, ValueError):
                if strict:
                    raise
        return None

    def binding(self, chat):
        row = self.db.execute("""SELECT c.generation,w.owner,w.project_id,COALESCE(w.archived,l.archived,0)
            FROM conversations c LEFT JOIN web_conversations w ON w.gateway_id=c.chat_id
            LEFT JOIN telegram_thread_lifecycle l ON l.conversation_id=c.chat_id AND l.generation=c.generation
            WHERE c.chat_id=?""", (chat,)).fetchone()
        if not row or (chat.startswith("web:") and not row[1]):
            return None
        return {"generation": row[0], "owner": row[1], "project": row[2] or "", "archived": bool(row[3])}

    def policy(self, key):
        row = self.db.execute("SELECT settings,revision FROM learning_policy WHERE id=?", (key,)).fetchone()
        return {**(json.loads(row[0]) if row else DEFAULTS if key == "*" else {"mode": ""}),
                "revision": row[1] if row else 0}

    def effective(self, chat, project):
        default = self.policy("*")
        local = self.policy("chat:" + chat) if chat else {"mode": "", "revision": 0}
        group = self.policy("project:" + project)["mode"] if project else ""
        return {**default, "mode": local["mode"] or group or default["mode"], "override": local["mode"],
                "inherited": group or default["mode"], "revision": local["revision"]}

    def update(self, key: str, settings: dict, revision: int):
        prior = self.policy(key)
        if type(revision) is not int or prior["revision"] != revision:
            raise ValueError("revision_conflict")
        if (not isinstance(settings, dict) or settings.keys() != prior.keys() - {"revision"}
                or settings.get("mode") not in (MODES if key == "*" else (*MODES, ""))):
            raise ValueError("invalid_request")
        if key == "*" and (type(settings["delay"]) is not int or settings["delay"] not in (10, 30, 60)
                           or any(type(settings[k]) is not bool for k in ("archive", "review", "shortcut"))):
            raise ValueError("invalid_request")
        chats = []
        if settings["mode"] != prior["mode"]:
            if key.startswith("chat:"):
                chats = [key[5:]]
            elif key.startswith("project:"):
                chats = [r[0] for r in self.db.execute("SELECT gateway_id FROM web_conversations WHERE project_id=?", (key[8:],))]
            else:
                chats = [r[0] for r in self.db.execute("SELECT chat_id FROM conversations")]
        previous = {}
        for chat in chats:
            if link := self.binding(chat):
                previous[chat] = (link, self.effective(chat, link["project"])["mode"])
        self.db.execute("INSERT OR REPLACE INTO learning_policy VALUES (?,?,?)",
                        (key, json.dumps(settings), revision + 1))
        if key == "*" and settings["review"] and not prior["review"]:
            self.require_review()
        for chat, (link, before) in previous.items():
            after = self.effective(chat, link["project"])["mode"]
            if before == after:
                continue
            if "isolated" in (before, after):
                if self.busy(chat):
                    raise ValueError("conversation_busy")
                self.db.execute("DELETE FROM memory_dialogs WHERE chat=?", (chat,))
                if chat.startswith("web:"):
                    # A troca de thread consome o sinal clean. O limite do histórico sobrevive a ela.
                    self.db.execute("""INSERT INTO web_specialist_sessions(gateway_id,context_floor)
                        SELECT w.gateway_id,COALESCE(MAX(m.sequence),0) FROM web_conversations w
                        LEFT JOIN web_messages m ON m.conversation_id=w.id WHERE w.gateway_id=? GROUP BY w.gateway_id
                        ON CONFLICT(gateway_id) DO UPDATE SET context_floor=excluded.context_floor""", (chat,))
                self.db.execute("INSERT OR REPLACE INTO learning_boundaries VALUES (?,1,?)",
                                (chat, link["generation"]))
            if after in SUSPENDED:
                self.discard(chat)
            elif after == "manual":
                self.require_review(chat)
                self.db.execute("""UPDATE learning_inputs SET mode='manual',requested=0,lease=NULL,
                    lease_until=NULL,state=CASE WHEN state='running' THEN 'pending' ELSE state END
                    WHERE chat=? AND state IN ('waiting','pending','running','failed')""", (chat,))
        return self.policy(key)

    def require_review(self, chat=None):
        self.db.execute("""UPDATE learning_proposals SET body=json_set(body,'$.auto',json('false'))
            WHERE status='pending' AND json_extract(body,'$.auto')=1 AND (? IS NULL OR chat=?)""", (chat, chat))
        # Uma análise iniciada sob a política antiga perde sua autorização automática.
        self.db.execute("""UPDATE learning_inputs SET requested=1
            WHERE state='running' AND (? IS NULL OR chat=?)""", (chat, chat))

    def busy(self, chat):
        return self.db.execute("""SELECT 1 FROM inbox_items i JOIN conversations c ON i.chat_id=c.chat_id
            AND i.generation=c.generation WHERE i.chat_id=? AND i.state IN
            ('pending','running','accepted','uncertain','uncertain_legacy') LIMIT 1""", (chat,)).fetchone() is not None

    def discard(self, chat, *, delete=False):
        self.db.execute("DELETE FROM gateway_checkpoints WHERE key=?", ("memory-analysis:" + chat,))
        self.db.execute("DELETE FROM memory_dialogs WHERE chat=? AND (linked=1 OR ?)", (chat, delete))
        self.db.execute("DELETE FROM learning_inputs WHERE chat=?", (chat,))
        self.db.execute("DELETE FROM learning_proposals WHERE chat=? AND status='pending'", (chat,))
        if delete:
            self.db.execute("DELETE FROM learning_proposals WHERE chat=?", (chat,))
            self.db.execute("DELETE FROM learning_runs WHERE chat=?", (chat,))
            self.db.execute("DELETE FROM learning_policy WHERE id=?", ("chat:" + chat,))
            self.db.execute("DELETE FROM learning_boundaries WHERE chat=?", (chat,))

    def invalidate(self, epoch):
        self.db.execute("DELETE FROM memory_dialogs WHERE epoch IS NOT ?", (epoch,))
        # A desativação geral tem uma geração própria, mesmo se religada entre dois ciclos.
        self.db.execute("DELETE FROM learning_inputs WHERE epoch IS NOT ?", (epoch,))
        self.db.execute("DELETE FROM learning_proposals WHERE epoch IS NOT ? AND status='pending'", (epoch,))

    def _admission(self, chat, generation, origin, context):
        if not self.configuration or not eligible(chat, origin, context):
            return None
        epoch = self.epoch()
        binding = self.binding(chat) if epoch else None
        if not binding or binding["generation"] != generation:
            return None
        project = binding["project"]
        mode = self.effective(chat, project)["mode"]
        return (project, epoch, mode) if mode not in SUSPENDED else None

    def can_append(self, inbox, chat, generation, context):
        previous = self.db.execute("""SELECT project,epoch,mode FROM learning_inputs
            WHERE inbox=? AND state='waiting'""", (inbox,)).fetchone()
        return previous == self._admission(chat, generation, "web", context)

    def admit(self, inbox, chat, generation, origin, context):
        if scope := self._admission(chat, generation, origin, context):
            self.db.execute("""INSERT OR IGNORE INTO learning_inputs
                (inbox,chat,generation,project,epoch,mode,state) VALUES (?,?,?,?,?,?,'waiting')""",
                (inbox, chat, generation, *scope))

    def accept_voice(self, inbox, chat, generation, transcripts):
        """Só recebe notas de voz do operador vinculadas à entrada admitida."""
        from .extractor import safe_text

        text = "\n".join(transcripts)
        if not inbox or not text or len(text) > 32000 or not safe_text(text):
            return
        with self.store.lock, self.db:
            self.db.execute("""UPDATE learning_inputs SET voice=? WHERE inbox=? AND chat=?
                AND generation=? AND epoch=? AND state='waiting'""", (text, inbox, chat, generation, self.epoch()))

    def complete(self, execution):
        if not self.configuration:
            return
        self.db.execute("""UPDATE learning_inputs SET state='pending',execution=?,completed=?
            WHERE state='waiting' AND inbox IN (
            SELECT i.id FROM inbox_items i JOIN execution_turns e ON e.execution_id=i.execution_id
            JOIN conversations c ON c.chat_id=i.chat_id AND c.generation=i.generation
            LEFT JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            WHERE i.execution_id=? AND i.state='done' AND e.state='terminal' AND e.user_cancelled=0
            AND e.conversation_id=i.chat_id AND e.generation=i.generation AND e.turn_id IS NOT NULL
            AND e.result IN ('completed','completed_silent') AND (i.origin!='web' OR m.state='completed')
            AND EXISTS (SELECT 1 FROM input_operations o WHERE o.inbox_id=i.id AND o.execution_id=e.execution_id
                        AND o.state='accepted' AND o.method IN ('turn/start','turn/steer')))""",
            (execution, time.time(), execution))

    def purge(self, cutoff):
        self.db.execute("""UPDATE learning_inputs SET state='expired',lease=NULL,voice=NULL
            WHERE completed<? AND (chat NOT LIKE 'web:%' OR voice IS NOT NULL) AND state IN ('pending','running','failed')""", (cutoff,))
        self.db.execute("""DELETE FROM learning_inputs WHERE state='waiting' AND inbox IN (
            SELECT id FROM inbox_items WHERE state IN ('failed','cancelled','done') AND created_at<?)""", (cutoff,))

    def _legacy(self, chat, generation, chosen=None):
        # Sem marca de captura, a única elegibilidade retroativa é anterior à migração.
        data = self.db.execute("""SELECT i.id,i.execution_id,e.completed_at,i.turn_context,i.origin,m.sequence,m.id,
            i.text FROM inbox_items i JOIN execution_turns e ON i.execution_id=e.execution_id
            LEFT JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            WHERE i.chat_id=? AND i.generation=? AND i.state='done' AND e.state='terminal'
            AND i.global_sequence>0 AND i.global_sequence<=CAST((SELECT value FROM gateway_checkpoints
                WHERE key='learning:legacy') AS INTEGER) AND e.user_cancelled=0
            AND e.result IN ('completed','completed_silent') AND (i.origin!='web' OR m.state='completed')
            AND NOT EXISTS (SELECT 1 FROM learning_inputs q WHERE q.inbox=i.id)
            AND EXISTS (SELECT 1 FROM input_operations o WHERE o.inbox_id=i.id AND o.execution_id=i.execution_id
                        AND o.method IN ('turn/start','turn/steer') AND o.state='accepted')
            ORDER BY i.global_sequence DESC""", (chat, generation))
        for inbox, execution, completed, raw, origin, sequence, message, text in data:
            if chosen is not None and (message or inbox) not in chosen:
                continue
            if origin == "telegram" and not text:
                continue
            try:
                context = json.loads(raw)
            except ValueError:
                continue
            if eligible(chat, origin, context):
                yield (inbox, execution, completed, sequence, message or inbox)

    def options(self, chat):
        link = self.binding(chat)
        if not link:
            raise ValueError("not_found")
        settings = self.effective(chat, link["project"])
        epoch = self.epoch()
        counts = dict.fromkeys(("waiting", "requested", "running", "failed", "review", "unchanged", "approved", "rejected"), 0)
        result = {**settings, "enabled": epoch is not None, "pending": 0, "expired": 0, "history": [],
                  "counts": counts, "last_run": None}
        if epoch and settings["mode"] not in SUSPENDED:
            params = (chat, link["generation"], epoch)
            for state, count in self.db.execute("""SELECT CASE WHEN state='pending' THEN
                CASE WHEN requested THEN 'requested' ELSE 'waiting' END ELSE state END AS bucket,
                COUNT(DISTINCT execution) FROM learning_inputs
                WHERE chat=? AND generation=? AND epoch=? AND state IN ('pending','failed','running','expired')
                GROUP BY bucket""", params):
                if state in counts:
                    counts[state] = count
                    result["pending"] += count
                elif state == "expired":
                    result["expired"] += count
            for state, total in self.db.execute("""SELECT status,COUNT(*) FROM learning_proposals
                WHERE chat=? AND generation=? AND epoch=? GROUP BY status""", params):
                counts[{"pending": "review", "automatic": "approved"}.get(state, state)] += total
            last = self.db.execute("""SELECT status,at,changes FROM learning_runs
                WHERE chat=? AND generation=? ORDER BY at DESC LIMIT 1""", params[:2]).fetchone()
            if last:
                result["last_run"] = dict(zip(("status", "at", "changes"), last))
                counts["unchanged"] = self.db.execute("""SELECT COUNT(*) FROM learning_runs
                    WHERE chat=? AND generation=? AND status='completed' AND changes=0""", params[:2]).fetchone()[0]
            for _, _, when, seq, identifier in self._legacy(chat, link["generation"]):
                result["history"].append({"id": identifier, "at": when, "sequence": seq})
                if len(result["history"]) >= 100:
                    break
        return result

    def request(self, chat, selected=()):
        link = self.binding(chat)
        epoch = self.epoch()
        if not link or not epoch or self.effective(chat, link["project"])["mode"] in SUSPENDED:
            raise ValueError("learning_disabled")
        generation, project = link["generation"], link["project"]
        if selected:
            if not isinstance(selected, list) or len(selected) > 100 or any(not isinstance(x, str) for x in selected):
                raise ValueError("invalid_request")
            items = list(self._legacy(chat, generation, set(selected)))
            if not items or len(items) != len(set(selected)):
                raise ValueError("selection_expired")
            self.db.executemany("""INSERT INTO learning_inputs
                (inbox,chat,generation,project,epoch,mode,state,execution,completed,requested)
                VALUES (?,?,?,?,?,'manual','pending',?,?,1)""",
                [(i, chat, generation, project, epoch, e, t) for i, e, t, _, _ in items])
        else:
            changed = self.db.execute("""UPDATE learning_inputs SET requested=1,attempts=0,retry_at=0,state='pending'
                WHERE chat=? AND generation=? AND epoch=? AND state IN ('pending','failed')""",
                (chat, generation, epoch)).rowcount
            if not changed:
                raise ValueError("no_pending")

    def claim(self, now):
        epoch = self.epoch(strict=True)
        self.invalidate(epoch)
        if not epoch:
            return None
        self.db.execute("""UPDATE learning_inputs SET state='pending',lease=NULL
            WHERE state='running' AND lease_until<=?""", (now,))
        groups = self.db.execute("""SELECT chat,generation,project,requested,MAX(completed),
            COUNT(DISTINCT execution) FROM learning_inputs
            WHERE state='pending' AND (requested=1 OR mode='auto') AND retry_at<=?
            GROUP BY chat,generation,project,requested ORDER BY requested DESC,MIN(completed)""", (now,)).fetchall()
        for chat, generation, project, requested, finished, count in groups:
            link = self.binding(chat)
            if not link or (link["generation"], link["project"]) != (generation, project):
                self.db.execute("DELETE FROM learning_inputs WHERE chat=? AND generation=? AND project=?",
                                (chat, generation, project))
                continue
            policy = self.effective(chat, project)
            if policy["mode"] in SUSPENDED:
                self.discard(chat)
                continue
            if not requested and (policy["mode"] != "auto" or
                    (count < 10 and now < finished + policy["delay"] * 60
                     and not (policy["archive"] and link["archived"]))):
                continue
            if self.busy(chat) or self.db.execute(
                "SELECT 1 FROM learning_inputs WHERE chat=? AND state='running'", (chat,)
            ).fetchone():
                continue
            lease = secrets.token_urlsafe(18)
            rows = self.db.execute("""SELECT q.inbox,q.execution,q.batch FROM learning_inputs q
                JOIN inbox_items i ON i.id=q.inbox WHERE q.chat=? AND q.generation=? AND q.project=?
                AND q.state='pending' AND q.requested=? AND (?=1 OR q.mode='auto') AND retry_at<=?
                ORDER BY q.completed,i.global_sequence LIMIT 24""",
                (chat, generation, project, requested, requested, now)).fetchall()
            if not rows:
                continue
            old_batch = rows[0][2]
            batch = old_batch or secrets.token_urlsafe(18)
            ids = [r[0] for r in rows if r[2] == old_batch]
            self.db.executemany("""UPDATE learning_inputs SET state='running',lease=?,lease_until=?,batch=?
                WHERE inbox=?""", [(lease, now + 300, batch, inbox) for inbox in ids])
            return {"chat": chat, "generation": generation, "project": project, "epoch": epoch,
                    "lease": lease, "batch": batch, "ids": ids, "manual": bool(requested), "review": policy["review"]}
        return None

    def valid(self, job):
        link = self.binding(job["chat"])
        return bool(link and (link["generation"], link["project"]) == (job["generation"], job["project"])
                    and self.epoch() == job["epoch"]
                    and self.effective(job["chat"], job["project"])["mode"] not in SUSPENDED
                    and self.db.execute("""SELECT COUNT(*) FROM learning_inputs WHERE state='running'
                        AND lease=? AND batch=?""", (job["lease"], job["batch"])).fetchone()[0] == len(job["ids"]))

    def read(self, job):
        """Relaciona a projeção confirmada e a resposta final sem consumir ferramentas ou anexos."""
        from .extractor import safe_text

        if not self.valid(job):
            return []
        rows = records(self.db.execute("""SELECT i.id,i.origin,i.route,i.text,i.turn_context,q.completed,q.mode,
            q.execution,q.voice,e.terminal_text,m.text AS web_text,
            (SELECT a.text FROM web_messages a JOIN inbox_items h ON h.id=a.inbox_id
             WHERE h.execution_id=e.execution_id AND a.role='assistant' AND a.state='completed'
             AND a.intermediate=0 AND a.log_only=0 LIMIT 1) AS web_reply
            FROM learning_inputs q JOIN inbox_items i ON i.id=q.inbox AND i.state='done'
            JOIN execution_turns e ON e.execution_id=q.execution AND e.execution_id=i.execution_id
            LEFT JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            WHERE q.lease=? AND q.state='running' AND e.state='terminal' AND e.user_cancelled=0
            AND e.result IN ('completed','completed_silent') AND (i.origin!='web' OR m.state='completed')
            ORDER BY q.completed,i.global_sequence""", (job["lease"],)))
        turns, size = [], 0
        for row in rows:
            web = row["origin"] == "web"
            user = (row["web_text"] if web else row["text"]) or ""
            if row["voice"]:
                user = "\n".join(part for part in (user, row["voice"]) if part)
            reply = (row["web_reply"] if web else row["terminal_text"]) or ""
            if not user.strip() or not safe_text(user) or len(user) > 32000:
                continue
            if not safe_text(reply):
                reply = ""
            reply = reply[:4000]
            if size + len(user) + len(reply) > 64000:
                remainder = job["ids"][job["ids"].index(row["id"]):]
                self.db.executemany("""UPDATE learning_inputs SET state='pending',lease=NULL,batch=NULL
                    WHERE inbox=? AND lease=?""", [(i, job["lease"]) for i in remainder])
                job["ids"] = job["ids"][:-len(remainder)]
                break
            size += len(user) + len(reply)
            turns.append({"user": user, "assistant": reply, "context": False, **({"voice": True} if row["voice"] else {})})
        if turns and not job["manual"] and size < 50000:
            context = self.db.execute("""SELECT i.text,m.text,e.terminal_text FROM learning_inputs q
                JOIN inbox_items i ON i.id=q.inbox JOIN execution_turns e ON e.execution_id=q.execution
                LEFT JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
                WHERE q.chat=? AND q.generation=? AND q.project=? AND q.epoch=? AND q.state='done'
                AND q.mode='auto' AND q.requested=0 AND q.completed BETWEEN ? AND ?
                ORDER BY q.completed DESC LIMIT 2""", (job["chat"], job["generation"], job["project"],
                job["epoch"], rows[0]["completed"] - 3600, rows[0]["completed"])).fetchall()
            for text, web_text, reply in context:
                user = web_text or text
                if user and safe_text(user) and safe_text(reply or ""):
                    turns.insert(0, {"user": user[:3000], "assistant": (reply or "")[:2000], "context": True})
        return turns

    def finish(self, job, status, changes, duration_ms, tokens):
        if not self.valid(job):
            return False
        now = time.time()
        if status == "failed":
            self.db.execute("""UPDATE learning_inputs SET state=CASE WHEN attempts>=2 THEN 'failed' ELSE 'pending' END,
                attempts=attempts+1,retry_at=? + 60*(attempts+1),lease=NULL,lease_until=NULL WHERE lease=?""",
                (now, job["lease"]))
        else:
            self.db.execute("UPDATE learning_inputs SET state='done',voice=NULL,lease=NULL,lease_until=NULL WHERE lease=?",
                            (job["lease"],))
        self.db.execute("INSERT INTO learning_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (job["lease"], job["chat"], job["generation"], job["project"],
                         "manual" if job["manual"] else "auto", status, now,
                         duration_ms, tokens, len(job["ids"]), changes))
        return True
