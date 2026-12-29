"""The list page: its filters, scopes and actions, and what the admin chose in the URL."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from .forms import Form, Input, Keys, parse, to_param
from .source import OPERATORS, Condition, Field, Invalid, Query, Row

if TYPE_CHECKING:
    from .resource import Resource

PAGE_SIZES = (10, 20, 50, 100)
TEXTS = ("string", "text", "email", "url")
_NUMBERS = ("integer", "decimal")
_TYPES = {"integer": "number", "decimal": "number", "date": "date", "datetime": "datetime-local", "time": "time"}
_COMPARE = (("eq", "=", "="), ("ne", "!=", "≠"), ("gt", ">", ">"), ("ge", ">=", "≥"), ("lt", "<", "<"), ("le", "<=", "≤"))
_COMPARE_TEXT = (
    ("has", "contains", "Contains"), ("starts", "starts", "Starts with"), ("ends", "ends", "Ends with"), ("eq", "=", "Is"),
    ("ne", "!=", "Is not"),
)
_SINGLE = {"equal": "=", "not_equal": "!=", "min": ">=", "max": "<=", "contains": "contains", "starts": "starts", "ends": "ends"}
_SEVERAL = {"in": "in", "not_in": "not in"}
_DATES = {"day": "date", "month": "month", "year": "number"}
KINDS = frozenset((*_SINGLE, *_SEVERAL, *_DATES, "between", "compare"))
# What the list itself keeps in the URL. A filter with such a name gets another parameter.
_TAKEN = frozenset(("q", "sort", "page", "per_page", "scope", "columns", "export", "format", "ids"))


@dataclass(frozen=True)
class Filter:
    """A filter of the list. A field name alone is the filter that suits the field's type."""

    name: str
    kind: str = ""
    """equal, not_equal, in, not_in, contains, starts, ends, min, max, between, day, month, year, or compare,
    which lets the admin choose how to compare."""
    label: str = ""
    options: Sequence[tuple[Any, str]] | Callable[[], Sequence[tuple[Any, str]]] = ()
    """Pairs of value and label, or a function that returns them."""
    look: str = ""
    """``heading`` puts it in the heading of the column, ``links`` shows the options as links above the list."""
    help: str = ""
    where: Callable[[Any], Iterable[Condition]] | None = None
    """Gets the value and returns conditions of its own. ``name`` then needs no field. ``between`` gives a pair."""
    key: str = ""
    """Its name in the URL, for a second filter of the same field."""

    @property
    def param(self) -> str:
        name = self.key or self.name
        return name + "_" if name in _TAKEN else name


@dataclass(frozen=True)
class Scope:
    """A tab above the list: ``Scope("Live", [("status", "=", "live")])``."""

    label: str
    where: Sequence[Condition] | Callable[[], Sequence[Condition]]
    """The conditions, or a function that returns them, such as for "this week"."""
    key: str = ""

    def conditions(self) -> tuple[Condition, ...]:
        return tuple(self.where() if callable(self.where) else self.where)


@dataclass(frozen=True)
class Redirect:
    """What an action returns to open a page: a URL of the site or another one."""

    url: str
    message: str = ""


@dataclass(frozen=True)
class Action:
    """A button that runs a function: ``Action("publish", "Publish", publish)``."""

    key: str
    label: str
    run: Callable[[list[Row], Row], str | Redirect | None]
    """Gets the rows and the values of the form, in a transaction. Returns the message the admin sees, or a Redirect.
    Raises Invalid to refuse."""
    kind: str = "row"
    """``row`` for a button in each row, ``batch`` for the selected rows, ``grid`` for a button above the list, without rows."""
    icon: str = "icon-bolt"
    confirm: str = ""
    """A question to answer first, for an action without a form."""
    danger: bool = False
    form: Sequence[str | Input] = ()
    """Inputs to fill in first."""
    detail: bool = False
    """Whether a row action is on the detail page too."""
    inputs: Form = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", self.key):
            raise ValueError(f"Super Admin: the action key {self.key!r} must have lowercase letters, digits and dashes.")
        if self.kind not in ("row", "batch", "grid"):
            raise ValueError(f"Super Admin: the action {self.key!r} has the unknown kind {self.kind!r}.")
        items = [item if isinstance(item, Input) else Input(item) for item in self.form]
        object.__setattr__(self, "inputs", Form(Keys(items), items))

    def own(self, sent: dict[str, list[Any]]) -> dict[str, list[Any]]:
        """What was sent for this action. Its inputs start with its key, so that two forms on a page don't mix."""
        return {name[len(self.key) + 1:]: values for name, values in sent.items() if name.startswith(self.key + ".")}

    def view(self, raw: dict[str, list[str]] | None = None, errors: dict[str, str] | None = None) -> list[Row]:
        before = self.key + "."
        return self.inputs.cells(None, raw, {before + name: text for name, text in (errors or {}).items()}, before, self.key, str)


def check_filter(resource: Resource, one: str | Filter) -> Filter:
    """The filter with its kind. Raises ValueError when the field can't have it."""
    found = Filter(one) if isinstance(one, str) else one
    field_, name = resource.source.fields.get(found.name), found.name
    if field_ is None and not found.where:
        raise ValueError(f"Super Admin: {resource.slug} has no field {name!r}. It has: {', '.join(resource.source.fields)}.")
    if field_ and field_.kind in ("many", "json") and not found.where:
        raise ValueError(f"Super Admin: {resource.slug} can't filter {name!r}, a field of the kind {field_.kind}, without where=.")
    kind = field_.kind if field_ else "string"
    choices = bool(found.options or (field_ and resource.options_of(name)) or kind in ("relation", "boolean") or name == resource.owner)
    default = "equal" if choices or found.where else "contains" if kind in TEXTS else "between" if kind in _TYPES else "equal"
    found = replace(found, kind=found.kind or default)
    wrong = (
        found.kind not in KINDS
        or found.kind in _SEVERAL and not choices
        or found.kind in ("contains", "starts", "ends") and kind not in TEXTS
        or found.kind in _DATES and kind not in ("date", "datetime")
        or found.kind in ("min", "max", "between") and kind not in _TYPES
        or found.kind == "compare" and kind not in (*TEXTS, *_TYPES)
        or found.look not in ("", "heading", "links")
        or found.look == "links" and not (choices and found.kind in ("equal", "not_equal"))
    )
    if wrong:
        raise ValueError(f"Super Admin: {resource.slug} can't have the filter {found.kind!r} {found.look!r} for {name!r}.")
    return found


def check_conditions(resource: Resource, conditions: Iterable[Condition]) -> None:
    for condition in conditions:
        if condition[0] not in resource.source.fields or (len(condition) == 3 and condition[1] not in OPERATORS):
            raise ValueError(f"Super Admin: {resource.slug} can't use the condition {condition!r}.")


class Listing:
    """The rows an admin asked for: search, filters, scope, order, columns and page, from the URL."""

    def __init__(self, resource: Resource, args: dict[str, list[str]], address: str = "") -> None:
        """``address`` is the URL of the list, without a query."""
        self.resource, self.args, self.address = resource, args, address
        source = resource.source
        self.kept: dict[str, Any] = {}
        """What a link to another page or order of the same list keeps."""
        self.error = ""
        self.search = self._last("q").replace("\x00", "").strip()
        self.sort = self._last("sort") or resource.sort
        named = source.fields.get(self.sort.lstrip("-"))
        if named is None or named.kind == "many":
            self.sort = resource.sort
        self.sizes = sorted({*PAGE_SIZES, resource.per_page})
        per_page = whole(self._last("per_page"), resource.per_page)
        self.per_page = per_page if per_page in self.sizes else resource.per_page
        self.page = max(1, min(whole(self._last("page"), 1), 10**9))

        self.scope = next((one for one in resource.scopes if one.key == self._last("scope")), None)
        chosen = args.get("columns", [])
        shown = [n for n, column in enumerate(resource.columns) if column.name in chosen]
        usual = [n for n, column in enumerate(resource.columns) if not column.hidden]
        self.columns = shown or usual
        """The positions of the columns that show."""
        self.kept = {
            "q": self.search, "sort": self.sort if self.sort != resource.sort else "",
            "scope": self.scope.key if self.scope else "",
            "per_page": str(self.per_page) if self.per_page != resource.per_page else "",
            "columns": [resource.columns[n].name for n in shown] if shown and shown != usual else [],
        }
        self.conditions: list[Condition] = [*(self.scope.conditions() if self.scope else ())]
        self.filters = [self._filter(one) for one in resource.filters]
        for view in self.filters:  # The links need what every filter keeps.
            if view["look"] == "links":
                view["links"] = [
                    {"label": "All", "url": self.url(**{view["param"]: ""}), "chosen": not view["active"]},
                    *(
                        {"label": one["label"], "url": self.url(**{view["param"]: one["value"]}), "chosen": one["selected"]}
                        for one in view["options"]
                    ),
                ]

    def _last(self, name: str) -> str:
        return (self.args.get(name) or [""])[-1]

    def url(self, **changes: Any) -> str:
        """The URL of the same list with these changes."""
        pairs = {name: value for name, value in {**self.kept, **changes}.items() if value}
        return self.address + ("?" + urlencode(pairs, doseq=True) if pairs else "")

    def rows(self, page: int = 1, per_page: int = 0, only: Sequence[Condition] = (), counted: bool = True) -> tuple[list[Row], int]:
        return self.resource.source.list(replace(
            self.base, filters=(*self.base.filters, *only), page=page, per_page=per_page or self.per_page, counted=counted,
        ))

    @property
    def base(self) -> Query:
        return Query(self.search, self.resource.search, tuple(self.conditions), self.sort.lstrip("-"), self.sort.startswith("-"))

    @property
    def dragging(self) -> bool:
        """Whether the rows are in the order that dragging changes."""
        return bool(self.resource.order) and self.sort == self.resource.order

    # Filters

    def _options(self, one: Filter, found: Field | None) -> list[tuple[Any, str]]:
        if one.options:
            return [*(one.options() if callable(one.options) else one.options)]
        if found is None:
            return []
        if options := self.resource.options_of(one.name):
            return options
        if found.kind == "relation":
            return self.resource.source.choices(one.name)
        return [(True, "Yes"), (False, "No")] if found.kind == "boolean" else []

    def _filter(self, one: Filter) -> Row:
        """Reads a filter: adds its conditions, and returns what the template needs."""
        found, param = self.resource.source.fields.get(one.name), one.param
        kind = found.kind if found else "string"
        sent = [value.strip() for value in self.args.get(param, []) if value.strip()]
        options = self._options(one, found)
        view: Row = {
            "param": param, "label": one.label or self.resource.label(one.name), "help": one.help, "look": one.look, "name": one.name,
            "input": "text", "type": _TYPES.get(kind, "text"), "value": "", "low": "", "high": "", "options": [], "operators": [],
            "links": [], "error": "", "active": False,
        }
        value: Any = None
        op = _SINGLE.get(one.kind, "=")
        try:
            if (options or kind == "relation") and one.kind in ("equal", "not_equal", *_SEVERAL):
                several = one.kind in _SEVERAL
                sent = sent if several else sent[-1:]
                picked = [choice for choice, _ in options if to_param(choice) in sent]
                view["input"] = "checkboxes" if several else "select"
                view["options"] = [{"value": to_param(v), "label": text, "selected": to_param(v) in sent} for v, text in options]
                if picked:
                    value, op = (picked, _SEVERAL[one.kind]) if several else (picked[0], op)
                    self.kept[param] = [to_param(choice) for choice in picked]
            elif one.kind == "between":
                value = self._between(one, kind, param, view)
            else:
                text = sent[-1] if sent else ""
                view["value"] = text
                if one.kind == "compare":
                    asked, table = self._last(f"{param}.op"), _COMPARE_TEXT if kind in TEXTS else _COMPARE
                    asked = asked if asked in {key for key, _, _ in table} else table[0][0]
                    op = next(mark for key, mark, _ in table if key == asked)
                    view["input"] = "compare"
                    view["operators"] = [{"value": key, "label": label, "selected": key == asked} for key, _, label in table]
                    if text and asked != table[0][0]:
                        self.kept[f"{param}.op"] = asked
                elif one.kind in _DATES:
                    view["type"] = _DATES[one.kind]
                if text:
                    self.kept[param] = text
                    value = _period(one.kind, text, kind) if one.kind in _DATES else parse(kind if kind in _TYPES else "string", text)
        except (ValueError, OverflowError) as error:
            view["error"] = str(error) if isinstance(error, ValueError) else "Enter another value."
            view["active"], self.error = True, "A filter wasn't used, because its value is wrong."
            return view
        if value is None:
            return view
        view["active"] = True
        if one.where:
            try:
                self.conditions += [*one.where(value)]
            except (Invalid, ValueError, OverflowError) as error:
                view["error"] = str(error) if isinstance(error, Invalid) else "Enter another value."
                self.error = "A filter wasn't used, because its value is wrong."
        elif one.kind in ("between", *_DATES):
            low, high, last = value if len(value) == 3 else (*value, "<")
            self.conditions += [(one.name, ">=", low)] if low is not None else []
            self.conditions += [(one.name, last, high)] if high is not None else []
        else:
            self.conditions.append((one.name, op, value))
        return view

    def _between(self, one: Filter, kind: str, param: str, view: Row) -> Any:
        """Days of a date and time are whole days: the end is the start of the day after it."""
        texts = [self._last(f"{param}.{end}").strip() for end in ("from", "to")]
        view.update(input="range", low=texts[0], high=texts[1])
        days = kind == "datetime"
        if days:
            view["type"] = "date"
        for end, text in zip(("from", "to"), texts):
            if text:
                self.kept[f"{param}.{end}"] = text
        if not any(texts):
            return None
        low, high = (parse("date" if days else kind, text) if text else None for text in texts)
        if one.where:
            return low, high
        if days:
            midnight = dt.time()
            low = low and dt.datetime.combine(low, midnight)
            high = high and dt.datetime.combine(high + dt.timedelta(days=1), midnight)
            return low, high, "<"
        return low, high, "<="


def _period(name: str, text: str, kind: str) -> tuple[Any, Any]:
    """The first moment of a day, month or year, and that of the next one."""
    if name == "day":
        first = parse("date", text)
        after = first + dt.timedelta(days=1)
    elif name == "month":
        if not re.fullmatch(r"[1-9]\d{3}-(0[1-9]|1[0-2])", text):
            raise ValueError("Enter a month such as 2026-12.")
        first = dt.date.fromisoformat(text + "-01")
        after = (first + dt.timedelta(days=31)).replace(day=1)
    else:
        if not re.fullmatch(r"[1-9]\d{3}", text) or text == "9999":
            raise ValueError("Enter a year such as 2026.")
        first, after = dt.date(int(text), 1, 1), dt.date(int(text) + 1, 1, 1)
    if kind == "datetime":
        return tuple(dt.datetime.combine(one, dt.time()) for one in (first, after))  # type: ignore[return-value]
    return first, after


def whole(text: str, default: int) -> int:
    return int(text) if text.isascii() and text.isdigit() and len(text) < 12 else default


def new_order(rows: list[Row], pk: str, name: str, ids: list[str]) -> list[tuple[Any, int]]:
    """The changed numbers of rows that were dragged into the order of ``ids``. They share out the numbers they had;
    numbers that two rows share become one apart."""
    known = {str(row[pk]): row for row in rows}
    if len(set(ids)) != len(ids) or known.keys() != set(ids):
        raise Invalid("The list has changed since you opened this page, so the order wasn't saved. Try again.")
    numbers = sorted(row[name] or 0 for row in rows)
    for n in range(1, len(numbers)):
        numbers[n] = max(numbers[n], numbers[n - 1] + 1)
    return [(known[key][pk], number) for key, number in zip(ids, numbers) if known[key][name] != number]


def page_links(number: int, last: int, url: Callable[[int], str]) -> list[Row]:
    """Previous, the pages around the current one, and next."""
    if last < 2:
        return []
    shown = sorted({1, last, *range(max(1, number - 2), min(last, number + 2) + 1)})
    links = [{"label": "‹", "url": url(number - 1) if number > 1 else "", "active": False}]
    previous = 0
    for n in shown:
        if n - previous > 1:
            links.append({"label": "…", "url": "", "active": False})
        links.append({"label": str(n), "url": url(n), "active": n == number})
        previous = n
    return [*links, {"label": "›", "url": url(number + 1) if number < last else "", "active": False}]
