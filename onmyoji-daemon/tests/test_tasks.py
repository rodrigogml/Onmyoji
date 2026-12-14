"""Verifica calendário, estado por ciclo e projeção para o agendador."""

from datetime import date, datetime, timezone
import os
import tomllib
from uuid import uuid4

import pytest

from onmyoji_daemon.task_scheduler.contracts import validate_definition
from onmyoji_daemon.task_scheduler.service import TaskScheduler
from onmyoji_daemon.task_scheduler.web import inspect_schedules
from onmyoji_daemon.tasks import GENERATED_SCHEDULES, SCHEDULE_PREFIX, TasksError
from onmyoji_daemon.tasks import scheduling
from onmyoji_daemon.tasks.calendar import next_date, parse, parse_prompt_schedule, instant, zone, civil_time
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


@pytest.mark.parametrize(("expression", "due", "hour"), [
    ("toda quarta-feira", "2026-12-16", None),
    ("todo qua, quarta-feira", "2026-12-16", None),
    ("EV WED", "2026-12-16", None),
    ("td quarta, fri às 20h", "2026-12-11", "20:00"),
    ("todo último dia do mês", "2026-12-31", None),
    ("todo o último dia do mês", "2026-12-31", None),
    ("every last day of the month", "2026-12-31", None),
    ("todo dia útil", "2026-12-10", None),
    ("every workday", "2026-12-10", None),
    ("todo fim de semana", "2026-12-12", None),
    ("todo primeiro dia útil", "2027-01-01", None),
    ("ev first workday", "2027-01-01", None),
    ("every 15th workday, first workday, last workday", "2026-12-21", None),
    ("todo 15º dia útil, todo primeiro dia útil, todo último dia útil", "2026-12-21", None),
    ("every 2, 15, 27", "2026-12-15", None),
    ("todo dia 2, 15, 27", "2026-12-15", None),
    ("todo 14 de jan., 14 abr., 15 jun., 15 set.", "2027-01-14", None),
    ("every 14 jan, 14 apr, 15 jun, 15 sep", "2027-01-14", None),
    ("every 1st wed jan, 3rd thu jul", "2027-01-06", None),
    ("every other fri", "2026-12-18", None),
    ("toda sexta sim, sexta não", "2026-12-18", None),
    ("semana sim, semana não", "2026-12-10", None),
    ("toda terça-feira alternada às 07:00 começando em 1 de janeiro", "2027-01-05", "07:00"),
    ("todos os dias por três semanas", "2026-12-10", None),
    ("todo dia de 10 de maio até 20 de maio", "2027-05-10", None),
    ("everyday from 10 May until 20 May", "2027-05-10", None),
    ("todo último dia útil às 15h", "2026-12-31", "15:00"),
    ("every fri at noon", "2026-12-11", "12:00"),
    ("a cada 12 horas iniciando às 21h", "2026-12-10", "21:00"),
    ("every 12 hours starting at 9pm", "2026-12-10", "21:00"),
    ("a cada! 2 meses", "2026-12-10", None),
    ("after 10 days", "2026-12-10", None),
    ("a cada 3 dias úteis", "2026-12-10", None),
    ("quarterly", "2026-12-10", None),
    ("sem data", None, None),
    ("tom morning", "2026-12-11", "09:00"),
    ("in 2 hours", "2026-12-10", "16:00"),
    ("+5 days", "2026-12-15", None),
    ("11 jan", "2026-01-11", None),
    ("end of month", "2026-12-31", None),
    ("50 days before new year's eve", "2026-11-11", None),
    ("3rd friday jan", "2027-01-15", None),
    ("de manhã", "2026-12-10", "09:00"),
    ("amanhã de manhã", "2026-12-11", "09:00"),
    ("sex às 1900", "2026-12-11", "19:00"),
])
def test_quick_entry_recognizes_documented_dates(expression, due, hour):
    now = datetime(2026, 12, 10, 14)
    result = parse("Revisar " + expression, now.date(), now)
    assert parse_prompt_schedule("Revisar " + expression, now.date(), now) == result
    assert "warning" not in result
    assert result["title"] == "Revisar"
    assert result.get("date") == due
    assert result.get("time") == hour


@pytest.mark.parametrize(("expression", "done", "following_date", "following_time"), [
    ("toda qua, fri", datetime(2026, 12, 12, 14), "2026-12-16", None),
    ("todo último dia do mês", datetime(2027, 1, 1, 14), "2027-01-31", None),
    ("every first workday", datetime(2027, 1, 4, 14), "2027-02-01", None),
    ("every 3 workdays", datetime(2026, 12, 14, 14), "2026-12-15", None),
    ("every 2 weeks", datetime(2026, 12, 15, 14), "2026-12-24", None),
    ("every! 2 weeks", datetime(2026, 12, 15, 14), "2026-12-29", None),
    ("every! 3 hours", datetime(2026, 12, 10, 15, 30), "2026-12-10", "18:30"),
    ("every 3 hours", datetime(2026, 12, 10, 15, 30), "2026-12-10", "17:00"),
    ("everyday until 11 dec", datetime(2026, 12, 11, 14), None, None),
])
def test_recurrence_is_preserved_through_completion(tasks, expression, done, following_date, following_time):
    repository, current = tasks
    repository.set_settings({"timezone": "UTC"})
    now = datetime(2026, 12, 10, 14)
    parsed = parse("Revisar " + expression, now.date(), now)
    assert parsed["recurrence"]
    item = repository.create("owner", uuid4().hex, parsed)
    current[0] = done.replace(tzinfo=timezone.utc)
    completed = repository.complete_user("owner", item["id"], uuid4().hex)
    assert completed["recurrence"] == item["recurrence"]
    if following_date is None:
        assert completed["closed_at"]
    else:
        assert not completed["closed_at"]
        assert (completed["date"], completed["time"]) == (following_date, following_time)


def test_quick_entry_preserves_title_when_recurrence_cannot_be_scheduled():
    today = date(2026, 12, 10)
    assert parse("Conferir todo o estoque amanhã", today)["title"] == "Conferir todo o estoque"
    unsupported = "Revisar every mon at 8pm, tue at 9pm"
    preview = parse(unsupported, today)
    assert preview["title"] == unsupported and "warning" in preview and "date" not in preview


@pytest.mark.parametrize(("expression", "title"), [
    ("ev wed, fri", "revisar"),
    ("toda quarta-feira e sexta às 9h", "Revisar o contrato"),
    ("toda terça-feira alternada às 07:00 começando em 1 de janeiro", "Conferir logs"),
    ("hoje às nove", "Pagar"),
    ("tomorrow morning", "Revisar"),
    ("13/12/2026", "Conferir andamento"),
    ("+7 dias", "Verificar data"),
    ("na quarta-feira", "Verificar logs"),
    ("no date", "Organizar"),
])
def test_quick_entry_recognizes_a_schedule_before_the_title(expression, title):
    now = datetime(2026, 12, 13, 10)
    suffix = parse(f"{title} {expression}", now.date(), now)
    prefix = parse(f"{expression} {title}", now.date(), now)
    assert prefix == suffix and prefix["title"] == title and "date" in prefix


def test_quick_entry_can_explain_a_schedule_without_a_title_while_typing():
    today = date(2026, 12, 13)
    expression = "ev wed, fri"
    assert parse(expression, today) == {"title": expression}
    preview = parse(expression, today, allow_schedule_only=True)
    assert preview == {
        "title": "", "date": "2026-12-16",
        "recurrence": {
            "frequency": "custom", "unit": "calendar", "interval": 1,
            "start": "2026-12-13", "description": "ev wed, fri",
            "selectors": [{"kind": "weekday", "value": 2}, {"kind": "weekday", "value": 4}],
        },
    }
    assert parse("amanhã", today, allow_schedule_only=True)["date"] == "2026-12-14"


@pytest.mark.parametrize(("prompt", "title", "due", "hour", "frequency"), [
    ("Hoje revisar documentos amanhã", "Hoje revisar documentos", "2026-12-14", None, None),
    ("hoje revisar amanhã contratos 25/12/2026", "hoje revisar contratos", "2026-12-25", None, None),
    ("Revisar hoje no escritório amanhã", "Revisar hoje no escritório", "2026-12-14", None, None),
    ("hoje revisar ev wed, fri às 9h", "hoje revisar", "2026-12-16", "09:00", "custom"),
    ("ev wed, fri revisar amanhã", "ev wed, fri revisar", "2026-12-14", None, None),
    ("ev wed, fri revisar every Monday at nine am", "ev wed, fri revisar", "2026-12-14", "09:00", "weekly"),
    ("Revisar hoje toda terça desde 15/12/2026 até 30/12/2026", "Revisar hoje", "2026-12-15", None, "custom"),
    ("amanhã de manhã revisar hoje às oito", "amanhã de manhã revisar", "2026-12-13", "08:00", None),
    ("hoje revisar hoje", "hoje revisar", "2026-12-13", None, None),
    ("Hoje revisar no date", "Hoje revisar", None, None, None),
    ("reunir hoje, amanhã", "reunir hoje,", "2026-12-14", None, None),
    ("hoje revisar 31/02/2026 amanhã", "hoje revisar 31/02/2026", "2026-12-14", None, None),
    ("hoje revisar 32/12", "revisar 32/12", "2026-12-13", None, None),
    ("Revisar hoje 32/12", "Revisar 32/12", "2026-12-13", None, None),
    ("hoje revisar ev 32nd", "revisar ev 32nd", "2026-12-13", None, None),
])
def test_quick_entry_keeps_first_schedule_and_uses_last_valid_occurrence(prompt, title, due, hour, frequency):
    now = datetime(2026, 12, 13, 10)
    result = parse_prompt_schedule(prompt, now.date(), now)
    assert result["title"] == title
    assert "date" in result and result["date"] == due
    assert result.get("time") == hour
    assert (result["recurrence"] or {}).get("frequency") == frequency


@pytest.mark.parametrize("prompt", [
    "ev wed, fri revisar",
    "Conferir todo o estoque amanhã",
    "Revisar every mon at 8pm, tue at 9pm",
    "Revisar every first workday",
    "Revisar every 1st Wednesday",
    "hoje às nove Pagar",
    "Revisar amanhã de manhã",
    "Revisar em 2 dias",
    "Revisar 02/03/2027",
    "amanhã",
])
def test_quick_entry_preserves_existing_single_schedule_behavior(prompt):
    now = datetime(2026, 12, 13, 10)
    assert parse_prompt_schedule(prompt, now.date(), now) == parse(prompt, now.date(), now, allow_schedule_only=True)


def test_quick_entry_handles_ambiguous_leading_words_and_invalid_recurrence():
    today = date(2026, 12, 13)
    assert parse("Ter reunião", today) == {"title": "Ter reunião"}
    assert parse("Tom de voz no vídeo", today) == {"title": "Tom de voz no vídeo"}
    assert parse("Daily report", today) == {"title": "Daily report"}
    assert parse("Hoje revisar tudo sexta", today)["title"] == "Hoje revisar tudo"
    assert parse("ev wed, fri revisar sexta", today)["title"] == "revisar sexta"
    assert "warning" in parse("ev wed, inválido revisar", today)
    assert "warning" in parse("ev wed, fri às 99:99 revisar", today)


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
    directory = tmp_path / GENERATED_SCHEDULES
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


def test_migrating_generated_dispatch_preserves_reserved_occurrence(tasks, tmp_path, monkeypatch):
    repository, current = tasks
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    item = repository.create("owner", uuid4().hex, {
        "title": "Acompanhar", "responsible": "agent", "date": "2026-12-11",
    })
    identifier = SCHEDULE_PREFIX + item["id"]
    data_dir = root / "configs/daemon/services/task-scheduler"
    generated = root / GENERATED_SCHEDULES / f"{identifier}.toml"
    legacy = data_dir / "schedules" / generated.name
    legacy.parent.mkdir(parents=True)
    reconcile(root, repository.schedules())
    generated.replace(legacy)
    os.utime(legacy, (1_700_000_000, 1_700_000_000))
    manual = legacy.with_name("local.toml")
    manual.write_text("[unfinished", encoding="utf-8")

    def fail_publication(*args):
        raise OSError("falha na publicação")

    with monkeypatch.context() as patch:
        patch.setattr(scheduling, "publish_instance_file", fail_publication)
        with pytest.raises(OSError, match="falha na publicação"):
            reconcile(root, repository.schedules())
    assert legacy.is_file() and not generated.exists()

    current[0] = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    scheduler = TaskScheduler(root, data_dir, workspace=workspace, clock=lambda: current[0])
    store = scheduler.repository
    try:
        store.reconcile()
        store.materialize()
        occurrence = store.claim()
        assert occurrence["definition_id"] == identifier
        revision = store.get(identifier)["revision"]

        reconcile(root, repository.schedules())
        assert generated.is_file() and not legacy.exists()
        assert manual.read_text(encoding="utf-8") == "[unfinished"
        # Um stash antigo pode voltar a expor a mesma cópia legada.
        legacy.write_bytes(generated.read_bytes())
        catalog = inspect_schedules(root, schedule_id=identifier)
        assert [row["id"] for row in catalog["items"]].count(identifier) == 1
        assert catalog["selected"]["origin"] == "delegated_task"
        reconcile(root, repository.schedules())
        assert not legacy.exists()

        store.reconcile()
        store.materialize()
        assert store.get(identifier)["revision"] == revision
        assert store.begin(occurrence["id"])
        store.finish(occurrence["id"], "completed")
        assert store.claim() is None
        history = store.history(identifier)["items"]
        assert [(row["id"], row["state"]) for row in history] == [(occurrence["id"], "completed")]
    finally:
        scheduler.close()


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
