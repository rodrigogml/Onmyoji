"""Indicadores privados do operador. Nenhum texto de conversa nos registros de execução."""
from __future__ import annotations

import time

from .learning_queue import records


def report(service, owner):
    db = service.db
    since = time.time() - 30 * 86400
    visible = "(w.owner=? OR p.chat NOT LIKE 'web:%')"
    counts = records(db.execute(f"""SELECT COUNT(*) AS runs,COALESCE(SUM(p.turns),0) AS turns,
            COALESCE(SUM(p.estimated_tokens),0) AS estimated_tokens,ROUND(AVG(p.duration_ms)) AS average_ms,
            COALESCE(SUM(p.status='failed'),0) AS failures,MAX(p.at) AS latest,
            COALESCE(SUM(p.status='completed' AND p.changes=0),0) AS no_change
        FROM learning_runs p LEFT JOIN web_conversations w ON w.gateway_id=p.chat
        WHERE p.at>=? AND {visible}""", (since, owner)))[0]
    statuses = dict(db.execute(f"""SELECT p.status,COUNT(*) FROM learning_proposals p
        LEFT JOIN web_conversations w ON w.gateway_id=p.chat
        WHERE p.decided>=? AND {visible} GROUP BY p.status""", (since, owner)))
    counts.update({key: statuses.get(key, 0) for key in ("approved", "rejected", "automatic")})
    epoch = service.queue.epoch()
    state = dict(db.execute(f"""SELECT p.state,COUNT(*) FROM learning_inputs p
        LEFT JOIN web_conversations w ON w.gateway_id=p.chat
        WHERE p.epoch=? AND p.state IN ('pending','running','failed','expired') AND {visible}
        GROUP BY p.state""", (epoch, owner)))
    counts.update({key: state.get(key, 0) for key in ("pending", "running", "failed", "expired")})
    counts["retry"] = records(db.execute(f"""SELECT p.batch,CASE WHEN w.owner IS NULL THEN 'Telegram privado' ELSE 'Conversa Web' END AS title,
            MAX(p.completed) AS completed,COUNT(*) AS entries
        FROM learning_inputs p LEFT JOIN web_conversations w ON w.gateway_id=p.chat
        WHERE p.epoch=? AND p.state='failed' AND {visible}
        GROUP BY p.batch ORDER BY completed DESC LIMIT 20""", (epoch, owner)))
    last = db.execute("SELECT value FROM gateway_checkpoints WHERE key='learning:daily'").fetchone()
    counts["last_consolidation"] = last[0] if last else None
    return counts


def retry(service, owner, batch):
    if not isinstance(batch, str) or not batch:
        raise ValueError("invalid_request")
    epoch = service.queue.epoch()
    row = service.db.execute("""SELECT chat FROM learning_inputs
        WHERE state='failed' AND epoch=? AND batch=? LIMIT 1""", (epoch, batch)).fetchone()
    if not row or not service._visible(row[0], owner):
        raise ValueError("not_found")
    service.db.execute("""UPDATE learning_inputs SET requested=1,attempts=0,retry_at=0,state='pending'
        WHERE batch=? AND epoch=? AND state='failed' AND chat=?""", (batch, epoch, row[0]))
    service.wake.set()
    return {"queued": True}
