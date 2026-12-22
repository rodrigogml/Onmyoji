"""Formato em disco e atualização offline da memória de instruções."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from ...config_publication import normalize_instance_file
from ...state_layout import SQLITE_COMPANIONS, MemoryMigrationBlocked, StateLayoutError, managed_state_path, memory_layout
from ..artifacts import reject_links


VERSION = 1
LEGACY = ("id", "applies_when", "instruction", "keywords_json", "applies_when_normalized")
CURRENT = LEGACY + ("scope", "active", "version", "origin", "evidence", "created_at", "updated_at")
FTS = """CREATE VIRTUAL TABLE instructions_fts USING fts5(
    id UNINDEXED, applies_when, instruction, keywords,
    tokenize='unicode61 remove_diacritics 2'
)"""


def database_path(root: Path) -> Path:
    return managed_state_path(root, "mcp", "memory", "instructions.sqlite3", legacy=("configs/mcp/memory",))


def _create(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE instructions (
        id TEXT NOT NULL PRIMARY KEY, applies_when TEXT NOT NULL, instruction TEXT NOT NULL,
        keywords_json TEXT NOT NULL, applies_when_normalized TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
        version INTEGER NOT NULL DEFAULT 1, origin TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '',
        created_at TEXT, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(scope, applies_when_normalized)
    )""")
    db.execute(FTS)
    db.execute("""CREATE TABLE instruction_history (
        id TEXT NOT NULL REFERENCES instructions(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, operation TEXT NOT NULL, scope TEXT NOT NULL, active INTEGER NOT NULL,
        applies_when TEXT NOT NULL, instruction TEXT NOT NULL, keywords_json TEXT NOT NULL,
        origin TEXT NOT NULL, evidence TEXT NOT NULL, changed_at TEXT NOT NULL,
        PRIMARY KEY (id, version)
    )""")
    db.execute(f"PRAGMA user_version={VERSION}")


def snapshot(db: sqlite3.Connection, operation: str, identifier: str | None = None) -> None:
    db.execute("""INSERT INTO instruction_history
        SELECT id, version, ?, scope, active, applies_when, instruction, keywords_json, origin, evidence, updated_at
        FROM instructions WHERE ? IS NULL OR id=?""", (operation, identifier, identifier))


def _version(db: sqlite3.Connection) -> int:
    return db.execute("PRAGMA user_version").fetchone()[0]


def _tables(db: sqlite3.Connection) -> set[str]:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


@dataclass(frozen=True)
class MemorySnapshot:
    kind: str
    total: int = 0
    digest: str = ""
    relocate: bool = False

    @property
    def pending(self) -> bool:
        return self.kind == "legacy" or self.relocate


def _legacy_keywords(encoded: str) -> list[str]:
    terms = json.loads(encoded)
    if not isinstance(terms, list) or not all(isinstance(term, str) for term in terms):
        raise StateLayoutError("Palavras-chave inválidas na memória legada. Nenhuma regra foi substituída.")
    return terms


def _instruction_digest(db: sqlite3.Connection, *, current: bool = False) -> str:
    digest = hashlib.sha256()
    columns = CURRENT if current else LEGACY
    for row in db.execute(f"SELECT {','.join(columns)} FROM instructions ORDER BY id"):
        if not all(isinstance(value, str) for value in row[:len(LEGACY)]):
            raise StateLayoutError("Uma instrução possui campos inválidos.")
        _legacy_keywords(row[3])
        digest.update(json.dumps(tuple(row), ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()


@contextmanager
def _preview_uri(root: Path, path: Path, relocate: bool):
    """Evita até a criação de WAL/SHM por uma conexão de leitura dentro de configs."""
    if not relocate:
        yield path.as_uri() + "?mode=ro"
        return
    wal = path.with_name(path.name + "-wal")
    if path.with_name(path.name + "-journal").exists():
        raise StateLayoutError("A base antiga exige verificação do diário de transações.")
    if not wal.exists():
        yield path.as_uri() + "?mode=ro&immutable=1"
        return
    # O modo immutable ignora o WAL. A cópia é apenas para a prévia. A conversão
    # verifica o mesmo conteúdo na transação exclusiva, com o daemon já parado.
    scratch = root.resolve() / "tmp"
    reject_links(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch, prefix="memory-preview-") as temporary:
        copy = Path(temporary) / path.name
        shutil.copyfile(path, copy)
        shutil.copyfile(wal, copy.with_name(wal.name))
        yield copy.as_uri() + "?mode=ro"


def inspect_memory(root: Path) -> MemorySnapshot:
    """Não abre o catálogo de escrita nem inicializa um banco durante a prévia."""
    directory = memory_layout(root)
    if directory.exists() and not directory.is_dir():
        raise StateLayoutError("A pasta de memória é inválida.")
    path = directory / "instructions.sqlite3"
    relocate = directory != managed_state_path(root, "mcp", "memory")
    for suffix in SQLITE_COMPANIONS:
        candidate = path.with_name(path.name + suffix)
        reject_links(candidate)
        if os.path.lexists(candidate) and not candidate.is_file():
            raise StateLayoutError("A memória exige arquivos locais regulares.")
    if not path.exists():
        if any(path.with_name(path.name + suffix).exists() for suffix in SQLITE_COMPANIONS[1:]):
            raise StateLayoutError("O banco da memória está ausente e há arquivos auxiliares a recuperar.")
        return MemorySnapshot("empty", relocate=relocate)
    with _preview_uri(root, path, relocate) as uri, closing(sqlite3.connect(uri, uri=True, timeout=2)) as view:
        view.execute("BEGIN")
        version, tables = _version(view), _tables(view)
        if not version and not tables:
            return MemorySnapshot("empty", relocate=relocate)
        columns = tuple(r[1] for r in view.execute("PRAGMA table_info(instructions)"))
        if not version and columns == LEGACY:
            _check(view)
            count = view.execute("SELECT COUNT(*) FROM instructions").fetchone()[0]
            return MemorySnapshot("legacy", count, _instruction_digest(view), relocate)
        if (version == VERSION and {"instructions", "instruction_history", "instructions_fts"} <= tables
                and set(CURRENT) <= set(columns)):
            count = view.execute("SELECT COUNT(*) FROM instructions").fetchone()[0]
            if not relocate:
                return MemorySnapshot("current", count)
            _check(view)
            return MemorySnapshot("current", count, _instruction_digest(view, current=True), True)
        raise StateLayoutError("Formato de memória desconhecido. A base foi preservada.")


def ensure_current(db: sqlite3.Connection) -> None:
    """Cria somente bases novas. Uma conexão MCP nunca migra dados por conta própria."""
    if _version(db) == VERSION:
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        if _version(db) == VERSION:
            return
        if _version(db) or _tables(db):
            raise StateLayoutError("No painel Web, abra MCP → Memória e confirme a migração antes de abrir o banco.")
        _create(db)


def _check(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
        raise StateLayoutError("Falha de integridade no banco de memória. A atualização foi interrompida.")


def _backup(root: Path, path: Path) -> Path:
    # Uma segunda conexão lê o último estado consolidado, incluindo páginas ainda no WAL.
    target = path.with_name(f"instructions-before-v{VERSION}-{uuid4().hex}.sqlite3")
    with target.open("xb"):
        pass
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source, closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")
        _check(copy)
    normalize_instance_file(root, target)
    return target


def migrate_memory(root: Path, *, active: bool, expected_digest: str | None = None,
                   progress: Callable[[str], None] | None = None) -> Path | None:
    """Atualiza o esquema independentemente da versão do layout de diretórios."""
    path = database_path(root)
    if not os.path.lexists(path):
        return None
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as view:
            version = _version(view)
            if version == VERSION or (not version and not _tables(view)):
                return None
            if version or tuple(r[1] for r in view.execute("PRAGMA table_info(instructions)")) != LEGACY:
                raise StateLayoutError("Formato de memória desconhecido. A base foi preservada.")
        if active:
            raise MemoryMigrationBlocked("Pare o daemon antes de atualizar o banco de memória.")
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if _version(db) == VERSION:
                return None
            if _version(db) != 0:
                raise StateLayoutError("A versão do banco de memória mudou durante a atualização.")
            if expected_digest is not None and _instruction_digest(db) != expected_digest:
                raise StateLayoutError("Os dados da memória mudaram. Confira novamente a prévia.")
            if progress:
                progress("backup")
            _check(db)
            backup = _backup(root, path)
            if progress:
                progress("convert")
            db.execute("ALTER TABLE instructions RENAME TO legacy_instructions")
            db.execute("DROP TABLE IF EXISTS instructions_fts")
            _create(db)
            columns = ",".join(LEGACY)
            db.execute(f"""INSERT INTO instructions ({columns},origin)
                           SELECT {columns},'legacy' FROM legacy_instructions""")
            for identifier, condition, instruction, encoded in db.execute(
                "SELECT id, applies_when, instruction, keywords_json FROM instructions"
            ):
                terms = _legacy_keywords(encoded)
                db.execute("INSERT INTO instructions_fts VALUES (?,?,?,?)",
                           (identifier, condition, instruction, " ".join(terms)))
            snapshot(db, "import")
            if progress:
                progress("verify")
            if db.execute(f"SELECT {columns} FROM legacy_instructions EXCEPT SELECT {columns} FROM instructions").fetchone():
                raise StateLayoutError("A conferência das instruções importadas falhou.")
            count = db.execute("SELECT COUNT(*) FROM legacy_instructions").fetchone()[0]
            for table in ("instructions", "instruction_history", "instructions_fts"):
                if db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] != count:
                    raise StateLayoutError("A contagem das instruções importadas divergiu da base original.")
            db.execute("INSERT INTO instructions_fts(instructions_fts) VALUES('integrity-check')")
            db.execute("DROP TABLE legacy_instructions")
            _check(db)
            return backup
    except (sqlite3.Error, OSError, ValueError, TypeError) as error:
        raise StateLayoutError("Falha ao atualizar a memória. A base original foi preservada.") from error
