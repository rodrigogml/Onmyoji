"""Mantém páginas, revisões e busca de Notas no SQLite da instância."""

from contextlib import closing, contextmanager
import logging
from pathlib import Path
import re
import sqlite3
import time
import unicodedata
from urllib.parse import unquote
from uuid import uuid4

from ..state_layout import state_path
from .contracts import NotesError, identifier, markdown_body
from .images import NotesImages
from .reviews import REVIEW_SCHEMA, Reviews


DAY = 86400
HISTORY_DAYS = 120
TRASH_DAYS = 30
PENDING = re.compile(r"onmyoji-note:new/([0-9a-f]{32})/([^\s<>)]+)\Z")
SCHEMA = (
    """CREATE TABLE notes (
        id TEXT PRIMARY KEY, parent_id TEXT REFERENCES notes(id), title TEXT NOT NULL,
        title_key TEXT NOT NULL, revision INTEGER NOT NULL, version INTEGER NOT NULL, trash_id TEXT
    )""",
    "CREATE INDEX notes_parent ON notes(parent_id)",
    "CREATE INDEX notes_trash ON notes(trash_id)",
    """CREATE UNIQUE INDEX notes_siblings ON notes(coalesce(parent_id, ''), title_key)
        WHERE trash_id IS NULL""",
    """CREATE TABLE versions (
        note_id TEXT REFERENCES notes(id) ON DELETE CASCADE, number INTEGER,
        body TEXT NOT NULL, created_at INTEGER NOT NULL, superseded_at INTEGER,
        PRIMARY KEY(note_id, number)
    )""",
    "CREATE INDEX versions_expiry ON versions(superseded_at)",
    """CREATE TABLE trash (
        id TEXT PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
        original_parent TEXT, original_path TEXT NOT NULL, expires_at INTEGER NOT NULL
    )""",
    """CREATE TABLE links (
        source_id TEXT REFERENCES notes(id) ON DELETE CASCADE, token TEXT,
        target_id TEXT NOT NULL, PRIMARY KEY(source_id, token)
    )""",
    """CREATE TABLE images (
        id TEXT PRIMARY KEY, mime TEXT NOT NULL, created_at INTEGER NOT NULL, staging_owner TEXT
    )""",
    """CREATE TABLE image_refs (
        note_id TEXT, version INTEGER, image_id TEXT REFERENCES images(id),
        PRIMARY KEY(note_id, version, image_id),
        FOREIGN KEY(note_id, version) REFERENCES versions(note_id, number) ON DELETE CASCADE
    )""",
    "CREATE INDEX image_refs_asset ON image_refs(image_id)",
    """CREATE VIRTUAL TABLE note_search USING fts5(
        id UNINDEXED, title, body, tokenize='unicode61 remove_diacritics 2'
    )""",
)
SUBTREE = """WITH RECURSIVE subtree(id) AS (
    SELECT id FROM notes WHERE id = ?
    UNION ALL SELECT notes.id FROM notes JOIN subtree ON notes.parent_id = subtree.id
)"""


def notes_path(root: Path) -> Path:
    return state_path(root, "daemon", "services", "notes")


def note_title(value):
    if not isinstance(value, str) or not (title := value.strip()) or len(title) > 160 or not title.isprintable():
        raise NotesError("invalid_input", "Informe um título válido de até 160 caracteres.")
    key = "".join(char for char in unicodedata.normalize("NFD", title.casefold()) if not unicodedata.combining(char))
    if not key:
        raise NotesError("invalid_input", "Informe um título válido.")
    return title, key


class Notes:
    """Aplica a mesma transação de negócio no portal e na manutenção do daemon."""

    def __init__(self, root: Path, clock=time.time):
        self.directory = notes_path(root)
        self.path = self.directory / "notes.sqlite3"
        self.images = NotesImages(root.resolve(), self.directory)
        self.reviews = Reviews(self)
        self.clock = clock

    @contextmanager
    def transaction(self, write=False):
        if self.directory.resolve() != self.directory or self.path.is_symlink():
            raise OSError("Caminho de Notas inválido.")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            schema = db.execute("PRAGMA user_version").fetchone()[0]
            if schema in (0, 1):
                db.execute("BEGIN IMMEDIATE")
                with db:
                    schema = db.execute("PRAGMA user_version").fetchone()[0]
                    if schema == 0:
                        for statement in SCHEMA:
                            db.execute(statement)
                        schema = 1
                    if schema == 1:
                        for statement in REVIEW_SCHEMA:
                            db.execute(statement)
                        db.execute("PRAGMA user_version = 2")
                        schema = 2
            if schema != 2:
                raise NotesError("notes_unavailable", "A versão do banco de Notas é incompatível com esta instalação.")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db

    def active(self, db, note):
        row = db.execute("SELECT * FROM notes WHERE id = ?", (identifier(note),)).fetchone()
        if row is None:
            raise NotesError("not_found", "A nota não está disponível.")
        if row["trash_id"]:
            self.trash_item(db, row["trash_id"], int(self.clock()))
            raise NotesError("in_trash", "Esta nota está na lixeira.", {"trash": row["trash_id"]})
        return row

    @staticmethod
    def path_titles(db, note, *, mcp=False):
        return [row[0] for row in db.execute("""WITH RECURSIVE ancestors(id, parent_id, title, mcp_access, depth) AS (
            SELECT id, parent_id, title, mcp_access, 0 FROM notes WHERE id = ? UNION ALL
            SELECT notes.id, notes.parent_id, notes.title, notes.mcp_access, ancestors.depth + 1
            FROM notes JOIN ancestors ON notes.id = ancestors.parent_id
        ) SELECT title FROM ancestors WHERE NOT ? OR mcp_access IN ('read','edit') ORDER BY depth DESC""", (note, mcp))]

    @staticmethod
    def revision(row, expected):
        if type(expected) is not int or row["revision"] != expected:
            raise NotesError("conflict", "A nota mudou desde que foi aberta. Seu texto pode ser recuperado no editor.")

    @staticmethod
    def check_title(db, parent, key, exclude=""):
        if db.execute("""SELECT 1 FROM notes WHERE parent_id IS ? AND title_key = ?
                        AND trash_id IS NULL AND id != ?""", (parent, key, exclude)).fetchone():
            raise NotesError("title_conflict", "Já existe uma nota com esse título nesse local.")

    @staticmethod
    def index(db, note):
        db.execute("DELETE FROM note_search WHERE id = ?", (note,))
        db.execute("""INSERT INTO note_search(id, title, body)
            SELECT n.id, n.title, v.body FROM notes n JOIN versions v
              ON v.note_id = n.id AND v.number = n.version WHERE n.id = ? AND n.trash_id IS NULL""", (note,))

    def tree(self, db, data, now):
        rows = db.execute("""SELECT n.id, n.parent_id AS parent, n.title, n.revision,
            (SELECT count(*) FROM notes_proposals p WHERE p.note_id = n.id AND p.resolved_at IS NULL) AS pending
            FROM notes n WHERE n.trash_id IS NULL ORDER BY n.title_key, n.id""")
        return {"notes": [dict(row) for row in rows]}

    def page(self, db, data, now):
        note = data.get("id")
        row = self.active(db, note)
        current = db.execute("SELECT body FROM versions WHERE note_id = ? AND number = ?", (note, row["version"])).fetchone()
        return {"id": note, "parent": row["parent_id"], "title": row["title"], "revision": row["revision"],
                "version": row["version"], "body": current["body"], "path": self.path_titles(db, note),
                "access": row["mcp_access"], "review_required": bool(row["review_required"]),
                "pending": self.reviews.pending(db, note)}

    def create(self, db, data, now):
        parent = data.get("parent")
        if parent is not None:
            self.active(db, parent)
        title, key = note_title(data.get("title"))
        self.check_title(db, parent, key)
        note = uuid4().hex
        db.execute("INSERT INTO notes(id, parent_id, title, title_key, revision, version) VALUES(?, ?, ?, ?, 1, 1)",
                   (note, parent, title, key))
        db.execute("INSERT INTO versions(note_id, number, body, created_at) VALUES(?, 1, '', ?)", (note, now))
        self.index(db, note)
        return self.page(db, {"id": note}, now)

    def organize(self, db, data, now):
        row = self.active(db, data.get("id"))
        self.revision(row, data.get("revision"))
        parent = data.get("parent", row["parent_id"])
        title, key = note_title(data.get("title", row["title"]))
        if parent == row["parent_id"] and title == row["title"]:
            return self.page(db, data, now)
        if parent is not None:
            self.active(db, parent)
            if db.execute(SUBTREE + " SELECT 1 FROM subtree WHERE id = ?", (row["id"], parent)).fetchone():
                raise NotesError("invalid_parent", "Escolha um destino fora da subárvore da nota.")
        self.check_title(db, parent, key, row["id"])
        db.execute("UPDATE notes SET parent_id = ?, title = ?, title_key = ?, revision = revision + 1 WHERE id = ?",
                   (parent, title, key, row["id"]))
        self.index(db, row["id"])
        return self.page(db, data, now)

    def write_body(self, db, row, body, now, staging_owner=None, *, origin="user", proposal_id=None):
        note, version = row["id"], row["version"]
        existing = db.execute("SELECT body FROM versions WHERE note_id = ? AND number = ?", (note, version)).fetchone()[0]
        if existing != body:
            db.execute("UPDATE versions SET superseded_at = ? WHERE note_id = ? AND number = ?", (now, note, version))
            db.execute("""INSERT INTO versions(note_id, number, body, created_at, origin, proposal_id)
                          VALUES(?, ?, ?, ?, ?, ?)""", (note, version + 1, body, now, origin, proposal_id))
            try:
                self.images.reference(db, note, version + 1, body, staging_owner, now)
            except ValueError as error:
                raise NotesError("image_unavailable", str(error)) from error
            db.execute("UPDATE notes SET version = ?, revision = revision + 1 WHERE id = ?", (version + 1, note))
            self.index(db, note)
        return self.page(db, {"id": note}, now)

    def save(self, db, data, now):
        row = self.active(db, data.get("id"))
        self.revision(row, data.get("revision"))
        return self.write_body(db, row, markdown_body(data.get("body")), now, data.get("_owner"))

    def search(self, db, data, now, *, mcp=False):
        query = data.get("query", "")
        if not isinstance(query, str) or len(query) > 200:
            raise NotesError("invalid_input", "Use até 200 caracteres por busca.")
        words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", query))
        if not words:
            return {"results": []}
        expression = " AND ".join(f'"{word}"' for word in words)
        rows = db.execute("""SELECT id, title, highlight(note_search, 2, char(1), char(2)) != body AS matched_body,
            snippet(note_search, 2, '', '', '…', 24) AS snippet
            FROM note_search WHERE note_search MATCH ? AND (NOT ? OR EXISTS (
                SELECT 1 FROM notes n WHERE n.id = note_search.id AND n.trash_id IS NULL AND n.mcp_access IN ('read','edit')
            )) ORDER BY bm25(note_search, 0, 4, 1), id LIMIT 50""", (expression, mcp))
        return {"results": [{"id": r["id"], "title": r["title"], "path": self.path_titles(db, r["id"], mcp=mcp),
                             "snippet": r["snippet"] if r["matched_body"] else ""} for r in rows]}

    def history(self, db, data, now):
        row = self.active(db, data.get("id"))
        versions = db.execute("""SELECT number, created_at, origin, proposal_id, superseded_at IS NULL AS current FROM versions
            WHERE note_id = ? AND (superseded_at IS NULL OR superseded_at > ?) ORDER BY number DESC""",
                              (row["id"], now - HISTORY_DAYS * DAY))
        return {"versions": [dict(version) for version in versions]}

    def version(self, db, data, now):
        row = self.active(db, data.get("id"))
        try:
            number = int(data.get("number"))
            if number < 1 or number > row["version"] or str(data.get("number")) != str(number):
                raise ValueError
        except (TypeError, ValueError) as error:
            raise NotesError("invalid_input", "Versão inválida.") from error
        version = db.execute("""SELECT number, body, created_at FROM versions WHERE note_id = ? AND number = ?
            AND (superseded_at IS NULL OR superseded_at > ?)""", (row["id"], number, now - HISTORY_DAYS * DAY)).fetchone()
        if version is None:
            raise NotesError("not_found", "Esta versão não está disponível.")
        return dict(version)

    def restore_version(self, db, data, now):
        row = self.active(db, data.get("id"))
        self.revision(row, data.get("revision"))
        return self.write_body(db, row, self.version(db, data, now)["body"], now, origin="restore")

    def resolve_link(self, db, data, now):
        source = self.page(db, data, now)
        link = data.get("link")
        pending = PENDING.fullmatch(link) if isinstance(link, str) and len(link) <= 2000 else None
        if not pending or not re.search(r"(?:\]\(<?|^\s*\[[^\n]+\]:\s*<?)" + re.escape(link) + r"(?:[\s>)]|$)",
                                        source["body"], re.MULTILINE):
            raise NotesError("unsaved_link", "Salve a nota com o link antes de abrir o destino.")
        token, encoded_title = pending.groups()
        bound = db.execute("SELECT target_id FROM links WHERE source_id = ? AND token = ?", (source["id"], token)).fetchone()
        if bound:
            return {"target": bound["target_id"]}
        title, key = note_title(unquote(encoded_title))
        hits = db.execute("""SELECT id, parent_id FROM notes WHERE title_key = ? AND trash_id IS NULL
                             ORDER BY CASE WHEN parent_id = ? THEN 0 ELSE 1 END, id""", (key, source["id"])).fetchall()
        if hits and hits[0]["parent_id"] == source["id"]:
            hits = hits[:1]
        selected = data.get("target")
        if selected is not None and not any(r["id"] == selected for r in hits):
            raise NotesError("conflict", "Os destinos mudaram. Abra o link novamente para atualizar a lista.")
        if selected is None and len(hits) > 1:
            return {"choices": [{"id": r["id"], "path": self.path_titles(db, r["id"])} for r in hits]}
        target = selected or (hits[0]["id"] if hits else self.create(db, {"title": title, "parent": source["id"]}, now)["id"])
        db.execute("INSERT INTO links VALUES(?, ?, ?)", (source["id"], token, target))
        return {"target": target}

    def send_to_trash(self, db, data, now):
        row = self.active(db, data.get("id"))
        self.revision(row, data.get("revision"))
        note = row["id"]
        path = " / ".join(self.path_titles(db, note))
        db.execute(SUBTREE + " UPDATE notes SET trash_id = ?, revision = revision + 1 WHERE id IN subtree", (note, note))
        db.execute("UPDATE notes SET parent_id = NULL WHERE id = ?", (note,))
        db.execute("INSERT INTO trash VALUES(?, ?, ?, ?)", (note, row["parent_id"], path, now + TRASH_DAYS * DAY))
        db.execute("DELETE FROM note_search WHERE id IN (SELECT id FROM notes WHERE trash_id = ?)", (note,))
        return {"id": note}

    def trash(self, db, data, now):
        rows = db.execute("""SELECT t.id, t.original_parent AS parent, t.original_path AS path, n.title,
            t.expires_at, (SELECT count(*) FROM notes WHERE trash_id = t.id) AS count
            FROM trash t JOIN notes n ON n.id = t.id WHERE t.expires_at > ? ORDER BY t.expires_at, t.id""", (now,))
        return {"items": [dict(row) for row in rows]}

    @staticmethod
    def trash_item(db, note, now):
        row = db.execute("SELECT * FROM trash WHERE id = ? AND expires_at > ?", (identifier(note), now)).fetchone()
        if row is None:
            raise NotesError("not_found", "Este item da lixeira não está disponível.")
        return row

    def restore_page(self, db, data, now):
        item = self.trash_item(db, data.get("id"), now)
        note = item["id"]
        parent = data.get("parent", item["original_parent"])
        if parent is not None:
            try:
                self.active(db, parent)
            except NotesError as error:
                raise NotesError("restore_destination", "Escolha um destino disponível para restaurar a nota.") from error
        row = db.execute("SELECT title FROM notes WHERE id = ?", (note,)).fetchone()
        title, key = note_title(data.get("title", row["title"]))
        self.check_title(db, parent, key)
        db.execute("UPDATE notes SET parent_id = ?, title = ?, title_key = ? WHERE id = ?", (parent, title, key, note))
        db.execute("UPDATE notes SET trash_id = NULL, revision = revision + 1 WHERE trash_id = ?", (note,))
        db.execute("DELETE FROM trash WHERE id = ?", (note,))
        db.execute("""INSERT INTO note_search(id, title, body)
            SELECT n.id, n.title, v.body FROM notes n JOIN versions v ON v.note_id = n.id AND v.number = n.version
            WHERE n.id IN (""" + SUBTREE + " SELECT id FROM subtree)", (note,))
        return self.page(db, {"id": note}, now)

    def purge(self, db, data, now):
        item = self.trash_item(db, data.get("id"), now)
        if data.get("confirm") is not True:
            raise NotesError("invalid_input", "Confirme a exclusão definitiva da nota.")
        db.execute("DELETE FROM notes WHERE trash_id = ?", (item["id"],))
        return {"id": item["id"]}

    def upload(self, db, data, now):
        try:
            return self.images.upload(db, data.get("content"), data.get("_owner"), now)
        except ImportError as error:
            raise NotesError("image_runtime_unavailable", "Prepare as bibliotecas Python da instância para anexar imagens.") from error
        except ValueError as error:
            raise NotesError("invalid_image", str(error)) from error

    def asset(self, db, data, now):
        try:
            return self.images.read(db, identifier(data.get("id")), data.get("_owner"), now, HISTORY_DAYS * DAY)
        except FileNotFoundError as error:
            raise NotesError("not_found", "Esta imagem não está disponível.") from error

    def maintain(self):
        if not self.path.is_file():
            return
        now = int(self.clock())
        with self.transaction(write=True) as db:
            db.execute("DELETE FROM notes WHERE trash_id IN (SELECT id FROM trash WHERE expires_at <= ?)", (now,))
            db.execute("""DELETE FROM versions WHERE superseded_at <= ? AND NOT EXISTS (
                SELECT 1 FROM notes_proposals p WHERE p.note_id = versions.note_id
                AND p.base_version = versions.number AND p.resolved_at IS NULL
            )""", (now - HISTORY_DAYS * DAY,))
        self.cleanup_images(now)

    def cleanup_images(self, now):
        # Only unlink files whose last reference was removed by a committed transaction.
        with self.transaction(write=True) as db:
            self.images.cleanup(db, now)

    def agent(self, action, data):
        operations = {"search": self.reviews.agent_search, "get": self.reviews.agent_get, "edit": self.reviews.agent_edit}
        if action not in operations or not isinstance(data, dict):
            raise NotesError("invalid_input", "Operação MCP de Notas inválida.")
        with self.transaction(write=action == "edit") as db:
            return operations[action](db, data, int(self.clock()))

    def execute(self, action, data):
        reads = {"tree": self.tree, "page": self.page, "search": self.search, "history": self.history,
                 "version": self.version, "trash": self.trash, "asset": self.asset,
                 "mcp-config": self.reviews.config, "proposals": self.reviews.proposals, "review": self.reviews.review}
        writes = {"create": self.create, "organize": self.organize, "save": self.save, "resolve-link": self.resolve_link,
                  "restore-version": self.restore_version, "send-to-trash": self.send_to_trash,
                  "restore-page": self.restore_page, "purge": self.purge, "upload": self.upload,
                  "configure-mcp": self.reviews.configure, "note-policy": self.reviews.policy,
                  "apply-review": self.reviews.apply}
        handler = (reads | writes).get(action)
        if not isinstance(data, dict) or handler is None:
            raise NotesError("invalid_input", "Operação de Notas inválida.")
        now = int(self.clock())
        with self.transaction(write=action in writes) as db:
            result = handler(db, data, now)
        if action == "purge":
            try:
                self.cleanup_images(now)
            except (NotesError, OSError, sqlite3.Error):
                logging.getLogger(__name__).warning("A limpeza das imagens da lixeira será retomada na manutenção de Notas.")
        return result
