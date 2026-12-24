"""Definições de projeto e vínculo permanente no SQLite do Gateway."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import TYPE_CHECKING, Any

from ..state_layout import codex_home
from .repository import MAX_CURSOR, MAX_TITLE, WebConversationError, _validate_id, _validate_option, _validate_owner, _validate_text

if TYPE_CHECKING:
    from ..telegram_persistence import GatewayStore


PROJECT_OPTIONS = ("model", "reasoning_effort", "service_tier")
DEFAULT_PROJECT_ICON = 1
PROJECT_ICON_COUNT = 207
_FIELDS = ("id", "name", "description", "workspace", "archived", "revision", *PROJECT_OPTIONS,
           "instructions", "icon", "specialists_folder")
_CHANGES = frozenset(_FIELDS) - {"id", "revision"}
_SELECT = ",".join(f"p.{key}" for key in _FIELDS)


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


def migrate_project_options(database: sqlite3.Connection) -> None:
    """Adiciona padrões facultativos e instruções aos projetos existentes."""
    for table, fields in (("web_projects", (*PROJECT_OPTIONS, "instructions")), ("web_conversations", ("instructions",))):
        columns = {row[1] for row in database.execute(f"PRAGMA table_info({table})")}
        for field in fields:
            if field not in columns:
                database.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT")


def migrate_project_icons(database: sqlite3.Connection) -> None:
    """Usa o primeiro ícone da coleção nos projetos de uma base anterior."""
    if "icon" not in {row[1] for row in database.execute("PRAGMA table_info(web_projects)")}:
        database.execute(f"ALTER TABLE web_projects ADD COLUMN icon INTEGER NOT NULL DEFAULT {DEFAULT_PROJECT_ICON}"
                         f" CHECK(typeof(icon)='integer' AND icon BETWEEN {DEFAULT_PROJECT_ICON} AND 18)")


def migrate_project_icon_collection(database: sqlite3.Connection, *, max_icon: int) -> None:
    """Amplia a faixa de ícones sem reconstruir a tabela referenciada pelas conversas."""
    database.execute(f"ALTER TABLE web_projects ADD COLUMN icon_expanded INTEGER NOT NULL DEFAULT {DEFAULT_PROJECT_ICON}"
                     f" CHECK(typeof(icon_expanded)='integer' AND icon_expanded BETWEEN {DEFAULT_PROJECT_ICON} AND {max_icon})")
    database.execute("UPDATE web_projects SET icon_expanded=icon")
    database.execute("ALTER TABLE web_projects DROP COLUMN icon")
    database.execute("ALTER TABLE web_projects RENAME COLUMN icon_expanded TO icon")


def migrate_project_specialists(database: sqlite3.Connection) -> None:
    """Projetos anteriores mantêm apenas o catálogo global até receberem uma subpasta."""
    if "specialists_folder" not in {row[1] for row in database.execute("PRAGMA table_info(web_projects)")}:
        database.execute("ALTER TABLE web_projects ADD COLUMN specialists_folder TEXT")


def normalize_specialists_folder(value: object) -> str | None:
    """Normaliza a subpasta portátil. A validação física ocorre no diretório de trabalho efetivo."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 4096 or not value.isprintable():
        raise WebConversationError("invalid_specialist_root", "Informe uma subpasta de especialistas válida.")
    path = value.strip().replace("\\", "/").rstrip("/")
    parts = path.split("/")
    if ":" in path or any(not part or part.endswith((".", " ")) for part in parts):
        raise WebConversationError("invalid_specialist_root", "Use apenas uma subpasta relativa ao diretório de trabalho.")
    return path


def _mounted_file_systems() -> dict[Path, str]:
    try:
        entries = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    mounts = {}
    for entry in entries:
        fields, _, metadata = entry.partition(" - ")
        if metadata:
            mount = Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields.split()[4]))
            mounts[mount] = metadata.split()[0]
    return mounts


def _file_system_type(path: Path, mounts: dict[Path, str]) -> str:
    return next((mounts[parent] for parent in (path, *path.parents) if parent in mounts), "")


def _network_mount(path: Path, mounts: dict[Path, str] | None = None) -> bool:
    if os.name == "nt":
        from ctypes import windll

        return path.drive.startswith("\\\\") or windll.kernel32.GetDriveTypeW(str(path.anchor)) == 4
    kind = _file_system_type(path, _mounted_file_systems() if mounts is None else mounts)
    return kind in {"9p", "afs", "ceph", "cifs", "davfs", "glusterfs", "nfs", "nfs4", "smb3"} or kind.startswith(
        ("fuse.sshfs", "fuse.rclone", "fuse.glusterfs", "fuse.davfs"))


def _directory_access(path: Path, *, writable: bool) -> bool:
    if os.name != "nt":
        return os.access(path, os.R_OK | os.X_OK | (os.W_OK if writable else 0))

    from ctypes import WinDLL, c_void_p, wintypes

    kernel = WinDLL("kernel32")
    open_directory = kernel.CreateFileW
    open_directory.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, c_void_p,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_directory.restype = wintypes.HANDLE
    close_handle = kernel.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    access = 0x01 | 0x20  # FILE_LIST_DIRECTORY | FILE_TRAVERSE
    if writable:
        access |= 0x02 | 0x04  # FILE_ADD_FILE | FILE_ADD_SUBDIRECTORY
    share_all, open_existing, open_directory_flag = 0x07, 3, 0x02000000
    handle = open_directory("\\\\?\\" + str(path), access, share_all, None, open_existing, open_directory_flag, None)
    if handle == c_void_p(-1).value:
        return False
    close_handle(handle)
    return True


def _absolute_workspace(value: object) -> Path:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\0" in value:
        raise WebConversationError("invalid_project_workspace", "Informe um diretório local absoluto no servidor.")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise WebConversationError("invalid_project_workspace", "Informe um diretório local absoluto no servidor.")
    return path


def _protected_workspaces(settings) -> tuple[Path, ...]:
    root = Path(settings.root).resolve()
    return codex_home(root).resolve(), *((root / sub).resolve() for sub in ("configs", "state", "log", "sessions"))


def validate_project_workspace(settings, value: object, *, inherited: bool = False) -> Path:
    """Resolve um diretório local sob a identidade do Gateway e sua política de acesso."""
    path = _absolute_workspace(value)
    try:
        mounts = {} if os.name == "nt" else _mounted_file_systems()
        if _network_mount(path, mounts):
            raise WebConversationError("invalid_project_workspace", "O diretório deve usar armazenamento local.")
        path = path.resolve(strict=True)
        if _network_mount(path, mounts) or not path.is_dir():
            raise WebConversationError("invalid_project_workspace", "O diretório deve usar armazenamento local.")
        if not inherited and any(path.is_relative_to(item) or item.is_relative_to(path) for item in _protected_workspaces(settings)):
            raise WebConversationError("invalid_project_workspace", "O diretório coincide com dados internos da instância.")
        if not _directory_access(path, writable=settings.sandbox != "read-only"):
            raise WebConversationError("project_workspace_unavailable", "O daemon não tem acesso ao diretório no modo atual.")
    except (OSError, RuntimeError, ValueError) as error:
        if isinstance(error, WebConversationError):
            raise
        raise WebConversationError("project_workspace_unavailable", "O diretório do projeto está indisponível.") from error
    return path


def project_instructions(value: object) -> str | None:
    """Valida o texto opcional enviado ao compositor de instruções."""
    if value is None or value == "":
        return None
    if len(_validate_text(value, 12000, "Instruções")) > 12000:
        raise WebConversationError("invalid_request", "As instruções podem ter até 12.000 bytes em UTF-8.")
    return value.strip()


def _project_icon(value: object) -> int:
    if type(value) is not int or not DEFAULT_PROJECT_ICON <= value <= PROJECT_ICON_COUNT:
        raise WebConversationError("invalid_project_icon", "Escolha um ícone da coleção de projetos.")
    return value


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
            row = self.db.execute(f"SELECT {_SELECT} FROM web_projects p WHERE p.owner=? AND p.id=?",
                                  (owner, identifier)).fetchone()
        if row is None:
            raise WebConversationError("not_found", "Projeto não encontrado.")
        return self._project(row)

    def list(self, owner: str) -> list[dict[str, Any]]:
        """Lista os projetos da conta em ordem de situação e nome."""
        _validate_owner(owner)
        with self.store.lock:
            rows = self.db.execute(f"""SELECT {_SELECT}, COUNT(w.id) FILTER(WHERE w.archived=0), COUNT(w.id), MAX(w.updated_at)
                FROM web_projects p LEFT JOIN web_conversations w ON w.project_id=p.id AND w.owner=p.owner
                WHERE p.owner=? GROUP BY p.id ORDER BY p.archived,p.name,p.id""", (owner,)).fetchall()
        return [{**self._project(row), "conversation_count": row[-3], "total_conversation_count": row[-2],
                 "last_activity": row[-1]} for row in rows]

    def create(self, owner: str, name: str, *, description: str = "", workspace: str | None = None,
               model: str | None = None, reasoning_effort: str | None = None, service_tier: str | None = None,
               instructions: str | None = None, icon: int = DEFAULT_PROJECT_ICON,
               specialists_folder: str | None = None) -> dict[str, Any]:
        """Cria um projeto ativo. A ausência de caminho herda a pasta da instância."""
        _validate_owner(owner)
        values = _values(name, description, workspace, False)
        options = (model, reasoning_effort, service_tier)
        for key, value in zip(PROJECT_OPTIONS, options):
            _validate_option(value, key)
        identifier, now = secrets.token_urlsafe(18), time.time()
        with self._write():
            self.db.execute("""INSERT INTO web_projects(id,owner,name,description,workspace,archived,created_at,updated_at,
                model,reasoning_effort,service_tier,instructions,icon,specialists_folder) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (identifier, owner, *values, now, now, *options, project_instructions(instructions), _project_icon(icon),
                 normalize_specialists_folder(specialists_folder)))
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
            for key in PROJECT_OPTIONS:
                _validate_option(updated[key], key)
            self.db.execute("""UPDATE web_projects SET name=?,description=?,workspace=?,archived=?,
                revision=revision+1,updated_at=?,model=?,reasoning_effort=?,service_tier=?,instructions=?,icon=?,
                specialists_folder=? WHERE owner=? AND id=?""",
                (*values, time.time(), *(updated[key] for key in PROJECT_OPTIONS), project_instructions(updated["instructions"]),
                 _project_icon(updated["icon"]), normalize_specialists_folder(updated["specialists_folder"]), owner, identifier))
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

    def context(self, owner: str, identifier: str, settings) -> dict[str, Any]:
        """Captura a revisão e o diretório efetivo para a admissão do trabalho."""
        project = self.get(owner, identifier)
        configured = project["workspace"]
        workspace = validate_project_workspace(settings, configured or str(settings.project), inherited=configured is None)
        return {**project, "workspace": str(workspace), "inherited_workspace": configured is None}
