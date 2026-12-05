"""Registro e snapshots de publicação do catálogo de Mini Apps."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import time
from typing import Any
from uuid import uuid4


SLUG_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
IDENTIFIER_PATTERN = re.compile(r"[a-f0-9]{32}", re.ASCII)
IMAGE_ID_PATTERN = re.compile(r"sha256:[a-f0-9]{64}", re.ASCII)
MANAGED_PARTS = Path(".onmyoji") / "mini-apps" / "releases"
STATIC_TYPES = frozenset({
    ".html", ".htm", ".css", ".js", ".mjs", ".json", ".webmanifest", ".txt", ".xml", ".wasm",
    ".svg", ".ico", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif",
    ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".ogg", ".wav", ".mp4", ".webm",
})
MAX_RELEASE_ENTRIES = 4096
MAX_RELEASE_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_DEPTH = 32
SOURCE_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
MUTABLE_FIELDS = {"title", "description", "root_path", "source_path", "image", "command"}


class CatalogError(ValueError):
    """Falha sanitizada do contrato de catálogo, com código RPC estável."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CatalogRelease:
    """Projeção interna da versão publicável, sem caminhos de origem."""

    app_id: str
    id: str
    slug: str
    kind: str
    path: Path
    image: str | None
    command: tuple[str, ...]
    revision: int
    image_id: str | None = None


def _slug(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 63 or not SLUG_PATTERN.fullmatch(value):
        raise CatalogError("invalid_slug", "Informe um slug de até 63 letras minúsculas, números ou hífens.")
    return value


def _text(value: Any, field: str, maximum: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise CatalogError("invalid_app", f"Campo {field} inválido.")
    return value.strip()


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directory(base: Path, relative: Path, *, create: bool = False) -> Path:
    current = base
    for part in relative.parts:
        current /= part
        if create:
            current.mkdir(exist_ok=True)
        info = current.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise CatalogError("invalid_directory", "O caminho deve conter apenas diretórios reais do workspace.")
    if current.resolve(strict=True) != current:
        raise CatalogError("invalid_directory", "O diretório deve permanecer no workspace.")
    return current


def _source_path(value: Any) -> Path:
    if not isinstance(value, str) or not value or ":" in value or "\\" in value or "\x00" in value:
        raise CatalogError("invalid_source", "Informe um diretório relativo em source_path.")
    path = Path(value)
    if path.is_absolute() or path.anchor or any(part.startswith(".") for part in path.parts):
        raise CatalogError("invalid_source", "O diretório de origem deve ficar dentro de root_path.")
    return path


def _safe_entry(name: str) -> bool:
    return (
        bool(name) and not name.startswith(".") and not name.endswith((" ", "."))
        and all(ord(char) >= 32 and char not in '<>:"\\|?*' for char in name)
        and not re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name.split(".", 1)[0])
    )


def static_file(root: Path, tail: str) -> tuple[Path, bool]:
    """Resolve um arquivo estático permitido e indica se a URL aponta para um índice de diretório."""
    parts = tail.removesuffix("/").split("/") if tail else []
    if any(not _safe_entry(part) for part in parts):
        raise CatalogError("invalid_source", "Recurso estático inválido.")
    relative = Path(*parts)
    parent = _directory(root, relative.parent)
    candidate = parent / relative.name
    info = candidate.lstat()
    is_index = stat.S_ISDIR(info.st_mode)
    if is_index:
        candidate = _directory(parent, Path(relative.name)) / "index.html"
        info = candidate.lstat()
    if (
        _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        or info.st_size > MAX_FILE_BYTES or candidate.suffix.lower() not in STATIC_TYPES
        or candidate.resolve(strict=True) != candidate or (tail.endswith("/") and not is_index)
    ):
        raise CatalogError("invalid_source", "Recurso estático inválido.")
    # FileResponse procura versões pré-comprimidas adjacentes sem passar pelo catálogo.
    for suffix in (".br", ".gz"):
        try:
            candidate.with_name(candidate.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise CatalogError("invalid_source", "O recurso estático possui uma variante comprimida não publicada.")
    return candidate, is_index


def _copy_tree(source: Path, destination: Path, *, static: bool) -> None:
    entries = total_bytes = 0

    def copy_directory(source_dir: Path, target_dir: Path, depth: int) -> None:
        nonlocal entries, total_bytes
        if depth > MAX_DEPTH or source_dir.resolve(strict=True) != source_dir or target_dir.resolve(strict=True) != target_dir:
            raise CatalogError("invalid_source", "A publicação excedeu a profundidade ou contém um elo inválido.")
        for child in source_dir.iterdir():
            entries += 1
            if entries > MAX_RELEASE_ENTRIES:
                raise CatalogError("release_too_large", "A publicação excedeu o limite de arquivos e diretórios.")
            info = child.lstat()
            if not _safe_entry(child.name) or _linked(info):
                raise CatalogError("invalid_source", "A publicação contém arquivo oculto, elo ou nome incompatível.")
            target = target_dir / child.name
            if stat.S_ISDIR(info.st_mode):
                target.mkdir()
                copy_directory(child, target, depth + 1)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (static and child.suffix.lower() not in STATIC_TYPES):
                raise CatalogError("invalid_source", "A publicação contém um tipo de arquivo incompatível.")
            total_bytes += info.st_size
            if info.st_size > MAX_FILE_BYTES or total_bytes > MAX_RELEASE_BYTES:
                raise CatalogError("release_too_large", "A publicação excedeu o limite de bytes.")
            descriptor = os.open(child, SOURCE_OPEN_FLAGS)
            with os.fdopen(descriptor, "rb") as original, target.open("xb") as output:
                opened = os.fstat(original.fileno())
                if not os.path.samestat(info, opened) or opened.st_nlink != 1 or child.resolve(strict=True) != child:
                    raise CatalogError("source_changed", "Um arquivo de origem mudou durante a publicação.")
                remaining = info.st_size
                while remaining:
                    block = original.read(min(remaining, 128 * 1024))
                    if not block:
                        break
                    output.write(block)
                    remaining -= len(block)
                if remaining or original.read(1) or os.fstat(original.fileno()).st_mtime_ns != info.st_mtime_ns:
                    raise CatalogError("source_changed", "Um arquivo de origem mudou durante a publicação.")
            if not static and os.name != "nt":
                target.chmod(0o644 | (info.st_mode & 0o111))

    copy_directory(source, destination, 0)


class CatalogStore:
    """Publica árvores copiadas por versão e mantém a ativação atômica por instância."""

    def __init__(self, root: Path, data_dir: Path, workspace: Callable[[], Path],
                 authorize_image: Callable[[str], str] | None = None):
        self.workspace, self.authorize_image = workspace, authorize_image
        configs = root.resolve() / "configs"
        data_dir = data_dir.resolve()
        if not data_dir.is_relative_to(configs):
            raise CatalogError("invalid_configuration", "O registro de Mini Apps deve permanecer em configs.")
        data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = data_dir / "catalog.sqlite3"
        with closing(self._connection()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS catalog (
                    id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
                    description TEXT NOT NULL, kind TEXT NOT NULL, root_path TEXT NOT NULL,
                    source_path TEXT NOT NULL, image TEXT, command TEXT NOT NULL,
                    external_enabled INTEGER NOT NULL DEFAULT 0, active_release TEXT,
                    previous_release TEXT, revision INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS releases (
                    id TEXT PRIMARY KEY, app_id TEXT NOT NULL REFERENCES catalog(id),
                    workspace TEXT NOT NULL, kind TEXT NOT NULL, image TEXT, image_id TEXT, command TEXT NOT NULL,
                    published_at REAL NOT NULL
                );
            """)

    def _connection(self) -> sqlite3.Connection:
        if self.db_path.exists() and self.db_path.resolve() != self.db_path:
            raise CatalogError("invalid_configuration", "O banco do catálogo deve ser um arquivo local.")
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def _workspace(self) -> Path:
        return self.workspace().resolve(strict=True)

    def _source(self, root_path: Any, source_path: Any, workspace: Path | None = None) -> Path:
        if not isinstance(root_path, str) or not root_path or "\x00" in root_path:
            raise CatalogError("invalid_source", "Informe root_path como subdiretório absoluto do workspace.")
        workspace = workspace or self._workspace()
        root = Path(root_path)
        try:
            relative = root.relative_to(workspace)
            if not relative.parts or any(part.startswith(".") for part in relative.parts):
                raise ValueError
            return _directory(workspace, relative / _source_path(source_path))
        except OSError:
            raise CatalogError("invalid_source", "O diretório indicado para a publicação não está disponível.") from None
        except CatalogError:
            raise
        except ValueError:
            raise CatalogError("invalid_source", "A origem deve ficar em um subdiretório do workspace.") from None

    @staticmethod
    def _lookup(db: sqlite3.Connection, slug: str) -> sqlite3.Row:
        app = db.execute("SELECT * FROM catalog WHERE slug = ?", (slug,)).fetchone()
        if app is None:
            raise CatalogError("app_not_found", "Mini App não encontrada no catálogo.")
        return app

    @staticmethod
    def _public(app: sqlite3.Row) -> dict[str, Any]:
        result = {key: app[key] for key in ("id", "slug", "title", "description", "kind", "active_release", "previous_release")}
        result["state"] = "published" if app["active_release"] else "draft"
        result["external_enabled"] = bool(app["external_enabled"])
        return result

    def _fields(self, values: dict[str, Any], kind: str) -> tuple[Any, ...]:
        if kind not in ("static", "backend"):
            raise CatalogError("invalid_app", "Informe static ou backend como tipo da Mini App.")
        title = _text(values.get("title"), "title", 120, required=True)
        description = _text(values.get("description", ""), "description", 600)
        source_path = _source_path(values.get("source_path", "public" if kind == "static" else "."))
        root_path = values.get("root_path")
        self._source(root_path, source_path.as_posix())
        image, command = values.get("image"), values.get("command")
        if kind == "backend":
            from .runtime import validate_backend

            try:
                validate_backend(image, command)
            except ValueError as error:
                raise CatalogError("invalid_backend", str(error)) from error
        elif image is not None or command is not None:
            raise CatalogError("invalid_app", "Imagem e comando são parâmetros de uma Mini App com backend.")
        return title, description, str(Path(root_path)), source_path.as_posix(), image, json.dumps(command)

    def _create(self, db: sqlite3.Connection, slug: str, params: dict[str, Any]) -> None:
        kind = params.get("kind", "static")
        fields = self._fields(params, kind)
        try:
            db.execute(
                """INSERT INTO catalog (id, slug, kind, title, description, root_path, source_path, image, command)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (uuid4().hex, slug, kind, *fields),
            )
        except sqlite3.IntegrityError:
            raise CatalogError("slug_in_use", "O slug já pertence a uma Mini App desta instância.") from None

    def _update(self, db: sqlite3.Connection, app: sqlite3.Row, values: Any) -> None:
        if not isinstance(values, dict) or not values or set(values) - MUTABLE_FIELDS:
            raise CatalogError("invalid_app", "Informe os campos de metadados ou origem a atualizar.")
        current = dict(app)
        current["command"] = json.loads(current["command"])
        current.update(values)
        fields = self._fields(current, app["kind"])
        db.execute(
            """UPDATE catalog SET title=?, description=?, root_path=?, source_path=?, image=?, command=?
               WHERE id=?""", (*fields, app["id"]),
        )

    def _release_path(self, workspace: Path, app_id: str, release_id: str) -> Path:
        if not IDENTIFIER_PATTERN.fullmatch(app_id) or not IDENTIFIER_PATTERN.fullmatch(release_id):
            raise CatalogError("invalid_release", "O identificador da publicação é inválido.")
        return _directory(workspace, MANAGED_PARTS / app_id / release_id)

    def _authorize_backend(self, image: str) -> str:
        if self.authorize_image is None:
            raise CatalogError("backend_unavailable", "O runtime isolado de Mini Apps está indisponível.")
        try:
            image_id = self.authorize_image(image)
        except ValueError as error:
            raise CatalogError("backend_unavailable", str(error)) from error
        if not isinstance(image_id, str) or not IMAGE_ID_PATTERN.fullmatch(image_id):
            raise CatalogError("backend_unavailable", "O ID da imagem aprovada é inválido.")
        return image_id

    def _publish(self, db: sqlite3.Connection, app: sqlite3.Row) -> None:
        image_id = self._authorize_backend(app["image"]) if app["kind"] == "backend" else None
        workspace = self._workspace()
        source = self._source(app["root_path"], app["source_path"], workspace)
        release_id = uuid4().hex
        target = _directory(workspace, MANAGED_PARTS / app["id"], create=True) / release_id
        target.mkdir()
        try:
            _copy_tree(source, target, static=app["kind"] == "static")
            if app["kind"] == "static" and not (target / "index.html").is_file():
                raise CatalogError("invalid_source", "Uma publicação estática precisa de index.html.")
            db.execute(
                """INSERT INTO releases (id, app_id, workspace, kind, image, image_id, command, published_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (release_id, app["id"], str(workspace), app["kind"], app["image"], image_id, app["command"], time.time()),
            )
            db.execute(
                """UPDATE catalog SET active_release=?, previous_release=COALESCE(active_release, previous_release),
                   revision=revision+1 WHERE id=?""", (release_id, app["id"]),
            )
            db.commit()
        except BaseException:
            if target.resolve() == target and target.is_relative_to(workspace / MANAGED_PARTS):
                shutil.rmtree(target, ignore_errors=True)
            raise

    def _rollback(self, db: sqlite3.Connection, app: sqlite3.Row) -> None:
        previous = self._load_release(db, app, app["previous_release"])
        if previous is None:
            raise CatalogError("release_not_found", "Nenhuma versão anterior está disponível neste workspace.")
        if previous.kind == "backend" and self._authorize_backend(previous.image) != previous.image_id:
            raise CatalogError("backend_unavailable", "A imagem aprovada mudou. Publique uma nova versão com a imagem atual.")
        db.execute(
            """UPDATE catalog SET active_release=?, previous_release=active_release,
               revision=revision+1 WHERE id=?""", (previous.id, app["id"]),
        )

    def _load_release(self, db: sqlite3.Connection, app: sqlite3.Row, release_id: str | None) -> CatalogRelease | None:
        if release_id is None:
            return None
        row = db.execute("SELECT * FROM releases WHERE id = ? AND app_id = ?", (release_id, app["id"])).fetchone()
        if row is None:
            return None
        try:
            workspace = self._workspace()
            if Path(row["workspace"]) != workspace:
                return None
            directory = self._release_path(workspace, app["id"], release_id)
        except (CatalogError, OSError, ValueError):
            return None
        return CatalogRelease(
            app["id"], row["id"], app["slug"], row["kind"], directory, row["image"],
            tuple(json.loads(row["command"]) or ()), app["revision"], row["image_id"],
        )

    def release(self, slug: str, *, external: bool = False) -> CatalogRelease | None:
        """Retorna a versão ativa e íntegra para a rota, exigindo exposição explícita se externa."""
        with closing(self._connection()) as db:
            app = db.execute("SELECT * FROM catalog WHERE slug = ?", (_slug(slug),)).fetchone()
            if app is None or (external and not app["external_enabled"]):
                return None
            return self._load_release(db, app, app["active_release"])

    def rpc(self, action: str, params: dict[str, Any]) -> Any:
        """Lista e inspeciona metadados seguros. Escritas exigem confirmação explícita."""
        with closing(self._connection()) as db:
            if action == "list":
                return [self._public(app) for app in db.execute("SELECT * FROM catalog ORDER BY title, slug")]
            slug = _slug(params.get("slug"))
            if action == "inspect":
                return self._public(self._lookup(db, slug))
            if params.get("confirm") is not True:
                raise CatalogError("confirmation_required", "Confirme a operação com confirm=true.")
            with db:
                db.execute("BEGIN IMMEDIATE")
                if action == "create":
                    self._create(db, slug, params)
                else:
                    self._mutate(db, action, self._lookup(db, slug), params)
                return self._public(self._lookup(db, slug))

    def _mutate(self, db: sqlite3.Connection, action: str, app: sqlite3.Row, params: dict[str, Any]) -> None:
        if action == "update":
            self._update(db, app, params.get("values"))
        elif action == "publish":
            self._publish(db, app)
        elif action == "rollback":
            self._rollback(db, app)
        elif action == "unpublish":
            db.execute(
                """UPDATE catalog SET previous_release=COALESCE(active_release, previous_release), active_release=NULL,
                   external_enabled=0, revision=revision+1 WHERE id=?""", (app["id"],),
            )
        elif action == "set-external":
            enabled = params.get("enabled")
            if type(enabled) is not bool:
                raise CatalogError("invalid_app", "Informe enabled como booleano.")
            if enabled and "expected_release" in params and params["expected_release"] != app["active_release"]:
                raise CatalogError("release_changed", "A versão ativa mudou. Confira a publicação antes de expor o aplicativo.")
            if enabled and self._load_release(db, app, app["active_release"]) is None:
                raise CatalogError("release_not_found", "Publique a Mini App antes de habilitar o acesso externo.")
            db.execute("UPDATE catalog SET external_enabled=? WHERE id=?", (enabled, app["id"]))
        else:
            raise CatalogError("invalid_action", "Operação do catálogo de Mini Apps desconhecida.")
