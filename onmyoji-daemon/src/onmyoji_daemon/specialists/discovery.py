"""Descoberta limitada a duas camadas e leitura confinada às raízes do operador."""
from __future__ import annotations

from hashlib import sha256
from itertools import islice
import os
from pathlib import Path
import re
import stat
from types import SimpleNamespace

from .manifest import Package, SpecialistError, read_package


_SIBLING_LINK = re.compile(rb"\]\((\.\./[^\s)#]+)")
_MAX_FILE = 4 * 1024 * 1024
_MAX_PACKAGE = 32 * 1024 * 1024


def _link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _ignored(path: Path) -> bool:
    return path.name.startswith(".") or path.name == "__pycache__" or ".proposed" in path.name.casefold()


def _stamp(path: Path) -> tuple[int, int, int]:
    info = path.lstat()
    return info.st_ino, info.st_mtime_ns, info.st_size


class CatalogDirectories:
    """Usa a mesma política de diretórios locais do Gateway, sempre em modo de leitura."""

    def __init__(self, root: Path):
        from ..web_conversations.projects import _mounted_file_systems

        self.settings = SimpleNamespace(root=root, sandbox="read-only")
        self.mounts = {} if os.name == "nt" else _mounted_file_systems()

    def _local(self, path: Path) -> bool:
        from ..web_conversations.project_browser import _VIRTUAL_FILE_SYSTEMS
        from ..web_conversations.projects import _file_system_type, _network_mount

        if path.drive.startswith("\\\\") or not path.is_absolute() or ".." in path.parts:
            return False
        if _network_mount(path, self.mounts) or _file_system_type(path, self.mounts) in _VIRTUAL_FILE_SYSTEMS:
            return False
        return not any(path.is_relative_to(self.settings.root / sub) for sub in ("tmp", ".git", "shikigami-skills"))

    def root(self, value: str) -> Path:
        from ..web_conversations.projects import validate_project_workspace

        try:
            path = Path(value)
            if not self._local(path) or any(_link(item.lstat()) for item in (*reversed(path.parents), path)):
                raise ValueError
            directory = validate_project_workspace(self.settings, value)
            if directory == directory.parent or not self._local(directory):
                raise ValueError
            return directory
        except (OSError, ValueError, RuntimeError) as error:
            raise SpecialistError("invalid_specialist_root", "Escolha uma pasta local absoluta e acessível, "
                                  "fora dos dados internos da instância, sem links ou junções.") from error

    def browse(self, data: dict) -> dict:
        from ..web_conversations.project_browser import browse_project_workspaces

        if not isinstance(data, dict) or data.keys() - {"path", "after"}:
            raise SpecialistError("invalid_request", "Consulta de pastas inválida.")
        path = data.get("path")
        try:
            if path is not None and (not isinstance(path, str) or not self._local(Path(path))
                                     or any(_link(item.lstat()) for item in (*reversed(Path(path).parents), Path(path)))):
                raise ValueError
            page = browse_project_workspaces(self.settings, path, after=data.get("after"))
        except (OSError, ValueError, RuntimeError) as error:
            raise SpecialistError("invalid_specialist_root", "Não foi possível abrir a pasta indicada.") from error
        directories = [{"name": item["name"], "path": item["workspace"]} for item in page["directories"]
                       if self._local(Path(item["workspace"]))]
        return {"path": page["workspace"], "parent": page["parent"], "next_cursor": page["after"],
                "selectable": page["selectable"] and bool(page["parent"]), "directories": directories}

    def _entries(self, directory: Path):
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                if _ignored(path) or (self.mounts and path in self.mounts):
                    continue
                info = entry.stat(follow_symlinks=False)
                if not _link(info):
                    yield path, info

    def candidates(self, root: Path, diagnostics: list, *, parent: Path | None = None):
        directory = parent or root
        try:
            for path, info in self._entries(directory):
                if not stat.S_ISDIR(info.st_mode):
                    continue
                try:
                    (path / "specialist.toml").lstat()
                except FileNotFoundError:
                    if parent is None:
                        yield from self.candidates(root, diagnostics, parent=path)
                except OSError:
                    diagnostics.append(_unreadable(path))
                else:
                    yield path, parent.name if parent else ""
        except OSError:
            diagnostics.append(_unreadable(directory))

    def _files(self, directory: Path, depth: int = 0):
        if depth > 12:
            raise SpecialistError("invalid_package", "Muitos níveis de subpastas no pacote.")
        for path, info in self._entries(directory):
            if stat.S_ISDIR(info.st_mode):
                yield from self._files(path, depth + 1)
            elif stat.S_ISREG(info.st_mode):
                yield path

    def _sibling(self, root: Path, path: Path, target: bytes) -> Path | None:
        candidate = Path(os.path.normpath(path.parent / target.decode("utf-8")))
        if not candidate.is_relative_to(root):
            return None
        try:
            relative = candidate.relative_to(root)
            for index in range(len(relative.parts)):
                item = root.joinpath(*relative.parts[:index + 1])
                if _ignored(item) or item in self.mounts or _link(item.lstat()):
                    return None
            info = candidate.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and candidate.name != "profile.png":
                return candidate
        except FileNotFoundError:
            pass
        return None

    def package(self, root: Path, directory: Path, category: str) -> Package:
        """Assina os arquivos locais e referências irmãs sem congelar o conteúdo entre envios."""
        for _ in range(2):
            pending = list(islice(self._files(directory), 1025))
            if len(pending) > 1024:
                raise SpecialistError("invalid_package", "Muitos arquivos no pacote de especialista.")
            seen, digests, files = {}, {}, {}
            size = 0
            while pending:
                path = pending.pop()
                if path in seen:
                    continue
                info = path.lstat()
                if _link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise OSError
                if info.st_size > _MAX_FILE or size + info.st_size > _MAX_PACKAGE or len(seen) >= 1024:
                    raise SpecialistError("invalid_package", "O pacote excede os limites de leitura do catálogo.")
                with path.open("rb") as stream:
                    if not os.path.samestat(info, os.fstat(stream.fileno())):
                        raise OSError
                    data = stream.read(_MAX_FILE + 1)
                size += len(data)
                seen[path] = (info.st_ino, info.st_mtime_ns, len(data))
                if path.parent == directory:
                    files[path.name] = data
                if path != directory / "profile.png":
                    digests[str(path)] = sha256(data).digest()
                if path.suffix == ".md":
                    for link in set(_SIBLING_LINK.findall(data)):
                        sibling = self._sibling(root, path, link)
                        if sibling is not None:
                            pending.append(sibling)
            if all(_stamp(path) == stamp for path, stamp in seen.items()):
                digest = sha256()
                for name, file_hash in sorted(digests.items()):
                    digest.update(name.encode("utf-8") + b"\0" + file_hash)
                return read_package(directory, category, files, digest.hexdigest())
        raise SpecialistError("unstable_package", "Os arquivos mudaram durante a leitura. Tente novamente.")


def _unreadable(path: Path) -> dict:
    return {"path": str(path), "code": "unreadable", "message": "Não foi possível ler o diretório ou seus arquivos."}


def discover(instance: Path, roots: list[str], target: str | None = None) -> tuple[dict[str, Package], list[dict]]:
    directories = CatalogDirectories(instance)
    diagnostics, candidates = [], {}
    for value in roots:
        try:
            root = directories.root(value)
        except SpecialistError as error:
            diagnostics.append({"path": value, "code": error.code, "message": str(error)})
            continue
        for directory, category in directories.candidates(root, diagnostics):
            if target is None or target == directory.name:
                candidates.setdefault(directory.name, {}).setdefault(directory, (root, category))
    packages, by_root = {}, {}
    for identifier, origins in candidates.items():
        if len(origins) > 1:
            for path in origins:
                diagnostics.append({"path": str(path), "code": "duplicate_specialist",
                                    "message": "ID repetido em pastas distintas. Mantenha apenas uma origem."})
            continue
        path, (root, category) = next(iter(origins.items()))
        try:
            packages[identifier] = directories.package(root, path, category)
            by_root.setdefault(root, []).append(identifier)
        except SpecialistError as error:
            diagnostics.append({"path": str(path), "code": error.code, "message": str(error)})
        except (OSError, UnicodeError, RuntimeError):
            diagnostics.append(_unreadable(path))
    # As referências também podem aparecer em texto livre e em templates. A revisão
    # profissional cobre a raiz inteira. O retrato possui revisão visual independente.
    for identifiers in by_root.values():
        if len(identifiers) > 1:
            revisions = [packages[key].card["revision"] for key in sorted(identifiers)]
            shared = sha256("".join(revisions).encode()).digest()
            for key in identifiers:
                card = packages[key].card
                card["revision"] = sha256(shared + card["revision"].encode()).hexdigest()
    return packages, diagnostics
