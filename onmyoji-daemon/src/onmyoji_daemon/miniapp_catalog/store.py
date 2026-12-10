"""Registro e publicação do catálogo de Mini Apps."""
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
import tomllib
from typing import Any
from uuid import uuid4

from ..state_layout import APPS_DIRECTORY, MINIAPPS_STATE, MINIAPPS_TMP


SLUG_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
CATALOG_DATABASE = MINIAPPS_STATE / "catalog.sqlite3"
IDENTIFIER_PATTERN = re.compile(r"[a-f0-9]{32}", re.ASCII)
IMAGE_ID_PATTERN = re.compile(r"sha256:[a-f0-9]{64}", re.ASCII)
MANAGED_PARTS = Path(".onmyoji") / "mini-apps" / "releases"
PUBLISH_TMP = MINIAPPS_TMP / "publish"
SQLITE_NAMES = re.compile(r"(?i)\.(?:sqlite\d*|db\d*|s3db)(?:-(?:wal|shm|journal))?$|-(?:wal|shm|journal)$")
SQLITE_HEADER = b"SQLite format 3\x00"
MANIFEST_NAME = "miniapp.toml"
MANIFEST_FIELDS = {"format_version", "slug", "title", "description", "kind", "source_path", "image", "command"}
MAX_MANIFEST_BYTES = 16 * 1024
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


def validate_publication_request(app: Any, params: dict[str, Any]) -> None:
    """Exige a origem e a revisão conferida após a primeira publicação do app."""
    has_history = app["revision"] > 0 or app["active_release"] is not None
    if has_history and not params.get("root_path"):
        raise CatalogError("publication_source_required", "Informe em root_path a cópia de trabalho que deseja republicar.")
    if "expected_revision" not in params:
        if has_history:
            raise CatalogError("publication_revision_required", "Informe a revision da cópia de fontes em expected_revision.")
        return
    revision = params["expected_revision"]
    if type(revision) is not int or revision < 0:
        raise CatalogError("invalid_revision", "Informe uma revisão inteira da publicação.")
    if revision != app["revision"]:
        raise CatalogError("release_changed", "A publicação mudou. Copie as fontes atuais e reaplique suas alterações antes de publicar.")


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
    data_path: Path | None = None
    tmp_path: Path | None = None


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


def _copy_tree(source: Path, destination: Path, *, public_path: Path | None = None,
               exclude_runtime: bool = False) -> None:
    entries = total_bytes = 0

    def copy_directory(source_dir: Path, target_dir: Path, depth: int) -> None:
        nonlocal entries, total_bytes
        if depth > MAX_DEPTH or source_dir.resolve(strict=True) != source_dir or target_dir.resolve(strict=True) != target_dir:
            raise CatalogError("invalid_source", "A publicação excedeu a profundidade ou contém um elo inválido.")
        for child in source_dir.iterdir():
            if depth == 0 and exclude_runtime and child.name in {"data", "tmp", "state", MANIFEST_NAME}:
                continue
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
            if (
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or SQLITE_NAMES.search(child.name)
                or (public_path is not None and child.is_relative_to(public_path) and child.suffix.lower() not in STATIC_TYPES)
            ):
                raise CatalogError("invalid_source", "A publicação contém um tipo de arquivo incompatível.")
            total_bytes += info.st_size
            if info.st_size > MAX_FILE_BYTES or total_bytes > MAX_RELEASE_BYTES:
                raise CatalogError("release_too_large", "A publicação excedeu o limite de bytes.")
            descriptor = os.open(child, SOURCE_OPEN_FLAGS)
            with os.fdopen(descriptor, "rb") as original, target.open("xb") as output:
                opened = os.fstat(original.fileno())
                if not os.path.samestat(info, opened) or opened.st_nlink != 1 or child.resolve(strict=True) != child:
                    raise CatalogError("source_changed", "Um arquivo de origem mudou durante a publicação.")
                if original.read(len(SQLITE_HEADER)) == SQLITE_HEADER:
                    raise CatalogError("invalid_source", "Bancos SQLite devem ficar em data/.")
                original.seek(0)
                remaining = info.st_size
                while remaining:
                    block = original.read(min(remaining, 128 * 1024))
                    if not block:
                        break
                    output.write(block)
                    remaining -= len(block)
                if remaining or original.read(1) or os.fstat(original.fileno()).st_mtime_ns != info.st_mtime_ns:
                    raise CatalogError("source_changed", "Um arquivo de origem mudou durante a publicação.")
            if os.name != "nt":
                target.chmod(0o644 | (info.st_mode & 0o111))

    copy_directory(source, destination, 0)


def _read_manifest(path: Path) -> dict[str, Any]:
    info = path.lstat()
    if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_MANIFEST_BYTES:
        raise CatalogError("invalid_source", "O manifesto do aplicativo deve ser um arquivo TOML local.")
    descriptor = os.open(path, SOURCE_OPEN_FLAGS)
    with os.fdopen(descriptor, "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())) or path.resolve(strict=True) != path:
            raise CatalogError("source_changed", "O manifesto mudou durante a publicação.")
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    try:
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError
        manifest = tomllib.loads(raw.decode("utf-8"))
    except ValueError as error:
        raise CatalogError("invalid_source", "O manifesto do aplicativo deve ser um TOML válido.") from error
    if set(manifest) - MANIFEST_FIELDS or type(manifest.get("format_version", 1)) is not int or manifest.get("format_version", 1) != 1:
        raise CatalogError("invalid_source", "O manifesto contém campos ou versão incompatíveis.")
    return manifest


def _write_manifest(path: Path, app: dict[str, Any]) -> None:
    fields = ("slug", "title", "description", "kind", "source_path", "image", "command")
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("format_version = 1\n")
        for field in fields:
            value = app.get(field)
            if value is not None:
                stream.write(f"{field} = {json.dumps(value, ensure_ascii=False)}\n")


def _replace(source: Path, destination: Path) -> None:
    """Tolera um bloqueio breve de arquivos recém-criados no Windows."""
    for delay in (0.02, 0.05, 0.12, 0):
        try:
            source.replace(destination)
            return
        except OSError as error:
            if not delay or getattr(error, "winerror", None) not in {5, 32, 33}:
                raise
            time.sleep(delay)


def require_published_app(root: Path, slug: str) -> None:
    """Confirma o estado persistido sem iniciar o runtime ou criar o catálogo."""
    if len(slug) > 63 or not SLUG_PATTERN.fullmatch(slug):
        raise ValueError("Escolha uma Mini App publicada.")
    path = root.resolve() / CATALOG_DATABASE
    try:
        if path.resolve() != path or not path.is_file():
            raise ValueError("O catálogo de Mini Apps está indisponível.")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            row = db.execute("""
                SELECT 1 FROM catalog JOIN releases ON releases.id = catalog.active_release
                WHERE catalog.slug = ? AND releases.app_id = catalog.id
            """, (slug,)).fetchone()
    except (OSError, sqlite3.Error) as error:
        raise ValueError("Não foi possível confirmar a publicação da Mini App.") from error
    if row is None:
        raise ValueError("Escolha uma Mini App publicada.")


class CatalogStore:
    """Publica o código em uma pasta ativa e conserva o estado privado de cada app."""

    def __init__(self, root: Path, data_dir: Path, workspace: Callable[[], Path],
                 authorize_image: Callable[[str], str] | None = None):
        self.root, self.workspace, self.authorize_image = root.resolve(), workspace, authorize_image
        data_dir = data_dir.resolve()
        if data_dir != self.root / MINIAPPS_STATE and not data_dir.is_relative_to(self.root / "configs"):
            raise CatalogError("invalid_configuration", "O registro de Mini Apps deve pertencer à instância.")
        self.root.mkdir(parents=True, exist_ok=True)
        directory = _directory(self.root, MINIAPPS_STATE, create=True)
        self.db_path = self.root / CATALOG_DATABASE
        self._migrate_catalog(directory / "legacy-catalog" / "catalog.sqlite3")
        if data_dir != directory:
            self._migrate_catalog(data_dir / "catalog.sqlite3")
        with closing(self._connection()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS catalog (
                    id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
                    description TEXT NOT NULL, kind TEXT NOT NULL, root_path TEXT NOT NULL,
                    source_path TEXT NOT NULL, image TEXT, command TEXT NOT NULL,
                    external_enabled INTEGER NOT NULL DEFAULT 0, active_release TEXT,
                    previous_release TEXT, revision INTEGER NOT NULL DEFAULT 0, legacy_data INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS releases (
                    id TEXT PRIMARY KEY, app_id TEXT NOT NULL REFERENCES catalog(id),
                    workspace TEXT NOT NULL, kind TEXT NOT NULL, image TEXT, image_id TEXT, command TEXT NOT NULL,
                    published_at REAL NOT NULL, source_path TEXT
                );
            """)
            if "source_path" not in {row["name"] for row in db.execute("PRAGMA table_info(releases)")}:
                db.execute("ALTER TABLE releases ADD COLUMN source_path TEXT")
            if "legacy_data" not in {row["name"] for row in db.execute("PRAGMA table_info(catalog)")}:
                db.execute("ALTER TABLE catalog ADD COLUMN legacy_data INTEGER NOT NULL DEFAULT 0")
                db.execute("""UPDATE catalog SET legacy_data=1 WHERE kind='backend' AND
                               EXISTS (SELECT 1 FROM releases WHERE app_id=catalog.id AND source_path IS NULL)""")
            apps = db.execute("SELECT * FROM catalog").fetchall()
            for app in apps:
                self._recover_publication(app)
                self._discard_legacy_releases(db, app)
            db.execute("UPDATE catalog SET previous_release=NULL WHERE previous_release IS NOT NULL")
            db.commit()

    def _migrate_catalog(self, legacy: Path) -> None:
        if self.db_path.exists() or not legacy.exists():
            return
        if _linked(legacy.lstat()) or legacy.resolve(strict=True) != legacy:
            raise CatalogError("invalid_configuration", "O catálogo SQLite legado deve ser um arquivo local.")
        temp = _directory(self.root, PUBLISH_TMP, create=True)
        candidate = temp / f"catalog-{uuid4().hex}.sqlite3"
        try:
            with closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as old, closing(sqlite3.connect(candidate)) as new:
                old.backup(new)
            _replace(candidate, self.db_path)
        finally:
            candidate.unlink(missing_ok=True)

    def _connection(self) -> sqlite3.Connection:
        if self.db_path.is_symlink() or (self.db_path.exists() and self.db_path.resolve() != self.db_path):
            raise CatalogError("invalid_configuration", "O banco do catálogo deve ser um arquivo local.")
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def _workspace(self) -> Path:
        return self.workspace().resolve(strict=True)

    def _workspace_root(self, root_path: Any, workspace: Path | None = None) -> Path:
        if not isinstance(root_path, str) or not root_path or "\x00" in root_path:
            raise CatalogError("invalid_source", "Informe root_path como subdiretório absoluto do workspace.")
        workspace = workspace or self._workspace()
        root = Path(root_path)
        try:
            relative = root.relative_to(workspace)
            if not relative.parts or any(part.startswith(".") for part in relative.parts):
                raise ValueError
            return _directory(workspace, relative)
        except OSError:
            raise CatalogError("invalid_source", "O diretório indicado para a publicação não está disponível.") from None
        except CatalogError:
            raise
        except ValueError:
            raise CatalogError("invalid_source", "A origem deve ficar em um subdiretório do workspace informado por mini_apps.diagnose.") from None

    @staticmethod
    def _application_source(source: Path) -> Path:
        try:
            info = (source / "app").lstat()
        except FileNotFoundError:
            return source
        if stat.S_ISREG(info.st_mode) and not _linked(info):
            return source
        try:
            (source / MANIFEST_NAME).lstat()
        except FileNotFoundError:
            if any(child.name not in {"app", "data", "tmp", "state"} for child in source.iterdir()):
                return source
        return _directory(source, Path("app"))

    def _source(self, root_path: Any, source_path: Any) -> Path:
        try:
            return _directory(self._application_source(self._workspace_root(root_path)), _source_path(source_path))
        except OSError:
            raise CatalogError("invalid_source", "O diretório indicado para a publicação não está disponível.") from None

    def _app_root(self, slug: str, *, create: bool = False) -> Path:
        return _directory(self.root, APPS_DIRECTORY / _slug(slug), create=create)

    def _runtime_root(self, slug: str, name: str, *, create: bool) -> Path:
        slug = _slug(slug)
        with closing(self._connection()) as db:
            self._lookup(db, slug)
        relative = APPS_DIRECTORY / slug / name
        try:
            return _directory(self.root, relative, create=create)
        except FileNotFoundError:
            if create:
                raise
            return self.root / relative

    def data_root(self, slug: str, *, create: bool = False) -> Path:
        """Confere a área de dados do app e a provisiona quando solicitado."""
        return self._runtime_root(slug, "data", create=create)

    def tmp_root(self, slug: str, *, create: bool = False) -> Path:
        """Confere a área temporária do app e a provisiona quando solicitado."""
        return self._runtime_root(slug, "tmp", create=create)

    def has_legacy_data(self, slug: str) -> bool:
        """Indica que o volume Docker anterior ainda precisa ser reconciliado."""
        with closing(self._connection()) as db:
            return bool(self._lookup(db, _slug(slug))["legacy_data"])

    def mark_data_migrated(self, slug: str) -> None:
        """Registra a migração confirmada pelo runtime."""
        with closing(self._connection()) as db, db:
            db.execute("UPDATE catalog SET legacy_data=0 WHERE slug=?", (_slug(slug),))

    @staticmethod
    def _optional_directory(root: Path, name: str) -> Path:
        try:
            return _directory(root, Path(name))
        except FileNotFoundError:
            return root / name

    @staticmethod
    def _lookup(db: sqlite3.Connection, slug: str) -> sqlite3.Row:
        app = db.execute("SELECT * FROM catalog WHERE slug = ?", (slug,)).fetchone()
        if app is None:
            raise CatalogError("app_not_found", "Mini App não encontrada no catálogo.")
        return app

    @staticmethod
    def _public(app: sqlite3.Row) -> dict[str, Any]:
        result = {key: app[key] for key in ("id", "slug", "title", "description", "kind", "active_release", "previous_release", "revision")}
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

    def _discard_legacy_releases(self, db: sqlite3.Connection, app: sqlite3.Row) -> None:
        old = db.execute(
            "SELECT * FROM releases WHERE app_id=? AND id IS NOT ?", (app["id"], app["active_release"]),
        ).fetchall()
        for release in old:
            if release["source_path"] is None:
                try:
                    workspace = self._workspace()
                    if Path(release["workspace"]) == workspace:
                        path = self._release_path(workspace, app["id"], release["id"])
                        shutil.rmtree(path)
                except (OSError, CatalogError, ValueError):
                    # A árvore anterior pode estar inacessível em uma instância relocada.
                    continue
            db.execute("DELETE FROM releases WHERE id=?", (release["id"],))

    def _stage_path(self, app_id: str, *, create: bool = False) -> Path:
        if not IDENTIFIER_PATTERN.fullmatch(app_id):
            raise CatalogError("invalid_app", "Identificador da Mini App inválido.")
        return _directory(self.root, PUBLISH_TMP / app_id, create=create)

    def _recover_publication(self, app: sqlite3.Row) -> None:
        try:
            stage = self._stage_path(app["id"])
        except FileNotFoundError:
            return
        journal = stage / "publication.json"
        try:
            operation = json.loads(journal.read_text(encoding="utf-8"))
        except FileNotFoundError:
            shutil.rmtree(stage)
            return
        if app["active_release"] != operation["activation"]:
            self._restore_previous(app["slug"], stage, operation)
        shutil.rmtree(stage)

    def _restore_previous(self, slug: str, stage: Path, operation: dict[str, Any]) -> None:
        root = self._app_root(slug)
        for name in ("app", MANIFEST_NAME):
            backup = stage / ("old-" + name)
            candidate = stage / ("next-" + name)
            active = root / name
            if backup.exists() or (not operation[name] and not candidate.exists()):
                if active.exists():
                    _replace(active, stage / ("discard-" + name))
                if backup.exists():
                    _replace(backup, active)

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

    def _publication_input(self, app: sqlite3.Row, root_path: Any) -> tuple[Path, dict[str, Any]]:
        root = self._workspace_root(root_path)
        source = self._application_source(root)
        values = dict(app)
        values["root_path"] = str(root)
        values["command"] = json.loads(app["command"])
        try:
            manifest = _read_manifest(root / MANIFEST_NAME)
        except FileNotFoundError:
            manifest = {}
        if manifest.get("slug", app["slug"]) != app["slug"] or manifest.get("kind", app["kind"]) != app["kind"]:
            raise CatalogError("invalid_app", "Slug e tipo do manifesto devem corresponder ao catálogo.")
        values.update(manifest)
        fields = self._fields(values, app["kind"])
        for key, value in zip(("title", "description", "root_path", "source_path", "image"), fields[:5]):
            values[key] = value
        values["command"] = json.loads(fields[5])
        return source, values

    def _publish(self, db: sqlite3.Connection, app: sqlite3.Row, root_path: Any) -> None:
        source, values = self._publication_input(app, root_path)
        static = app["kind"] == "static"
        image_id = None if static else self._authorize_backend(values["image"])
        root = self._app_root(app["slug"], create=True)
        _directory(root, Path("data"), create=True)
        _directory(root, Path("tmp"), create=True)
        self._recover_publication(app)
        stage = self._stage_path(app["id"], create=True)
        candidate = _directory(stage, Path("next-app"), create=True)
        activation = uuid4().hex
        operation = {"activation": activation}
        journal = stage / "publication.json"
        ready = False
        try:
            path_from_code = _source_path(values["source_path"])
            _copy_tree(
                source, candidate, public_path=source / path_from_code if static else None,
                exclude_runtime=source == Path(values["root_path"]),
            )
            if static and not (candidate / path_from_code / "index.html").is_file():
                raise CatalogError("invalid_source", "Uma publicação estática precisa de index.html.")
            _write_manifest(stage / ("next-" + MANIFEST_NAME), values)
            for name in ("app", MANIFEST_NAME):
                active = root / name
                try:
                    info = active.lstat()
                except FileNotFoundError:
                    operation[name] = False
                    continue
                expected = stat.S_ISDIR(info.st_mode) if name == "app" else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                if _linked(info) or not expected or active.resolve(strict=True) != active:
                    raise CatalogError("invalid_directory", "A pasta ativa ou manifesto possui um elo inválido.")
                operation[name] = True
            candidate_journal = stage / "publication.new"
            with candidate_journal.open("x", encoding="utf-8") as stream:
                json.dump(operation, stream)
                stream.flush()
                os.fsync(stream.fileno())
            _replace(candidate_journal, journal)
            ready = True
            for name in ("app", MANIFEST_NAME):
                active = root / name
                if operation[name]:
                    _replace(active, stage / ("old-" + name))
                _replace(stage / ("next-" + name), active)
            command = json.dumps(values["command"])
            db.execute(
                """INSERT INTO releases (id, app_id, workspace, kind, image, image_id, command, published_at, source_path)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (activation, app["id"], "", app["kind"], values["image"], image_id, command, time.time(), values["source_path"]),
            )
            db.execute(
                """UPDATE catalog SET active_release=?, previous_release=NULL, revision=revision+1,
                   title=?, description=?, root_path=?, source_path=?, image=?, command=? WHERE id=?""",
                (activation, values["title"], values["description"], values["root_path"], values["source_path"],
                 values["image"], command, app["id"]),
            )
            db.commit()
        except BaseException:
            if ready:
                self._restore_previous(app["slug"], stage, operation)
            shutil.rmtree(stage, ignore_errors=True)
            raise
        shutil.rmtree(stage, ignore_errors=True)
        self._discard_legacy_releases(db, self._lookup(db, app["slug"]))

    def _load_release(self, db: sqlite3.Connection, app: sqlite3.Row, release_id: str | None) -> CatalogRelease | None:
        if release_id is None:
            return None
        row = db.execute("SELECT * FROM releases WHERE id = ? AND app_id = ?", (release_id, app["id"])).fetchone()
        if row is None:
            return None
        data_path = tmp_path = None
        try:
            if row["source_path"] is None:
                workspace = self._workspace()
                if Path(row["workspace"]) != workspace:
                    return None
                directory = self._release_path(workspace, app["id"], release_id)
            else:
                root = self._app_root(app["slug"])
                directory = _directory(root, Path("app") / _source_path(row["source_path"]))
                data_path = self._optional_directory(root, "data")
                tmp_path = self._optional_directory(root, "tmp")
        except (CatalogError, OSError, ValueError):
            return None
        return CatalogRelease(
            app["id"], row["id"], app["slug"], row["kind"], directory, row["image"],
            tuple(json.loads(row["command"]) or ()), app["revision"], row["image_id"], data_path, tmp_path,
        )

    def _copy_source(self, db: sqlite3.Connection, app: sqlite3.Row, target_path: Any) -> dict[str, str | int]:
        workspace = self._workspace()
        if not isinstance(target_path, str) or not target_path or "\x00" in target_path:
            raise CatalogError("invalid_source", "Informe um novo subdiretório absoluto do workspace em target_path.")
        target = Path(target_path)
        try:
            relative = target.relative_to(workspace)
            if not relative.parts or any(not _safe_entry(part) for part in relative.parts):
                raise ValueError
            parent = _directory(workspace, relative.parent, create=True)
        except (OSError, ValueError) as error:
            raise CatalogError("invalid_source", "O destino da cópia deve ficar no workspace informado por mini_apps.diagnose.") from error
        try:
            canonical = self._app_root(app["slug"])
            source = _directory(canonical, Path("app"))
            manifest = _read_manifest(canonical / MANIFEST_NAME)
            subdirectory = Path()
        except FileNotFoundError:
            legacy = self._load_release(db, app, app["active_release"])
            if legacy is None or legacy.data_path is not None:
                raise CatalogError("release_not_found", "Publique a Mini App antes de copiar seu código.") from None
            source = legacy.path
            manifest = dict(app)
            manifest.update(command=list(legacy.command) if legacy.kind == "backend" else None, image=legacy.image)
            subdirectory = _source_path(app["source_path"])
        target = parent / relative.name
        try:
            target.mkdir()
        except FileExistsError as error:
            raise CatalogError("target_exists", "O destino da cópia já existe no workspace.") from error
        try:
            destination = _directory(target, Path("app") / subdirectory, create=True)
            _copy_tree(source, destination)
            _write_manifest(target / MANIFEST_NAME, manifest)
        except BaseException:
            if target.resolve() == target and target.is_relative_to(workspace):
                shutil.rmtree(target, ignore_errors=True)
            raise
        return {"slug": app["slug"], "target_path": str(target), "root_path": str(target), "revision": app["revision"]}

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
            if action == "copy-source":
                return self._copy_source(db, self._lookup(db, slug), params.get("target_path"))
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
            validate_publication_request(app, params)
            self._publish(db, app, params.get("root_path", app["root_path"]))
        elif action == "rollback":
            raise CatalogError("git_required", "Restaure as fontes do commit desejado no Git e publique novamente.")
        elif action == "unpublish":
            db.execute(
                """UPDATE catalog SET previous_release=NULL, active_release=NULL,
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
