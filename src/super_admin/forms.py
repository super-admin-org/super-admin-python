"""Forms: the inputs, their layout, reading what was sent, and what the template needs."""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from functools import cached_property
from typing import TYPE_CHECKING, Any

from markupsafe import Markup

from .files import IMAGES, Upload, check
from .source import Field, Invalid, Query, headline, is_secret
from .source import Row as Data

if TYPE_CHECKING:
    from .source import Source

Raw = dict[str, list[str]]
REQUIRED = "This field is required."
CHOOSE = "Choose from the list."
MAX_ROWS = 1000

_INPUTS = {
    "string": "text", "text": "textarea", "json": "textarea", "boolean": "checkbox", "relation": "select",
    "many": "multiselect", "integer": "number", "decimal": "number", "datetime": "datetime-local",
}
_TEXTS = ("string", "text", "email", "url")
_FILES = ("file", "image", "files", "images")
_SEVERAL = ("multiselect", "checkboxes", "listbox")
_LISTS = ("tags", "list", "keyvalue", "files", "images")
_RANGES = ("number", "date", "datetime-local", "time", "month", "year")
_IN_ROWS = (
    "text", "textarea", "email", "url", "ip", "phone", "number", "checkbox", "switch", "date", "datetime-local", "time",
    "month", "year", "select",
)
KINDS = frozenset((
    *_IN_ROWS, *_FILES, *_SEVERAL, *_LISTS, "password", "color", "slider", "radio", "icon", "timezone", "hidden", "display",
))
_ELEMENTS = {"ip": "text", "phone": "tel", "year": "number", "timezone": "select"}


@dataclass(frozen=True)
class Input:
    """A field of the form."""

    name: str
    label: str = ""
    kind: str = ""
    """Replaces the input the field's type gives. One of KINDS."""
    help: str = ""
    required: bool | None = None
    options: Sequence[tuple[Any, str]] = ()
    """Pairs of value and label, for select, radio, multiselect, checkboxes and listbox; suggestions for tags."""
    placeholder: str = ""
    prepend: str = ""
    append: str = ""
    min: Any = None
    max: Any = None
    step: Any = None
    look: str = ""
    """``buttons`` or ``cards``, for radio and checkboxes."""
    end: str = ""
    """A second field, which makes this a range: ``Input("starts_on", end="ends_on")``."""
    accept: Sequence[str] = ()
    """The file extensions a file field takes."""
    max_size: int = 0
    """The largest file in bytes. The whole form is limited by ``Admin(max_body=...)`` too."""
    folder: str = ""
    """The folder in the storage. Default: the resource's slug."""
    check: Callable[[Any], str | None] | None = None
    """Gets the value and returns a message when it is wrong."""


@dataclass(frozen=True)
class Divider:
    label: str = ""


@dataclass(frozen=True)
class Html:
    """HTML between the fields, or a function that gets the row, or None for a new one, and returns HTML. It isn't escaped."""

    html: str | Callable[[Data | None], str]


def element(kind: str) -> str:
    """The type of the HTML input for a kind."""
    return _ELEMENTS.get(kind, kind)


class _Group:
    def __init__(self, *items: Any) -> None:
        self.items = items


class Row(_Group):
    """Fields beside each other, up to four."""


class Tab(_Group):
    def __init__(self, label: str, *items: Any) -> None:
        super().__init__(*items)
        self.label = label


class Fieldset(_Group):
    """Fields that can be folded away."""

    def __init__(self, label: str, *items: Any, collapsed: bool = False) -> None:
        super().__init__(*items)
        self.label, self.collapsed = label, collapsed


class When(_Group):
    """Fields for one value of another field. While they are hidden, they are neither checked nor saved."""

    def __init__(self, name: str, value: Any, *items: Any) -> None:
        super().__init__(*items)
        self.name, self.value = name, to_param(value)


class Embeds:
    """The keys of one JSON object, each with an input of its own."""

    def __init__(self, name: str, items: Iterable[str | Input], label: str = "") -> None:
        self.name, self.items, self.label = name, [*items], label


class Rows(Embeds):
    """A JSON list of objects, as a table with a row for each."""


class HasMany:
    """Rows of another model that belong to this row: ``HasMany(Comment, "post_id", ["author", "body"])``."""

    def __init__(self, model: Any, key: str, items: Iterable[str | Input] = (), label: str = "", name: str = "") -> None:
        self.model, self.key, self.items, self.label, self.name = model, key, [*items], label, name


class Keys:
    """Stands in for a Source, for the keys of a JSON object."""

    pk = ""

    def __init__(self, items: Iterable[Input]) -> None:
        kinds = {
            "text": "string", "textarea": "text", "number": "number", "checkbox": "boolean", "switch": "boolean",
            "date": "date", "datetime-local": "datetime", "time": "time", "email": "email", "url": "url", "year": "integer",
            "file": "file", "image": "image", **dict.fromkeys((*_SEVERAL, *_LISTS), "json"),
        }
        self.fields = {
            i.name: Field(i.name, kinds.get(i.kind or "text", "string"), nullable=not i.required, label=i.label) for i in items
        }

    def choices(self, name: str) -> list[tuple[Any, str]]:
        return []

    def labels(self, name: str, ids: Iterable[Any]) -> dict[Any, str]:
        return {}


class Form:
    def __init__(self, source: Any, items: Iterable[Any], *, folder: str = "") -> None:
        self.source: Source | Keys = source
        self.folder = folder
        self.text: Callable[[str, Data], Any] = lambda name, row: row.get(name)
        """The text of a display input."""
        self.dynamic: dict[str, Callable[[Data | None], list[tuple[Any, str]]]] = {}
        """Inputs whose choices depend on the row, which is None for a new one. The value "" stands for none."""
        self.starts: dict[str, Any] = {}
        """What inputs start with in a new form, in place of the model's default."""
        self.offers: dict[str, Callable[[Any], bool]] = {}
        """Which of the related rows an input offers. Those that are chosen already stay."""
        self.late: set[str] = set()
        """Inputs that a form for a new row leaves out."""
        self.inputs: list[Input] = []
        self.ends: set[str] = set()
        self.nested: dict[str, tuple[Any, Form]] = {}
        """The rows and objects in the form, with the form of one of them."""
        self._conditions: dict[str, tuple[When, ...]] = {}
        self._whens: list[When] = []
        self.items = [self._add(item, ()) for item in items]
        for when in self._whens:
            if when.name not in {i.name for i in self.inputs}:
                raise ValueError(f"Super Admin: When({when.name!r}) needs an input {when.name!r} in the form.")

    # Building

    def _add(self, item: Any, whens: tuple[When, ...]) -> Any:
        if isinstance(item, str):
            item = Input(item)
        if isinstance(item, When):
            self._whens.append(item)
            whens = (*whens, item)
        if isinstance(item, _Group):
            item.items = tuple(self._add(one, whens) for one in item.items)
        elif isinstance(item, HasMany):
            child = self.source.sibling(item.model)  # type: ignore[union-attr]
            if item.key not in child.fields:
                raise ValueError(f"Super Admin: {child.slug} has no field {item.key!r}.")
            item.name = item.name or child.slug
            if item.name in self.source.fields or not re.fullmatch(r"[A-Za-z0-9_-]+", item.name):
                raise ValueError(f"Super Admin: HasMany needs another name than {item.name!r}: pass name=.")
            names = item.items or [
                f.name for f in child.fields.values()
                if f.editable and f.name != item.key and f.kind not in ("many", "json", "file", "image") and not is_secret(f.name)
            ]
            self._nest(item, Form(child, names), whens)
        elif isinstance(item, Embeds):
            self._known(item.name, "json")
            item.items = [i if isinstance(i, Input) else Input(i) for i in item.items]
            self._nest(item, Form(Keys(item.items), item.items), whens)
        elif isinstance(item, Input):
            self._input(item, whens)
        elif not isinstance(item, (Divider, Html)):
            raise ValueError(f"Super Admin: {item!r} can't be in a form.")
        return item

    def _nest(self, item: Any, form: Form, whens: tuple[When, ...]) -> None:
        for one in form.inputs:
            if form.kind(one) not in _IN_ROWS or one.end:
                raise ValueError(f"Super Admin: {item.name}.{one.name} can't be a {form.kind(one)} in a row.")
        if item.name in self._conditions:
            raise ValueError(f"Super Admin: the form has {item.name!r} twice.")
        self.nested[item.name] = (item, form)
        self._conditions[item.name] = whens

    def _known(self, name: str, kind: str = "") -> Field:
        field = self.source.fields.get(name)
        if field is None:
            raise ValueError(f"Super Admin: there is no field {name!r}. There are: {', '.join(self.source.fields)}.")
        if kind and field.kind != kind:
            raise ValueError(f"Super Admin: {name!r} must be a JSON field for this input.")
        return field

    def _input(self, item: Input, whens: tuple[When, ...]) -> None:
        field, kind = self._known(item.name), self.kind(item)
        if kind not in KINDS:
            raise ValueError(f"Super Admin: {item.name!r} has the unknown kind {kind!r}.")
        if kind in _LISTS or (kind in _SEVERAL and field.kind != "many"):
            self._known(item.name, "json")
        if kind == "timezone" and not _timezones():
            raise ValueError("Super Admin: this system has no time zones. Install the package tzdata.")
        if item.name in self._conditions:
            raise ValueError(f"Super Admin: the form has {item.name!r} twice.")
        self.inputs.append(item)
        self._conditions[item.name] = whens
        if item.end:
            if kind not in _RANGES:
                raise ValueError(f"Super Admin: {item.name!r} can't be a range.")
            self._input(replace(item, name=item.end, end="", label=f"{item.label or self.label(item.name)}, end"), whens)
            self.ends.add(item.end)

    # Questions about a field

    def label(self, name: str) -> str:
        field = self.source.fields.get(name)
        return (field.label if field else "") or headline(name)

    def named(self, name: str) -> Input | None:
        return next((item for item in self.inputs if item.name == name), None)

    def options(self, item: Input) -> list[tuple[Any, str]]:
        if item.options:
            return [*item.options]
        if item.kind == "timezone":
            return _timezones()
        return [*self.source.fields[item.name].options]

    def kind(self, item: Input) -> str:
        if item.kind:
            return item.kind
        field = self.source.fields[item.name]
        return "select" if item.name in self.dynamic or self.options(item) else _INPUTS.get(field.kind, field.kind)

    def required(self, item: Input, creating: bool) -> bool:
        field, kind = self.source.fields[item.name], self.kind(item)
        if item.required is not None:
            return item.required
        if kind == "password" and not isinstance(self.source, Keys):
            return creating
        return not (field.nullable or field.has_default) and kind not in ("checkbox", "switch", "display") and field.kind != "many"

    @cached_property
    def uploads(self) -> list[Input]:
        return [item for item in self.inputs if self.kind(item) in _FILES]

    @cached_property
    def folded(self) -> bool:
        """Whether some fields can be out of sight."""
        return _folds(self.items)

    def shows(self, name: str) -> bool:
        """Whether the form has a place for this field's message."""
        return name.split(".")[0] in self._conditions

    def _active(self, name: str, raw: Raw) -> bool:
        """Whether every When around the field has its value."""
        def holds(when: When) -> bool:
            controller = self.named(when.name)
            sent = raw.get(when.name, [])
            if controller and self.kind(controller) in ("checkbox", "switch"):
                sent = ["1" if sent else "0"]
            return when.value in sent and self._active(when.name, raw)

        return all(holds(when) for when in self._conditions.get(name, ()))

    def conditional(self, name: str) -> bool:
        """Whether the field is inside a When."""
        return bool(self._conditions.get(name))

    # Reading

    def read(self, raw: Raw, files: dict[str, list[Upload]], row: Data | None, only: Iterable[str] | None = None) -> Data:
        """The values of a sent form. ``row`` is None for a new one. ``only`` are the fields to read, when the form
        wasn't the whole one. Raises Invalid."""
        values: Data = {}
        errors: dict[str, str] = {}
        for item in self.inputs:
            if item.name not in only if only is not None else not self._active(item.name, raw):
                continue
            if row is None and item.name in self.late:
                continue
            try:
                self._read_one(item, raw, files, row, values)
            except ValueError as error:
                errors[item.name] = str(error)
        around = {**(row or {}), **values} if only is not None else values
        for item in self.inputs:
            if not item.end or not values.keys() & {item.name, item.end}:
                continue
            start, end = around.get(item.name), around.get(item.end)
            if start is not None and end is not None and _comparable(end) < _comparable(start):
                errors[item.end] = "The end must not be before the start."
        for name, (item, form) in self.nested.items():
            if only is None and self._active(name, raw):
                values[name] = self._read_nested(item, form, raw, errors)
        if errors:
            raise Invalid(errors)
        return values

    def _read_nested(self, item: Any, form: Form, raw: Raw, errors: dict[str, str]) -> Any:
        if not isinstance(item, (Rows, HasMany)):
            inner = {i.name: raw.get(f"{item.name}.{i.name}", []) for i in form.inputs}
            try:
                return _plain(form.read(inner, {}, None))
            except Invalid as invalid:
                errors.update({f"{item.name}.{name}": text for name, text in invalid.errors.items()})
                return None
        result = []
        for number, (key, inner) in enumerate(self._sent_rows(item, form, raw)):
            try:
                values = form.read(inner, {}, {} if key else None)
            except Invalid as invalid:
                errors.update({f"{item.name}.{number}.{name}": text for name, text in invalid.errors.items()})
                continue
            result.append({**values, "_key": key} if isinstance(item, HasMany) else _plain(values))
        if isinstance(item, HasMany):
            return {"rows": result, "had": raw.get(f"{item.name}._had", [])}
        return result

    def _sent_rows(self, item: Any, form: Form, raw: Raw) -> list[tuple[str, Raw]]:
        """The rows of a table. Each input sends one value for every row."""
        keys = raw.get(f"{item.name}._key", [])
        columns = {i.name: raw.get(f"{item.name}.{i.name}", []) for i in form.inputs}
        if len(keys) > MAX_ROWS or any(len(sent) != len(keys) for sent in columns.values()):
            raise Invalid({item.name: "The rows didn't arrive complete. Reload the page and try again."})
        rows = []
        for number, key in enumerate(keys):
            inner = {name: [sent[number]] for name, sent in columns.items()}
            for i in form.inputs:
                if form.kind(i) in ("checkbox", "switch") and inner[i.name] == ["0"]:
                    inner[i.name] = []
            rows.append((key, inner))
        return rows

    def _read_one(self, item: Input, raw: Raw, files: dict[str, list[Upload]], row: Data | None, values: Data) -> None:
        name, field, kind = item.name, self.source.fields[item.name], self.kind(item)
        required, sent = self.required(item, row is None), raw.get(name, [])
        if kind == "display":
            return
        if kind in ("checkbox", "switch"):
            values[name] = bool(sent)
        elif kind in _FILES:
            self._read_files(item, kind, raw, files.get(name, []), row, required, values)
        elif kind in _SEVERAL:
            values[name] = self._several(item, field, [one for one in sent if one])
            if required and not values[name]:
                raise ValueError(REQUIRED)
        elif kind in ("tags", "list"):
            texts = [one.strip() for one in sent if one.strip()]
            values[name] = [*dict.fromkeys(texts)] if kind == "tags" else texts
            if required and not texts:
                raise ValueError(REQUIRED)
        elif kind == "keyvalue":
            pairs = [(k.strip(), v) for k, v in zip(raw.get(f"{name}._keys", []), sent) if k.strip()]
            if len({k for k, _ in pairs}) < len(pairs):
                raise ValueError("Use each key once.")
            values[name] = dict(pairs)
            if required and not pairs:
                raise ValueError(REQUIRED)
        else:
            text = sent[-1] if sent else ""
            if kind != "password" and field.kind != "text":
                text = text.strip()
            if text:
                values[name] = self._parse(item, field, kind, text, row)
            elif required:
                raise ValueError(REQUIRED)
            elif kind == "password" or (field.has_default and not field.nullable and (row is None or item.required is False)):
                return  # Keep the password, or let the model give its default.
            elif field.nullable:
                values[name] = None
            elif field.kind in _TEXTS and not self.options(item):
                values[name] = ""
            else:
                raise ValueError(REQUIRED)
        if item.check and values.get(name) is not None and (message := item.check(values[name])):
            raise ValueError(message)

    def _several(self, item: Input, field: Field, sent: list[str]) -> list[Any]:
        if field.kind == "many":
            known = {to_param(value): value for value in self.source.labels(item.name, sent)} if sent else {}
        else:
            known = {to_param(value): value for value, _ in self.options(item)}
        if any(one not in known for one in sent):
            raise ValueError(CHOOSE)
        return [known[one] for one in dict.fromkeys(sent)]

    def _read_files(
        self, item: Input, kind: str, raw: Raw, uploads: list[Upload], row: Data | None, required: bool, values: Data
    ) -> None:
        old = _paths((row or {}).get(item.name))
        removed = raw.get(f"{item.name}._remove", [])
        folder = item.folder or self.source.fields[item.name].folder or self.folder
        new: list[Any] = [
            check(one, folder=folder, picture=kind.startswith("image"), accept=item.accept, max_size=item.max_size)
            for one in uploads
        ]
        if kind in ("files", "images"):
            kept = [*(path for path in old if path not in removed), *new]
            if new or len(kept) < len(old) or row is None:
                values[item.name] = kept
        elif new:
            kept = values[item.name] = new[-1]
        else:
            kept = [path for path in old if path not in removed]
            if old and not kept:
                values[item.name] = None if self.source.fields[item.name].nullable else ""
        if required and not kept:
            raise ValueError(REQUIRED)

    def _parse(self, item: Input, field: Field, kind: str, text: str, row: Data | None) -> Any:
        if field.max_length and len(text) > field.max_length:
            raise ValueError(f"Use at most {field.max_length} characters.")
        if options := self.dynamic[item.name](row) if item.name in self.dynamic else self.options(item):
            for value, _ in options:
                if to_param(value) == text:
                    return value
            raise ValueError(CHOOSE)
        if field.kind == "relation":
            for value in self.source.labels(item.name, [text]):
                return value
            raise ValueError(CHOOSE)
        _check_kind(kind, text)
        value = parse(field.kind, text)
        for limit, wrong, words in ((item.min, -1, "at least"), (item.max, 1, "at most")):
            if limit is not None and _compare(value, limit) == wrong:
                raise ValueError(f"Use {words} {limit}.")
        return value

    # Showing

    def view(self, row: Data | None, raw: Raw | None, errors: dict[str, str], url: Callable[[str], str]) -> list[Data]:
        """The tree the template draws. ``raw`` is what was sent when the form is shown again with errors."""
        return self._level(self.items, row, raw, errors, url, "tab")

    def _level(self, items: Iterable[Any], row: Data | None, raw: Raw | None, errors: dict[str, str], url: Any, path: str) -> list[Data]:
        nodes: list[Data] = []
        for number, item in enumerate(items):
            here = f"{path}-{number}"
            children = self._level(item.items, row, raw, errors, url, here) if isinstance(item, _Group) else []
            if isinstance(item, Input):
                if row is None and item.name in self.late:
                    continue
                nodes.append({"node": "field", "field": self.show(item, row, raw, errors, url)})
            elif isinstance(item, Divider):
                nodes.append({"node": "divider", "label": item.label})
            elif isinstance(item, Html):
                nodes.append({"node": "html", "html": Markup(item.html(row) if callable(item.html) else item.html)})
            elif isinstance(item, Tab):
                if not nodes or nodes[-1]["node"] != "tabs":
                    nodes.append({"node": "tabs", "children": []})
                nodes[-1]["children"].append({"id": here, "label": item.label, "children": children, "active": False})
            elif isinstance(item, Row):
                columns = {1: "", 2: "md:grid-cols-2", 3: "md:grid-cols-3"}.get(len(children), "md:grid-cols-4")
                nodes.append({"node": "row", "columns": columns, "children": children})
            elif isinstance(item, Fieldset):
                opened = not item.collapsed or _has_error(children)
                nodes.append({"node": "fieldset", "label": item.label, "open": opened, "children": children})
            elif isinstance(item, When):
                nodes.append({
                    "node": "when", "name": item.name, "value": item.value, "children": children,
                    "hidden": not self._shown(item, row, raw),
                })
            elif isinstance(item, (Rows, HasMany)):
                nodes.append(self._show_rows(item, row, raw, errors, url))
            else:
                nodes.append(self._show_object(item, row, raw, errors, url))
        for node in nodes:
            if node["node"] == "tabs":
                tabs = node["children"]
                next((tab for tab in tabs if _has_error(tab["children"])), tabs[0])["active"] = True
        return nodes

    def _shown(self, when: When, row: Data | None, raw: Raw | None) -> bool:
        controller = self.named(when.name)
        assert controller is not None
        field = self.show(controller, row, raw, {}, str)
        if field["kind"] in ("checkbox", "switch"):
            return when.value == ("1" if field["checked"] else "0")
        if field["options"]:
            return any(option["selected"] and option["value"] == when.value for option in field["options"])
        return bool(field["value"] == when.value)

    def _show_object(self, item: Embeds, row: Data | None, raw: Raw | None, errors: dict[str, str], url: Any) -> Data:
        form = self.nested[item.name][1]
        stored = (row or {}).get(item.name)
        inner = None if raw is None else {i.name: raw.get(f"{item.name}.{i.name}", []) for i in form.inputs}
        cells = form.cells(stored if isinstance(stored, dict) else {}, inner, errors, f"{item.name}.", item.name, url)
        return {"node": "embeds", "name": item.name, "label": item.label or self.label(item.name), "children": cells}

    def _show_rows(self, item: Any, row: Data | None, raw: Raw | None, errors: dict[str, str], url: Any) -> Data:
        form = self.nested[item.name][1]
        stored: list[Data] = []
        if isinstance(item, HasMany):
            source: Any = form.source
            if row:
                query = Query(filters=((item.key, row[self.source.pk]),), sort=source.pk, per_page=MAX_ROWS)
                stored = source.list(query)[0]
            keys = [to_param(one[source.pk]) for one in stored]
        else:
            found = (row or {}).get(item.name)
            stored = [one for one in found if isinstance(one, dict)] if isinstance(found, list) else []
            keys = ["" for _ in stored]
        shown = [{"key": key, "cells": form.cells(one, None, {}, "", item.name, url)} for key, one in zip(keys, stored)]
        had = [key for key in keys if key]
        if raw is not None:
            had = raw.get(f"{item.name}._had", [])
            try:
                sent = self._sent_rows(item, form, raw)
            except Invalid:
                sent = []
            shown = [
                {"key": key, "cells": form.cells({}, inner, errors, f"{item.name}.{n}.", item.name, url)}
                for n, (key, inner) in enumerate(sent)
            ]
        return {
            "node": "rows", "name": item.name, "label": item.label or self.label(item.name), "rows": shown, "had": had,
            "blank": {"key": "", "cells": form.cells(None, None, {}, "", item.name, url)}, "error": errors.get(item.name, ""),
        }

    def cells(self, row: Data | None, raw: Raw | None, errors: dict[str, str], before: str, name: str, url: Any) -> list[Data]:
        own = {key[len(before):]: text for key, text in errors.items() if before and key.startswith(before)}
        return [{**self.show(item, row, raw, own, url), "name": f"{name}.{item.name}"} for item in self.inputs]

    def show(self, item: Input, row: Data | None, raw: Raw | None, errors: dict[str, str], url: Callable[[str], str]) -> Data:
        """What the template needs for one field."""
        field, kind = self.source.fields[item.name], self.kind(item)
        value = self.starts.get(item.name, field.default) if row is None else row.get(item.name)
        sent = None if raw is None else raw.get(item.name, [])
        step = item.step if item.step is not None else "any" if field.kind in ("decimal", "number") else ""
        shown: Data = {
            "name": item.name, "label": item.label or self.label(item.name), "kind": "select" if kind == "timezone" else kind,
            "type": element(kind), "help": "" if row is None and kind == "password" else item.help,
            "error": errors.get(item.name, ""), "required": kind != "display" and self.required(item, row is None),
            "value": "", "checked": False, "options": [], "list": [], "files": [], "placeholder": item.placeholder,
            "prepend": item.prepend, "append": item.append, "look": item.look, "end": None,
            "grouped": kind in ("radio", "checkboxes", "listbox", "list", "keyvalue", "display"),
            "min": "" if item.min is None else to_param(item.min), "max": "" if item.max is None else to_param(item.max),
            "step": "1" if kind in ("datetime-local", "time") and not step else to_param(step),
        }
        if kind == "display":
            shown["value"] = self.text(item.name, row) if row else ""
        elif kind in ("checkbox", "switch"):
            shown["checked"] = bool(value) if sent is None else bool(sent)
        elif kind in _FILES:
            paths = _paths(value)
            shown.update(
                files=[{"path": path, "name": path.rsplit("/", 1)[-1], "url": url(path)} for path in paths],
                pictures=kind.startswith("image"), removable=not shown["required"] or kind in ("files", "images"),
                accept=",".join("." + one.lstrip(".") for one in item.accept or (IMAGES if kind.startswith("image") else ())),
            )
        elif item.name in self.dynamic:
            chosen = to_param("" if value is None else value) if sent is None else "".join(sent[-1:])
            choices = [(to_param(one), label) for one, label in self.dynamic[item.name](row)]
            if chosen == "" and "" not in dict(choices):
                chosen = "0"
            shown["options"] = [{"value": one, "label": label, "selected": one == chosen} for one, label in choices]
            shown["blank"] = not any(option["selected"] for option in shown["options"])
        elif kind in _SEVERAL or self.options(item) or field.kind == "relation":
            chosen = [one for one in (value if isinstance(value, list) else [value]) if one is not None]
            picked = sent if sent is not None else [to_param(one) for one in chosen]
            if kind == "tags":
                shown["list"] = picked
            shown["options"] = [
                {"value": to_param(one), "label": label, "selected": to_param(one) in picked}
                for one, label in self._choices(item, field, chosen)
            ]
            shown["blank"] = field.nullable or not any(option["selected"] for option in shown["options"])
            if kind == "radio" and field.nullable and not shown["required"]:
                shown["options"].insert(0, {"value": "", "label": "None", "selected": not any(picked)})
        elif kind in ("tags", "list"):
            shown["list"] = sent if sent is not None else [to_param(one) for one in value or []]
        elif kind == "keyvalue":
            pairs = zip((raw or {}).get(f"{item.name}._keys", []), sent) if sent is not None else (value or {}).items()
            shown["list"] = [{"key": key, "value": to_param(one)} for key, one in pairs]
        elif kind != "password":
            shown["value"] = (sent[-1] if sent else "") if sent is not None else to_input(value, field)
            if kind == "slider":
                shown.update(min=shown["min"] or "0", max=shown["max"] or "100", step=shown["step"] or "1")
                shown["value"] = shown["value"] or shown["min"]
        if item.end:
            other = self.named(item.end)
            assert other is not None
            shown["end"] = self.show(other, row, raw, errors, url)
        return shown

    def choices(self, item: Input, rows: Iterable[Data]) -> list[tuple[Any, str]]:
        """The choices of an input for all of these rows, so that a list asks for them once."""
        chosen: list[Any] = []
        field = self.source.fields[item.name]
        for row in rows if field.kind in ("relation", "many") else ():
            value = row.get(item.name)
            chosen += value if isinstance(value, list) else [] if value is None else [value]
        return self._choices(item, field, [*dict.fromkeys(chosen)])

    def _choices(self, item: Input, field: Field, chosen: list[Any]) -> list[tuple[Any, str]]:
        """The choices of a select. The chosen rows are added when the table has more than fit."""
        if options := self.options(item):
            return options
        if field.kind not in ("relation", "many"):
            return []
        choices = self.source.choices(item.name)
        if offered := self.offers.get(item.name):
            choices = [(value, label) for value, label in choices if value in chosen or offered(value)]
        known = {value for value, _ in choices}
        missing = [value for value in chosen if value not in known]
        return [*choices, *self.source.labels(item.name, missing).items()] if missing else choices


def _folds(items: Iterable[Any]) -> bool:
    return any(isinstance(item, (Tab, When, Fieldset)) or (isinstance(item, _Group) and _folds(item.items)) for item in items)


def _has_error(nodes: Iterable[Data]) -> bool:
    for node in nodes:
        if node["node"] == "field":
            field = node["field"]
            if field["error"] or (field["end"] and field["end"]["error"]):
                return True
        elif node["node"] == "rows":
            if node["error"] or any(cell["error"] for row in node["rows"] for cell in row["cells"]):
                return True
        elif node["node"] == "embeds":
            if any(cell["error"] for cell in node["children"]):
                return True
        elif node["node"] == "tabs":
            if any(_has_error(tab["children"]) for tab in node["children"]):
                return True
        elif _has_error(node.get("children", ())):
            return True
    return False


def _timezones() -> list[tuple[Any, str]]:
    from zoneinfo import available_timezones

    return [(name, name.replace("_", " ")) for name in sorted(available_timezones())]


def _paths(value: Any) -> list[str]:
    return [one for one in value if one] if isinstance(value, list) else [str(value)] if value else []


def _plain(values: Data) -> Data:
    """The values as JSON holds them."""
    return {name: value.isoformat() if isinstance(value, (dt.date, dt.time)) else value for name, value in values.items()}


def _comparable(value: Any) -> Any:
    return Decimal(str(value)) if isinstance(value, (int, float, Decimal)) else value


def _compare(value: Any, limit: Any) -> int:
    if isinstance(value, (int, float, Decimal)):
        left, right = Decimal(str(value)), Decimal(str(limit))
        return (left > right) - (left < right)
    one, two = (part.isoformat() if isinstance(part, (dt.date, dt.time)) else str(part) for part in (value, limit))
    return (one > two) - (one < two)


def _check_kind(kind: str, text: str) -> None:
    patterns = {
        "phone": (r"\+?[0-9 ().-]{4,30}", "Enter a phone number."),
        "color": (r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", "Enter a color such as #3b82f6."),
        "month": (r"\d{4}-(0[1-9]|1[0-2])", "Enter a month such as 2026-12."),
        "year": (r"\d{4}", "Enter a year such as 2026."),
        "icon": (r"[a-zA-Z0-9 _-]+", "Enter the name of an icon."),
        "email": (r"[^@\s]+@[^@\s]+\.[^@\s]+", "Enter an email address."),
        "url": (r"https?://[^\s/]\S*", "Enter a URL that starts with http:// or https://."),
    }
    if kind in patterns and not re.fullmatch(patterns[kind][0], text):
        raise ValueError(patterns[kind][1])
    if kind == "ip":
        try:
            ipaddress.ip_address(text)
        except ValueError as error:
            raise ValueError("Enter an IP address.") from error


def parse(kind: str, text: str) -> Any:
    """The value a text stands for. Raises ValueError with a message for the form."""
    messages = {
        "integer": "Enter a whole number.", "decimal": "Enter a number.", "number": "Enter a number.", "date": "Enter a date.",
        "datetime": "Enter a date and time.", "time": "Enter a time.", "json": "Enter valid JSON.",
    }
    try:
        if kind == "integer":
            return int(text)
        if kind in ("decimal", "number"):
            number = Decimal(text)
            if not number.is_finite():
                raise ValueError
            if kind == "number":
                return int(number) if number == number.to_integral_value() else float(number)
            return number
        if kind == "date":
            return dt.date.fromisoformat(text)
        if kind == "datetime":
            return dt.datetime.fromisoformat(text)
        if kind == "time":
            return dt.time.fromisoformat(text)
        if kind == "json":
            return json.loads(text)
    except (ValueError, InvalidOperation) as error:
        raise ValueError(messages[kind]) from error
    if kind in ("email", "url"):
        _check_kind(kind, text)
    if "\x00" in text:
        raise ValueError("Remove the invalid characters.")
    return text


def to_param(value: Any) -> str:
    return "1" if value is True else "0" if value is False else str(value)


def to_input(value: Any, field: Field) -> str:
    if value is None:
        return ""
    if field.kind == "json":
        return json.dumps(value, ensure_ascii=False, indent=2)
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    return str(value)
