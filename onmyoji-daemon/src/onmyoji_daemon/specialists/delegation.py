"""Cadeia de chamadas e espera por uma decisão. As transações pertencem ao Gateway."""
from __future__ import annotations

import json
import secrets
import time


def migrate_web_delegations(db):
    """Preserva o saldo e a sessão de uma delegação também entre turnos do solicitante."""
    db.execute("""CREATE TABLE IF NOT EXISTS web_delegation_roots(
        root TEXT PRIMARY KEY, gateway_id TEXT NOT NULL REFERENCES web_conversations(gateway_id) ON DELETE CASCADE,
        generation INTEGER NOT NULL, execution TEXT NOT NULL UNIQUE, max_depth INTEGER NOT NULL, max_calls INTEGER NOT NULL,
        used INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'running',
        message TEXT, block TEXT, reply_inbox TEXT UNIQUE)""")
    db.execute("""CREATE INDEX IF NOT EXISTS web_delegation_wait
        ON web_delegation_roots(gateway_id,generation,state)""")
    db.execute("""CREATE TABLE IF NOT EXISTS web_delegation_calls(
        call_id TEXT PRIMARY KEY, root TEXT NOT NULL REFERENCES web_delegation_roots(root) ON DELETE CASCADE,
        parent TEXT NOT NULL, delegation TEXT NOT NULL, target TEXT NOT NULL,
        inputs TEXT NOT NULL, status TEXT NOT NULL, response TEXT, thread TEXT, contract TEXT, turn TEXT)""")
    db.execute("""CREATE INDEX IF NOT EXISTS web_delegation_branch
        ON web_delegation_calls(root,parent,target)""")


def pending_decision(db, execution):
    """Só uma pendência do turno atual pode suspender a fila depois de uma resposta humana."""
    row = db.execute("""SELECT 1
        FROM web_delegation_roots r JOIN web_delegation_calls c USING(root)
        JOIN web_specialist_interactions i ON i.execution_id=r.execution AND i.call_id=c.call_id AND i.phase='request'
        WHERE r.execution=? AND r.state='running' AND c.parent='' AND c.status='needs_creator'
        AND NOT EXISTS (SELECT 1 FROM web_delegation_calls n
                        WHERE n.root=c.root AND n.delegation=c.delegation AND n.rowid>c.rowid)
        ORDER BY c.rowid DESC LIMIT 1""", (execution,)).fetchone()
    return bool(row)


def finish_delegations(db, execution, *, message=None, blocks=None, cancelled=False):
    """Vincula a pausa à pergunta publicada na mesma transação da mensagem do chat."""
    if cancelled:
        db.execute("UPDATE web_delegation_roots SET state='cancelled' WHERE execution=?", (execution,))
        return
    question = next((b for b in blocks or () if b.get("type") == "question"), None)
    if message and question and pending_decision(db, execution):
        db.execute("""UPDATE web_delegation_roots SET state='waiting',message=?,block=?,reply_inbox=NULL
            WHERE execution=? AND state='running'""", (message, question["id"], execution))
    else:
        db.execute("UPDATE web_delegation_roots SET state='finished' WHERE execution=? AND state='running'", (execution,))


def waiting_control(db, gateway_id, generation):
    row = db.execute("""SELECT execution FROM web_delegation_roots WHERE gateway_id=? AND generation=?
        AND state='waiting'""", (gateway_id, generation)).fetchone()
    if row:
        return {"token": row[0], "kind": "turn", "state": "waiting_for_user"}


def link_decision(db, gateway_id, generation, reply, context):
    """Um envio comum nunca ganha prioridade e não pode autorizar o trabalho."""
    from ..web_conversations.repository import WebConversationError

    row = db.execute("""SELECT r.root,r.state,i.turn_context FROM web_delegation_roots r
        JOIN inbox_items i ON i.execution_id=r.execution AND i.route!='steer'
        WHERE r.gateway_id=? AND r.generation=? AND r.message=? AND r.block=?""",
        (gateway_id, generation, reply["message_id"], reply["block_id"])).fetchone()
    if not row:
        return
    root, state, previous = row
    if state != "waiting":
        raise WebConversationError("block_already_answered", "A decisão já foi resolvida ou cancelada.")
    original = json.loads(previous)
    prior, current = original.get("web_project") or {}, context.get("web_project") or {}
    if any(prior.get(k) != current.get(k) for k in ("id", "workspace", "specialists_folder", "instructions")):
        raise WebConversationError("project_context_changed", "O projeto mudou. Confira o escopo da decisão.")
    context["web_delegation"] = root
    context["web_separate"] = True


def cancel_waiting(db, destination, generation, token):
    updated = db.execute("""UPDATE web_delegation_roots SET state='cancelled'
        WHERE execution=? AND gateway_id=? AND generation=? AND state='waiting'""", (token, destination, generation))
    if updated.rowcount:
        message, block = db.execute("SELECT message,block FROM web_delegation_roots WHERE execution=?",
                                    (token,)).fetchone()
        blocks = json.loads(db.execute("SELECT blocks FROM web_messages WHERE id=?", (message,)).fetchone()[0])
        for item in blocks:
            if item.get("id") == block:
                item["cancelled"] = True
        db.execute("UPDATE web_messages SET blocks=?,updated_at=? WHERE id=?",
                   (json.dumps(blocks, ensure_ascii=False), time.time(), message))
        db.execute("INSERT OR REPLACE INTO web_queue_pauses VALUES (?,?,?,?)",
                   (destination, generation, secrets.token_urlsafe(18), token))
        return True
    return False
