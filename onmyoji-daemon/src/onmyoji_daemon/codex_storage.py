"""Reloca o armazenamento nativo do Codex preservando as threads da instância."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path


SESSION_DIRECTORIES = {"sessions", "archived_sessions"}
NATIVE_PATHS = (
    "sessions", "archived_sessions", "agents", "cache", "generated_images", "log",
    "memories", "packages", "plugins", "rules", "skills", "thread-writer-locks",
    ".sandbox", ".sandbox-bin", ".sandbox-secrets", ".sandbox_migration",
    ".sqlite-maintenance.lock", ".codex-global-state.json", ".codex-global-state.json.bak",
    "auth.json", "config.toml", "history.jsonl", "history.jsonl.lock", "installation_id",
    "models_cache.json", "session_index.jsonl", "session_index.jsonl.lock", "version.json",
)
NATIVE_DATABASE = re.compile(
    r"(?:state|logs|goals|memories|queue|thread_history)_\d+\.sqlite(?:-shm|-wal|-journal)?"
)
ROLLOUT_TABLES = ("threads", "rollout_migration_skipped_rollouts")


def _regular_storage(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"O armazenamento do Codex exige um caminho regular: {path}.")


def _relocated_rollout(value: str, root: Path, home: Path) -> str:
    prefix = ""
    normal_path = value
    if os.name == "nt" and value.startswith("\\\\?\\"):
        prefix, normal_path = value[:4], value[4:]
        if normal_path[:4].upper() == "UNC\\":
            prefix, normal_path = value[:8], "\\\\" + normal_path[4:]
    try:
        relative = Path(normal_path).relative_to(root)
    except ValueError:
        return value
    if len(relative.parts) < 2 or relative.parts[0].casefold() not in SESSION_DIRECTORIES or ".." in relative.parts:
        return value
    destination = str(home / relative)
    return prefix + (destination[2:] if len(prefix) == 8 else destination)


def _update_rollout_paths(root: Path, home: Path, database: Path) -> None:
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            for table in ROLLOUT_TABLES:
                columns = connection.execute("SELECT name FROM pragma_table_info(?)", (table,))
                if not any(name == "rollout_path" for (name,) in columns):
                    continue
                rows = connection.execute(f"SELECT DISTINCT rollout_path FROM {table} WHERE rollout_path IS NOT NULL")
                replacements = [(new, old) for (old,) in rows if isinstance(old, str)
                                and (new := _relocated_rollout(old, root, home)) != old]
                connection.executemany(f"UPDATE {table} SET rollout_path = ? WHERE rollout_path = ?", replacements)
    except sqlite3.Error as error:
        raise ValueError(f"Não foi possível atualizar os caminhos das sessões no banco do Codex: {database.name}.") from error


def move_codex_storage(root: Path, home: Path) -> list[str]:
    """Move os caminhos nativos e corrige o índice absoluto com o Codex parado.

    Uma nova execução continua após uma interrupção. Se os dois lados de um
    caminho existirem, a migração preserva ambos para evitar perda de dados.
    """
    for path in (root / "state", home.parent, home):
        _regular_storage(path)
    names = (*NATIVE_PATHS, *(path.name for path in sorted(root.iterdir()) if NATIVE_DATABASE.fullmatch(path.name)))
    moves = []
    for name in names:
        source, destination = root / name, home / name
        _regular_storage(source)
        _regular_storage(destination)
        if not source.exists():
            continue
        if destination.exists():
            raise ValueError(f"A migração preservou os dois caminhos e não pode escolher qual estado manter: {source} e {destination}.")
        moves.append((source, destination))
    if moves:
        home.mkdir(parents=True, exist_ok=True)
        for source, destination in moves:
            os.replace(source, destination)
    for database in home.glob("state_*.sqlite"):
        _regular_storage(database)
        _update_rollout_paths(root, home, database)
    return [source.name for source, _ in moves]
