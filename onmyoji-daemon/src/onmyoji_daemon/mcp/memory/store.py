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

from ...state_layout import managed_state_path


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
    """Mantém apenas instruções vigentes; revisão substitui e exclusão remove."""

    def __init__(self, root: Path):
        self.directory = managed_state_path(root, "mcp", "memory", legacy=("configs/mcp/memory",))
        self.path = self.directory / "instructions.sqlite3"

    def _connect(self) -> sqlite3.Connection:
        self.directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS instructions (
                id TEXT PRIMARY KEY,
                applies_when TEXT NOT NULL,
                instruction TEXT NOT NULL,
                keywords_json TEXT NOT NULL,
                applies_when_normalized TEXT NOT NULL UNIQUE
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS instructions_fts USING fts5(
                id UNINDEXED, applies_when, instruction, keywords,
                tokenize='unicode61 remove_diacritics 2'
            );
            """
        )
        return connection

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
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection

    def _current(
        self, connection: sqlite3.Connection, identifier: str, expected_revision: str | None = None,
    ) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM instructions WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise MemoryStoreError("Instrução de memória não encontrada.", code="not_found")
        if expected_revision is not None and instruction_revision(self._item(row)) != expected_revision:
            raise MemoryStoreError(
                "A memória mudou desde que foi aberta. Consulte a versão atual antes de continuar.",
                code="stale_revision",
            )
        return row

    def learn(self, applies_when: object, instruction: object, keywords: object) -> dict[str, object]:
        condition = self._text(applies_when, "applies_when", 10, 500)
        directive = self._text(instruction, "instruction", 10, 2000)
        terms = normalize_keywords(keywords)
        normalized = normalize_text(condition)
        with self._transaction(write=True) as connection:
            existing = connection.execute("SELECT * FROM instructions WHERE applies_when_normalized=?", (normalized,)).fetchone()
            if existing:
                if normalize_text(existing["instruction"]) == normalize_text(directive) and json.loads(existing["keywords_json"]) == terms:
                    return {"created": False, "instruction": self._item(existing)}
                raise MemoryStoreError(
                    "Já existe uma instrução para essa condição. Consulte-a e use memory.revise_instruction em vez de criar uma duplicata.",
                    code="duplicate_condition",
                )
            identifier = str(uuid4())
            encoded = json.dumps(terms, ensure_ascii=False, separators=(",", ":"))
            connection.execute("INSERT INTO instructions VALUES (?, ?, ?, ?, ?)", (identifier, condition, directive, encoded, normalized))
            connection.execute("INSERT INTO instructions_fts(id, applies_when, instruction, keywords) VALUES (?, ?, ?, ?)", (identifier, condition, directive, " ".join(terms)))
            row = connection.execute("SELECT * FROM instructions WHERE id=?", (identifier,)).fetchone()
        return {"created": True, "instruction": self._item(row)}

    def get(self, identifier: object) -> dict[str, object]:
        value = self._text(identifier, "id", 1, 100)
        with closing(self._connect()) as connection, connection:
            return self._item(self._current(connection, value))

    def revise(
        self, identifier: object, applies_when: object, instruction: object, keywords: object,
        *, expected_revision: str | None = None,
    ) -> dict[str, object]:
        value = self._text(identifier, "id", 1, 100)
        condition = self._text(applies_when, "applies_when", 10, 500)
        directive = self._text(instruction, "instruction", 10, 2000)
        terms = normalize_keywords(keywords)
        encoded = json.dumps(terms, ensure_ascii=False, separators=(",", ":"))
        normalized = normalize_text(condition)
        with self._transaction(write=True) as connection:
            self._current(connection, value, expected_revision)
            duplicate = connection.execute("SELECT id FROM instructions WHERE applies_when_normalized=? AND id<>?", (normalized, value)).fetchone()
            if duplicate:
                raise MemoryStoreError("Outra memória já usa essa condição.", code="duplicate_condition")
            connection.execute("UPDATE instructions SET applies_when=?, instruction=?, keywords_json=?, applies_when_normalized=? WHERE id=?", (condition, directive, encoded, normalized, value))
            connection.execute("DELETE FROM instructions_fts WHERE id=?", (value,))
            connection.execute("INSERT INTO instructions_fts(id, applies_when, instruction, keywords) VALUES (?, ?, ?, ?)", (value, condition, directive, " ".join(terms)))
            row = connection.execute("SELECT * FROM instructions WHERE id=?", (value,)).fetchone()
        return {"revised": True, "instruction": self._item(row)}

    def delete(self, identifier: object, *, expected_revision: str | None = None) -> dict[str, object]:
        value = self._text(identifier, "id", 1, 100)
        with self._transaction(write=True) as connection:
            self._current(connection, value, expected_revision)
            connection.execute("DELETE FROM instructions_fts WHERE id=?", (value,))
            connection.execute("DELETE FROM instructions WHERE id=?", (value,))
        return {"deleted": True, "id": value}

    def search(self, query: object, limit: int) -> dict[str, object]:
        text = self._text(query, "query", 2, 500)
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT i.* FROM instructions_fts f JOIN instructions i ON i.id=f.id WHERE instructions_fts MATCH ? ORDER BY bm25(instructions_fts) LIMIT ?",
                (self._fts_query(text), limit),
            ).fetchall()
        return {"instructions": [self._item(row) for row in rows], "count": len(rows)}

    def list(self, limit: int, offset: int) -> dict[str, object]:
        with self._transaction() as connection:
            total = int(connection.execute("SELECT COUNT(*) FROM instructions").fetchone()[0])
            rows = connection.execute("SELECT * FROM instructions ORDER BY applies_when_normalized LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return {"instructions": [self._item(row) for row in rows], "count": len(rows), "total": total, "offset": offset}

    def search_page(self, query: str, limit: int, offset: int) -> dict[str, object]:
        """Lê uma página administrativa e o total a partir da mesma visão do índice."""
        match = self._fts_query(self._text(query, "query", 2, 500))
        with self._transaction() as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM instructions_fts WHERE instructions_fts MATCH ?", (match,),
            ).fetchone()[0]
            rows = connection.execute(
                """SELECT i.* FROM instructions_fts f JOIN instructions i ON i.id=f.id
                   WHERE instructions_fts MATCH ?
                   ORDER BY bm25(instructions_fts), i.applies_when_normalized LIMIT ? OFFSET ?""",
                (match, limit, offset),
            ).fetchall()
        return {"instructions": [self._item(row) for row in rows], "count": len(rows), "total": total, "offset": offset}
