"""Projeção limitada dos eventos públicos de um turno Web do Codex."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePath, PureWindowsPath
import re


MAX_TURN_FILES = 48
MAX_DIFF_TEXT = 12_000
_MAX_DIFF_INPUT = 1_048_576
_MAX_DIFF_LINES = 320
_MAX_SAFE_INTEGER = (1 << 53) - 1
_CODEX_CONTEXT_RESERVE = 12_000
_PLAN_STATUSES = ("pending", "inProgress", "completed")
_HUNK_HEADER = re.compile(r"^@@ -\d{1,12}(?:,(\d{1,12}))? \+\d{1,12}(?:,(\d{1,12}))? @@")
_DIFF_SECTION = re.compile(r"(?m)^diff --git ")
_PRIVATE_COMPONENTS = frozenset({".git", ".onmyoji", ".codex", ".ssh", ".gnupg", ".aws"})
_PRIVATE_INSTANCE_ROOTS = frozenset({"configs", "state", "sessions", "tmp", "log"})


@dataclass
class TurnTelemetry:
    sequence: int = 0
    aggregate_paths: set[str] = field(default_factory=set)
    metadata_files: dict[str, dict] = field(default_factory=dict)
    file_items: set[str] = field(default_factory=set)

    def files_from_item(self, identifier: str, files: list[dict]) -> list[dict]:
        """Mantém alterações sem conteúdo que o diff agregado do Codex pode omitir."""
        if identifier in self.file_items:
            return []
        if len(self.file_items) < 2 * MAX_TURN_FILES:
            self.file_items.add(identifier)
        changes = []
        for change in files:
            path = change["path"]
            self.metadata_files.pop(path, None)
            if "previous_path" in change:
                self.metadata_files.pop(change["previous_path"], None)
            if (change["kind"] != "modified" and not change["added"] and not change["removed"]
                    and not change["truncated"] and len(self.metadata_files) < MAX_TURN_FILES):
                self.metadata_files[path] = change
            if path not in self.aggregate_paths:
                changes.append(change)
        return changes

    def files_from_aggregate(self, files: list[dict], complete: bool) -> list[dict]:
        if complete:
            self.aggregate_paths = {change["path"] for change in files}
        combined = {change["path"]: change for change in files}
        for path, change in self.metadata_files.items():
            combined.setdefault(path, change)
        return list(combined.values())[:MAX_TURN_FILES]


def _display_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(char for char in value[:limit] if char.isprintable() or char in "\t\n").strip()


def normalize_plan(params: dict) -> dict | None:
    plan = params.get("plan")
    if not isinstance(plan, list):
        return None
    steps = []
    for item in plan[:30]:
        if isinstance(item, dict) and item.get("status") in _PLAN_STATUSES:
            step = _display_text(item.get("step"), 600)
            if step:
                steps.append({"step": step, "status": item["status"]})
    if plan and not steps:
        return None
    result = {"steps": steps}
    explanation = _display_text(params.get("explanation"), 1200)
    if explanation:
        result["explanation"] = explanation
    return result


def normalize_context_usage(params: dict) -> dict | None:
    usage = params.get("tokenUsage")
    last = usage.get("last") if isinstance(usage, dict) else None
    used = last.get("totalTokens") if isinstance(last, dict) else None
    if type(used) is not int or not 0 <= used <= _MAX_SAFE_INTEGER:
        return None
    window = usage.get("modelContextWindow")
    if type(window) is not int or not 0 < window <= _MAX_SAFE_INTEGER:
        window = None
    percent = None
    if window is not None:
        effective = window - _CODEX_CONTEXT_RESERVE
        if effective <= 0:
            percent = 100
        else:
            remaining = max(0, effective - max(0, used - _CODEX_CONTEXT_RESERVE))
            percent = 100 - (100 * remaining + effective // 2) // effective
    return {"used_tokens": used, "context_window": window, "percent_used": percent}


def _workspace_path(raw: object, workspace: PurePath, instance: PurePath) -> str | None:
    if not isinstance(raw, str) or not 0 < len(raw) <= 1024 or not raw.isprintable():
        return None
    text = raw.replace("\\", "/")
    if ".." in text.split("/") or text.startswith("//"):
        return None
    candidate = type(workspace)(text)
    if candidate.is_absolute():
        if not candidate.is_relative_to(workspace):
            return None
    else:
        if PureWindowsPath(text).anchor:
            return None
        candidate = workspace / candidate
    relative = candidate.relative_to(workspace)
    parts = relative.parts
    if not parts or any(part.endswith((" ", ".")) or ":" in part or part.casefold() in _PRIVATE_COMPONENTS for part in parts):
        return None
    if candidate.is_relative_to(instance):
        local = candidate.relative_to(instance).parts
        if local and local[0].casefold() in _PRIVATE_INSTANCE_ROOTS:
            return None
    name = parts[-1].casefold()
    if (name in {".env", "auth.json", "id_rsa", "id_ed25519"} or name.startswith(".env.")
            or name.endswith((".key", ".pem", ".p12", ".pfx", ".kdbx"))):
        return None
    return relative.as_posix()


def _file_payload(path: str, kind: str, raw: object, *, previous: str | None = None,
                  plain_content: bool = False) -> dict:
    result = {"path": path, "kind": kind, "added": 0, "removed": 0, "truncated": False}
    if previous:
        result["previous_path"] = previous
    if not isinstance(raw, str) or not raw:
        return result
    if len(raw) > _MAX_DIFF_INPUT or "\x00" in raw:
        result["truncated"] = True
        return result
    lines = raw.replace("\r\n", "\n").removesuffix("\n").split("\n")
    if plain_content:
        if kind == "added":
            lines = [f"@@ -0,0 +1,{len(lines)} @@", *("+" + line for line in lines)]
        else:
            lines = [f"@@ -1,{len(lines)} +0,0 @@", *("-" + line for line in lines)]
        if not raw.endswith("\n"):
            lines.append(r"\ No newline at end of file")

    shown = []
    available = MAX_DIFF_TEXT
    old_remaining = new_remaining = 0
    seen_hunk = False
    for line in lines:
        header = _HUNK_HEADER.match(line)
        if header:
            if old_remaining or new_remaining:
                result["truncated"] = True
                break
            old_remaining = int(header[1]) if header[1] is not None else 1
            new_remaining = int(header[2]) if header[2] is not None else 1
            seen_hunk = True
            line = header[0]
        elif seen_hunk and line == r"\ No newline at end of file":
            pass
        elif old_remaining or new_remaining:
            prefix = line[:1]
            if prefix in ("-", " ") and old_remaining:
                old_remaining -= 1
                result["removed"] += prefix == "-"
            elif prefix != "+":
                result["truncated"] = True
                break
            if prefix in ("+", " ") and new_remaining:
                new_remaining -= 1
                result["added"] += prefix == "+"
            elif prefix != "-":
                result["truncated"] = True
                break
        elif seen_hunk:
            break
        else:
            continue
        if len(shown) >= _MAX_DIFF_LINES or available <= 1:
            result["truncated"] = True
            available = 0
        else:
            clipped = line[:available - 1]
            if len(clipped) < len(line):
                result["truncated"] = True
            shown.append("".join(char for char in clipped if char.isprintable() or char == "\t"))
            available -= len(clipped) + 1
    if old_remaining or new_remaining:
        result["truncated"] = True
    if len(shown) > 1:
        result["diff"] = "\n".join(shown) + "\n"
    return result


def normalize_file_changes(item: dict, workspace: PurePath, instance: PurePath) -> list[dict]:
    changes = item.get("changes")
    if item.get("status") != "completed" or not isinstance(changes, list):
        return []
    result = {}
    for change in changes[:MAX_TURN_FILES]:
        if not isinstance(change, dict) or not isinstance(kind := change.get("kind"), dict):
            continue
        path = _workspace_path(change.get("path"), workspace, instance)
        kind_type = kind.get("type")
        action = {"add": "added", "update": "modified", "delete": "deleted"}.get(kind_type) if isinstance(kind_type, str) else None
        if not path or not action:
            continue
        previous = None
        move = kind.get("move_path")
        if action == "modified" and move is not None:
            destination = _workspace_path(move, workspace, instance)
            if not destination:
                continue
            previous, path, action = path, destination, "renamed"
        result[path] = _file_payload(path, action, change.get("diff"), previous=previous,
                                     plain_content=action in ("added", "deleted"))
    return list(result.values())


def _diff_header_path(line: str | None, side: str, workspace: PurePath, instance: PurePath) -> str | None:
    if line == "/dev/null":
        return ""
    if line is None or not line.startswith(side + "/"):
        return None
    return _workspace_path(line[2:], workspace, instance)


def _diff_paths(header: str, workspace: PurePath, instance: PurePath) -> tuple[str | None, str | None] | None:
    before, after = re.search(r"(?m)^--- (.+)$", header), re.search(r"(?m)^\+\+\+ (.+)$", header)
    first = header.partition("\n")[0]
    if before is not None and after is not None:
        old_label, new_label = before[1], after[1]
        old_git = "a/" + new_label[2:] if old_label == "/dev/null" else old_label
        new_git = "b/" + old_label[2:] if new_label == "/dev/null" else new_label
        if not first.startswith("--- ") and first != f"{old_git} {new_git}":
            return None
        return _diff_header_path(before[1], "a", workspace, instance), _diff_header_path(after[1], "b", workspace, instance)
    previous, destination = re.search(r"(?m)^rename from (.+)$", header), re.search(r"(?m)^rename to (.+)$", header)
    if previous is not None and destination is not None:
        if first != f"a/{previous[1]} b/{destination[1]}":
            return None
        return _workspace_path(previous[1], workspace, instance), _workspace_path(destination[1], workspace, instance)

    # Arquivos vazios ou binários podem ter somente o cabeçalho com o mesmo caminho dos dois lados.
    middle = (len(first) - 1) // 2
    if not first.startswith("a/") or first[middle:middle + 3] != " b/" or first[2:middle] != first[middle + 3:]:
        return None
    path = _workspace_path(first[2:middle], workspace, instance)
    if re.search(r"(?m)^new file mode ", header):
        return "", path
    if re.search(r"(?m)^deleted file mode ", header):
        return path, ""
    return (path, path) if re.search(r"(?m)^(?:Binary files |GIT binary patch|old mode )", header) else None


def normalize_turn_diff(raw: object, workspace: PurePath, instance: PurePath) -> tuple[list[dict], bool] | None:
    """Lê os cabeçalhos e hunks emitidos pelo rastreador do Codex, sem abrir arquivos."""
    if not isinstance(raw, str) or len(raw) > _MAX_DIFF_INPUT or "\x00" in raw:
        return None
    if not raw.strip():
        return [], True
    diff = raw.replace("\r\n", "\n")
    if not diff.startswith(("diff --git ", "--- ")):
        return None
    sections = _DIFF_SECTION.split(diff, maxsplit=MAX_TURN_FILES + 1)
    sections = sections[1:] if diff.startswith("diff --git ") else sections
    whole = len(sections) <= MAX_TURN_FILES
    result = {}
    recognized = 0
    for section in sections[:MAX_TURN_FILES]:
        header = section.split("\n@@ ", 1)[0]
        paths = _diff_paths(header, workspace, instance)
        if paths is None:
            whole = False
            continue
        recognized += 1
        old, new = paths
        if old is None or new is None or not (new or old):
            continue
        kind = "added" if not old else "deleted" if not new else "modified" if old == new else "renamed"
        path = new or old
        binary = re.search(r"(?m)^(?:Binary files |GIT binary patch)", header)
        result[path] = _file_payload(path, kind, None if binary else section, previous=old if kind == "renamed" else None)
    return (list(result.values()), whole) if recognized else None
