"""Caixa de saída dos avisos Web, independente do recibo do evento recebido pelo agente."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass

from ..agent_notification.origin import EMAIL_RECEIVED


FOREGROUND_SECONDS = 5
PORTAL_TTL = 300
PUSH_TTL = 3600
RETRY_DELAYS = (15, 60, 300)
TEST = "test"


def migrate_notifications(db: sqlite3.Connection) -> None:
    # Sem varredura do histórico. Só eventos novos têm entregas para os dispositivos da época.
    db.execute("""CREATE TABLE IF NOT EXISTS web_notification_devices(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, label TEXT NOT NULL, email_enabled INTEGER NOT NULL DEFAULT 1,
        subscription TEXT, endpoint_hash TEXT UNIQUE, subject TEXT, updated_at REAL NOT NULL, push_status TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS web_devices_owner ON web_notification_devices(owner)")
    db.execute("""CREATE TABLE IF NOT EXISTS web_notifications(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, conversation_id TEXT,
        created_at REAL NOT NULL, UNIQUE(owner,kind,conversation_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS web_notices_created ON web_notifications(created_at)")
    db.execute("""CREATE TABLE IF NOT EXISTS web_notification_deliveries(
        notice TEXT NOT NULL, device TEXT NOT NULL, state TEXT NOT NULL, due REAL NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, ticket TEXT, PRIMARY KEY(notice,device))""")
    db.execute("CREATE INDEX IF NOT EXISTS web_deliveries_due ON web_notification_deliveries(state,due)")
    db.execute("CREATE INDEX IF NOT EXISTS web_deliveries_device ON web_notification_deliveries(device,state)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS web_drop_notice AFTER DELETE ON web_notifications
        BEGIN DELETE FROM web_notification_deliveries WHERE notice=OLD.id; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS web_drop_device AFTER DELETE ON web_notification_devices
        BEGIN DELETE FROM web_notification_deliveries WHERE device=OLD.id; END""")


def enqueue_email(db: sqlite3.Connection, owner: str, conversation: str, now: float) -> None:
    """Participa da transação de publish_event, sem abrir conexão nem efetuar commit."""
    if not db.execute("SELECT 1 FROM web_notification_devices WHERE owner=? AND email_enabled=1 LIMIT 1",
                      (owner,)).fetchone():
        return
    notice = secrets.token_urlsafe(18)
    inserted = db.execute("""INSERT INTO web_notifications(id,owner,kind,conversation_id,created_at)
        VALUES (?,?,?,?,?) ON CONFLICT(owner,kind,conversation_id) DO NOTHING""",
        (notice, owner, EMAIL_RECEIVED, conversation, now))
    if inserted.rowcount:
        db.execute("""INSERT INTO web_notification_deliveries(notice,device,state,due)
            SELECT ?,id,'pending',? FROM web_notification_devices WHERE owner=? AND email_enabled=1""",
            (notice, now + FOREGROUND_SECONDS, owner))


def discard_conversation(db: sqlite3.Connection, owner: str, conversation: str) -> None:
    db.execute("DELETE FROM web_notifications WHERE owner=? AND conversation_id=?", (owner, conversation))


@dataclass(frozen=True, repr=False)
class Delivery:
    notice: str
    device: str
    owner: str
    kind: str
    conversation: str | None
    created: float
    subscription: str
    subject: str
    attempt: int
    ticket: str


class NotificationStore:
    def __init__(self, web):
        self.db, self.web = web.db, web

    def devices(self, owner: str) -> list[dict]:
        with self.web.store.lock:
            return [{"id": key, "label": label, "email": bool(email), "push": bool(push),
                     "updated_at": updated, "push_status": status}
                    for key, label, email, push, updated, status in self.db.execute(
                        """SELECT id,label,email_enabled,subscription IS NOT NULL,updated_at,push_status
                           FROM web_notification_devices WHERE owner=? ORDER BY updated_at DESC,id""", (owner,))]

    def register(self, owner, device, label, subscription, subject) -> bool:
        fingerprint = content = None
        if subscription:
            fingerprint = hashlib.sha256(subscription["endpoint"].encode()).hexdigest()
            content = json.dumps(subscription, separators=(",", ":"), sort_keys=True)
        with self.web._write():
            if fingerprint:
                # Um navegador que perdeu o armazenamento local pode recuperar a sua inscrição.
                other = self.db.execute("SELECT id,owner FROM web_notification_devices WHERE endpoint_hash=?",
                                        (fingerprint,)).fetchone()
                if other and other[1] != owner:
                    return False
                if other and other[0] != device:
                    self.db.execute("DELETE FROM web_notification_devices WHERE id=?", (other[0],))
            # Uma mudança de canal não deve ressuscitar avisos antigos nem enviar testes pendentes.
            previous = self.db.execute("SELECT subscription FROM web_notification_devices WHERE id=? AND owner=?",
                                       (device, owner)).fetchone()
            if previous and previous[0] != content:
                self.db.execute("""DELETE FROM web_notification_deliveries WHERE device=?
                    AND state IN ('pending','offered','push','sending')""", (device,))
            self.db.execute("""INSERT INTO web_notification_devices(
                id,owner,label,subscription,endpoint_hash,subject,updated_at) VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET label=excluded.label,subscription=excluded.subscription,
                endpoint_hash=excluded.endpoint_hash,subject=excluded.subject,updated_at=excluded.updated_at,
                push_status=NULL WHERE owner=excluded.owner""",
                (device, owner, label, content, fingerprint, subject, time.time()))
        return True

    def remove(self, owner, device) -> None:
        with self.web._write():
            self.db.execute("DELETE FROM web_notification_devices WHERE owner=? AND id=?", (owner, device))

    def set_email(self, owner, device, enabled) -> bool:
        with self.web._write():
            changed = self.db.execute("""UPDATE web_notification_devices SET email_enabled=?
                WHERE owner=? AND id=?""", (enabled, owner, device)).rowcount
            if changed and not enabled:
                self.db.execute("""DELETE FROM web_notification_deliveries WHERE device=? AND notice IN
                    (SELECT id FROM web_notifications WHERE owner=? AND kind=?)""", (device, owner, EMAIL_RECEIVED))
            return bool(changed)

    def test(self, owner, device) -> tuple[str, str | None]:
        now = time.time()
        with self.web._write():
            row = self.db.execute("SELECT subscription IS NOT NULL FROM web_notification_devices WHERE owner=? AND id=?",
                                  (owner, device)).fetchone()
            if row is None:
                return "missing", None
            if self.db.execute("""SELECT 1 FROM web_notification_deliveries d JOIN web_notifications n ON n.id=d.notice
                    WHERE d.device=? AND n.kind=? AND n.created_at>?""", (device, TEST, now - 10)).fetchone():
                return "limited", None
            notice = secrets.token_urlsafe(18)
            self.db.execute("INSERT INTO web_notifications(id,owner,kind,created_at) VALUES (?,?,?,?)",
                            (notice, owner, TEST, now))
            # O teste de push verifica o transporte mesmo com a tela de configurações em foco.
            self.db.execute("""INSERT INTO web_notification_deliveries(notice,device,state,due)
                VALUES (?,?,?,?)""", (notice, device, "push" if row[0] else "pending", now))
            if row[0]:
                self.db.execute("UPDATE web_notification_devices SET push_status='queued' WHERE id=?", (device,))
            return ("push" if row[0] else "portal"), notice

    def test_status(self, owner, device, notice) -> str | None:
        with self.web.store.lock:
            row = self.db.execute("""SELECT d.state,d.attempts FROM web_notification_deliveries d
                JOIN web_notifications n ON n.id=d.notice
                WHERE d.device=? AND d.notice=? AND n.owner=? AND n.kind=?""",
                (device, notice, owner, TEST)).fetchone()
            if row is None:
                return None
            if row[0] == "push":
                return "retry" if row[1] else "queued"
            return "queued" if row[0] == "sending" else row[0]

    def claim(self, owner, device) -> dict:
        now = time.time()
        with self.web._write():
            row = self.db.execute("SELECT subscription IS NOT NULL FROM web_notification_devices WHERE owner=? AND id=?",
                                  (owner, device)).fetchone()
            if not row:
                return {"registered": False, "items": []}
            notices = self.db.execute("""SELECT n.id,n.kind,n.conversation_id FROM web_notification_deliveries d
                JOIN web_notifications n ON d.notice=n.id WHERE n.owner=? AND d.device=? AND n.created_at>?
                AND ((d.state='pending' AND (?=0 OR d.due>?)) OR (d.state='offered' AND ?=0 AND d.due<=?))
                ORDER BY n.created_at,n.id LIMIT 20""",
                (owner, device, now - PORTAL_TTL, row[0], now, row[0], now)).fetchall()
            result = {"registered": True, "push": bool(row[0]), "items": [
                {"id": key, "kind": kind, "conversation": conversation} for key, kind, conversation in notices]}
            if notices:
                ticket = result["ticket"] = secrets.token_urlsafe(18)
                self.db.executemany("""UPDATE web_notification_deliveries SET state='offered',ticket=?,due=?
                    WHERE device=? AND notice=?""",
                    ((ticket, now + FOREGROUND_SECONDS, device, key) for key, _, _ in notices))
            return result

    def acknowledge(self, device, ticket) -> None:
        with self.web._write():
            self.db.execute("""UPDATE web_notification_deliveries SET state='portal',ticket=NULL
                WHERE device=? AND ticket=? AND state='offered'""", (device, ticket))

    def next_delay(self) -> float:
        now = time.time()
        with self.web.store.lock:
            due = self.db.execute("""SELECT MIN(d.due) FROM web_notification_deliveries d
                JOIN web_notifications n ON n.id=d.notice
                JOIN web_notification_devices s ON s.id=d.device AND s.owner=n.owner
                WHERE d.state IN ('pending','offered','push','sending') AND s.subscription IS NOT NULL
                    AND n.created_at>? AND d.attempts<=?""", (now - PUSH_TTL, len(RETRY_DELAYS))).fetchone()[0]
        return 60 if due is None else min(60, max(0.05, due - now))

    def reserve(self) -> Delivery | None:
        now = time.time()
        with self.web._write():
            row = self.db.execute("""SELECT n.id,s.id,n.owner,n.kind,n.conversation_id,n.created_at,
                    s.subscription,s.subject,d.attempts
                FROM web_notification_deliveries d JOIN web_notifications n ON n.id=d.notice
                JOIN web_notification_devices s ON s.id=d.device AND s.owner=n.owner
                WHERE d.state IN ('pending','offered','push','sending') AND d.due<=?
                  AND s.subscription IS NOT NULL AND n.created_at>? AND d.attempts<=?
                ORDER BY d.due,n.created_at,n.id LIMIT 1""", (now, now - PUSH_TTL, len(RETRY_DELAYS))).fetchone()
            if not row:
                return None
            ticket = secrets.token_urlsafe(18)
            self.db.execute("""UPDATE web_notification_deliveries SET state='sending',ticket=?,due=?,attempts=attempts+1
                WHERE notice=? AND device=?""", (ticket, now + 60, row[0], row[1]))
            return Delivery(*row[:-1], row[-1] + 1, ticket)

    def finish(self, item: Delivery, status: int, retry_after: int = 0) -> str:
        now = time.time()
        state, due = "failed", now
        if 200 <= status < 300:
            state = "sent"
        elif status in (404, 410):
            state = "expired"
        elif (status in (0, 408, 429) or 500 <= status < 600) and item.attempt <= len(RETRY_DELAYS):
            due = now + max(retry_after, RETRY_DELAYS[item.attempt - 1])
            if due < item.created + PUSH_TTL:
                state = "push"
        with self.web._write():
            changed = self.db.execute("""UPDATE web_notification_deliveries SET state=?,due=?,ticket=NULL
                WHERE notice=? AND device=? AND ticket=? AND state='sending'""",
                (state, due, item.notice, item.device, item.ticket)).rowcount
            if not changed:
                return "cancelled"
            # Uma resposta atrasada da inscrição antiga não pode apagar a nova.
            if state == "expired":
                self.db.execute("""UPDATE web_notification_devices SET subscription=NULL,endpoint_hash=NULL,
                    subject=NULL,push_status='expired' WHERE id=? AND subscription=?""", (item.device, item.subscription))
            else:
                self.db.execute("UPDATE web_notification_devices SET push_status=? WHERE id=? AND subscription=?",
                                ("retry" if state == "push" else state, item.device, item.subscription))
        return state

    def prune(self) -> None:
        now = time.time()
        with self.web._write():
            self.db.execute("DELETE FROM web_notifications WHERE created_at<=?", (now - PUSH_TTL,))
