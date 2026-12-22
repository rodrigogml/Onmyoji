"""Consolidação diária de regras aprovadas, sem reler mensagens ou acionar o modelo."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import time
import unicodedata

from .learning_queue import SUSPENDED, records
from .store import MemoryStore, normalize_text


def _key(value):
    # Conserva negações, números, símbolos e acentos internos.
    return unicodedata.normalize("NFC", normalize_text(value)).rstrip(" .")


def _matching(store, ids):
    """Busca fora da trava do Gateway. A aplicação revalida as duas versões."""
    grouped = defaultdict(list)
    with store.transaction() as db:
        for row in db.execute("SELECT * FROM instructions WHERE active=1 ORDER BY rowid"):
            key = row["scope"], _key(row["applies_when"]), _key(row["instruction"])
            grouped[key].append(store._description(row))
    for group in grouped.values():
        if len(group) < 2:
            continue
        keeper = group[0]
        for duplicate in group[1:]:
            identifier = duplicate["instruction"]["id"]
            if identifier not in ids:
                continue
            keywords = list(dict.fromkeys(keeper["instruction"]["keywords"] + duplicate["instruction"]["keywords"]))
            if len(keywords) <= 8:
                yield keeper, duplicate, keywords


def consolidate(service, now=None):
    """Executa no primeiro ciclo a partir das 03h locais, uma vez ao dia."""
    now = now if now is not None else time.time()
    current = time.localtime(now)
    if current.tm_hour < 3:
        return 0
    day = time.strftime("%Y-%m-%d", current)
    key = "learning:daily"
    db = service.db
    with service.lock:
        saved = db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", (key,)).fetchone()
        if saved and saved[0] >= day:
            return 0
        epoch = service.queue.epoch()
        if not epoch:
            return 0
        # A marca temporal também cobre decisões perto da meia-noite e reinícios longos.
        marker = db.execute("SELECT value FROM gateway_checkpoints WHERE key='learning:watermark'").fetchone()
        start = float(marker[0]) if marker else 0
        changes = records(db.execute("""SELECT * FROM learning_proposals WHERE epoch=? AND decided>=?
            AND decided<? AND rule_id IS NOT NULL AND status IN ('automatic','approved')
            ORDER BY decided""", (epoch, start, now)))
    sources = {change["rule_id"]: change for change in changes}
    matches = list(_matching(MemoryStore(service.root, project=None), sources)) if sources else []
    count = 0
    with service._write():
        if service.queue.epoch() != epoch or service.gateway.stop_event.is_set():
            return 0
        if not db.execute("""INSERT INTO gateway_checkpoints(key,value) VALUES (?,?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value<excluded.value""", (key, day)).rowcount:
            return 0
        for keep, drop, keywords in matches:
            old = drop["instruction"]
            entry = sources[old["id"]]
            chat = entry["chat"]
            binding = service.queue.binding(chat)
            if (not binding or binding["generation"] != entry["generation"] or binding["project"] != entry["project"]
                    or drop["details"]["scope"] not in ("", entry["project"])
                    or drop["details"]["origin"] not in ("automatic", "review")
                    or service.queue.effective(chat, entry["project"])["mode"] in SUSPENDED):
                continue
            identifier = hashlib.sha256(("merge:" + keep["revision"] + ":" + drop["revision"]).encode()).hexdigest()
            body = {"action": "merge", "auto": False, "target": old["id"], "revision": drop["revision"],
                    "keeper": keep["instruction"]["id"], "keeper_revision": keep["revision"],
                    "scope": drop["details"]["scope"], "applies_when": keep["instruction"]["applies_when"],
                    "instruction": keep["instruction"]["instruction"], "keywords": keywords,
                    "quote": drop["details"]["evidence"], "reason": "As duas versões têm a mesma condição e conduta. "
                    "Preserve a mais antiga com os termos de ambas e desative a duplicata."}
            count += db.execute("""INSERT OR IGNORE INTO learning_proposals
                (id,chat,generation,project,epoch,batch,body,status,created)
                VALUES (?,?,?,?,?, ?,?,'pending',?)""",
                (identifier, chat, entry["generation"], entry["project"], epoch, "daily-" + day,
                 json.dumps(body, ensure_ascii=False), now)).rowcount
        db.execute("INSERT OR REPLACE INTO gateway_checkpoints VALUES ('learning:watermark',?)", (str(now),))
    return count
