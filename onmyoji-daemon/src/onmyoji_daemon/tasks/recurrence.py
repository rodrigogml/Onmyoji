"""Regras de recorrência com intervalos e seleção de dias do calendário."""

import calendar
from datetime import date, datetime, timedelta

from . import TasksError


UNITS = {"days", "workdays", "weeks", "months", "years", "hours", "calendar"}
POSITIONS = {
    "weekday": range(7),
    "day": range(1, 32),
    "workday": range(1, 24),
    "ordinal": range(1, 6),
}


def validate(rule):
    def valid_date(value):
        return (isinstance(value, str) and date.fromisoformat(value).isoformat() == value
                and 1900 <= date.fromisoformat(value).year <= 9990)

    required = {"frequency", "unit", "interval", "start", "description"}
    if (not required <= rule.keys() or rule.keys() - required - {"until", "selectors", "from_completion"}
            or not isinstance(rule["unit"], str) or rule["unit"] not in UNITS
            or type(rule["interval"]) is not int or not 1 <= rule["interval"] <= 999
            or not isinstance(rule["description"], str) or not 0 < len(rule["description"]) <= 2000
            or type(rule.get("from_completion", False)) is not bool):
        return False
    try:
        if not valid_date(rule["start"]) or ("until" in rule and
                (not valid_date(rule["until"]) or rule["until"] < rule["start"])):
            return False
    except ValueError:
        return False
    if rule["unit"] != "calendar":
        return "selectors" not in rule
    selectors = rule.get("selectors")
    return (not rule.get("from_completion") and isinstance(selectors, list) and 0 < len(selectors) <= 64
            and all(_valid_selector(selector) for selector in selectors)
            and (rule["interval"] == 1 or all(selector["kind"] == "weekday" for selector in selectors)))


def _valid_selector(selector):
    if not isinstance(selector, dict) or selector.keys() - {"kind", "value", "month", "weekday"}:
        return False
    kind, value = selector.get("kind"), selector.get("value")
    if (not isinstance(kind, str) or kind not in POSITIONS or type(value) is not int
            or value not in POSITIONS[kind] and (value != -1 or kind == "weekday")):
        return False
    if "month" in selector:
        month = selector["month"]
        if type(month) is not int or not 1 <= month <= 12 or kind == "weekday":
            return False
        if kind == "day" and value > calendar.monthrange(2000, month)[1]:
            return False
    if kind == "ordinal":
        return type(selector.get("weekday")) is int and selector["weekday"] in range(7)
    return "weekday" not in selector


def month_offset(day, count):
    year, month = divmod(day.year * 12 + day.month - 1 + count, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def _matches(day, selector):
    if selector.get("month", day.month) != day.month:
        return False
    kind, value = selector["kind"], selector["value"]
    if kind == "weekday":
        return day.weekday() == value
    last = calendar.monthrange(day.year, day.month)[1]
    if kind == "day":
        return day.day == (last if value == -1 else value)
    if kind == "ordinal":
        if day.weekday() != selector["weekday"]:
            return False
        return day.day + 7 > last if value == -1 else (day.day - 1) // 7 + 1 == value
    if day.weekday() >= 5:
        return False
    if value == -1:
        return day.day + (3 if day.weekday() == 4 else 1) > last
    weeks, remainder = divmod(day.day - 1, 7)
    return weeks * 5 + sum((day.weekday() - offset) % 7 < 5 for offset in range(remainder + 1)) == value


def _advance_workdays(day, count):
    while day.weekday() >= 5:
        day += timedelta(days=1)
        count -= 1 if day.weekday() == 0 else 0
        if not count:
            return day
    weeks, extra = divmod(count, 5)
    return day + timedelta(days=weeks * 7 + extra + (2 if day.weekday() + extra >= 5 else 0))


def _interval_days(anchor, after, unit, step):
    if unit in {"days", "weeks"}:
        stride = step * (7 if unit == "weeks" else 1)
        index = max(0, (after - anchor).days // stride + 1)
        while True:
            yield anchor + timedelta(days=stride * index)
            index += 1
    if unit in {"months", "years"}:
        stride = step * (12 if unit == "years" else 1)
        months = (after.year - anchor.year) * 12 + after.month - anchor.month
        index = max(0, months // stride)
        while True:
            day = month_offset(anchor, stride * index)
            if day > after:
                yield day
            index += 1
    day = anchor
    while True:
        if day > after:
            yield day
        day = _advance_workdays(day, step)


def next_day(rule, after, anchor, valid):
    """Retorna a primeira ocorrência posterior a after, respeitando o limite inclusivo."""
    start = date.fromisoformat(rule["start"])
    after = max(after, start - timedelta(days=1))
    end = date.fromisoformat(rule["until"]) if "until" in rule else date(9990, 12, 31)
    if end <= after:
        return None
    unit, step = rule["unit"], rule["interval"]
    if unit != "calendar":
        for day in _interval_days(anchor, after, unit, step):
            if day > end:
                return None
            if valid(day):
                return day
    else:
        # A maior lacuna entre seletores de calendário válidos é de oito anos (29/02).
        window = max(366 * 9, step * 7 + 7)
        limit = date.fromordinal(min(end.toordinal(), after.toordinal() + window))
        week_start = start - timedelta(days=start.weekday())
        day = after + timedelta(days=1)
        while day <= limit:
            week = (day - week_start).days // 7
            if week % step == 0 and any(_matches(day, selector) for selector in rule["selectors"]) and valid(day):
                return day
            day += timedelta(days=1)
        if limit == end:
            return None
    raise TasksError("A regra não tem uma próxima data válida.", "invalid_recurrence")


def next_hour(rule, due, after, valid):
    """Usa a hora da conclusão ou a cadência do vencimento, inclusive no mesmo dia."""
    anchor = after if rule.get("from_completion") else due
    stride = timedelta(hours=rule["interval"])
    index = max(1, (after - anchor) // stride + 1)
    end = date.fromisoformat(rule["until"]) if "until" in rule else date(9990, 12, 31)
    while True:
        candidate = anchor + index * stride
        if candidate.date() > end:
            return None
        if valid(candidate.date(), candidate.time()):
            return candidate
        index += 1
