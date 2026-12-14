"""Consulta paginada do catálogo e do histórico para o painel administrativo."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
import tomllib

from .calendar import instant
from .repository import definition_paths, occurrence_page, read_definition
from ..agent_notification.contract import is_uuid7
from ..mcp.email.scheduling import MANAGED_BY
from ..rpc import RpcError, call
from ..supervisor import endpoint
from ..tasks import GENERATED_SCHEDULES


PAGE_SIZE = 20
HISTORY_LIMIT = 10
UNAVAILABLE = (OSError, ValueError, RpcError)


def _code(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,100}", value) else None


def _open_history(root, relative):
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise OSError("Histórico fora da instância.")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.4)
    db.row_factory = sqlite3.Row
    return closing(db)


def _saved_history(root, schedule_id):
    try:
        with _open_history(root, "state/daemon/services/task-scheduler/scheduler.sqlite3") as db:
            latest = db.execute("""SELECT definition_id,state FROM (
                SELECT definition_id,state,ROW_NUMBER() OVER (PARTITION BY definition_id
                    ORDER BY COALESCE(completed_at,scheduled_at) DESC,id DESC) AS position
                FROM occurrences WHERE state IN ('completed','failed','uncertain','resolved','discarded'))
                WHERE position=1""")
            return dict(latest), occurrence_page(db, schedule_id, 0, HISTORY_LIMIT) if schedule_id else {"items": [], "total": 0}
    except FileNotFoundError:
        return {}, {"items": [], "total": 0}
    except (OSError, ValueError, sqlite3.Error):
        return {}, None


def _saved_catalog(root, offset, schedule_id):
    directory = root / "configs/daemon/services/task-scheduler/schedules"
    generated = root / GENERATED_SCHEDULES
    if any(not source.resolve().is_relative_to(root) for source in (directory, generated)):
        raise OSError("Catálogo fora da instância.")
    paths = definition_paths(directory, generated)
    latest, history = _saved_history(root, schedule_id)
    system = root / "configs/onmyoji-system.toml"
    scheduler = directory.parent / "config.toml"
    workspace = Path(tomllib.loads(system.read_text(encoding="utf-8")).get("codex", {}).get("project_directory") or root) if system.is_file() else root
    timeout = tomllib.loads(scheduler.read_text(encoding="utf-8")).get("script_timeout_seconds", 900) if scheduler.is_file() else 900
    now = datetime.now(timezone.utc)
    ids = sorted(paths)
    page_ids = ids[offset:offset + PAGE_SIZE]
    candidates = dict.fromkeys(page_ids + ([schedule_id] if schedule_id in paths else []))
    for identifier in candidates:
        try:
            path = paths[identifier]
            item = read_definition(path, workspace, now, timeout, generated=path.parent == generated)
            item["status"] = "enabled" if item["enabled"] else "disabled"
        except UNAVAILABLE as error:
            item = {"status": "invalid", "diagnosis": getattr(error, "code", "invalid_toml")}
        candidates[identifier] = {**item, "id": identifier, "last_result": latest.get(identifier)}
    catalog = {"items": [candidates[item] for item in page_ids], "total": len(ids), "history_available": history is not None}
    return catalog, candidates.get(schedule_id), history


def _item(item):
    rule = item.get("time", {})
    action = item.get("action", {})
    email = item.get("managed_by") == MANAGED_BY and action.get("type") == "email_check"
    return {"id": item["id"], "description": item.get("description", item["id"]),
            "origin": "email" if email else _code(action.get("type")),
            "account": action.get("account") if email else None,
            "time": rule, "status": _code(item.get("status")), "diagnosis": _code(item.get("diagnosis")),
            "next_run_at": item.get("next_run_at"), "last_result": _code(item.get("last_result"))}


def _run(row):
    start, end = row.get("started_at"), row.get("completed_at")
    duration = max(0, round((instant(end) - instant(start)).total_seconds(), 1)) if start and end else None
    action = (row.get("snapshot") or {}).get("action", {}).get("type")
    result = row.get("result") or {}
    data = result.get("result") or {}
    summary = {}
    if action == "email_check":
        summary = {key: data[key] for key in ("new", "processed", "baseline") if type(data.get(key)) is int}
        counts = data.get("counts") or {}
        summary.update({key: counts[key] for key in ("filtered", "accepted", "retryable", "acceptance_uncertain") if type(counts.get(key)) is int})
        retention = data.get("retention") or {}
        summary.update({"retention_" + key: retention[key] for key in ("waiting", "protected", "removed", "source_missing")
                        if type(retention.get(key)) is int})
        summary["diagnosis"] = _code(data.get("diagnostic"))
    elif action == "event":
        summary = {"execution": _code(result.get("execution")), "delivery": _code(result.get("delivery"))}
    elif action == "script" and type(result.get("returncode")) is int:
        summary = {"exit_code": result["returncode"]}
    return {"scheduled_at": row.get("scheduled_at"), "started_at": start,
            "manual": row.get("trigger_source") == "manual",
            "duration": duration, "status": _code(row.get("state")), "reason": _code(row.get("reason")),
            "summary": summary}


def _email_events(root, address, account):
    try:
        with _open_history(root, "state/mcp/email-monitor.sqlite3") as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
            mode = "submission_mode" if "submission_mode" in columns else "NULL"
            rows = db.execute(f"""SELECT event_id,state,last_error,{mode} AS mode FROM messages
                WHERE account=? AND event_id IS NOT NULL ORDER BY updated_at DESC,rowid DESC LIMIT ?""",
                (account, HISTORY_LIMIT)).fetchall()
    except FileNotFoundError:
        return []
    except (OSError, sqlite3.Error):
        return None
    events = []
    for row in rows:
        identifier = row["event_id"]
        if not is_uuid7(identifier):
            continue
        event = {"id": identifier, "status": _code(row["state"]), "reason": _code(row["last_error"])}
        if address and row["mode"] == "rpc" and row["state"] in ("accepted", "acceptance_uncertain"):
            try:
                receipt = call(*address, "notification.monitor-status", {"account": account, "event_id": identifier}, timeout=0.5)
                if receipt.get("accepted") is True:
                    event["gateway"] = {key: _code(receipt.get(key)) for key in ("execution", "delivery", "reason")}
            except UNAVAILABLE:
                address = None
        events.append(event)
    return events


def inspect_schedules(root: Path, offset: int = 0, schedule_id: str | None = None) -> dict:
    """Usa o runtime ativo ou consulta os TOMLs e o histórico persistido sem iniciar o serviço."""
    root = root.resolve()
    address, service = None, "unavailable"
    try:
        address = endpoint(root)
        service = call(*address, "status", {"service": "task-scheduler"}, timeout=0.6)["state"]
    except UNAVAILABLE:
        pass
    selected, history, catalog = None, None, None
    if service == "running":
        try:
            catalog = call(*address, "task.list", {"offset": offset, "limit": PAGE_SIZE}, timeout=2)
            if schedule_id:
                try:
                    selected = call(*address, "task.get", {"id": schedule_id}, timeout=1)
                except RpcError as error:
                    if error.code != "not_found":
                        raise
                if selected:
                    history = call(*address, "task.history", {"id": schedule_id, "limit": HISTORY_LIMIT}, timeout=2)
        except UNAVAILABLE:
            service, catalog = "unavailable", None
    if catalog is None:
        catalog, selected, history = _saved_catalog(root, offset, schedule_id)
    items = [_item(value) for value in catalog["items"]]
    detail = _item(selected) if selected else None
    ingress = None
    if address and any(item["origin"] == "email" for item in (items + ([detail] if detail else []))):
        try:
            status = call(*address, "notification.status", {}, timeout=0.6)
            ingress = status.get("email_monitor_enabled", status.get("enabled"))
        except UNAVAILABLE:
            pass
    if detail:
        detail["runs"] = [_run(row) for row in history["items"]] if history is not None else None
        if detail["origin"] == "email":
            detail["email_events"] = _email_events(root, address, detail["account"])
    return {"items": items, "total": catalog["total"], "limit": PAGE_SIZE, "service": service,
            "history_available": catalog.get("history_available", True), "ingress_enabled": ingress,
            "selected": detail, "selection_missing": bool(schedule_id and detail is None)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("action", choices=["inspect"])
    args = parser.parse_args()
    try:
        request = json.load(sys.stdin)
        page, identifier = request.get("page", 1), request.get("id")
        if type(page) is not int or page < 1 or (identifier is not None and (
                not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", identifier))):
            raise ValueError
        data = inspect_schedules(args.home, (page - 1) * PAGE_SIZE, identifier)
    except (OSError, ValueError, RpcError):
        print(json.dumps({"ok": False, "error": {"code": "catalog_unavailable", "message": "Não foi possível consultar os agendamentos."}}))
        return 1
    print(json.dumps({"ok": True, "data": data}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
