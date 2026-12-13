"""Datas civis e regras de recorrência usadas pela lista de tarefas."""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone
import re
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import TasksError
from . import recurrence as rules


WEEKDAYS = ("segunda seg monday mon", "terça terca ter tuesday tue tues", "quarta qua quar wednesday wed weds",
            "quinta qui quin thursday thu thur thurs", "sexta sex friday fri",
            "sábado sabado sáb sab saturday sat", "domingo dom sunday sun")
WEEKDAY = {name: index for index, names in enumerate(WEEKDAYS) for name in names.split()}
MONTHS = ("janeiro january jan", "fevereiro february fev feb", "março marco march mar", "abril april abr apr",
          "maio may mai", "junho june jun", "julho july jul", "agosto august ago aug", "setembro september set sep sept",
          "outubro october out oct", "novembro november nov", "dezembro december dez dec")
MONTH = {name: index for index, names in enumerate(MONTHS, 1) for name in names.split()}
WORD_DAY = "|".join(WEEKDAY)
WORD_MONTH = "|".join(MONTH)
HOUR = r"(?:\d{1,2}:\d{2}(?:\s*[ap]m)?|\d{1,2}\s*[ap]m|\d{1,2}h(?:\d{2})?|noon|midnight|meio-dia|meia-noite)"
RELATIVE = (r"hoje|today|tod|amanhã|amanha|tomorrow|tom|"
            r"(?:daqui a |em |in |\+)\d+\s*(?:dias?|days?|semanas?|weeks?|meses?|months?|anos?|years?|horas?|hours?|minutos?|minutes?)")
ABSOLUTE = (rf"\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}(?:/\d{{4}})?|"
            rf"\d{{1,2}} (?:de )?(?:{WORD_MONTH})\.?(?: (?:de )?\d{{4}})?|"
            rf"(?:{WORD_MONTH})\.? \d{{1,2}}(?:,? \d{{4}})?|\d{{4}}/\d{{1,2}}/\d{{1,2}}")
WEEKDAY_EXPRESSION = rf"(?:(?:na|no|next|próxim[oa]|proxim[oa]) )?(?:{WORD_DAY})(?:-feira| feira)?"
RECURRENCE = (rf"todos os dias|todo dia|every day|daily|semanalmente|weekly|mensalmente|monthly|anualmente|yearly|"
              rf"(?:toda|todo|every) (?:{WORD_DAY})(?:-feira)?|"
              rf"(?:todo mês(?: no)? dia|every month on(?: day)?) \d{{1,2}}|"
              rf"(?:todo ano em|every year on) (?:{ABSOLUTE})")
TIME_SUFFIX = rf"(?:\s+(?:(?:às|as|at|ao|à)\s+)?(?P<hour>{HOUR}))?"
TIME_EXPRESSION = re.compile(rf"(?:^|\s)(?:(?:às|as|at|ao|à)\s+)?(?P<hour>{HOUR})$", re.IGNORECASE)
SPOKEN_HOURS = ("zero one two three four five six seven eight nine ten eleven twelve",
                "zero uma duas três quatro cinco seis sete oito nove dez onze doze")
SPOKEN_HOUR = {word: number for words in SPOKEN_HOURS for number, word in enumerate(words.split())}
SPOKEN_HOUR.update({"um": 1, "dois": 2})
SPOKEN_TIME_VALUE = (rf"\b(às|as|at)\s+({'|'.join(SPOKEN_HOUR)}|\d{{1,2}})"
                     r"(?:\s*([ap])\.?m\.?|\s+da (manhã|tarde|noite))?")
SPOKEN_TIME = re.compile(SPOKEN_TIME_VALUE + "$", re.IGNORECASE)


def _normalized(value):
    return "".join(char for char in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(char))


ALTERNATING_PERIOD = r"dia sim,\s*dia n[aã]o|semana sim,\s*semana n[aã]o|m[eê]s sim,\s*m[eê]s n[aã]o"
REPEAT_PREFIX = (rf"(?:every\s+other|{ALTERNATING_PERIOD}|a\s+cada|everyday|every|ev|"
                 rf"todo(?:s\s+os)?|toda(?:s\s+as)?|td|after|depois\s+de)")
REPEAT_WORDS = {
    "diario": ("days", 1), "diariamente": ("days", 1), "daily": ("days", 1),
    "semanal": ("weeks", 1), "semanalmente": ("weeks", 1), "weekly": ("weeks", 1),
    "mensal": ("months", 1), "mensalmente": ("months", 1), "monthly": ("months", 1),
    "anual": ("years", 1), "anualmente": ("years", 1), "annually": ("years", 1), "yearly": ("years", 1),
    "trimestral": ("months", 3), "trimestralmente": ("months", 3), "quarterly": ("months", 3),
}
REPEAT_START = re.compile(
    rf"(?<!\S)(?:every\s+other|everyday|every!?|ev!?|todo(?:s\s+os)?!?|toda(?:s\s+as)?!?|"
    rf"td!?|a\s+cada!?|after|depois\s+de|{ALTERNATING_PERIOD})(?=\s|$)|"
    rf"(?<!\S)(?:{'|'.join(REPEAT_WORDS)}|diário)(?=\s|$)", re.IGNORECASE,
)
UNITS = {
    name: unit for names, unit in [
        ("dia dias day days", "days"), ("semana semanas week weeks", "weeks"),
        ("mes meses month months", "months"), ("ano anos year years", "years"),
        ("hora horas hour hours", "hours"), ("minuto minutos minute minutes", "minutes"),
        ("weekday weekdays workday workdays", "workdays"), ("trimestre trimestres quarter quarters", "quarters"),
    ] for name in names.split()
}
ORDINALS = {
    word: number for number, group in enumerate((
        "first primeiro primeira", "second segundo segunda", "third terceiro terceira",
        "fourth quarto quarta", "fifth quinto quinta",
    ), 1) for word in group.split()
} | {"last": -1, "ultimo": -1, "ultima": -1}
WORKDAY = r"(?:workdays?|weekdays?|dias?\s+(?:uteis|util|de\s+semana|de\s+trabalho))"
BOUNDARY = re.compile(
    r"\s+(?:(?P<start>starting(?: on| at)?|from|(?:comecando|iniciando)(?: em| as)?|"
    r"a partir (?:de|das?)|desde)"
    r"|(?P<until>ending(?: on)?|until|ate|terminando(?: em)?|termine em)|(?P<duration>for|por|durante))\s+"
)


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
        if frequency == "custom" and rules.validate(value):
            return value
        fields = {"daily": {}, "weekly": {"weekday": range(7)}, "monthly": {"day": range(1, 32)},
                  "yearly": {"month": range(1, 13), "day": range(1, 32)}}
        limits = fields.get(frequency) if isinstance(frequency, str) else None
        if limits is not None and set(value) == {"frequency", *limits} and all(
            type(value[key]) is int and value[key] in bounds for key, bounds in limits.items()
        ) and (frequency != "yearly" or value["day"] <= calendar.monthrange(2000, value["month"])[1]):
            return value
    raise TasksError("Informe uma regra de recorrência válida.", "invalid_recurrence")


def _hour(value: str) -> str:
    if value in {"noon", "meio-dia"}:
        return "12:00"
    if value in {"midnight", "meia-noite"}:
        return "00:00"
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
        if re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", value):
            return date(*map(int, value.split("/")))
        first, second, *year = map(int, value.split("/"))
        if first <= 12 and second <= 12 and first != second:
            raise TasksError("Data ambígua. Escolha a data no formulário.", "ambiguous_date")
        day, month = (second, first) if second > 12 else (first, second)
        return date(year[0] if year else today.year, month, day)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return civil_date(value)
    fields = value.replace(",", "").replace(".", "").replace(" de ", " ").split()
    if fields[0] in MONTH:
        month, day = MONTH[fields[0]], int(fields[1])
    else:
        day, month = int(fields[0]), MONTH[fields[1]]
    return date(int(fields[2]) if len(fields) == 3 else today.year, month, day)


def _interpret(value: str, today: date) -> tuple[date | None, dict | None]:
    words = value.replace("-feira", "").removesuffix(" feira").split()
    if value in {"hoje", "today", "tod", "amanhã", "amanha", "tomorrow", "tom"}:
        return today + timedelta(days=value in {"amanhã", "amanha", "tomorrow", "tom"}), None
    if offset := re.search(r"(\d+)\s*([a-z]+)$", _normalized(value)):
        if re.fullmatch(RELATIVE, value):
            count, unit = int(offset[1]), UNITS[offset[2]]
            if unit in {"months", "years"}:
                return rules.month_offset(today, count * (12 if unit == "years" else 1)), None
            if unit in {"days", "weeks"}:
                return today + timedelta(days=count * (7 if unit == "weeks" else 1)), None
    if re.fullmatch(WEEKDAY_EXPRESSION, value) or (
        len(words) == 2 and words[0] in {"todo", "toda", "every"} and words[-1] in WEEKDAY
    ):
        weekday = WEEKDAY[words[-1]]
        repeat = words[0] in {"todo", "toda", "every"}
        distance = (weekday - today.weekday()) % 7
        if words[0] in {"next", "próxima", "próximo", "proxima", "proximo"}:
            distance = 7 - today.weekday() + weekday
        return today + timedelta(days=distance), (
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
    if re.fullmatch(SPECIAL_DATES, value):
        return _special_date(value, today), None
    return _absolute(value, today), None


def _ordinal(raw):
    if raw in ORDINALS:
        return ORDINALS[raw]
    match = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th|[ºªo])?", raw)
    return int(match[1]) if match else None


HOLIDAYS = {
    "new year day": (1, 1), "new years day": (1, 1), "ano novo": (1, 1), "dia de ano novo": (1, 1),
    "valentine": (2, 14), "valentines day": (2, 14), "namorados": (6, 12), "dia dos namorados": (6, 12),
    "halloween": (10, 31), "dia das bruxas": (10, 31),
    "christmas": (12, 25), "natal": (12, 25), "new year eve": (12, 31),
    "new years eve": (12, 31), "vespera de ano novo": (12, 31),
}
ORDINAL_WORD = r"(?:\d{1,2}(?:st|nd|rd|th|[ºªo])?|" + "|".join(ORDINALS) + r")"
HOLIDAY_WORD = "|".join(key.replace("years", "year['’]?s").replace("valentines", "valentine['’]?s")
                        .replace("vespera", "v[eé]spera") for key in HOLIDAYS)
PART_OF_DAY = {
    "morning": "09:00", "manhã": "09:00", "manha": "09:00",
    "afternoon": "12:00", "tarde": "12:00", "evening": "19:00", "night": "22:00", "noite": "19:00",
}
SPECIAL_DATES = (
    rf"no (?:due )?date|sem (?:data(?: de vencimento)?|vencimento)|someday|algum dia|next (?:week|month|year)|"
    rf"pr[oó]xim[oa] (?:semana|m[eê]s|ano)|(?:this|next) weekend|(?:neste|(?:no )?pr[oó]ximo) fim de semana|"
    rf"later this week|(?:mais tarde |ainda )?nesta semana|end of (?:the )?month|(?:fim|final) do m[eê]s|"
    rf"(?:mid[- ]|(?:meados|meio) (?:de )?)(?:{WORD_MONTH})|(?:{HOLIDAY_WORD})|"
    rf"(?:{ORDINAL_WORD}) (?:{WORD_DAY})(?:-feira)? (?:(?:de|of) )?(?:{WORD_MONTH})|"
    rf"dia \d{{1,2}}|\d{{1,2}}(?:st|nd|rd|th|[ºª])|"
    rf"\d+ (?:days? |weeks? |dias? |semanas? )?(?:before|after|antes(?: d[eo])?|depois(?: d[eo])?) (?:{ABSOLUTE}|{HOLIDAY_WORD})"
)
PART_WORD = "|".join(PART_OF_DAY)
PART_DATE = (
    rf"(?:(?P<day>tomorrow|tom|amanh[ãa]|today|tod|hoje)\s*(?:(?:de|pela|à|a)\s+)?|in the\s+|(?:de|pela|à|a)\s+)"
    rf"(?P<part>{PART_WORD})"
)
PART_EXPRESSION = re.compile(rf"(?:^|\s){PART_DATE}$", re.IGNORECASE)
DATE_VALUE = rf"(?:{RELATIVE}|{SPECIAL_DATES}|{ABSOLUTE}|{WEEKDAY_EXPRESSION})"
EXPRESSION = re.compile(
    rf"(?:^|\s)(?P<value>{RECURRENCE}|{DATE_VALUE})"
    rf"{TIME_SUFFIX}$", re.IGNORECASE,
)
LEADING_DATE = re.compile(
    rf"(?:{RELATIVE}|{SPECIAL_DATES}|{ABSOLUTE}|{HOUR}|(?:na|no|next|pr[oó]xim[oa]) (?:{WORD_DAY})(?:-feira| feira)?"
    rf"|(?:{WORD_DAY})(?:-feira| feira)|(?:de|pela|in the) (?:{PART_WORD})|(?:às|as|at|ao|à))(?=\s|$|[.!?])",
    re.IGNORECASE,
)
SCHEDULE_CONTINUATION = re.compile(
    rf"^(?:[,;]|(?:às|as|at|ao|à)\s+(?:\d|{HOUR}(?:\s|$)|(?:{'|'.join(SPOKEN_HOUR)})(?:\s|$)))",
    re.IGNORECASE,
)
PROMPT_CLOCK = rf"(?:(?:(?:às|as|at|ao|à)\s+)?{HOUR}|(?:às|as|at)\s+\d{{4}}|{SPOKEN_TIME_VALUE})"
PROMPT_DATE = re.compile(
    rf"(?:{PART_DATE}|{DATE_VALUE}(?:\s+{PROMPT_CLOCK})?|{PROMPT_CLOCK})[.!?,;]*(?=\s|$)", re.IGNORECASE,
)
REPEAT_LIST = re.compile(r"(?:,|\s(?:e|and|virgula|vírgula|comma))$", re.IGNORECASE)
PROMPT_CLOCK_TOKEN = re.compile(rf"{PROMPT_CLOCK}(?=\s|$|[.!?])", re.IGNORECASE)
ORDINAL_WEEKDAY = re.compile(rf"{ORDINAL_WORD}\s+(?:{WORD_DAY})(?:-feira| feira)?(?=\s|$|[,.!?])", re.IGNORECASE)


def _selector(value):
    value = value.replace(".", "").replace("'", "").replace("’", "").strip()
    if value in HOLIDAYS:
        month, day = HOLIDAYS[value]
        return {"kind": "day", "month": month, "value": day}
    if re.fullmatch(r"(?:last day|ultimo dia)(?: of (?:the )?month| do mes)?", value):
        return {"kind": "day", "value": -1}
    day = value.removesuffix("-feira").removesuffix(" feira")
    if day in WEEKDAY:
        return {"kind": "weekday", "value": WEEKDAY[day]}
    if match := re.fullmatch(rf"({ORDINAL_WORD})\s+{WORKDAY}(?: of (?:the )?month| do mes)?", value):
        return {"kind": "workday", "value": _ordinal(match[1])}
    if match := re.fullmatch(
        rf"({ORDINAL_WORD})\s+({WORD_DAY})(?:-feira| feira)?"
        rf"(?:\s+(?:(?:de|of)\s+)?({WORD_MONTH})|\s+(?:of (?:the )?month|do mes))?", value,
    ):
        return {"kind": "ordinal", "value": _ordinal(match[1]), "weekday": WEEKDAY[match[2]],
                **({"month": MONTH[match[3]]} if match[3] else {})}
    if match := re.fullmatch(
        rf"(?:(?:day|dia) )?({ORDINAL_WORD})(?:\s+(?:de )?({WORD_MONTH})| of (?:the )?month| do mes)?", value,
    ):
        return {"kind": "day", "value": _ordinal(match[1]), **({"month": MONTH[match[2]]} if match[2] else {})}
    if match := re.fullmatch(rf"({WORD_MONTH}) ({ORDINAL_WORD})", value):
        return {"kind": "day", "month": MONTH[match[1]], "value": _ordinal(match[2])}
    return None


def _special_date(value, today):
    value = _normalized(value).replace("'", "").replace("’", "")
    if value in {"no date", "no due date", "sem data", "sem vencimento", "sem data de vencimento"}:
        return None
    if value in {"someday", "algum dia"}:
        return rules.month_offset(today, 2)
    if value in {"next month", "proximo mes"}:
        return rules.month_offset(today, 1)
    if value in {"next year", "proximo ano"}:
        return date(today.year + 1, 1, 1)
    if value in {"next week", "proxima semana"}:
        return today + timedelta(days=7 - today.weekday())
    if value in {"this weekend", "next weekend", "neste fim de semana", "no proximo fim de semana", "proximo fim de semana"}:
        later = value.startswith(("next", "no proximo", "proximo"))
        return today + timedelta(days=(5 - today.weekday()) % 7 + (7 if later else 0))
    if value in {"later this week", "mais tarde nesta semana", "ainda nesta semana", "nesta semana"}:
        return today + timedelta(days=2 if today.weekday() < 4 else 1)
    if value in {"end of month", "end of the month", "fim do mes", "final do mes"}:
        return today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if match := re.fullmatch(rf"(?:mid[- ]|(?:meados|meio) (?:de )?)({WORD_MONTH})", value):
        day = date(today.year, MONTH[match[1]], 15)
        return day.replace(year=day.year + 1) if day < today else day
    if match := re.fullmatch(r"(\d+)\s+(?:(\w+)\s+)?(before|after|antes(?: d[eo])?|depois(?: d[eo])?)\s+(.+)", value):
        day = _bound(match[4], today)
        count = int(match[1]) * (7 if UNITS.get(match[2]) == "weeks" else 1)
        return day + timedelta(days=-count if match[3].startswith(("before", "antes")) else count)
    selector = _selector(value)
    if selector is None:
        raise ValueError
    rule = {"unit": "calendar", "interval": 1, "selectors": [selector], "start": today.isoformat()}
    return rules.next_day(rule, today - timedelta(days=1), today, lambda _: True)


def _interval(value):
    if re.fullmatch(WORKDAY, value):
        return "workdays", 1
    numbers = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
               "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    match = re.fullmatch(rf"(?:(\d+|{'|'.join(numbers)})\s+)?(.+)", value)
    count, name = match.groups() if match else (None, "")
    unit = "workdays" if re.fullmatch(WORKDAY, name) else UNITS.get(name)
    count = numbers[count] if count in numbers else int(count or 1)
    return ("months", count * 3) if unit == "quarters" else (unit, count)


def _bound(value, today):
    if re.fullmatch(ABSOLUTE, value):
        result = _absolute(value, today)
        if result < today and not re.search(r"\b\d{4}\b", value):
            result = result.replace(year=result.year + 1)
        return result
    if re.fullmatch(rf"{RELATIVE}|(?:{WORD_DAY})(?:-feira| feira)?", value):
        return _interpret(value.replace(" feira", "-feira"), today)[0]
    if value in HOLIDAYS or re.fullmatch(SPECIAL_DATES, value):
        day = _special_date(value, today)
        if day is not None:
            return day
    raise ValueError


def _duration(start, value):
    unit, count = _interval(re.sub(r"^(?:em|in)\s+", "", value))
    if unit in {"days", "weeks"}:
        return start + timedelta(days=count * (7 if unit == "weeks" else 1) - 1)
    if unit in {"months", "years"}:
        return rules.month_offset(start, count * (12 if unit == "years" else 1)) - timedelta(days=1)
    raise ValueError


def _repeat(value, today, now):
    # Separa início e fim antes de ler o horário ou a lista de dias.
    normalized = re.sub(r"^((?:todo|cada) dia) de (?=\d)", r"\1 desde ", _normalized(value))
    markers = list(BOUNDARY.finditer(normalized))
    pattern = normalized[:markers[0].start()] if markers else normalized
    boundaries = {}
    for index, marker in enumerate(markers):
        key = marker.lastgroup
        if key in boundaries:
            raise ValueError
        end = markers[index + 1].start() if index + 1 < len(markers) else len(normalized)
        boundaries[key] = normalized[marker.end():end]
    if "until" in boundaries and "duration" in boundaries:
        raise ValueError
    hour = None
    if match := re.search(rf"\s+((?:as|at|ao|a)\s+)?({HOUR}|\d{{1,2}})$", pattern):
        if match[1] or not match[2].isdecimal():
            hour = _hour(match[2])
            pattern = pattern[:match.start()]
    start = today
    if entry := boundaries.get("start"):
        if match := re.search(rf"(?:^|\s+)(?:(?:as|at)\s+)?({HOUR})$", entry):
            hour = _hour(match[1])
            entry = entry[:match.start()].strip()
        if entry:
            start = _bound(entry, today)
    end = None
    if "until" in boundaries:
        entry = boundaries["until"]
        end = _duration(start, entry) if entry.startswith(("in ", "em ")) else _bound(entry, start)
    if "duration" in boundaries:
        end = _duration(start, boundaries["duration"])
    if pattern in REPEAT_WORDS:
        unit, count = REPEAT_WORDS[pattern]
        selectors = []
        from_completion = False
    else:
        prefix = re.match(rf"({REPEAT_PREFIX})(!)?(?:\s+|$)", pattern)
        if not prefix:
            raise ValueError
        name = prefix[1]
        body = re.sub(r"^[oa]\s+", "", pattern[prefix.end():])
        alternating_period = re.fullmatch(ALTERNATING_PERIOD, name)
        alternate = name == "every other" or alternating_period is not None
        from_completion = bool(prefix[2]) or name in {"after", "depois de"}
        if not body and name == "everyday":
            body = "day"
        if not body and alternating_period:
            body = name.split()[0]
        if body in {"weekend", "fim de semana"}:
            body = "sat, sun"
        if body.endswith((" alternado", " alternada")):
            alternate = True
            body = body.rsplit(" ", 1)[0]
        if alternating := re.fullmatch(r"(.+) sim,\s*\1 nao", body):
            alternate = True
            body = alternating[1]
        unit, count = _interval(body)
        selectors = []
        if unit is None:
            count = 1
            parts = re.split(r"\s*,\s*(?:(?:e|and)\s+)?|\s+(?:e|and|virgula|comma)\s+", body)
            for part in parts:
                part = re.sub(r"^(?:todo|toda|every|td|ev)\s+", "", part)
                match = _selector(part)
                if match is None:
                    raise ValueError
                if match not in selectors:
                    selectors.append(match)
            unit = "calendar"
        if alternate:
            count *= 2
            if unit == "calendar" and all(selector["kind"] == "weekday" for selector in selectors):
                start += timedelta(days=min((selector["value"] - start.weekday()) % 7 for selector in selectors))
                if "start" not in boundaries:
                    start += timedelta(days=7)
    if unit == "workdays" and start.weekday() >= 5:
        start += timedelta(days=7 - start.weekday())
    rule = {"frequency": "custom", "unit": unit, "interval": count, "start": start.isoformat(), "description": value}
    if selectors:
        rule["selectors"] = selectors
    if end:
        rule["until"] = end.isoformat()
    if from_completion:
        rule["from_completion"] = True
    recurrence(rule)
    if unit == "hours":
        local = now or datetime.combine(today, time())
        first = datetime.combine(start, civil_time(hour) if hour else local.time().replace(second=0, microsecond=0))
        if first < local.replace(second=0, microsecond=0):
            first = rules.next_hour(rule, first, local, lambda *_: True)
        if first is None or end and first.date() > end:
            raise ValueError
        return first.date(), rule, first.strftime("%H:%M")
    first = rules.next_day(rule, today - timedelta(days=1), start, lambda _: True)
    if first is None:
        raise ValueError
    return first, rule, hour


def _looks_recurring(marker, text):
    prefix = _normalized(marker[0])
    if prefix not in {"todo", "toda", "todos os", "todas as", "every", "after", "depois de"}:
        return True
    rest = re.sub(r"^[oa]\s+", "", _normalized(text[marker.end():].strip()))
    head = re.split(r"[\s,.-]", rest, maxsplit=1)[0]
    return (not head or head[0].isdigit() or head in WEEKDAY or head in MONTH or head in UNITS
            or head in ORDINALS or head in {"fim", "weekend", "day", "dia", "other", "christmas"}
            or any(rest.startswith(holiday) for holiday in HOLIDAYS))


def following(rule, due, hour, now, tz):
    """Calcula o próximo ciclo e mantém o horário civil explícito, quando houver."""
    if rule["frequency"] != "custom":
        return next_date(rule, max(now.date(), due), hour, tz), None
    if rule["unit"] == "hours":
        current = now.replace(tzinfo=None)
        anchor = datetime.combine(due, hour or time())
        result = rules.next_hour(rule, anchor, current, lambda day, at: instant(day, at, tz) is not None)
        return (result.date(), result.strftime("%H:%M")) if result else (None, None)
    anchor = now.date() if rule.get("from_completion") else due
    # Um intervalo sempre avança pelo menos um passo em relação à sua âncora.
    after = max(anchor, now.date())
    if rule.get("from_completion"):
        after = max(after, date.fromisoformat(rule["start"]))
    return rules.next_day(rule, after, anchor, lambda day: hour is None or instant(day, hour, tz) is not None), None


def _parse_suffix(text: str, today: date, now: datetime | None) -> dict:
    """Interpreta o sufixo de data em português ou inglês."""
    original = text.strip()
    text = original.rstrip(".!?")
    text = re.sub(r"(\b(?:às|as|at)\s+)(\d{2})(\d{2})$", r"\1\2:\3", text, flags=re.I)
    spoken = SPOKEN_TIME.search(text)
    if spoken:
        preposition, raw_hour, period, part_of_day = (value.casefold() if value else value for value in spoken.groups())
        hour = int(raw_hour) if raw_hour.isdecimal() else SPOKEN_HOUR[raw_hour]
        suffix = (period or ("a" if part_of_day == "manhã" else "p")) + "m" if period or part_of_day else "h"
        text = text[:spoken.start()] + f"{preposition} {hour}{suffix}"
    part = PART_EXPRESSION.search(text)
    if part and text[:part.start()].strip():
        day = _interpret(part["day"].casefold(), today)[0] if part["day"] else today
        return {"title": text[:part.start()].strip(), "date": day.isoformat(), "recurrence": None,
                "time": PART_OF_DAY[part["part"].casefold()]}
    match = EXPRESSION.search(text) or TIME_EXPRESSION.search(text)
    repeat = next((marker for marker in REPEAT_START.finditer(text)
                   if text[:marker.start()].strip() and _looks_recurring(marker, text)), None)
    if repeat and not (match and match.groupdict().get("value") and match.start() <= repeat.start()):
        title = text[:repeat.start()].strip()
        try:
            day, rule, hour = _repeat(text[repeat.start():], today, now)
            return {"title": title, "date": civil_date(day.isoformat()).isoformat(), "recurrence": rule,
                    **({"time": hour} if hour else {})}
        except (OverflowError, ValueError, TasksError):
            # "after" e "depois de" também aparecem em títulos comuns.
            if not re.match(r"^(?:after|depois)", repeat[0], re.I) or re.search(r"\d", text[repeat.end():]):
                return {"title": original, "warning": "Recorrência não reconhecida. Confira a regra no formulário."}
    if match is None or not text[:match.start()].strip():
        return {"title": original}
    result = {"title": text[:match.start()].strip()}
    try:
        value = match.groupdict().get("value")
        if value and re.fullmatch(RELATIVE, value, re.I):
            relative = re.search(r"(\d+)\s*([a-z]+)$", _normalized(value))
            if relative and (unit := UNITS[relative[2]]) in {"hours", "minutes"}:
                if now is None:
                    raise ValueError
                due = now + timedelta(minutes=int(relative[1]) * (60 if unit == "hours" else 1))
                return {**result, "date": due.date().isoformat(), "recurrence": None, "time": due.strftime("%H:%M")}
        day, rule = _interpret(value.casefold(), today) if value else (today, None)
        result.update(date=civil_date(day.isoformat()).isoformat() if day else None, recurrence=rule)
        if match["hour"]:
            hour = _hour(match["hour"].casefold())
            if day is None:
                raise ValueError
            if value is None and now and civil_time(hour) < now.time():
                result["date"] = (day + timedelta(days=1)).isoformat()
            result["time"] = hour
    except (OverflowError, ValueError, TasksError) as error:
        return {**result, "warning": str(error) if isinstance(error, TasksError) else "Escolha uma data válida no formulário."}
    return result


def _parse_schedule(value, today, now):
    # A marca serve de título para reutilizar a gramática de sufixos.
    result = _parse_suffix("Tarefa " + value, today, now)
    if result["title"] == "Tarefa" and ("date" in result or "warning" in result):
        return {key: value for key, value in result.items() if key != "title"}
    return None


def parse(text: str, today: date, now: datetime | None = None, *, allow_schedule_only: bool = False) -> dict:
    """Interpreta a data no fim ou no início do texto, preservando o título."""
    original = text.strip()
    marker = REPEAT_START.match(original)
    explicit_repeat = marker and _normalized(marker[0]) not in REPEAT_WORDS and _looks_recurring(marker, original)
    leading_date = LEADING_DATE.match(original)
    # Abreviações como "tom" também podem iniciar um título comum em português.
    leading_date = leading_date and leading_date[0].casefold() not in {"tom", "tod"}
    if (allow_schedule_only or explicit_repeat or leading_date) and original:
        schedule = _parse_schedule(original, today, now)
        if schedule and allow_schedule_only:
            return {**schedule, "title": ""}
        if schedule and "warning" not in schedule:
            return {"title": original}

    suffix = _parse_suffix(original, today, now)
    if not explicit_repeat and (not leading_date or "date" in suffix or "warning" in suffix):
        return suffix

    # Procura a maior expressão completa: "ev wed, fri" antes de "revisar".
    for boundary in reversed(list(re.finditer(r"\s+", original))):
        prefix, title = original[:boundary.start()], original[boundary.end():]
        if SCHEDULE_CONTINUATION.match(title) or (
            explicit_repeat and (BOUNDARY.match(" " + _normalized(title)) or re.match(r"(?:e|and)\s", title, re.I))
        ):
            continue
        if schedule := _parse_schedule(prefix, today, now):
            return {**schedule, "title": title}

    if explicit_repeat and "date" not in suffix:
        return {"title": original, "warning": "Recorrência não reconhecida. Confira a regra no formulário."}
    return suffix


def _prompt_recurrence(text, words, index, marker, today, now):
    """Encontra a regra mais longa sem confundir datas de início ou fim com outra regra."""
    start = words[index].start()
    limit = len(words)
    date_end = marker.end()
    for next_index in range(index + 1, limit):
        boundary = words[next_index].start()
        prefix = text[start:boundary].rstrip()
        if REPEAT_START.match(text, boundary) and not REPEAT_LIST.search(prefix):
            limit = next_index
            break
        if boundary < date_end:
            continue
        if ordinal := ORDINAL_WEEKDAY.match(text, boundary):
            date_end = ordinal.end()
        if candidate := PROMPT_DATE.match(text, boundary):
            date_end = max(date_end, candidate.end())
            if PROMPT_CLOCK_TOKEN.match(text, boundary) or REPEAT_LIST.search(prefix):
                continue
            schedule = _parse_schedule(prefix, today, now)
            if schedule and "warning" not in schedule:
                limit = next_index
                break

    for end_index in range(limit - 1, index - 1, -1):
        end = words[end_index].end()
        remainder = text[end:].lstrip()
        if (SCHEDULE_CONTINUATION.match(remainder) or BOUNDARY.match(" " + _normalized(remainder))
                or re.match(r"(?:e|and|vírgula|comma)\s", remainder, re.I)):
            continue
        schedule = _parse_schedule(text[start:end], today, now)
        if schedule and "warning" not in schedule:
            return end, schedule
    return None


def _invalid_recurrence_end(text, marker):
    """Mantém datas de uma lista malformada como parte da regra, sem reaproveitá-las."""
    end = marker.end()
    while gap := re.compile(r"\s+(?:(?:e|and)\s+)?").match(text, end):
        member = PROMPT_DATE.match(text, gap.end())
        if not member:
            break
        end = member.end()
        if not member[0].endswith(","):
            break
    return end


def parse_prompt_schedule(text: str, today: date, now: datetime | None = None) -> dict:
    """Em caso de conflito, conserva a primeira expressão e usa a última válida."""
    original = text.strip()
    words = list(re.finditer(r"\S+", original))
    occurrences = []
    invalid = False
    index = 0
    while index < len(words):
        start = words[index].start()
        marker = REPEAT_START.match(original, start)
        match = PROMPT_DATE.match(original, start)
        found = None
        if marker and _looks_recurring(marker, original):
            found = _prompt_recurrence(original, words, index, marker, today, now)
            if not found:
                invalid = True
                end = _invalid_recurrence_end(original, marker)
                while index < len(words) and words[index].start() < end:
                    index += 1
                continue
        elif match and match[0].casefold().rstrip(".,;!?") not in {"tom", "tod"}:
            schedule = _parse_schedule(match[0].rstrip(",;"), today, now)
            if schedule:
                if "warning" in schedule:
                    invalid = True
                else:
                    found = match.end(), schedule
        if found:
            end, schedule = found
            occurrences.append((start, end, schedule))
            while index < len(words) and words[index].start() < end:
                index += 1
        else:
            index += 1

    if not occurrences or len(occurrences) == 1 and not invalid:
        return parse(original, today, now, allow_schedule_only=True)
    fragments = []
    previous = 0
    consumed = occurrences[1:] if len(occurrences) > 1 else occurrences
    for start, end, schedule in consumed:
        fragments.append(original[previous:start])
        previous = end
    fragments.append(original[previous:])
    return {**schedule, "title": " ".join(" ".join(fragments).split())}
