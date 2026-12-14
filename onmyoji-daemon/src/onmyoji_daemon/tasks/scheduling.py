"""Publica disparos únicos derivados do estado persistido de Tarefas."""

import json
from pathlib import Path
import tempfile
import tomllib

from . import GENERATED_SCHEDULES, MANAGED_BY, SCHEDULE_PREFIX, TasksError
from .repository import IDENTIFIER
from ..config_publication import publish_instance_file


def _owned(path, task):
    if path.is_symlink() or not path.is_file():
        return False
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return False
    action = document.get("action")
    return (document.get("managed_by") == MANAGED_BY and isinstance(action, dict)
            and action.get("type") == "delegated_task" and action.get("task_id") == task)


def _render(item):
    task, key, at = item["id"], item["schedule_key"], item["dispatch_at"]
    return "\n".join((
        "schema_version = 1", "enabled = true", 'description = "Tarefa delegada"',
        f"managed_by = {json.dumps(MANAGED_BY)}", f"created_at = {json.dumps(at)}",
        "[time]", 'type = "once"', f"at = {json.dumps(at)}",
        "[action]", 'type = "delegated_task"', f"task_id = {json.dumps(task)}",
        f"dispatch_id = {json.dumps(key)}", "",
    ))


def reconcile(root, schedules):
    directory = root / GENERATED_SCHEDULES
    legacy = root / "configs/daemon/services/task-scheduler/schedules"
    staging = root / "tmp" / "task-schedules"
    active = {schedule["id"] for schedule in schedules}
    for item in schedules:
        task = item["id"]
        target = directory / f"{SCHEDULE_PREFIX}{task}.toml"
        old = legacy / target.name
        if (old.exists() or old.is_symlink()) and not _owned(old, task):
            raise TasksError("Um arquivo local ocupa o agendamento reservado de Tarefas.", "schedule_collision")
        expected = _render(item)
        if target.exists() or target.is_symlink():
            if not _owned(target, task):
                raise TasksError("Um arquivo local ocupa o agendamento reservado de Tarefas.", "schedule_collision")
            if target.read_text(encoding="utf-8") == expected:
                continue
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=staging, suffix=".tmp", delete=False, mode="w",
                                         encoding="utf-8", newline="\n") as stream:
            temporary = Path(stream.name)
            stream.write(expected)
        try:
            publish_instance_file(root, temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    for target in directory.glob(f"{SCHEDULE_PREFIX}*.toml"):
        task = target.stem.removeprefix(SCHEDULE_PREFIX)
        if task not in active and IDENTIFIER.fullmatch(task) and _owned(target, task):
            target.unlink(missing_ok=True)
    # Só retire a fonte legada após publicar todos os disparos ativos.
    for old in legacy.glob(f"{SCHEDULE_PREFIX}*.toml"):
        task = old.stem.removeprefix(SCHEDULE_PREFIX)
        if IDENTIFIER.fullmatch(task) and _owned(old, task):
            old.unlink(missing_ok=True)
