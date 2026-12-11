"""Publica imagens imutáveis e conserva as referências das revisões de Notas."""

import base64
import binascii
from io import BytesIO
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4


MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 20_000_000
STAGING_SECONDS = 86400
FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}
IMAGE_DESTINATION = re.compile(r"onmyoji-image:([0-9a-f]{32})(?![0-9a-f])")
IMAGE_FILENAME = re.compile(r"[0-9a-f]{32}\Z")


class NotesImages:
    def __init__(self, root: Path, directory: Path):
        self.directory = directory / "images"
        self.temporary = root / "tmp" / "notes-images"

    @staticmethod
    def checked_directory(path):
        if path.resolve() != path:
            raise OSError("O diretório de imagens de Notas está fora da raiz.")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)

    def upload(self, db, encoded, owner, now):
        from PIL import Image

        if not isinstance(owner, str) or not owner or not isinstance(encoded, str):
            raise ValueError("Envie uma imagem válida.")
        if len(encoded) > ((MAX_BYTES + 2) // 3) * 4:
            raise ValueError("Envie uma imagem de até 5 MiB.")
        try:
            content = base64.b64decode(encoded.encode("ascii"), validate=True)
            if len(content) > MAX_BYTES:
                raise ValueError("Envie uma imagem de até 5 MiB.")
            with Image.open(BytesIO(content), formats=list(FORMATS)) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise ValueError("A imagem deve ter até 20 megapixels.")
                mime = FORMATS[image.format]
                image.verify()
            with Image.open(BytesIO(content), formats=list(FORMATS)) as image:
                image.load()
        except (binascii.Error, UnicodeEncodeError, Image.DecompressionBombError, OSError, SyntaxError) as error:
            raise ValueError("Use uma imagem PNG, JPEG, WebP ou GIF válida.") from error

        self.checked_directory(self.directory)
        self.checked_directory(self.temporary)
        identifier = uuid4().hex
        path = self.directory / identifier
        with NamedTemporaryFile(dir=self.temporary, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, path)
            db.execute("INSERT INTO images VALUES(?, ?, ?, ?)", (identifier, mime, now, owner))
        finally:
            temporary.unlink(missing_ok=True)
        return {"id": identifier, "mime": mime}

    def file(self, identifier):
        path = self.directory / identifier
        if self.directory.resolve() != self.directory or path.is_symlink() or not path.is_file():
            raise FileNotFoundError(path)
        return path

    def reference(self, db, note, version, body, owner, now):
        # References in examples are conservative too, so cleanup cannot break a restored document.
        for identifier in set(IMAGE_DESTINATION.findall(body)):
            record = db.execute("SELECT staging_owner, created_at FROM images WHERE id = ?", (identifier,)).fetchone()
            if record is None or (record["staging_owner"] is not None and (
                record["staging_owner"] != owner or record["created_at"] <= now - STAGING_SECONDS
            )):
                raise ValueError("Uma imagem da nota não está disponível. Insira-a novamente.")
            try:
                self.file(identifier)
            except FileNotFoundError as error:
                raise ValueError("Uma imagem da nota não está disponível. Insira-a novamente.") from error
            db.execute("UPDATE images SET staging_owner = NULL WHERE id = ?", (identifier,))
            db.execute("INSERT INTO image_refs VALUES(?, ?, ?)", (note, version, identifier))

    def read(self, db, identifier, owner, now, history_seconds):
        record = db.execute("""SELECT mime FROM images i WHERE i.id = ? AND (
            (i.staging_owner = ? AND i.created_at > ?) OR EXISTS (
                SELECT 1 FROM image_refs r JOIN versions v ON v.note_id = r.note_id AND v.number = r.version
                JOIN notes n ON n.id = r.note_id LEFT JOIN trash t ON t.id = n.trash_id
                WHERE r.image_id = i.id AND (n.trash_id IS NULL OR t.expires_at > ?)
                AND (v.superseded_at IS NULL OR v.superseded_at > ? OR EXISTS (
                    SELECT 1 FROM notes_proposals p WHERE p.note_id = v.note_id
                    AND p.base_version = v.number AND p.resolved_at IS NULL
                ))
            ))""", (identifier, owner, now - STAGING_SECONDS, now, now - history_seconds)).fetchone()
        if record is None:
            raise FileNotFoundError(identifier)
        with self.file(identifier).open("rb") as stream:
            content = stream.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise FileNotFoundError(identifier)
        return {"content": base64.b64encode(content).decode("ascii"), "mime": record["mime"]}

    def cleanup(self, db, now):
        if self.directory.resolve() != self.directory:
            raise OSError("O diretório de imagens de Notas está fora da raiz.")
        rows = db.execute("""SELECT id FROM images WHERE (staging_owner IS NULL OR created_at <= ?)
            AND NOT EXISTS (SELECT 1 FROM image_refs WHERE image_id = images.id)""", (now - STAGING_SECONDS,)).fetchall()
        for row in rows:
            (self.directory / row["id"]).unlink(missing_ok=True)
            db.execute("DELETE FROM images WHERE id = ?", (row["id"],))
        if self.directory.is_dir():
            for file in self.directory.iterdir():
                if IMAGE_FILENAME.fullmatch(file.name) and file.lstat().st_mtime <= now - STAGING_SECONDS:
                    if not db.execute("SELECT 1 FROM images WHERE id = ?", (file.name,)).fetchone():
                        file.unlink(missing_ok=True)
        if self.temporary.is_dir() and self.temporary.resolve() == self.temporary:
            for file in self.temporary.glob("tmp*"):
                if file.is_file() and file.lstat().st_mtime <= now - STAGING_SECONDS:
                    file.unlink(missing_ok=True)
