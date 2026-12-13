"""Contratos HTTP reaproveitados pelo listener autenticado do Gateway Web."""

import re

from ..instance import identity
from . import TasksError
from .calendar import civil_date, civil_time, parse, zone
from .repository import folder_parts, text


TASK_PATH = re.compile(
    r"/api/tasks(?:/(?:settings|preview|dictation|tags|folders(?:/[a-f0-9]{32}|/inbox)?|"
    r"[a-f0-9]{32}(?:/(?:run|postpone|complete|reopen|resolve))?))?"
)
PLUS = (r'\+(?!\d+\s+(?:days?|dias?|weeks?|semanas?|months?|meses?|years?|anos?|'
        r'hours?|horas?|minutes?|minutos?)\b)')
# Os limites e as alternativas também são usados pelo destaque em tasks.js.
COMMAND = re.compile(
    rf'(?<!\S)(?:p(?P<priority>[1-4])|/(?P<folder>(?:\\ |[^\s"\\])+)|(?P<prefix>[#@%\\]|{PLUS})'
    r'(?:"(?P<quoted>[^"\r\n]+)"|(?P<bare>[^\s"]+)))(?!\S)', re.I,
)
INCOMPLETE = re.compile(rf"(?<!\S)(?:[#@%/\\]|{PLUS})", re.I)
COMMAND_LABELS = {"#": "projeto", "@": "etiqueta", "%": "etiqueta", "/": "pasta", "\\": "pasta", "+": "responsável"}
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
        if key in {"tags", "project", "responsible"}:
            selectors.setdefault(key, []).append(value)
        else:
            selectors[key] = value
        if key == "folder":
            slash_folder = match["folder"] is not None
    task_text = COMMAND.sub(" ", entry)
    if incomplete := INCOMPLETE.search(task_text):
        raise TasksError(f"Comando de {COMMAND_LABELS[incomplete[0]]} incompleto. Escolha um valor da lista.",
                         "invalid_request")
    repository = service.repository
    now = repository.clock().astimezone(zone(repository.settings()["timezone"]))
    parsed = parse(" ".join(task_text.split()), now.date(), now, allow_schedule_only=True)
    if "warning" in parsed:
        raise TasksError(parsed["warning"], "invalid_request")
    text(parsed["title"], "um título", 240, required=fields.get("draft") is not True)
    if priority is not None:
        parsed["priority"] = priority
    folders, tags, projects = _catalogues(service, owner)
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
            raise TasksError("Pasta não encontrada. Use / no início do caminho para criar uma nova pasta.",
                             "invalid_request")
    if "project" in selectors:
        for name in selectors["project"]:
            matches = [project["id"] for project in projects if not project["archived"]
                       and project["name"].casefold() == name.casefold()]
            if len(matches) != 1:
                raise TasksError(f"Projeto «{name}» não encontrado ou ambíguo. Escolha um projeto da lista.",
                                 "invalid_request")
            parsed["project"] = matches[0]
    for key, catalogue, error in (
        ("folder", folders, "Pasta não encontrada."),
        ("project", [project for project in projects if not project["archived"]], "Projeto não encontrado."),
    ):
        if key not in parsed and not (key == "folder" and "folder_path" in parsed) and fields.get(key):
            if not any(item["id"] == fields[key] for item in catalogue):
                raise TasksError(error, "invalid_request")
            parsed[key] = fields[key]
    if "responsible" in selectors:
        agent = identity(service.root)
        aliases = {agent.casefold(): "agent", "onmyōji": "agent", "agente": "agent", "agent": "agent",
                   "usuário": "user", "usuario": "user", "user": "user", "você": "user", "voce": "user"}
        for name in selectors["responsible"]:
            value = aliases.get(name.casefold())
            if value is None:
                raise TasksError(f"Responsável «{name}» inválido. Escolha Você ou {agent}.", "invalid_request")
            parsed["responsible"] = value
    elif "responsible" in fields:
        if fields["responsible"] not in ("user", "agent"):
            raise TasksError("Escolha Você ou o Shikigami como responsável.", "invalid_request")
        parsed["responsible"] = fields["responsible"]
    if "tags" in selectors:
        for name in selectors["tags"]:
            text(name, "um nome de etiqueta", 100, required=True)
        names = {name.casefold(): name for name in selectors["tags"]}
        parsed["tags"] = [tag["id"] for tag in tags if tag["name"].casefold() in names]
        parsed["new_tags"] = [name for key, name in names.items() if all(t["name"].casefold() != key for t in tags)]
    chosen_schedule = {}
    if fields.get("date_text"):
        expression = text(fields["date_text"], "uma data ou regra de recorrência", 2000, required=True)
        schedule = parse("Tarefa " + expression, now.date(), now)
        if schedule.get("warning") or "date" not in schedule or schedule["title"] != "Tarefa":
            raise TasksError(schedule.get("warning", "Data ou recorrência não reconhecida no seletor de data."),
                             "invalid_schedule")
        chosen_schedule = {key: schedule[key] for key in ("date", "time", "recurrence") if key in schedule}
    elif fields.get("date"):
        chosen_schedule["date"] = civil_date(fields["date"]).isoformat()
    schedule = parsed if "date" in parsed else chosen_schedule
    if fields.get("time") and schedule.get("date") and "time" not in schedule:
        schedule["time"] = civil_time(fields["time"]).strftime("%H:%M")
    if "date" not in parsed:
        parsed.update(chosen_schedule)
    return {"preview": parsed, "warnings": []}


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
