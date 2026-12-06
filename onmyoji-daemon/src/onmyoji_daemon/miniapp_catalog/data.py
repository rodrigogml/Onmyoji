"""Transferências delimitadas da área persistente de um Mini App."""
from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO
from uuid import uuid4

from ..config_publication import publish_file
from ..state_layout import APPS_DIRECTORY, MINIAPPS_TMP


DATA_BYTES = 1024 * 1024 * 1024
DATA_ENTRIES = 8192
DATA_DEPTH = 32
READ_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
DIGEST = re.compile(r"[a-f0-9]{64}", re.ASCII)
BACKUP_ID = re.compile(r"[a-f0-9]{32}", re.ASCII)
STAGING_PATH = MINIAPPS_TMP / "data-restores"


class DataTransferError(ValueError):
    """Erro de transferência sem exposição de conteúdo ou caminhos privados."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _component(name: str) -> bool:
    return (
        name not in ("", ".", "..")
        and not name.endswith((" ", "."))
        and all(ord(char) >= 32 and ord(char) != 127 and char not in '<>:"/\\|?*' for char in name)
        and not re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name.split(".", 1)[0])
    )


def _real_directory(path: Path) -> os.stat_result:
    info = path.lstat()
    if _linked(info) or not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path:
        raise DataTransferError("invalid_data_path", "A transferência exige diretórios reais, sem elos.")
    return info


def _directory(base: Path, relative: Path, *, create: bool = False) -> Path:
    _real_directory(base)
    current = base
    for part in relative.parts:
        if not _component(part):
            raise DataTransferError("invalid_data_path", "O caminho da transferência contém um nome incompatível.")
        current /= part
        if create:
            current.mkdir(mode=0o700, exist_ok=True)
        _real_directory(current)
    return current


def _sync_directory(path: Path) -> None:
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _data_error() -> DataTransferError:
    return DataTransferError("data_io", "Não foi possível transferir os dados. Confira o espaço e as permissões.")


def _recovery_error() -> DataTransferError:
    return DataTransferError("data_recovery_required", "A restauração anterior precisa ser recuperada antes de abrir o Mini App.")


def _scan(source: Path, slug: str, target: Path | None = None, *, durable: bool = False) -> str:
    """Calcula uma revisão pelo conteúdo dos arquivos e pela árvore de diretórios."""
    digest = hashlib.sha256(b"onmyoji-mini-app-data-v1\x00" + slug.encode("ascii") + b"\x00")
    source_device = _real_directory(source).st_dev
    entries = total = 0

    def visit(directory: Path, output: Path | None, depth: int) -> None:
        nonlocal entries, total
        before = _real_directory(directory)
        if depth > DATA_DEPTH:
            raise DataTransferError("data_too_large", "Os dados excedem a profundidade da transferência.")
        if output is not None:
            _real_directory(output)
        for child in sorted(directory.iterdir(), key=lambda item: item.name):
            entries += 1
            if entries > DATA_ENTRIES:
                raise DataTransferError("data_too_large", "Os dados excedem o limite de arquivos e diretórios.")
            if not _component(child.name):
                raise DataTransferError("invalid_data_path", "Os dados contêm um nome incompatível.")
            info = child.lstat()
            if _linked(info) or info.st_dev != source_device:
                raise DataTransferError("invalid_data_path", "Os dados contêm um elo ou ponto de montagem incompatível.")

            name = child.relative_to(source).as_posix().encode("utf-8")
            if output is not None:
                _real_directory(output)
            destination = output / child.name if output is not None else None
            if stat.S_ISDIR(info.st_mode):
                digest.update(b"d" + len(name).to_bytes(4, "big") + name)
                if destination is not None:
                    destination.mkdir(mode=0o700)
                visit(child, destination, depth + 1)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise DataTransferError("invalid_data_path", "Os dados contêm um arquivo especial ou elo físico.")
            total += info.st_size
            if total > DATA_BYTES:
                raise DataTransferError("data_too_large", "Os dados excedem o limite de bytes da transferência.")
            digest.update(b"f" + len(name).to_bytes(4, "big") + name + info.st_size.to_bytes(8, "big"))
            with os.fdopen(os.open(child, READ_FLAGS), "rb") as incoming:
                opened = os.fstat(incoming.fileno())
                if not os.path.samestat(info, opened) or opened.st_nlink != 1 or child.resolve(strict=True) != child:
                    raise DataTransferError("data_changed", "Um arquivo mudou durante a transferência.")
                if destination is None:
                    _read_file(incoming, info, digest)
                else:
                    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                    with os.fdopen(descriptor, "wb") as outgoing:
                        _read_file(incoming, info, digest, outgoing)
                        if durable:
                            outgoing.flush()
                            os.fsync(outgoing.fileno())
        after = _real_directory(directory)
        if not os.path.samestat(before, after) or after.st_mtime_ns != before.st_mtime_ns:
            raise DataTransferError("data_changed", "Um diretório mudou durante a transferência.")
        if output is not None and durable:
            _sync_directory(output)

    visit(source, target, 0)
    return digest.hexdigest()


def _read_file(incoming: BinaryIO, info: os.stat_result, digest, outgoing: BinaryIO | None = None) -> None:
    remaining = info.st_size
    while remaining:
        block = incoming.read(min(remaining, 128 * 1024))
        if not block:
            break
        digest.update(block)
        if outgoing is not None:
            outgoing.write(block)
        remaining -= len(block)
    if remaining or incoming.read(1) or os.fstat(incoming.fileno()).st_mtime_ns != info.st_mtime_ns:
        raise DataTransferError("data_changed", "Um arquivo mudou durante a transferência.")


class AppDataTransfer:
    """Copia e restaura dados sem incorporar estado local à publicação.

    A chamada deve ter exclusividade sobre os dados do app. Um marcador no
    estado da instância permite recuperar a árvore original se houver interrupção
    depois que ela sair do caminho ativo.
    """

    def __init__(self, root: Path, workspace: Callable[[], Path]):
        self.root = root.resolve()
        self.workspace = workspace

    def _data_path(self, slug: str, data_path: Path) -> Path:
        if not isinstance(slug, str) or len(slug) > 63 or not SLUG.fullmatch(slug):
            raise DataTransferError("invalid_data_path", "Identificador de Mini App inválido.")
        if data_path != self.root / APPS_DIRECTORY / slug / "data":
            raise DataTransferError("invalid_data_path", "A operação exige a área de dados gerenciada desta Mini App.")
        return _directory(self.root, data_path.parent.relative_to(self.root)) / "data"

    def _workspace_location(self, raw_path: str) -> tuple[Path, Path]:
        if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
            raise DataTransferError("invalid_data_path", "Informe um caminho absoluto abaixo do workspace.")
        workspace = self.workspace().resolve(strict=True)
        try:
            relative = Path(raw_path).relative_to(workspace)
        except ValueError as error:
            raise DataTransferError("invalid_data_path", "Informe um caminho absoluto abaixo do workspace.") from error
        if not relative.parts or any(not _component(part) for part in relative.parts):
            raise DataTransferError("invalid_data_path", "Informe um caminho absoluto abaixo do workspace.")
        candidate = workspace / relative
        if candidate.is_relative_to(self.root) or self.root.is_relative_to(candidate):
            raise DataTransferError("invalid_data_path", "Use um caminho fora da estrutura da instância.")
        parent = _directory(workspace, relative.parent)
        return workspace, parent / relative.name

    def copy(self, slug: str, data_path: Path, target_path: str) -> dict[str, str]:
        """Copia para um diretório novo e entrega a revisão exigida para restaurar."""
        try:
            data_path = self._data_path(slug, data_path)
            self.recover(slug, data_path)
            _real_directory(data_path)
            workspace, target = self._workspace_location(target_path)
            try:
                target.mkdir(mode=0o700)
            except FileExistsError as error:
                raise DataTransferError("data_target_exists", "Escolha um destino novo no workspace.") from error
            identity = _real_directory(target)
            try:
                revision = _scan(data_path, slug, target)
            except BaseException:
                if target.is_relative_to(workspace):
                    try:
                        if os.path.samestat(identity, _real_directory(target)):
                            shutil.rmtree(target)
                    except (OSError, DataTransferError):
                        pass
                raise
        except (OSError, UnicodeError) as error:
            raise _data_error() from error
        return {"slug": slug, "data_path": str(target), "data_revision": revision}

    def _marker(self, slug: str) -> Path | None:
        if not isinstance(slug, str) or len(slug) > 63 or not SLUG.fullmatch(slug):
            raise DataTransferError("invalid_data_path", "Identificador de Mini App inválido.")
        try:
            path = _directory(self.root, APPS_DIRECTORY / slug / "state" / "backups") / "pending.json"
            info = path.lstat()
        except FileNotFoundError:
            return None
        if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1024:
            raise _recovery_error()
        return path

    def needs_recovery(self, slug: str) -> bool:
        """Identifica uma restauração pendente sem criar diretórios."""
        return self._marker(slug) is not None

    def recover(self, slug: str, data_path: Path) -> bool:
        """Recupera um estado interrompido e informa se o novo conjunto já estava ativo."""
        try:
            marker = self._marker(slug)
            if marker is None:
                return False
            data_path = self._data_path(slug, data_path)
            with marker.open("rb") as stream:
                record = json.loads(stream.read(1025))
            backup_id, revision = record["backup_id"], record["data_revision"]
            if not BACKUP_ID.fullmatch(backup_id) or not DIGEST.fullmatch(revision):
                raise _recovery_error()
            backup = _directory(marker.parent, Path(backup_id)) / "data"
            if backup.exists() or backup.is_symlink():
                _real_directory(backup)
                try:
                    _real_directory(data_path)
                except FileNotFoundError:
                    backup.rename(data_path)
                    _sync_directory(data_path.parent)
                    _sync_directory(backup.parent)
                    installed = False
                else:
                    if _scan(data_path, slug) != revision:
                        raise _recovery_error()
                    installed = True
            else:
                _real_directory(data_path)
                installed = False
            marker.unlink()
            _sync_directory(marker.parent)
            if not installed:
                try:
                    backup.parent.rmdir()
                except OSError:
                    pass
            return installed
        except (OSError, KeyError, TypeError, ValueError) as error:
            raise _recovery_error() from error

    def restore(self, slug: str, data_path: Path, source_path: str, expected_revision: str) -> dict[str, Any]:
        """Substitui uma árvore de dados somente se a revisão ativa ainda coincidir."""
        if not isinstance(expected_revision, str) or not DIGEST.fullmatch(expected_revision):
            raise DataTransferError("invalid_data_revision", "Informe a revisão devolvida pela cópia dos dados.")
        try:
            data_path = self._data_path(slug, data_path)
            self.recover(slug, data_path)
            _real_directory(data_path)
            _workspace, source = self._workspace_location(source_path)
            _real_directory(source)
            staging = _directory(self.root, STAGING_PATH, create=True)
            with TemporaryDirectory(dir=staging) as operation:
                directory = Path(operation)
                candidate = directory / "data"
                candidate.mkdir(mode=0o700)
                revision = _scan(source, slug, candidate, durable=True)
                current = _scan(data_path, slug)
                if current != expected_revision:
                    raise DataTransferError("data_changed", "Os dados ativos mudaram. Faça uma nova cópia antes de restaurar.")
                if current == revision:
                    return {"slug": slug, "data_revision": current, "backup_id": None}

                backup_id = uuid4().hex
                parent = _directory(self.root, APPS_DIRECTORY / slug / "state" / "backups", create=True)
                backup = parent / backup_id
                backup.mkdir(mode=0o700)
                marker = parent / "pending.json"
                prepared = directory / "pending.json"
                with prepared.open("xb") as stream:
                    stream.write(json.dumps({"backup_id": backup_id, "data_revision": revision}).encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                publish_file(prepared, marker)
                _sync_directory(parent)
                try:
                    data_path.rename(backup / "data")
                    _sync_directory(backup)
                    _sync_directory(data_path.parent)
                    candidate.rename(data_path)
                    _sync_directory(data_path.parent)
                except OSError:
                    if not self.recover(slug, data_path):
                        raise
                else:
                    try:
                        marker.unlink()
                        _sync_directory(parent)
                    except OSError as error:
                        raise _recovery_error() from error
                return {"slug": slug, "data_revision": revision, "backup_id": backup_id}
        except (OSError, UnicodeError) as error:
            raise _data_error() from error
