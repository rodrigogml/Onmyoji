"""Anexos Web privados, publicados por ID e vinculados ao ledger do Gateway."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import time
from typing import BinaryIO, TYPE_CHECKING, Any

from ..execution_gateway.media_policy import MAX_ATTACHMENTS_PER_MESSAGE
from .audio import AUDIO_SUFFIXES, playable_media_type
from .repository import MAX_CURSOR, MAX_PAGE, PUBLIC_ID, WebConversationError, _validate_id, _validate_text

if TYPE_CHECKING:
    from .repository import WebConversationRepository


MAX_ATTACHMENT_NAME = 240
MAX_MESSAGE_ATTACHMENTS = 10
MAX_STAGED_ATTACHMENTS = MAX_ATTACHMENTS_PER_MESSAGE
MAX_RETAINED_ATTACHMENTS = 2048
DEFAULT_ATTACHMENT_BATCH = 50 * 1024 * 1024
STAGED_SECONDS = 24 * 60 * 60
IO_CHUNK = 64 * 1024
RASTER_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP", "image/gif": "GIF"}
THUMBNAIL_SIDE = 320
MAX_PREVIEW_PIXELS = 64_000_000
ORPHAN_SECONDS = 60 * 60
_CATALOG_CURSOR = re.compile(r"([1-9][0-9]{0,18})-([0-9])")
# As ferramentas podem recuperar o turno atual e o histórico autorizado. A interface
# do operador continua permitindo download de todo o histórico visível.
_EXECUTION_ATTACHMENT = """EXISTS (SELECT 1 FROM inbox_items i
    JOIN conversations c ON c.chat_id=i.chat_id AND c.generation=i.generation
    LEFT JOIN web_specialist_sessions s ON s.gateway_id=i.chat_id
    WHERE i.id=m.inbox_id AND a.generation=i.generation AND m.sequence>COALESCE(s.context_floor,0)
    AND (m.state='completed' OR i.execution_id=?))"""
_METADATA = "a.id,a.name,a.size,a.created_at,a.media_type"


@dataclass(frozen=True)
class PreparedAttachment:
    id: str
    name: str
    path: Path
    size: int
    media_type: str
    sha256: str


def migrate_web_attachments(database: sqlite3.Connection) -> None:
    database.execute("""CREATE TABLE IF NOT EXISTS web_attachments(
        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, generation INTEGER NOT NULL,
        upload_id TEXT, name TEXT NOT NULL, size INTEGER NOT NULL CHECK(size>=0), media_type TEXT NOT NULL,
        storage_path TEXT NOT NULL, sha256 TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
        message_id TEXT, position INTEGER,
        UNIQUE(conversation_id,generation,upload_id), UNIQUE(message_id,position),
        CHECK((message_id IS NULL AND position IS NULL) OR (message_id IS NOT NULL AND position IS NOT NULL)),
        FOREIGN KEY(conversation_id) REFERENCES web_conversations(id), FOREIGN KEY(message_id) REFERENCES web_messages(id)
    )""")
    database.execute("CREATE INDEX IF NOT EXISTS web_attachments_scope ON web_attachments(conversation_id,generation)")
    database.execute("CREATE INDEX IF NOT EXISTS web_attachments_expiry ON web_attachments(expires_at) WHERE message_id IS NULL")
    database.execute("""CREATE TABLE IF NOT EXISTS web_attachment_cleanup(
        id TEXT PRIMARY KEY, storage_path TEXT NOT NULL
    )""")
    database.execute("""CREATE INDEX IF NOT EXISTS resource_references_retained_consumer
        ON resource_references(consumer) WHERE state='retained'""")


def attachment_media_type(stream: BinaryIO, size: int) -> str:
    """Classifica imagens e áudio a partir de bytes; cabeçalhos de trilhas podem estar após a mídia."""
    stream.seek(0)
    header = stream.read(64)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if header.startswith(b"RIFF") and header[8:16] in {b"WEBPVP8 ", b"WEBPVP8L", b"WEBPVP8X"}:
        return "image/webp"
    return playable_media_type(stream, size, header) or "application/octet-stream"


def web_attachment_root(workspace: Path) -> Path:
    return workspace.resolve(strict=True) / ".onmyoji" / "web" / "attachments"


def image_thumbnail(stream: BinaryIO, media_type: str) -> bytes:
    """Gera um PNG do primeiro quadro, com orientação de câmera e sem os metadados originais."""
    from PIL import Image, ImageOps

    try:
        with Image.open(stream, formats=[RASTER_FORMATS[media_type]]) as image:
            if image.width * image.height > MAX_PREVIEW_PIXELS:
                raise ValueError("Dimensões excedem o limite da prévia.")
            image.thumbnail((THUMBNAIL_SIDE, THUMBNAIL_SIDE), Image.Resampling.LANCZOS)
            converted = ImageOps.exif_transpose(image).convert("RGBA")
            converted.info.clear()
            output = BytesIO()
            converted.save(output, format="PNG")
            return output.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError, OverflowError) as error:
        raise WebConversationError("unsupported_image", "Não foi possível gerar a miniatura.") from error


def validate_attachment_name(name: str) -> None:
    _validate_text(name, MAX_ATTACHMENT_NAME, "Nome do anexo")
    if name in {".", ".."} or "/" in name or "\\" in name or not name.isprintable():
        raise WebConversationError("invalid_request", "Nome do anexo inválido.")


def _directory(path: Path) -> Path:
    if path.resolve() != path:
        raise OSError("Diretório de anexos fora da raiz esperada.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.resolve() != path:
        raise OSError("Diretório de anexos fora da raiz esperada.")
    return path


def _regular_file(path: Path, size: int | None = None) -> bool:
    try:
        info = path.lstat()
        return (path.is_absolute() and path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1 and (size is None or info.st_size == size))
    except (OSError, RuntimeError):
        return False


class WebAttachmentFiles:
    """Recebe o fluxo fora do mutex SQLite e publica conteúdo imutável no workspace."""

    def __init__(self, root: Path, workspace: Path):
        self.root, self.workspace = root.resolve(), workspace

    def _path(self, identifier: str, storage_path: str | None = None) -> Path:
        _validate_id(identifier)
        path = web_attachment_root(self.workspace) / f"{identifier}.blob"
        if storage_path is not None and Path(storage_path) != path:
            raise OSError("Caminho do anexo fora do workspace.")
        return path

    def prepare(self, source: BinaryIO, length: int, name: str) -> PreparedAttachment:
        """Limita a escrita ao tamanho declarado e não publica um fluxo parcial."""
        validate_attachment_name(name)
        if type(length) is not int or length < 0:
            raise WebConversationError("invalid_request", "Tamanho do anexo inválido.")
        spool = _directory(self.root / "tmp" / "web-ui" / "upload")
        digest = hashlib.sha256()
        with tempfile.TemporaryFile(dir=spool) as staged:
            remaining = length
            while remaining:
                chunk = source.read(min(IO_CHUNK, remaining))
                if not chunk or len(chunk) > remaining:
                    raise WebConversationError("invalid_request", "Upload incompleto.")
                staged.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
            identifier = secrets.token_urlsafe(24)
            path = self._path(identifier)
            media_type = attachment_media_type(staged, length)
            _directory(path.parent)
            staged.seek(0)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            with os.fdopen(os.open(path, flags, 0o600), "wb") as output:
                try:
                    shutil.copyfileobj(staged, output, length=IO_CHUNK)
                    output.flush()
                    os.fsync(output.fileno())
                    if hasattr(os, "O_DIRECTORY"):
                        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(parent)
                        finally:
                            os.close(parent)
                except BaseException:
                    output.close()
                    self.remove(identifier, str(path))
                    raise
        return PreparedAttachment(identifier, name, path, length, media_type, digest.hexdigest())

    @contextmanager
    def open(self, attachment: dict[str, Any], *, verify_hash: bool = True) -> Iterator[BinaryIO]:
        path = self._path(attachment["id"], attachment["storage_path"])
        if not _regular_file(path, attachment["size"]):
            raise FileNotFoundError(path.name)
        before = path.lstat()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            actual = os.fstat(stream.fileno())
            if (not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1 or actual.st_size != attachment["size"]
                    or (actual.st_dev, actual.st_ino) != (before.st_dev, before.st_ino) or path.resolve() != path):
                raise FileNotFoundError(path.name)
            if verify_hash:
                if hashlib.file_digest(stream, "sha256").hexdigest() != attachment["sha256"]:
                    raise FileNotFoundError(path.name)
                stream.seek(0)
            yield stream

    def remove(self, identifier: str, storage_path: str) -> bool:
        try:
            path = self._path(identifier, storage_path)
            if path.parent.resolve() != path.parent:
                return False
            if not path.is_symlink() and not path.exists():
                return True
            if _regular_file(path):
                path.unlink()
                return True
        except (OSError, RuntimeError):
            pass
        return False

    def remove_orphans(self, tracked: set[str], *, now: float) -> None:
        directory = web_attachment_root(self.workspace)
        if not directory.is_dir() or directory.resolve() != directory:
            return
        for path in directory.glob("*.blob"):
            identifier = path.stem
            if identifier not in tracked and PUBLIC_ID.fullmatch(identifier) and _regular_file(path):
                try:
                    if now - path.lstat().st_mtime >= ORPHAN_SECONDS:
                        self.remove(identifier, str(path))
                except OSError:
                    continue


def _public(row) -> dict[str, Any]:
    return dict(zip(("id", "name", "size", "created_at", "media_type"), row))


def _private(row) -> dict[str, Any]:
    return dict(zip(("id", "name", "size", "mime_type", "storage_path", "sha256"), row))


class WebAttachmentRepository:
    """Controla staging, promoção e leitura no mesmo SQLite do Gateway."""

    def __init__(self, web: WebConversationRepository):
        self.web, self.db = web, web.db

    def authorize_upload(self, owner: str, conversation: str) -> int:
        with self.web.store.lock:
            owned = self.web._owned(owner, conversation)
            self.web._check_writable(self.web._conversation(owned))
            return owned[-1]

    def stage(self, owner: str, conversation: str, generation: int, upload_id: str | None,
              attachment: PreparedAttachment, *, retained_bytes: int) -> dict[str, Any]:
        if upload_id is not None:
            _validate_id(upload_id)
        with self.web._write():
            owned = self.web._owned(owner, conversation)
            self.web._check_writable(self.web._conversation(owned))
            if owned[-1] != generation:
                raise WebConversationError("invalid_attachments", "A geração da conversa mudou durante a preparação.")
            now = time.time()
            self._drop("conversation_id=? AND message_id IS NULL AND expires_at<=?", (conversation, now))
            prior = self.db.execute(f"""SELECT {_METADATA},a.sha256 FROM web_attachments a
                WHERE a.conversation_id=? AND a.generation=? AND a.upload_id=?""", (conversation, generation, upload_id)).fetchone()
            if prior is not None:
                if (prior[1], prior[2], prior[5]) != (attachment.name, attachment.size, attachment.sha256):
                    raise WebConversationError("idempotency_conflict", "O identificador de upload já está associado a outro arquivo.")
                return _public(prior)

            count, staged, used = self.db.execute("""SELECT COUNT(*),SUM(message_id IS NULL),COALESCE(SUM(size),0)
                FROM web_attachments WHERE conversation_id=?""", (conversation,)).fetchone()
            if (count >= MAX_RETAINED_ATTACHMENTS or (staged or 0) >= MAX_STAGED_ATTACHMENTS
                    or used + attachment.size > retained_bytes):
                raise WebConversationError("attachment_quota_exceeded", "A conversa atingiu o limite de anexos retidos.")
            self.db.execute("""INSERT INTO web_attachments(id,conversation_id,generation,upload_id,name,size,
                media_type,storage_path,sha256,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (attachment.id, conversation, generation, upload_id, attachment.name, attachment.size,
                 attachment.media_type, str(attachment.path), attachment.sha256, now, now + STAGED_SECONDS))
            return _public((attachment.id, attachment.name, attachment.size, now, attachment.media_type))

    def _drop(self, condition: str, args: tuple) -> int:
        self.db.execute(f"""INSERT OR IGNORE INTO web_attachment_cleanup(id,storage_path)
            SELECT id,storage_path FROM web_attachments WHERE {condition}""", args)
        return self.db.execute(f"DELETE FROM web_attachments WHERE {condition}", args).rowcount

    def drop_conversation(self, conversation: str) -> None:
        self._drop("conversation_id=?", (conversation,))

    def discard(self, owner: str, conversation: str, identifier: str) -> None:
        _validate_id(identifier)
        with self.web._write():
            owned = self.web._owned(owner, conversation)
            row = self.db.execute("SELECT message_id,expires_at FROM web_attachments WHERE id=? AND conversation_id=? AND generation=?",
                                  (identifier, conversation, owned[-1])).fetchone()
            if row and row[0] is not None:
                raise WebConversationError("attachment_already_sent", "O anexo já está vinculado a uma mensagem.")
            if row is None or row[1] <= time.time():
                raise WebConversationError("not_found", "Anexo não encontrado.")
            self._drop("id=?", (identifier,))

    def validate_for_submission(self, conversation: str, generation: int, identifiers: list[str], *, batch_bytes: int,
                                voice_notes: list[str], pending_message: str | None = None) -> None:
        if not identifiers:
            return
        by_id = self.db.execute(f"""SELECT id,size,storage_path,media_type FROM web_attachments
            WHERE conversation_id=? AND generation=? AND ((message_id IS NULL AND expires_at>?) OR message_id=?)
              AND id IN ({','.join('?' for _ in identifiers)})""",
            (conversation, generation, time.time(), pending_message, *identifiers)).fetchall()
        if len(by_id) != len(identifiers) or any(not _regular_file(Path(path), size) for _, size, path, _ in by_id):
            raise WebConversationError("invalid_attachments", "Um dos anexos selecionados é indisponível.")
        if any(identifier in voice_notes and mime not in AUDIO_SUFFIXES for identifier, _, _, mime in by_id):
            raise WebConversationError("invalid_attachments", "Uma nota de voz exige um anexo de áudio.")
        if sum(size for _, size, _, _ in by_id) > batch_bytes:
            raise WebConversationError("attachment_too_large", "Os anexos ultrapassam o limite da mensagem.")

    def attach(self, message: str, identifiers: list[str]) -> None:
        self.db.executemany("UPDATE web_attachments SET message_id=?,position=? WHERE id=?",
                            ((message, position, identifier) for position, identifier in enumerate(identifiers)))

    def release_queue_message(self, message: str, *, discard: bool, now: float) -> None:
        if discard:
            self._drop("message_id=?", (message,))
        else:
            self.db.execute("UPDATE web_attachments SET message_id=NULL,position=NULL,expires_at=? WHERE message_id=?",
                            (now + STAGED_SECONDS, message))

    def for_message(self, message: str) -> list[dict[str, Any]]:
        rows = self.db.execute(f"SELECT {_METADATA} FROM web_attachments a WHERE a.message_id=? ORDER BY a.position", (message,))
        return [_public(row) for row in rows]

    def catalog(self, owner: str, conversation: str, *, cursor: str | None, limit: int,
                execution: str | None = None) -> dict[str, Any]:
        boundary, parameters = "", ()
        if cursor is not None:
            match = _CATALOG_CURSOR.fullmatch(cursor) if isinstance(cursor, str) else None
            if match is None or int(match[1]) > MAX_CURSOR:
                raise WebConversationError("invalid_request", "Cursor dos anexos inválido.")
            sequence, position = map(int, match.groups())
            boundary, parameters = "AND (m.sequence<? OR (m.sequence=? AND a.position>?))", (sequence, sequence, position)
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
            raise WebConversationError("invalid_request", "Limite de leitura de anexos inválido.")
        with self.web.store.lock:
            self.web._owned(owner, conversation)
            rows = self.db.execute(f"""SELECT {_METADATA},m.sequence,a.position FROM web_attachments a
                JOIN web_messages m ON m.id=a.message_id WHERE a.conversation_id=? {boundary}
                AND (? IS NULL OR {_EXECUTION_ATTACHMENT})
                ORDER BY m.sequence DESC,a.position LIMIT ?""",
                (conversation, *parameters, execution, execution, limit + 1)).fetchall()
        next_cursor = f"{rows[limit - 1][5]}-{rows[limit - 1][6]}" if len(rows) > limit else None
        return {"attachments": [_public(row) for row in rows[:limit]], "next_cursor": next_cursor}

    def get(self, owner: str, conversation: str, identifier: str, *, execution: str | None = None) -> dict[str, Any]:
        _validate_id(identifier)
        with self.web.store.lock:
            self.web._owned(owner, conversation)
            row = self.db.execute(f"""SELECT a.id,a.name,a.size,a.media_type,a.storage_path,a.sha256 FROM web_attachments a
                JOIN web_messages m ON m.id=a.message_id WHERE a.id=? AND a.conversation_id=?
                AND (? IS NULL OR {_EXECUTION_ATTACHMENT})""", (identifier, conversation, execution, execution)).fetchone()
        if row is None:
            raise WebConversationError("not_found", "Anexo não encontrado.")
        return _private(row)

    def for_turn(self, gateway_id: str, generation: int, inbox: str, identifiers: list[str]) -> list[dict[str, Any]]:
        with self.web.store.lock:
            rows = self.db.execute("""SELECT a.id,a.name,a.size,a.media_type,a.storage_path,a.sha256
                FROM web_attachments a JOIN web_messages m ON a.message_id=m.id AND m.role='user'
                JOIN web_conversations w ON m.conversation_id=w.id AND a.conversation_id=w.id
                JOIN conversations c ON c.chat_id=w.gateway_id AND c.generation=a.generation
                WHERE w.gateway_id=? AND a.generation=? AND m.inbox_id=? ORDER BY a.position""",
                (gateway_id, generation, inbox)).fetchall()
        if [row[0] for row in rows] != identifiers:
            raise WebConversationError("invalid_attachments", "O vínculo dos anexos da mensagem foi alterado.")
        return [_private(row) for row in rows]

    def cleanup(self, files: WebAttachmentFiles, *, sweep_orphans: bool = False) -> None:
        now = time.time()
        with self.web._write():
            self._drop("message_id IS NULL AND expires_at<=?", (now,))
            waiting = self.db.execute("SELECT id,storage_path FROM web_attachment_cleanup").fetchall()
        removed = [(identifier, path) for identifier, path in waiting if files.remove(identifier, path)]
        if removed:
            with self.web._write():
                self.db.executemany("DELETE FROM web_attachment_cleanup WHERE id=? AND storage_path=?", removed)
        if sweep_orphans:
            with self.web.store.lock:
                tracked = {row[0] for row in self.db.execute("SELECT id FROM web_attachments UNION SELECT id FROM web_attachment_cleanup")}
            files.remove_orphans(tracked, now=now)

    def classify_older_audio(self, files: WebAttachmentFiles, before: float, after: str) -> str | None:
        """Reclassifica um lote da instalação anterior sem manter a transação durante leitura dos blobs."""
        limit = 16
        with self.web.store.lock:
            rows = self.db.execute("""SELECT id,name,size,media_type,storage_path,sha256 FROM web_attachments
                WHERE id>? AND created_at<? AND media_type='application/octet-stream' ORDER BY id LIMIT ?""",
                (after, before, limit)).fetchall()
        changes = []
        for row in rows:
            metadata = _private(row)
            try:
                with files.open(metadata, verify_hash=False) as stream:
                    mime = attachment_media_type(stream, metadata["size"])
                    if mime.startswith("audio/"):
                        stream.seek(0)
                        if hashlib.file_digest(stream, "sha256").hexdigest() == metadata["sha256"]:
                            changes.append((mime, metadata["id"], metadata["sha256"]))
            except (OSError, RuntimeError):
                continue
        if changes:
            with self.web._write():
                self.db.executemany("""UPDATE web_attachments SET media_type=?
                    WHERE id=? AND sha256=? AND media_type='application/octet-stream'""", changes)
        return rows[-1][0] if len(rows) == limit else None

    def maintenance_pending(self) -> bool:
        with self.web.store.lock:
            return bool(self.db.execute("""SELECT EXISTS(SELECT 1 FROM web_attachment_cleanup)
                OR EXISTS(SELECT 1 FROM web_attachments WHERE message_id IS NULL)""").fetchone()[0])
