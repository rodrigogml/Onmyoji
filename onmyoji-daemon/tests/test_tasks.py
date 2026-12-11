"""Verifica calendário, estado por ciclo e projeção para o agendador."""

from datetime import date, datetime, timezone
import tomllib
from uuid import uuid4

import pytest

from onmyoji_daemon.task_scheduler.contracts import validate_definition
from onmyoji_daemon.tasks import TasksError
from onmyoji_daemon.tasks.calendar import next_date, parse, instant, zone, civil_time
from onmyoji_daemon.tasks.repository import TaskRepository
from onmyoji_daemon.tasks.scheduling import reconcile


@pytest.fixture
def tasks(tmp_path):
    current = [datetime(2026, 12, 10, 12, tzinfo=timezone.utc)]
    repository = TaskRepository(tmp_path / "tasks.sqlite3", clock=lambda: current[0])
    try:
        yield repository, current
    finally:
        repository.close()


@pytest.mark.parametrize("phrase", ["Revisar toda terça às 9h", "Revisar every Tuesday at 9 am",
                                    "Revisar toda terça às nove", "Revisar every Tuesday at nine a.m."])
def test_weekly_quick_entry_uses_identical_dates_in_both_languages(phrase):
    assert parse(phrase, date(2026, 12, 10)) == {
        "title": "Revisar", "date": "2026-12-15", "time": "09:00",
        "recurrence": {"frequency": "weekly", "weekday": 1},
    }


def test_civil_calendar_preserves_nominal_rule_and_rejects_ambiguous_dates():
    today = date(2026, 12, 10)
    assert parse("Revisar in 2 days at 9:05 pm", today)["time"] == "21:05"
    assert parse("Revisar em 2 dias", today)["date"] == "2026-12-12"
    assert parse("Revisar 02/03/2027", today)["warning"].startswith("Data ambígua")
    assert parse("Revisar every year on February 29", today)["date"] == "2028-02-29"
    assert next_date({"frequency": "monthly", "day": 31}, date(2027, 1, 31)) == date(2027, 3, 31)
    assert instant(date(2027, 3, 14), civil_time("02:30"), zone("America/New_York")) is None
    assert instant(date(2027, 11, 7), civil_time("01:30"), zone("America/New_York")).hour == 5


def test_folder_removal_moves_its_subtree_and_preserves_task_fields(tasks):
    repository, _ = tasks
    parent = repository.create_folder("Trabalho")
    child = repository.create_folder("Financeiro", parent["id"])
    tag = repository.create_tag("Orçamento")
    item = repository.create("owner", uuid4().hex, {
        "title": "Revisar", "folder": child["id"], "tags": [tag["id"]], "date": "2026-12-16",
    })
    repository.delete_folder(parent["id"])
    moved = repository.get("owner", item["id"])
    assert moved["folder"] == "inbox"
    assert moved["tags"] == [tag["id"]]
    assert moved["date"] == "2026-12-16"
    assert repository.folders() == [{"id": "inbox", "parent": None, "name": "Inbox"}]
    with pytest.raises(TasksError, match="Inbox é protegida"):
        repository.delete_folder("inbox")


def test_explicit_validation_and_duplicate_low_preserve_current_cycle(tasks):
    repository, current = tasks
    item = repository.create("owner", uuid4().hex, {
        "title": "Revisão semanal", "responsible": "agent", "requires_validation": True,
        "date": "2026-12-08", "time": "09:00", "recurrence": {"frequency": "weekly", "weekday": 1},
    })
    assert repository.schedules() == []
    assert item["can_run"]
    run_id = uuid4().hex
    repository.reserve("owner", item["id"], run_id)
    repository.observe(run_id, "running", conversation="fixture")
    token = repository.pending()[0]["token"]
    with pytest.raises(TasksError):
        repository.agent_action(token, summary=" ")
    with pytest.raises(TasksError):
        repository.agent_action(token, summary="x" * 301)
    assert repository.agent_action(token, summary="Revisei o orçamento.")["validation_required"]
    assert repository.get("owner", item["id"])["completions"] == []
    repository.observe(run_id, "finished", conversation="fixture", result="Revisei o orçamento.")
    current[0] = datetime(2026, 12, 16, 11, tzinfo=timezone.utc)
    request_id = uuid4().hex
    confirmed = repository.complete_user("owner", item["id"], request_id)
    assert confirmed["date"] == "2026-12-22"
    assert confirmed["completions"][0]["summary"] == "Revisei o orçamento."
    assert confirmed == repository.complete_user("owner", item["id"], request_id)
    assert repository.agent_action(token, summary="Reenvio") == {"state": "completed"}
    assert len(repository.get("owner", item["id"])["completions"]) == 1


def test_postpone_replaces_dispatch_and_recovery_admits_it_once(tasks, tmp_path):
    repository, current = tasks
    item = repository.create("owner", uuid4().hex, {
        "title": "Acompanhar", "responsible": "agent", "date": "2026-12-11",
    })
    first = repository.schedules()[0]
    repository.update("owner", item["id"], item["revision"], {"date": "2026-12-12"})
    second = repository.schedules()[0]
    assert first["schedule_key"] != second["schedule_key"]
    assert repository.reserve(None, item["id"], first["schedule_key"], scheduled=True) == {"discarded": True}
    reconcile(tmp_path, repository.schedules())
    directory = tmp_path / "configs/daemon/services/task-scheduler/schedules"
    definition = tomllib.loads(next(directory.iterdir()).read_text(encoding="utf-8"))
    action = validate_definition(definition, tmp_path, current[0])["action"]
    assert action["dispatch_id"] == second["schedule_key"]
    current[0] = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    repository.reserve(None, item["id"], second["schedule_key"], scheduled=True)
    duplicate = repository.reserve(None, item["id"], second["schedule_key"], scheduled=True)
    assert duplicate == {"attempt_id": action["dispatch_id"]}
    assert len(repository.pending()) == 1
    reconcile(tmp_path, repository.schedules())
    assert list(directory.iterdir()) == []


def test_uncertain_attempt_requires_confirmed_outcome_before_retry(tasks):
    repository, _ = tasks
    item = repository.create("owner", uuid4().hex, {"title": "Acompanhar", "responsible": "agent"})
    run_id = uuid4().hex
    repository.reserve("owner", item["id"], run_id)
    repository.observe(run_id, "uncertain")
    assert not repository.get("owner", item["id"])["can_run"]
    with pytest.raises(TasksError, match="não pode ser executada"):
        repository.reserve("owner", item["id"], uuid4().hex)
    repository.resolve("owner", item["id"], run_id, "failed", "Falha confirmada na conversa.")
    assert repository.get("owner", item["id"])["can_run"]


def test_avulsa_completes_and_reopens_with_a_new_cycle(tasks):
    repository, _ = tasks
    request_id = uuid4().hex
    item = repository.create("owner", request_id, {"title": "Publicar"})
    assert repository.create("owner", request_id, {"title": "Publicar"}) == item
    completed = repository.complete_user("owner", item["id"], uuid4().hex)
    assert completed["closed_at"]
    reopened = repository.reopen("owner", item["id"])
    assert reopened["closed_at"] is None
    assert len(repository.complete_user("owner", item["id"], uuid4().hex)["completions"]) == 2
