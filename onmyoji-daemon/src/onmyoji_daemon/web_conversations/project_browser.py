"""Navegação de diretórios locais com as permissões da conta do Gateway."""
from __future__ import annotations

from heapq import nsmallest
import os
from pathlib import Path
import stat
from string import ascii_uppercase

from .projects import (_absolute_workspace, _directory_access, _file_system_type, _mounted_file_systems,
                       _network_mount, _protected_workspaces)
from .repository import WebConversationError


_PAGE_SIZE = 80
_VIRTUAL_FILE_SYSTEMS = frozenset({"autofs", "cgroup", "cgroup2", "debugfs", "devpts", "devtmpfs",
                                   "efivarfs", "fuse.gvfsd-fuse", "mqueue", "proc", "securityfs", "sysfs", "tracefs"})


def _local_roots() -> list[Path]:
    if os.name != "nt":
        return [Path("/")]

    from ctypes import windll

    kernel = windll.kernel32
    available = kernel.GetLogicalDrives()
    roots = [Path(f"{letter}:\\") for index, letter in enumerate(ascii_uppercase) if available & (1 << index)]
    return [root for root in roots if kernel.GetDriveTypeW(str(root)) in (2, 3, 5, 6)]


def _sort_key(name: str) -> tuple[str, str]:
    return name.casefold(), name


def browse_project_workspaces(settings, workspace: object, *, after: object = None) -> dict:
    """Lista uma página de subpastas. Ancestrais de dados internos só permitem navegação."""
    if after is not None and (workspace is None or not isinstance(after, str) or not 0 < len(after) <= 4096
                              or not after.isprintable()):
        raise WebConversationError("invalid_request", "Paginação de pastas inválida.")
    try:
        protected = _protected_workspaces(settings)
    except (OSError, RuntimeError) as error:
        raise WebConversationError("project_workspace_unavailable", "O Gateway não pode consultar os diretórios.") from error
    mounts = {} if os.name == "nt" else _mounted_file_systems()

    def visible(path: Path) -> bool:
        return (str(path).isprintable() and not any(path.is_relative_to(item) for item in protected)
                and not _network_mount(path, mounts) and _file_system_type(path, mounts) not in _VIRTUAL_FILE_SYSTEMS)

    def readable(path: Path) -> Path | None:
        try:
            if visible(Path(os.path.normpath(path))):
                resolved = path.resolve(strict=True)
                if visible(resolved) and resolved.is_dir() and _directory_access(resolved, writable=False):
                    return resolved
        except (OSError, RuntimeError, ValueError):
            pass
        return None

    if workspace is None:
        roots = [str(path) for root in _local_roots() if (path := readable(root)) is not None]
        return {"workspace": None, "name": None, "parent": None, "selectable": False, "after": None,
                "directories": [{"name": path, "workspace": path} for path in dict.fromkeys(roots)]}

    directory = readable(_absolute_workspace(workspace))
    if directory is None:
        raise WebConversationError("project_workspace_unavailable", "O Gateway não pode abrir esse diretório.")
    cursor = _sort_key(after) if after is not None else None

    def candidates(entries):
        for entry in entries:
            if not entry.name.isprintable() or (cursor is not None and _sort_key(entry.name) <= cursor):
                continue
            try:
                child = directory / entry.name
                if not visible(child) or not entry.is_dir(follow_symlinks=False):
                    continue
                if os.name == "nt" and entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                resolved = readable(child)
                if resolved is not None:
                    yield {"name": entry.name, "workspace": str(resolved)}
            except OSError:
                continue

    try:
        with os.scandir(directory) as entries:
            page = nsmallest(_PAGE_SIZE + 1, candidates(entries), key=lambda item: _sort_key(item["name"]))
        selectable = (not any(item.is_relative_to(directory) for item in protected)
                      and _directory_access(directory, writable=settings.sandbox != "read-only"))
    except OSError as error:
        raise WebConversationError("project_workspace_unavailable", "O Gateway não pode abrir esse diretório.") from error
    parent = directory.parent
    return {"workspace": str(directory), "name": directory.name or str(directory),
            "parent": str(parent) if parent != directory and readable(parent) is not None else None,
            "selectable": selectable, "after": page[_PAGE_SIZE - 1]["name"] if len(page) > _PAGE_SIZE else None,
            "directories": page[:_PAGE_SIZE]}
