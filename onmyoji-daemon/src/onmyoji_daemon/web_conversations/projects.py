"""Definições de projeto e vínculo permanente no SQLite do Gateway."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import secrets
import sqlite3
import time
from typing import TYPE_CHECKING, Any

from .repository import MAX_CURSOR, MAX_TITLE, WebConversationError, _validate_id, _validate_owner, _validate_text

if TYPE_CHECKING:
    from ..telegram_persistence import GatewayStore


_FIELDS = ("id", "name", "description", "workspace", "archived", "revision")
_CHANGES = frozenset({"name", "description", "workspace", "archived"})


def migrate_web_projects(database: sqlite3.Connection) -> None:
    """Preserva conversas existentes em Sem projeto e protege novos vínculos."""
    database.execute("""CREATE TABLE IF NOT EXISTS web_projects(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
        description TEXT NOT NULL, workspace TEXT,
        archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
        revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1),
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    )""")
    if "project_id" not in {row[1] for row in database.execute("PRAGMA table_info(web_conversations)")}:
        database.execute("ALTER TABLE web_conversations ADD COLUMN project_id TEXT REFERENCES web_projects(id)")
    database.execute("""CREATE INDEX IF NOT EXISTS web_projects_owner ON web_projects(owner,archived,name,id)""")
    database.execute("""CREATE INDEX IF NOT EXISTS web_conversations_project
        ON web_conversations(project_id,owner,archived,pinned DESC,updated_at DESC,id DESC)""")
    database.execute("""CREATE TRIGGER IF NOT EXISTS web_conversation_project_owner
        BEFORE INSERT ON web_conversations WHEN NEW.project_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM web_projects p WHERE p.id=NEW.project_id AND p.owner=NEW.owner)
        BEGIN SELECT RAISE(ABORT,'invalid conversation project owner'); END""")
    database.execute("""CREATE TRIGGER IF NOT EXISTS web_conversation_project_fixed
        BEFORE UPDATE OF project_id,owner ON web_conversations
        WHEN NEW.project_id IS NOT OLD.project_id OR (OLD.project_id IS NOT NULL AND NEW.owner!=OLD.owner)
        BEGIN SELECT RAISE(ABORT,'conversation project is fixed'); END""")
    database.execute("""CREATE TRIGGER IF NOT EXISTS web_project_owner_fixed
        BEFORE UPDATE OF owner ON web_projects WHEN NEW.owner!=OLD.owner
        BEGIN SELECT RAISE(ABORT,'project owner is fixed'); END""")


def _values(name: str, description: str, workspace: str | None, archived: bool) -> tuple[str, str, str | None, bool]:
    _validate_text(name, MAX_TITLE, "Nome do projeto")
    if description != "":
        _validate_text(description, 2000, "Descrição do projeto")
    if workspace is not None:
        _validate_text(workspace, 4096, "Diretório do projeto")
        if not Path(workspace).is_absolute():
            raise WebConversationError("invalid_project_workspace", "Informe o caminho absoluto do diretório do projeto.")
    if type(archived) is not bool:
        raise WebConversationError("invalid_request", "Situação do projeto inválida.")
    return name.strip(), description.strip(), workspace, archived


class WebProjectRepository:
    """Administra projetos da conta usando a mesma transação das conversas.

    O chamador valida o acesso ao diretório no host do daemon antes de persistir
    seu caminho absoluto. O repositório só acessa o SQLite.
    """

    def __init__(self, store: GatewayStore):
        self.store, self.db = store, store.db

    @contextmanager
    def _write(self):
        with self.store.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            yield

    @staticmethod
    def _project(row: tuple) -> dict[str, Any]:
        project = dict(zip(_FIELDS, row))
        project["archived"] = bool(project["archived"])
        return project

    def get(self, owner: str, identifier: str) -> dict[str, Any]:
        """Consulta o projeto da conta, inclusive quando arquivado."""
        _validate_owner(owner)
        _validate_id(identifier)
        with self.store.lock:
            row = self.db.execute("""SELECT id,name,description,workspace,archived,revision
                FROM web_projects WHERE owner=? AND id=?""", (owner, identifier)).fetchone()
        if row is None:
            raise WebConversationError("not_found", "Projeto não encontrado.")
        return self._project(row)

    def list(self, owner: str) -> list[dict[str, Any]]:
        """Lista os projetos da conta em ordem de situação e nome."""
        _validate_owner(owner)
        with self.store.lock:
            rows = self.db.execute("""SELECT id,name,description,workspace,archived,revision
                FROM web_projects WHERE owner=? ORDER BY archived,name,id""", (owner,)).fetchall()
        return [self._project(row) for row in rows]

    def create(self, owner: str, name: str, *, description: str = "", workspace: str | None = None) -> dict[str, Any]:
        """Cria um projeto ativo. A ausência de caminho herda a pasta da instância."""
        _validate_owner(owner)
        values = _values(name, description, workspace, False)
        identifier, now = secrets.token_urlsafe(18), time.time()
        with self._write():
            self.db.execute("""INSERT INTO web_projects(id,owner,name,description,workspace,archived,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?)""", (identifier, owner, *values, now, now))
            return self.get(owner, identifier)

    def _current(self, owner: str, identifier: str, revision: int) -> dict[str, Any]:
        if type(revision) is not int or not 1 <= revision <= MAX_CURSOR:
            raise WebConversationError("invalid_request", "Revisão do projeto inválida.")
        current = self.get(owner, identifier)
        if revision != current["revision"]:
            raise WebConversationError("revision_conflict", "O projeto foi alterado. Confira a revisão atual.", current=current)
        return current

    def update(self, owner: str, identifier: str, *, revision: int, changes: dict[str, Any]) -> dict[str, Any]:
        """Atualiza o projeto, inclusive a pasta usada pelas próximas execuções."""
        if not changes or changes.keys() - _CHANGES:
            raise WebConversationError("invalid_request", "Alterações de projeto inválidas.")
        with self._write():
            current = self._current(owner, identifier, revision)
            updated = current | changes
            values = _values(updated["name"], updated["description"], updated["workspace"], updated["archived"])
            self.db.execute("""UPDATE web_projects SET name=?,description=?,workspace=?,archived=?,
                revision=revision+1,updated_at=? WHERE owner=? AND id=?""", (*values, time.time(), owner, identifier))
            return self.get(owner, identifier)

    def delete(self, owner: str, identifier: str, *, revision: int) -> None:
        """Exclui um projeto vazio; projetos com conversas podem ser arquivados."""
        with self._write():
            self._current(owner, identifier, revision)
            if self.db.execute("SELECT 1 FROM web_conversations WHERE project_id=? LIMIT 1", (identifier,)).fetchone():
                raise WebConversationError("project_has_conversations", "Arquive o projeto para manter suas conversas.")
            self.db.execute("DELETE FROM web_projects WHERE owner=? AND id=?", (owner, identifier))

    def require_active(self, owner: str, identifier: str) -> None:
        """Valida a criação de um vínculo novo para a conta autenticada."""
        if self.get(owner, identifier)["archived"]:
            raise WebConversationError("project_archived", "Reative o projeto para criar uma conversa.")
