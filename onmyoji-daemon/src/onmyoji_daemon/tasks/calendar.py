"""Datas civis e regras de recorrência usadas pela lista de tarefas."""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import TasksError


WEEKDAYS = ("segunda monday", "terça tuesday", "quarta wednesday", "quinta thursday",
            "sexta friday", "sábado saturday", "domingo sunday")
WEEKDAY = {name: index for index, names in enumerate(WEEKDAYS) for name in names.split()}
MONTHS = ("janeiro january", "fevereiro february", "março march", "abril april", "maio may", "junho june",
          "julho july", "agosto august", "setembro september", "outubro october", "novembro november", "dezembro december")
MONTH = {name: index for index, names in enumerate(MONTHS, 1) for name in names.split()}
WORD_DAY = "|".join(WEEKDAY)
WORD_MONTH = "|".join(MONTH)
HOUR = r"(?:\d{1,2}:\d{2}(?:\s*[ap]m)?|\d{1,2}\s*[ap]m|\d{1,2}h(?:\d{2})?)"
RELATIVE = r"hoje|today|amanhã|tomorrow|daqui a \d+ dias?|em \d+ dias?|in \d+ days?"
ABSOLUTE = (rf"\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}(?:/\d{{4}})?|"
            rf"\d{{1,2}} de (?:{WORD_MONTH})(?: de \d{{4}})?|(?:{WORD_MONTH}) \d{{1,2}}(?:,? \d{{4}})?")
RECURRENCE = (rf"todos os dias|todo dia|every day|daily|semanalmente|weekly|mensalmente|monthly|anualmente|yearly|"
              rf"(?:toda|todo|every) (?:{WORD_DAY})(?:-feira)?|"
              rf"(?:todo mês(?: no)? dia|every month on(?: day)?) \d{{1,2}}|"
              rf"(?:todo ano em|every year on) (?:{ABSOLUTE})")
EXPRESSION = re.compile(
    rf"(?:^|\s)(?P<value>{RECURRENCE}|{RELATIVE}|{ABSOLUTE}|(?:(?:na|no|next) )?(?:{WORD_DAY})(?:-feira)?)"
    rf"(?:\s+(?:(?:às|as|at)\s+)?(?P<hour>{HOUR}))?$", re.IGNORECASE,
)
TIME_EXPRESSION = re.compile(rf"(?:^|\s)(?:às|as|at)\s+(?P<hour>{HOUR})$", re.IGNORECASE)
SPOKEN_HOURS = ("zero one two three four five six seven eight nine ten eleven twelve",
                "zero uma duas três quatro cinco seis sete oito nove dez onze doze")
SPOKEN_HOUR = {word: number for words in SPOKEN_HOURS for number, word in enumerate(words.split())}
SPOKEN_HOUR.update({"um": 1, "dois": 2})
SPOKEN_TIME = re.compile(rf"\b(às|as|at)\s+({'|'.join(SPOKEN_HOUR)}|\d{{1,2}})"
                         r"(?:\s*([ap])\.?m\.?|\s+da (manhã|tarde|noite))?$", re.IGNORECASE)


def zone(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(value)
    except (TypeError, ValueError, ZoneInfoNotFoundError) as error:
        raise TasksError("Selecione um fuso horário IANA válido.", "invalid_timezone") from error


def civil_date(value: str) -> date:
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        result = date.fromisoformat(value)
        if not 1900 <= result.year <= 9990:
            raise ValueError
        return result
    except (TypeError, ValueError) as error:
        raise TasksError("Informe uma data válida.", "invalid_date") from error


def civil_time(value: str) -> time:
    try:
        if not re.fullmatch(r"\d{2}:\d{2}", value):
            raise ValueError
        return time.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise TasksError("Informe um horário válido.", "invalid_time") from error


def instant(day: date, hour: time, tz: ZoneInfo) -> datetime | None:
    """Usa a primeira ocorrência de hora duplicada e pula horas inexistentes."""
    wall = datetime.combine(day, hour)
    candidate = wall.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
    return candidate if candidate.astimezone(tz).replace(tzinfo=None) == wall else None


def next_date(rule: dict, after: date, hour: time | None = None, tz: ZoneInfo | None = None) -> date:
    """Retorna a primeira data da regra posterior ao dia efetivo da baixa."""
    day = after
    while day.year <= after.year + 8:
        day += timedelta(days=1)
        frequency = rule["frequency"]
        matches = (frequency == "daily" or frequency == "weekly" and day.weekday() == rule["weekday"]
                   or frequency == "monthly" and day.day == rule["day"]
                   or frequency == "yearly" and (day.month, day.day) == (rule["month"], rule["day"]))
        if matches and (hour is None or tz is None or instant(day, hour, tz) is not None):
            return day
    raise TasksError("A regra não tem uma próxima data válida.", "invalid_recurrence")


def recurrence(value: dict | None) -> dict | None:
    if value is None:
        return None
    if isinstance(value, dict):
        frequency = value.get("frequency")
        fields = {"daily": {}, "weekly": {"weekday": range(7)}, "monthly": {"day": range(1, 32)},
                  "yearly": {"month": range(1, 13), "day": range(1, 32)}}
        limits = fields.get(frequency) if isinstance(frequency, str) else None
        if limits is not None and set(value) == {"frequency", *limits} and all(
            type(value[key]) is int and value[key] in bounds for key, bounds in limits.items()
        ) and (frequency != "yearly" or value["day"] <= calendar.monthrange(2000, value["month"])[1]):
            return value
    raise TasksError("Informe uma regra de recorrência válida.", "invalid_recurrence")


def _hour(value: str) -> str:
    parts = re.fullmatch(r"(\d{1,2})(?:[:h](\d{2})|h)?\s*([ap]m)?", value)
    hour, minute, period = parts.groups()
    number = int(hour)
    if period:
        if not 1 <= number <= 12:
            raise TasksError("Informe um horário válido.", "invalid_time")
        number = number % 12 + (12 if period == "pm" else 0)
    result = f"{number:02}:{int(minute or 0):02}"
    civil_time(result)
    return result


def _absolute(value: str, today: date) -> date:
    if "/" in value:
        first, second, *year = map(int, value.split("/"))
        if first <= 12 and second <= 12 and first != second:
            raise TasksError("Data ambígua. Escolha a data no formulário.", "ambiguous_date")
        day, month = (second, first) if second > 12 else (first, second)
        return date(year[0] if year else today.year, month, day)
    if not value[0].isdigit() or " de " in value:
        fields = value.replace(",", "").replace(" de ", " ").split()
        return date(int(fields[2]) if len(fields) == 3 else today.year,
                    MONTH[fields[0] if fields[0] in MONTH else fields[1]],
                    int(fields[1] if fields[0] in MONTH else fields[0]))
    return civil_date(value)


def _interpret(value: str, today: date) -> tuple[date, dict | None]:
    words = value.replace("-feira", "").split()
    weekday = WEEKDAY.get(words[-1])
    if value in {"hoje", "today", "amanhã", "tomorrow"}:
        return today + timedelta(days=value in {"amanhã", "tomorrow"}), None
    if re.fullmatch(RELATIVE, value):
        return today + timedelta(days=int(re.search(r"\d+", value)[0])), None
    if weekday is not None:
        repeat = words[0] in {"todo", "toda", "every"}
        distance = (weekday - today.weekday()) % 7
        return today + timedelta(days=distance or (7 if words[0] == "next" else 0)), (
            {"frequency": "weekly", "weekday": weekday} if repeat else None)
    if re.fullmatch(RECURRENCE, value):
        if value.startswith(("todo ano em ", "every year on ")):
            entry = _absolute(value.split(" ", 3)[-1], date(2000, 1, 1))
            rule = {"frequency": "yearly", "month": entry.month, "day": entry.day}
        elif value.startswith(("todo mês", "every month")):
            rule = {"frequency": "monthly", "day": int(words[-1])}
        else:
            rule = {"semanalmente": {"frequency": "weekly", "weekday": today.weekday()},
                    "weekly": {"frequency": "weekly", "weekday": today.weekday()},
                    "mensalmente": {"frequency": "monthly", "day": today.day},
                    "monthly": {"frequency": "monthly", "day": today.day},
                    "anualmente": {"frequency": "yearly", "month": today.month, "day": today.day},
                    "yearly": {"frequency": "yearly", "month": today.month, "day": today.day}}.get(value, {"frequency": "daily"})
        return next_date(recurrence(rule), today - timedelta(days=1)), rule
    return _absolute(value, today), None


def parse(text: str, today: date) -> dict:
    """Interpreta o sufixo de data em português ou inglês, preservando o título."""
    spoken = SPOKEN_TIME.search(text)
    if spoken:
        preposition, raw_hour, period, part_of_day = (value.casefold() if value else value for value in spoken.groups())
        hour = int(raw_hour) if raw_hour.isdecimal() else SPOKEN_HOUR[raw_hour]
        suffix = (period or ("a" if part_of_day == "manhã" else "p")) + "m" if period or part_of_day else "h"
        text = text[:spoken.start()] + f"{preposition} {hour}{suffix}"
    match = EXPRESSION.search(text) or TIME_EXPRESSION.search(text)
    if match is None or not text[:match.start()].strip():
        return {"title": text.strip()}
    result = {"title": text[:match.start()].strip()}
    try:
        value = match.groupdict().get("value")
        day, rule = _interpret(value.casefold(), today) if value else (today, None)
        result.update(date=civil_date(day.isoformat()).isoformat(), recurrence=rule)
        if match["hour"]:
            result["time"] = _hour(match["hour"].casefold())
    except (OverflowError, ValueError, TasksError) as error:
        return {**result, "warning": str(error) if isinstance(error, TasksError) else "Escolha uma data válida no formulário."}
    return result
