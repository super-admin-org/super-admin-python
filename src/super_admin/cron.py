"""Cron expressions with five fields: minute, hour, day of the month, month, day of the week."""

from __future__ import annotations

import datetime as dt
import re

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
)
_DAY_NAMES = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
_MACROS = {
    "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *", "@weekly": "0 0 * * 0", "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *", "@hourly": "0 * * * *",
}
_FIELDS: tuple[tuple[str, int, int, tuple[str, ...]], ...] = (
    ("minute", 0, 59, ()), ("hour", 0, 23, ()), ("day of the month", 1, 31, ()), ("month", 1, 12, _MONTHS),
    ("day of the week", 0, 7, _DAYS),
)
_MINUTE = dt.timedelta(minutes=1)


class Cron:
    """Each field takes ``*``, numbers, lists such as ``1,15``, ranges such as ``1-5``, steps such as ``*/10`` and, for months and
    weekdays, English names. ``@hourly``, ``@daily``, ``@weekly``, ``@monthly`` and ``@yearly`` work too."""

    def __init__(self, expression: str) -> None:
        self.expression = expression.strip()
        text = _MACROS.get(self.expression.lower(), self.expression)
        self.fields = text.split()
        if len(self.fields) != 5:
            raise ValueError(
                f"Super Admin: the schedule {expression!r} needs five fields, minute, hour, day of the month, month and day of the "
                'week, such as "0 3 * * *"; or @hourly, @daily, @weekly, @monthly or @yearly.'
            )
        try:
            self._minutes, self._hours, self._days, self._months, week = (
                _numbers(field, *about) for field, about in zip(self.fields, _FIELDS)
            )
        except ValueError as error:
            raise ValueError(f"Super Admin: the schedule {expression!r} is wrong: {error}") from None
        self._weekdays = {day % 7 for day in week}
        self._either = not self.fields[2].startswith("*") and not self.fields[4].startswith("*")

    def _is_day(self, local: dt.datetime) -> bool:
        """As cron does: when both fields are limited, either of them is enough."""
        day, weekday = local.day in self._days, local.isoweekday() % 7 in self._weekdays
        return day or weekday if self._either else day and weekday

    def next(self, after: dt.datetime, zone: dt.tzinfo) -> dt.datetime | None:
        """The first run after a time, by the clock of the zone, or None when there is none within five years."""
        local = after.astimezone(zone).replace(tzinfo=None, second=0, microsecond=0, fold=0)
        end = local + dt.timedelta(days=5 * 366)
        while local < end:
            if local.month not in self._months:
                local = (local.replace(day=1, hour=0, minute=0) + dt.timedelta(days=32)).replace(day=1)
            elif not self._is_day(local):
                local = local.replace(hour=0, minute=0) + dt.timedelta(days=1)
            elif local.hour not in self._hours:
                local = local.replace(minute=0) + dt.timedelta(hours=1)
            elif local.minute not in self._minutes:
                local += _MINUTE
            else:
                # When the clock goes back, an hour comes twice: a run belongs to its first pass. When it goes forward, an hour is missing.
                run = local.replace(tzinfo=zone).astimezone(dt.timezone.utc)
                if run > after and run.astimezone(zone).replace(tzinfo=None, fold=0) == local:
                    return run
                local += _MINUTE
        return None

    def matches(self, minute: dt.datetime, zone: dt.tzinfo) -> bool:
        """Whether a run starts in this minute."""
        return self.next(minute - dt.timedelta(microseconds=1), zone) == minute

    def words(self) -> str:
        """The common schedules in words, such as "Every day at 03:00", or nothing for the others."""
        when, days = self._time(), self._which_days()
        if when is None or days is None:
            return ""
        text, is_time = when
        if is_time:
            return f"{days[0].upper()}{days[1:]} at {text}" if days else f"Every day at {text}"
        return f"{text}, {days}" if days else text

    def _time(self) -> tuple[str, bool] | None:
        minutes, hours = self.fields[:2]
        every = _step(hours)
        if hours == "*" and (minutes == "*" or _step(minutes)):
            return _every(_step(minutes) or 1, "minute"), False
        found = _list(minutes)
        if found is None or len(found) != 1:
            return None
        if hours == "*" or every:
            text = _every(every or 1, "hour")
            return (f"{text} at minute {found[0]}" if found[0] else text), False
        at = _list(hours)
        return (_join([f"{hour:02}:{found[0]:02}" for hour in at]), True) if at else None

    def _which_days(self) -> str | None:
        """Nothing for every day, and None when words would be longer than the expression."""
        days, months, week = self.fields[2:]
        if days == "*" and months == "*":
            if week == "*":
                return ""
            if week.lower() in ("1-5", "mon-fri"):
                return "on weekdays"
            named = _list(week, _DAYS)
            return _join([f"every {_DAY_NAMES[day % 7]}" for day in named]) if named else None
        numbers = _list(days)
        if week != "*" or not numbers:
            return None
        on = "on day " + _join([*map(str, numbers)])
        if months == "*":
            return on + " of every month"
        chosen = _list(months, _MONTHS, 1)
        return f"{on} of {_join([_MONTH_NAMES[month - 1] for month in chosen])}" if chosen else None


def _numbers(field: str, what: str, low: int, high: int, names: tuple[str, ...]) -> set[int]:
    def number(text: str) -> int:
        if text.lower() in names:
            return names.index(text.lower()) + low
        if not re.fullmatch(r"[0-9]{1,4}", text) or not low <= int(text) <= high:
            raise ValueError(f'"{text}" isn\'t a {what} from {low} to {high}.')
        return int(text)

    allowed: set[int] = set()
    for part in field.split(","):
        span, slash, step = part.partition("/")
        if slash and (not re.fullmatch(r"[0-9]{1,4}", step) or not 1 <= int(step) <= high):
            raise ValueError(f'"{part}" isn\'t a step of the {what}.')
        first, dash, last = span.partition("-")
        start = low if span == "*" else number(first)
        end = number(last) if dash else high if span == "*" or slash else start
        if end < start:
            raise ValueError(f'the range "{span}" of the {what} ends before it starts.')
        allowed.update(range(start, end + 1, int(step) if slash else 1))
    return allowed


def _step(field: str) -> int:
    found = re.fullmatch(r"\*/([0-9]+)", field)
    return int(found[1]) if found else 0


def _list(field: str, names: tuple[str, ...] = (), first: int = 0) -> list[int] | None:
    """The numbers of a plain list such as ``1,15``."""
    found = []
    for text in field.lower().split(","):
        if text in names:
            found.append(names.index(text) + first)
        elif re.fullmatch(r"[0-9]+", text):
            found.append(int(text))
        else:
            return None
    return found


def _every(number: int, unit: str) -> str:
    return f"Every {unit}" if number == 1 else f"Every {number} {unit}s"


def _join(words: list[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)
