"""Persistência SQLite privada das instruções atuais do Shikigami."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4

from .schema import database_path, ensure_current, snapshot


class MemoryStoreError(ValueError):
    """Erro funcional da memória, seguro para apresentação ao agente."""

    def __init__(self, message: str, *, code: str):
        super().__init__(message)
        self.code = code


def instruction_revision(instruction: dict[str, object]) -> str:
    """Identifica o conteúdo vigente para edição administrativa concorrente."""
    encoded = json.dumps(instruction, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_text(value: str) -> str:
    """Normaliza texto somente para comparação, sem alterar o conteúdo salvo."""
    return " ".join(value.casefold().split())


def normalize_keywords(values: object) -> list[str]:
    """Valida e normaliza termos de recuperação informados pelo agente."""
    if not isinstance(values, list):
        raise MemoryStoreError("Informe de 3 a 8 palavras-chave específicas.", code="invalid_keywords")
    normalized: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise MemoryStoreError("Cada palavra-chave deve ser texto.", code="invalid_keywords")
        keyword = " ".join(value.strip().casefold().split())
        if not 2 <= len(keyword) <= 40:
            raise MemoryStoreError("Cada palavra-chave deve ter entre 2 e 40 caracteres.", code="invalid_keywords")
        if keyword not in normalized:
            normalized.append(keyword)
    if not 3 <= len(normalized) <= 8:
        raise MemoryStoreError("Informe de 3 a 8 palavras-chave distintas.", code="invalid_keywords")
    return normalized


class MemoryStore:
    """Serviço interno. Projeto vazio consulta o global e None é reservado à administração."""

    def __init__(self, root: Path, *, project: str | None = ""):
        self.root = root.resolve()
        self.path = database_path(root)
        self.directory = self.path.parent
        self.project = None if project is None else self.scope(project)

    def _connect(self) -> sqlite3.Connection:
        self.directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            ensure_current(connection)
            connection.execute("PRAGMA journal_mode=WAL")
            return connection
        except BaseException:
            connection.close()
            raise

    @staticmethod
    def _text(value: object, field: str, minimum: int, maximum: int) -> str:
        if not isinstance(value, str):
            raise MemoryStoreError(f"{field} deve ser texto.", code=f"invalid_{field}")
        text = " ".join(value.strip().split())
        if not minimum <= len(text) <= maximum:
            raise MemoryStoreError(f"{field} deve ter entre {minimum} e {maximum} caracteres.", code=f"invalid_{field}")
        return text

    @staticmethod
    def _item(row: sqlite3.Row) -> dict[str, object]:
        return {"id": row["id"], "applies_when": row["applies_when"], "instruction": row["instruction"], "keywords": json.loads(row["keywords_json"])}

    @staticmethod
    def _fts_query(query: str) -> str:
        folded = "".join(char for char in unicodedata.normalize("NFKD", query) if not unicodedata.combining(char))
        tokens = re.findall(r"[^\W_]{2,}", folded, flags=re.UNICODE)
        if not tokens:
            raise MemoryStoreError("Informe ao menos um termo com duas letras ou números.", code="invalid_query")
        return " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens[:20])

    @contextmanager
    def transaction(self, *, write: bool = False, db: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
        if db is not None:
            if not db.in_transaction:
                raise RuntimeError("A operação de memória exige uma transação ativa.")
            yield db
            return
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection

    def _filter(self) -> tuple[str, tuple]:
        if self.project is None:
            return "1", ()
        if not self.project:
            return "i.active=1 AND i.scope=''", ()
        # Uma exceção do projeto substitui a regra global de condição idêntica inclusive por ID.
        return """i.active=1 AND (i.scope=? OR (i.scope='' AND NOT EXISTS (
            SELECT 1 FROM instructions p WHERE p.active=1 AND p.scope=?
            AND p.applies_when_normalized=i.applies_when_normalized)))""", (self.project, self.project)

    def _current(
        self, db: sqlite3.Connection, identifier: str, expected_revision: str | None = None,
    ) -> sqlite3.Row:
        where, values = self._filter()
        row = db.execute(f"SELECT i.* FROM instructions i WHERE i.id=? AND {where}", (identifier, *values)).fetchone()
        if row is None:
            raise MemoryStoreError("Instrução de memória não encontrada.", code="not_found")
        if expected_revision is not None and self.revision(row) != expected_revision:
            raise MemoryStoreError(
                "A memória mudou desde que foi aberta. Consulte a versão atual antes de continuar.",
                code="stale_revision",
            )
        return row

    @staticmethod
    def revision(row: sqlite3.Row | dict) -> str:
        return instruction_revision({"id": row["id"], "version": row["version"], "scope": row["scope"]})

    @classmethod
    def fields(cls, applies_when: object, instruction: object, keywords: object) -> tuple[str, str, list[str]]:
        return (cls._text(applies_when, "applies_when", 10, 500),
                cls._text(instruction, "instruction", 10, 2000), normalize_keywords(keywords))

    @staticmethod
    def scope(value: object) -> str:
        if not isinstance(value, str) or len(value) > 160 or value != value.strip() or any(ord(c) < 32 for c in value):
            raise MemoryStoreError("Escopo de memória inválido.", code="invalid_scope")
        return value

    def _write_scope(self, scope: object) -> str:
        value = self.scope(scope)
        if self.project is not None and value != self.project:
            raise MemoryStoreError("Escopo de memória indisponível.", code="invalid_scope")
        return value

    def _record(self, db: sqlite3.Connection, identifier: str, operation: str) -> dict:
        row = db.execute("SELECT * FROM instructions WHERE id=?", (identifier,)).fetchone()
        db.execute("DELETE FROM instructions_fts WHERE id=?", (identifier,))
        item = self._item(row)
        if row["active"]:
            db.execute("INSERT INTO instructions_fts VALUES (?,?,?,?)",
                       (identifier, row["applies_when"], row["instruction"], " ".join(item["keywords"])))
        snapshot(db, operation, identifier)
        return self._description(row)

    def learn(
        self, applies_when: object, instruction: object, keywords: object, *,
        scope: str | None = None, origin: str = "operator", evidence: str = "", db: sqlite3.Connection | None = None,
    ) -> dict[str, object]:
        condition, directive, terms = self.fields(applies_when, instruction, keywords)
        target = self._write_scope((self.project or "") if scope is None else scope)
        normalized = normalize_text(condition)
        with self.transaction(write=True, db=db) as connection:
            existing = connection.execute(
                "SELECT * FROM instructions WHERE scope=? AND applies_when_normalized=?", (target, normalized),
            ).fetchone()
            if existing:
                if existing["active"] and normalize_text(existing["instruction"]) == normalize_text(directive) and json.loads(existing["keywords_json"]) == terms:
                    return {"created": False, "instruction": self._item(existing), "revision": self.revision(existing)}
                raise MemoryStoreError("Já existe uma instrução para essa condição. Revise a regra existente.",
                                       code="duplicate_condition")
            identifier = str(uuid4())
            connection.execute("""INSERT INTO instructions
                (id, applies_when, instruction, keywords_json, applies_when_normalized, scope, origin, evidence, created_at)
                VALUES (?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
                (identifier, condition, directive, json.dumps(terms, ensure_ascii=False), normalized, target, origin, evidence))
            return {"created": True, **self._record(connection, identifier, "create")}

    def _description(self, row: sqlite3.Row) -> dict:
        return {"instruction": self._item(row), "revision": self.revision(row),
                "details": {key: row[key] for key in ("version", "scope", "active", "origin", "evidence", "created_at", "updated_at")}}

    def inspect(self, identifier: object, *, db: sqlite3.Connection | None = None) -> dict:
        value = self._text(identifier, "id", 1, 100)
        with self.transaction(db=db) as connection:
            return self._description(self._current(connection, value))

    def get(self, identifier: object) -> dict[str, object]:
        return self.inspect(identifier)["instruction"]

    def revise(
        self, identifier: object, applies_when: object, instruction: object, keywords: object,
        *, expected_revision: str | None = None, scope: str | None = None, origin: str = "operator",
        evidence: str = "", db: sqlite3.Connection | None = None,
    ) -> dict[str, object]:
        value = self._text(identifier, "id", 1, 100)
        condition, directive, terms = self.fields(applies_when, instruction, keywords)
        with self.transaction(write=True, db=db) as connection:
            row = self._current(connection, value, expected_revision)
            target = self._write_scope(row["scope"] if scope is None else scope)
            self._write_scope(row["scope"])
            return {"revised": True, **self._replace(connection, value, target, condition, directive,
                    json.dumps(terms, ensure_ascii=False), row["active"], origin, evidence, "revise")}

    def _replace(self, db, identifier, scope, condition, directive, encoded, active, origin, evidence, operation):
        normalized = normalize_text(condition)
        if db.execute("SELECT 1 FROM instructions WHERE scope=? AND applies_when_normalized=? AND id<>?",
                      (scope, normalized, identifier)).fetchone():
            raise MemoryStoreError("Outra memória já usa essa condição.", code="duplicate_condition")
        db.execute("""UPDATE instructions SET scope=?, applies_when=?, instruction=?, keywords_json=?,
            applies_when_normalized=?, active=?, origin=?, evidence=?, version=version+1, updated_at=CURRENT_TIMESTAMP
            WHERE id=?""", (scope, condition, directive, encoded, normalized, active, origin, evidence, identifier))
        return self._record(db, identifier, operation)

    def revoke(self, identifier: str, *, expected_revision: str, origin="operator", evidence="", db=None) -> dict:
        with self.transaction(write=True, db=db) as connection:
            row = self._current(connection, identifier, expected_revision)
            self._write_scope(row["scope"])
            if not row["active"]:
                raise MemoryStoreError("Instrução já desativada.", code="stale_revision")
            return self._replace(connection, identifier, row["scope"], row["applies_when"], row["instruction"],
                                 row["keywords_json"], 0, origin, evidence, "revoke")

    def history(self, identifier: str, *, limit: int = -1, offset: int = 0, expected_revision: str | None = None) -> list[dict]:
        if self.project is not None:
            raise MemoryStoreError("Histórico restrito à administração.", code="not_found")
        with self.transaction() as db:
            self._current(db, identifier, expected_revision)
            rows = db.execute("SELECT * FROM instruction_history WHERE id=? ORDER BY version DESC LIMIT ? OFFSET ?",
                              (identifier, limit, offset))
            return [{**self._item(r), **{key: r[key] for key in ("version", "scope", "active", "operation",
                     "origin", "evidence", "changed_at")}} for r in rows]

    def historical(self, identifier: str, version: int, *, db: sqlite3.Connection) -> dict:
        """Obtém a mesma versão para prévia e restauração, dentro da transação administrativa."""
        if self.project is not None or type(version) is not int or not 1 <= version < 2**63:
            raise MemoryStoreError("Versão inválida.", code="invalid_version")
        row = db.execute("SELECT * FROM instruction_history WHERE id=? AND version=?", (identifier, version)).fetchone()
        if not row:
            raise MemoryStoreError("Versão não encontrada.", code="not_found")
        return {**self._item(row), "scope": row["scope"], "version": version, "active": bool(row["active"])}

    def restore(self, identifier: str, version: int, *, expected_revision: str, origin="operator",
                evidence: str | None = None, db: sqlite3.Connection | None = None) -> dict:
        with self.transaction(write=True, db=db) as connection:
            self._current(connection, identifier, expected_revision)
            row = self.historical(identifier, version, db=connection)
            return self._replace(connection, identifier, row["scope"], row["applies_when"], row["instruction"],
                                 json.dumps(row["keywords"], ensure_ascii=False), row["active"], origin,
                                 evidence if evidence is not None else f"Versão {version}", "restore")

    def delete(self, identifier: object, *, expected_revision: str | None = None) -> dict[str, object]:
        value = self._text(identifier, "id", 1, 100)
        with self.transaction(write=True) as db:
            row = self._current(db, value, expected_revision)
            self._write_scope(row["scope"])
            db.execute("DELETE FROM instructions_fts WHERE id=?", (value,))
            db.execute("DELETE FROM instructions WHERE id=?", (value,))
            return {"deleted": True, "id": value}

    def search(self, query: object, limit: int, *, intent: object | None = None) -> dict[str, object]:
        from ..configuration import McpConfiguration

        terms = self._text(query, "query", 2, 500)
        match = self._fts_query(terms)
        meaning = terms if intent is None else self._text(intent, "intent", 2, 240)
        hybrid = self.project is not None and McpConfiguration(self.root).memory().get("hybrid") is True
        if hybrid:
            try:
                from . import vectors

                return {**vectors.search(self, match, meaning, limit), "retrieval": "hybrid"}
            except Exception:
                # Falhas das bibliotecas nativas opcionais não devem impedir o acesso ao FTS.
                # A consulta textual repete os mesmos filtros e expõe falhas do banco principal.
                pass
        page = self._page(match, limit, 0)
        result = {"instructions": page["instructions"], "count": page["count"]}
        if hybrid:
            result["retrieval"] = "lexical_fallback"
        return result

    def list(self, limit: int, offset: int) -> dict[str, object]:
        return self._page(None, limit, offset)

    def search_page(self, query: object, limit: int, offset: int) -> dict[str, object]:
        return self._page(self._fts_query(self._text(query, "query", 2, 500)), limit, offset)

    def _page(self, match: str | None, limit: int, offset: int) -> dict:
        where, values = self._filter()
        source = "instructions i"
        order = "i.applies_when_normalized, i.id"
        if match:
            source += " JOIN instructions_fts f ON f.id=i.id"
            where += " AND instructions_fts MATCH ?"
            values += (match,)
            order = "bm25(instructions_fts), " + order
        if self.project:
            order = "(i.scope=''), " + order
        with self.transaction() as db:
            total = db.execute(f"SELECT COUNT(*) FROM {source} WHERE {where}", values).fetchone()[0]
            rows = db.execute(f"SELECT i.* FROM {source} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                              (*values, limit, offset)).fetchall()
            result = {"instructions": [self._item(row) for row in rows], "count": len(rows), "total": total, "offset": offset}
            if self.project is None:
                result["details"] = {r["id"]: {"scope": r["scope"], "active": r["active"], "version": r["version"]}
                                     for r in rows}
            return result
