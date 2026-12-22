"""Busca exata por cosseno no SQLite e fusão dos rankings com FTS5."""
from __future__ import annotations

from contextlib import closing
import sqlite3

from .vector_runtime import DIMENSIONS, MODEL, VectorError, encoder, installed


WINDOW = 5
RRF = 60
BATCH = 32


def _prepare(store):
    with store.transaction() as db:
        if db.execute("""SELECT COUNT(*) FROM sqlite_master
            WHERE (type='table' AND name='instruction_vectors')
               OR (type='trigger' AND name='memory_vector_changed')""").fetchone()[0] == 2:
            return
    with store.transaction(write=True) as db:
        db.execute(f"""CREATE TABLE IF NOT EXISTS instruction_vectors (
            id TEXT PRIMARY KEY REFERENCES instructions(id) ON DELETE CASCADE,
            version INTEGER NOT NULL, model TEXT NOT NULL, embedding BLOB NOT NULL
            CHECK(typeof(embedding)='blob' AND length(embedding)={4 * DIMENSIONS}))""")
        # Também invalida o índice quando o editor não carregou a extensão de busca.
        db.execute("""CREATE TRIGGER IF NOT EXISTS memory_vector_changed AFTER UPDATE ON instructions
            BEGIN DELETE FROM instruction_vectors WHERE id=OLD.id; END""")


def pending(store):
    _prepare(store)
    where, values = store._filter()
    with store.transaction() as db:
        rows = db.execute(f"""SELECT i.* FROM instructions i
            LEFT JOIN instruction_vectors v ON v.id=i.id AND v.version=i.version AND v.model=?
            WHERE {where} AND i.active=1 AND v.id IS NULL
            ORDER BY i.rowid LIMIT ?""", (MODEL, *values, BATCH))
        return [(r["id"], r["version"], store._item(r)) for r in rows]


def _passage(item):
    return f"passage: {item['applies_when']} {item['instruction']} {' '.join(item['keywords'])}"


def _publish(store, rows, *, rebuild=False):
    where, values = store._filter()
    with store.transaction(write=True) as db:
        if rebuild:
            # Mantém os vetores atuais criados por outra consulta durante a reconstrução.
            db.execute("""DELETE FROM instruction_vectors WHERE model<>? OR NOT EXISTS (
                SELECT 1 FROM instructions i WHERE i.id=instruction_vectors.id AND i.active=1
                    AND i.version=instruction_vectors.version)""", (MODEL,))
        # Não reintroduz texto, escopo ou versão alterados durante a inferência.
        return db.executemany(f"""INSERT OR REPLACE INTO instruction_vectors (id,version,model,embedding)
            SELECT i.id,i.version,?,? FROM instructions i
            WHERE {where} AND i.active=1 AND i.id=? AND i.version=?""",
            ((MODEL, vector, *values, identifier, version) for identifier, version, vector in rows)).rowcount


def refresh(store, runtime=None):
    rows = pending(store)
    if not rows:
        return 0
    # O modelo nunca segura o lock de escrita do catálogo.
    runtime = runtime or encoder(store.root)
    vectors = [(identifier, version, runtime.encode(_passage(item))) for identifier, version, item in rows]
    return _publish(store, vectors)


def rebuild(store, runtime):
    """Valida o novo conjunto antes de substituir o anterior, inclusive em reparos."""
    _prepare(store)
    if store.project is not None:
        raise VectorError("A reconstrução integral é restrita à administração.")
    with store.transaction() as db:
        rows = [(row["id"], row["version"], store._item(row))
                for row in db.execute("SELECT * FROM instructions WHERE active=1 ORDER BY rowid")]
    vectors = [(identifier, version, runtime.encode(_passage(item))) for identifier, version, item in rows]
    return _publish(store, vectors, rebuild=True)


def combine(lexical, semantic, limit):
    """Reciprocal Rank Fusion com desempate estável a favor da busca textual."""
    score = {}
    for ranking in (lexical[:WINDOW], semantic[:WINDOW]):
        for rank, identifier in enumerate(ranking, 1):
            score[identifier] = score.get(identifier, 0.0) + 1 / (RRF + rank)
    merged = sorted(score, key=score.get, reverse=True)
    merged.extend(identifier for identifier in lexical[WINDOW:] if identifier not in score)
    return merged[:limit]


def search(store, match, intent, limit):
    runtime = encoder(store.root)
    vector = runtime.encode("query: " + intent)
    refresh(store, runtime)
    where, values = store._filter()
    order = "(i.scope=''), " if store.project else ""
    with store.transaction() as db:
        runtime.attach(db)
        lexical = db.execute(f"""SELECT i.id FROM instructions i JOIN instructions_fts f ON f.id=i.id
            WHERE {where} AND instructions_fts MATCH ?
            ORDER BY {order}bm25(instructions_fts),i.applies_when_normalized,i.id LIMIT ?""",
            (*values, match, max(limit, WINDOW))).fetchall()
        semantic = db.execute(f"""SELECT i.id,vec_distance_cosine(v.embedding,?) AS distance
            FROM instructions i JOIN instruction_vectors v ON v.id=i.id AND v.version=i.version
            WHERE {where} AND i.active=1 AND v.model=?
            ORDER BY distance,{order}i.applies_when_normalized,i.id LIMIT ?""",
            (vector, *values, MODEL, WINDOW)).fetchall()
        ids = combine([r[0] for r in lexical], [r[0] for r in semantic if r[1] is not None], limit)
        result = [store._item(store._current(db, key)) for key in ids]
    return {"instructions": result, "count": len(result)}


def status(store):
    """Consulta barata do painel. Não importa bibliotecas nem cria bancos."""
    state = {"installed": bool(installed(store.root)), "indexed": 0, "active": 0}
    if not store.path.is_file():
        return state
    with closing(sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        state["active"] = db.execute("SELECT COUNT(*) FROM instructions WHERE active=1").fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='instruction_vectors'").fetchone():
            state["indexed"] = db.execute("""SELECT COUNT(*) FROM instructions i JOIN instruction_vectors v
                ON v.id=i.id AND v.version=i.version WHERE i.active=1 AND v.model=?""", (MODEL,)).fetchone()[0]
    return state
