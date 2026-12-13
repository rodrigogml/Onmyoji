"""Contratos HTTP reaproveitados pelo listener autenticado do Gateway Web."""

import re

from . import TasksError
from .calendar import civil_date, civil_time, parse, zone
from .repository import folder_parts, text


TASK_PATH = re.compile(
    r"/api/tasks(?:/(?:settings|preview|dictation|tags|folders(?:/[a-f0-9]{32}|/inbox)?|"
    r"[a-f0-9]{32}(?:/(?:run|postpone|complete|reopen|resolve))?))?"
)
# Os limites e as alternativas também são usados pelo destaque em tasks.js.
COMMAND = re.compile(
    r'(?<!\S)(?:p(?P<priority>[1-4])|/(?P<folder>(?:\\ |[^\s"\\])+)|(?P<prefix>[#@%\\]|\+(?!\d+\s+(?:days?|dias?|weeks?|semanas?|'
    r'months?|meses?|years?|anos?|hours?|horas?|minutes?|minutos?)\b))'
    r'(?:"(?P<quoted>[^"\r\n]+)"|(?P<bare>[^\s"]+)))(?!\S)', re.I,
)
MAX_DICTATION = 5 * 1024 * 1024


def methods(path):
    name = path.split("/")[-1]
    if name == "tasks":
        return ("GET", "POST")
    if name == "settings":
        return ("GET", "PATCH")
    if name in {"preview", "dictation", "tags", "folders", "run", "postpone", "complete", "reopen", "resolve"}:
        return ("POST",)
    if "/folders/" in path:
        return ("DELETE",)
    return ("GET", "PATCH")


def _folders(items):
    by_id = {item["id"]: item for item in items}
    for item in items:
        parent = by_id.get(item["parent"])
        parts = [item["name"]]
        while parent:
            parts.append(parent["name"])
            parent = by_id.get(parent["parent"])
        item["path"] = "\\" + "\\".join(reversed(parts))
    return items


def _preview(service, owner, fields):
    entry = text(fields.get("text"), "o texto da tarefa", 2000, required=True)
    priority = fields.get("priority")
    if priority is not None and (type(priority) is not int or priority not in range(1, 5)):
        raise TasksError("Informe uma prioridade de 1 a 4.", "invalid_request")
    prefixes = {"#": "project", "@": "tags", "%": "tags", "+": "responsible", "\\": "folder"}
    selectors = {}
    slash_folder = False
    for match in COMMAND.finditer(entry):
        if match["priority"]:
            priority = int(match["priority"])
            continue
        if match["folder"]:
            key, value = "folder", match[0]
        else:
            key = prefixes[match["prefix"]]
            value = (match["quoted"] or match["bare"]).strip()
        if key == "tags":
            selectors.setdefault(key, []).append(value)
        else:
            selectors[key] = value
        if key == "folder":
            slash_folder = match["folder"] is not None
    task_text = COMMAND.sub(" ", entry)
    repository = service.repository
    now = repository.clock().astimezone(zone(repository.settings()["timezone"]))
    parsed = parse(" ".join(task_text.split()), now.date(), now)
    if priority is not None:
        parsed["priority"] = priority
    folders, tags, projects = _catalogues(service, owner)
    warnings = [parsed.pop("warning")] if "warning" in parsed else []
    if "folder" in selectors:
        value = selectors["folder"]
        parts = folder_parts(value[1:].replace(r"\ ", " ").split("/")) if slash_folder else None
        path = "\\" + "\\".join(parts) if parts else "\\" + value
        match = next((folder["id"] for folder in folders if folder["path"].casefold() == path.casefold()), None)
        if match:
            parsed["folder"] = match
        elif parts:
            parsed["folder_path"] = parts
        else:
            warnings.append("Pasta não encontrada. Escolha uma pasta no formulário.")
    if "project" in selectors:
        needle = selectors["project"].casefold()
        matches = [project["id"] for project in projects if not project["archived"] and project["name"].casefold() == needle]
        if len(matches) == 1:
            parsed["project"] = matches[0]
        else:
            warnings.append("Selecione o Projeto no formulário.")
    for key, catalogue, error in (
        ("folder", folders, "Pasta não encontrada."),
        ("project", [project for project in projects if not project["archived"]], "Projeto não encontrado."),
    ):
        if key not in parsed and not (key == "folder" and "folder_path" in parsed) and fields.get(key):
            if not any(item["id"] == fields[key] for item in catalogue):
                raise TasksError(error, "invalid_request")
            parsed[key] = fields[key]
    if "responsible" in selectors:
        value = {"usuário": "user", "usuario": "user", "user": "user", "agente": "agent", "agent": "agent"}.get(
            selectors["responsible"].casefold())
        if value:
            parsed["responsible"] = value
        else:
            warnings.append("Selecione o responsável no formulário.")
    if "tags" in selectors:
        names = {name.casefold(): name for name in selectors["tags"]}
        parsed["tags"] = [tag["id"] for tag in tags if tag["name"].casefold() in names]
        parsed["new_tags"] = [name for key, name in names.items() if all(t["name"].casefold() != key for t in tags)]
    if "date" not in parsed and fields.get("date"):
        parsed["date"] = civil_date(fields["date"]).isoformat()
        if fields.get("time"):
            parsed["time"] = civil_time(fields["time"]).strftime("%H:%M")
    return {"preview": parsed, "warnings": warnings}


def _catalogues(service, owner):
    repository = service.repository
    with repository.lock:
        return (_folders(repository.folders()), repository.tags(), service.gateway.store.projects.list(owner))


def _list(service, owner, query):
    result = service.repository.catalogue(owner)
    result["folders"], result["tags"], result["projects"] = _catalogues(service, owner)
    result["diagnostic"] = service.diagnostic
    fields = {"from", "to", "view", "folder", "project", "tag", "responsible", "priority", "state"}
    if query.keys() - fields:
        raise TasksError("Filtros de Tarefas inválidos.", "invalid_request")
    if not query:
        return result
    start, end = query.get("from"), query.get("to")
    for value in (start, end):
        if value is not None:
            civil_date(value)
    if start and end and start > end:
        raise TasksError("Intervalo de datas inválido.", "invalid_date")
    view = query.get("view")
    if view not in {None, "period", "undated", "completed", "folder"}:
        raise TasksError("Visão de Tarefas inválida.", "invalid_request")

    def matches(item):
        if view and bool(item["closed_at"]) != (view == "completed"):
            return False
        day = item["date"]
        if view == "undated" and day:
            return False
        if start or end:
            today_only = start == end == result["today"]
            if not day or end and day > end or start and day < start and not today_only:
                return False
        return (all(key not in query or str(item[key]) == query[key] for key in ("folder", "project", "responsible", "priority"))
                and ("tag" not in query or query["tag"] in item["tags"])
                and ("state" not in query or item["execution_state"] == query["state"]))

    result["items"] = [item for item in result["items"] if matches(item)]
    return result


def dispatch(service, handler, owner, path, query):
    repository = service.repository
    method = handler.command
    if method not in methods(path):
        return 405, {"error": {"code": "method_not_allowed"}}
    if path == "/api/tasks/dictation":
        if set(query) not in ({"format"}, {"format", "language"}):
            raise TasksError("Informe o formato da gravação.", "invalid_request")
        length = handler.headers.get("Content-Length", "")
        if (not re.fullmatch(r"[0-9]{1,8}", length) or handler.headers.get("Transfer-Encoding") is not None
                or handler.headers.get_content_type() != "application/octet-stream"):
            raise TasksError("Gravação inválida.", "invalid_request")
        if not 0 < int(length) <= MAX_DICTATION:
            raise OverflowError
        return 200, service.transcribe(handler.rfile, int(length), query["format"], query.get("language"))
    if path == "/api/tasks" and method == "GET":
        return 200, _list(service, owner, query)
    if query:
        raise TasksError("Parâmetros inválidos.", "invalid_request")
    fields = handler._json() if method in ("POST", "PATCH") else {}
    parts = path.split("/")[3:]
    target = parts[0] if parts else None
    if target is None:
        request_id = fields.pop("request_id", None)
        service.assert_project(owner, fields.get("project"))
        result = repository.create(owner, request_id, fields)
        status = 201
    elif target == "settings":
        return 200, repository.set_settings(fields) if method == "PATCH" else repository.settings()
    elif target == "preview":
        return 200, _preview(service, owner, fields)
    elif target == "tags":
        return 201, repository.create_tag(fields.get("name"))
    elif target == "folders":
        if method == "DELETE":
            repository.delete_folder(parts[1])
            return 200, {"removed": True}
        parent = fields.get("parent")
        if parent is not None and not isinstance(parent, str):
            raise TasksError("Pasta superior inválida.", "invalid_request")
        return 201, repository.create_folder(fields.get("name"), parent)
    elif len(parts) == 1:
        if method == "GET":
            return 200, repository.get(owner, target)
        revision = fields.pop("revision", None)
        if "project" in fields:
            service.assert_project(owner, fields["project"])
        result, status = repository.update(owner, target, revision, fields), 200
    elif parts[1] == "run":
        return 202, service.run(owner, target, fields.get("request_id"))
    elif parts[1] == "postpone":
        postpone = {"date": civil_date(fields.get("date")).isoformat()}
        if "time" in fields:
            postpone["time"] = fields["time"]
        result, status = repository.update(owner, target, fields.get("revision"), postpone), 200
    elif parts[1] == "complete":
        result, status = repository.complete_user(owner, target, fields.get("request_id"), fields.get("summary")), 200
    elif parts[1] == "reopen":
        result, status = repository.reopen(owner, target), 200
    else:
        repository.resolve(owner, target, fields.get("attempt_id"), fields.get("outcome"), fields.get("reason"))
        result, status = repository.get(owner, target), 200
    service.wake.set()
    return status, result
