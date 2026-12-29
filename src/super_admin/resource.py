"""A model with its list, form and detail page."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable, Iterable, Sequence
from copy import copy
from dataclasses import dataclass, replace
from functools import cache
from typing import Any

from markupsafe import Markup, escape

from .cells import Cell, Look, Shown
from .cells import apply as apply_looks
from .files import Batch, Storage, Upload
from .forms import Form, HasMany, Input, element, to_input, to_param
from .lists import Action, Filter, Scope, check_conditions, check_filter, new_order
from .related import Many, One, Panel, planned
from .source import Backend, Invalid, Owned, Query, Row, Source, headline, is_secret
from .tree import Tree, walk

Url = Callable[[str], str]
Pairs = list[tuple[Any, str]]


@dataclass(frozen=True)
class Column:
    """A column of the list, and a line of the detail page."""

    name: str
    label: str = ""
    display: Callable[[Row], Any] | None = None
    """Gets the row and returns the content. Text is escaped; return ``markupsafe.Markup`` for HTML."""
    show: Look | Sequence[Look] = ()
    """How the value looks: one of the functions in ``cells``, such as ``cells.badge()``, or several, one after another."""
    edit: bool | str | Sequence[str] = False
    """Lets the admin change the value in the list. True chooses the input that suits the field; or name one: text,
    textarea, switch, select, radio, checkboxes, or order, for arrows that move the row up and down the order of a
    whole number field. A list of boolean fields shows a switch for each."""
    total: bool = False
    """Shows the sum of all rows below the list."""
    hidden: bool = False
    """Leaves the column out until the admin chooses it in the columns menu."""
    help: str = ""


SLUG = re.compile(r"[a-z0-9_-]+(/[a-z0-9_-]+)*")
EDITORS = ("text", "textarea", "switch", "select", "radio", "checkboxes", "order")
_INPUT_TYPES = ("number", "email", "url", "tel", "date", "datetime-local", "time", "month", "color")

Saving = Callable[[Row, "Row | None"], "Row | None"]


class Resource:
    def __init__(
        self,
        source: Source,
        *,
        slug: str = "",
        title: str = "",
        icon: str = "icon-table",
        list: Iterable[str | Column] = (),
        form: Iterable[Any] = (),
        show: Iterable[str | Column] = (),
        panels: Iterable[One | Many | Panel] = (),
        search: Iterable[str] = (),
        filters: Iterable[str | Filter] = (),
        scopes: Iterable[Scope] = (),
        actions: Iterable[Action] = (),
        sort: str = "",
        order: str = "",
        tree: Tree | None = None,
        per_page: int = 20,
        read_only: bool = False,
        can_create: bool = True,
        quick_create: Iterable[str] = (),
        batch_edit: bool = False,
        exports: bool = True,
        export_limit: int = 100_000,
        header: Callable[[Sequence[Row]], Any] | None = None,
        footer: Callable[[Sequence[Row]], Any] | None = None,
        fix_header: bool = False,
        fix_columns: tuple[int, int] = (0, 0),
        double_click: bool = False,
        hotkeys: bool = False,
        owner: str = "",
        locked: Callable[[Row], str | None] | None = None,
        history: bool = True,
        saving: Saving | None = None,
        saved: Callable[[Any, Row], None] | None = None,
        deleting: Callable[[Row], None] | None = None,
        deleted: Callable[[Row], None] | None = None,
    ) -> None:
        """``form`` holds field names, Input, Row, Tab, Fieldset, When, HasMany, Embeds, Rows, Divider and Html.
        ``panels`` stand below the detail page: One, Many, or a function that gets the row and returns a widget.
        ``order`` is a whole number field that keeps the order of the rows, which the admin changes by dragging them.
        ``tree`` shows the rows as a tree in place of the list. Deleting a row then deletes those below it too.
        ``quick_create`` are fields of the form for new rows above the list. ``batch_edit`` opens the forms of the
        selected rows one after another. ``header`` and ``footer`` get the rows of the page and return text or HTML.
        ``fix_columns`` are the numbers of columns that stay in view on the left and on the right.
        ``double_click`` opens a row. ``hotkeys``: s, f, c, r and the arrows search, filter, create, reload and turn pages.
        ``owner`` is a field with the ID of the admin a row belongs to, such as ``admin_user_id``. While the user hierarchy
        is on, admins reach only their own rows and those of the users below them; administrators reach every row.
        ``locked`` returns why nobody may change or delete a row here, or nothing. ``history=False`` keeps the changes out
        of the change history.
        The hooks run in the transaction: ``saving(values, row)`` may return other values, ``saved(id, values)``,
        ``deleting(row)`` and ``deleted(row)``. Each may raise Invalid."""
        self.source = source
        self.slug = slug or source.slug
        self.title = title or source.title
        self.icon = icon
        self.search = tuple(search)
        self.scopes = tuple(
            scope if scope.key else replace(scope, key=re.sub(r"[^a-z0-9]+", "-", scope.label.lower()).strip("-") or str(n))
            for n, scope in enumerate(scopes, 1)
        )
        actions = tuple(actions)
        self.actions = {action.key: action for action in actions}
        self.order = order
        self.sort = sort or order or "-" + source.pk
        self.batch_edit = batch_edit and not read_only
        self.exports, self.export_limit = exports, export_limit
        self.header, self.footer = header, footer
        self.fix_header, self.fix_columns = fix_header, fix_columns
        self.double_click, self.hotkeys = double_click, hotkeys
        self.per_page = per_page
        self.read_only = read_only
        self.can_create = can_create and not read_only
        self.owner, self.locked, self.history = owner, locked, history
        self._people: Callable[[], Pairs] | None = None
        self.saving, self.saved = saving, saved
        self.deleting, self.deleted = deleting, deleted

        # Fields that look like secrets show up only when they are named.
        open_fields = [f for f in source.fields.values() if not is_secret(f.name)]
        plain = [f.name for f in open_fields if f.kind not in ("many", "text", "json")]
        self.columns = [c if isinstance(c, Column) else Column(c) for c in (list or plain[:8])]
        self.form = Form(source, form or [f.name for f in open_fields if f.editable], folder=self.slug)
        self.form.text = self._display
        self.details = [c if isinstance(c, Column) else Column(c) for c in (show or [f.name for f in open_fields])]
        self.tree = self._planted(tree) if tree else None
        self.quick = tuple(quick_create) if self.can_create else ()
        self.filters = tuple(check_filter(self, one) for one in filters)
        self._check()
        self.panels = planned(self, panels)
        if len(self.actions) < len(actions):
            raise ValueError(f"Super Admin: {self.slug} has two actions with the same key.")
        self.editors = {n: self._editor(column) for n, column in enumerate(self.columns) if column.edit}
        """How the columns at these positions are changed in the list, with the inputs that check the value."""

    def _check(self) -> None:
        if not SLUG.fullmatch(self.slug):
            raise ValueError(f"Super Admin: {self.slug!r} can't be a slug.")
        fields = self.source.fields
        named = [*self.search, self.sort.lstrip("-"), *filter(None, (self.order, self.owner)), *(c.name for c in self.columns if c.total)]
        named += [c.name for c in (*self.columns, *self.details) if c.display is None and not _is_group(c)]
        for name in named:
            if name not in fields:
                raise ValueError(f"Super Admin: {self.slug} has no field {name!r}. It has: {', '.join(fields)}.")
        for name in self.search:
            if fields[name].kind not in ("string", "text", "email", "url"):
                raise ValueError(f"Super Admin: {self.slug} can't search {name!r}, which isn't text.")
        params = [one.param for one in self.filters]
        if len(set(params)) < len(params):
            raise ValueError(f"Super Admin: {self.slug} has two filters of the same field. Give one of them a key=.")
        if len({scope.key for scope in self.scopes}) < len(self.scopes):
            raise ValueError(f"Super Admin: {self.slug} has two scopes with the same key. Give one of them a key=.")
        if self.order and ((self.read_only and not self.tree) or fields[self.order].kind != "integer"):
            raise ValueError(f"Super Admin: {self.slug} can't keep its order in {self.order!r}: it needs a whole number field, and forms.")
        for column in self.columns:
            if column.total and fields[column.name].kind not in ("integer", "decimal"):
                raise ValueError(f"Super Admin: {self.slug} can't total {column.name!r}, which isn't a number.")
        if self.owner and fields[self.owner].kind not in ("integer", "relation"):
            raise ValueError(f"Super Admin: the owner of {self.slug} must be a whole number field with an admin's ID, not {self.owner!r}.")
        for scope in self.scopes:
            if not callable(scope.where):
                check_conditions(self, scope.where)
        for name in self.quick:
            item = self.form.named(name)
            if item is None or self.form.kind(item) == "display" or self.form.conditional(name):
                raise ValueError(f"Super Admin: {self.slug} can't have {name!r} in quick_create: it must be an input of the form.")
        for item in self.form.inputs if self.quick else ():
            if item.name not in (*self.quick, self.owner) and self.form.required(item, True) and not self.form.conditional(item.name):
                raise ValueError(f"Super Admin: quick_create of {self.slug} needs {item.name!r} too, which is required.")

    def _planted(self, tree: Tree) -> Tree:
        """The tree with its title, after a check of its fields."""
        fields, wrong = self.source.fields, f"Super Admin: the tree of {self.slug} "
        tree = replace(tree, title=tree.title or ("title" if "title" in fields else "name"))
        for name in (tree.parent, tree.title):
            if name not in fields:
                raise ValueError(f"{wrong}has no field {name!r}. There are: {', '.join(fields)}.")
        if not self.order:
            raise ValueError(wrong + "needs order=, a whole number field that keeps the order of the rows.")
        if not fields[tree.parent].nullable and fields[tree.parent].kind != "integer":
            raise ValueError(f"{wrong}needs {tree.parent!r} to be nullable: it is empty at the top.")
        if tree.switch:
            item = self.form.named(tree.switch)
            if item is None or self.form.kind(item) not in ("checkbox", "switch") or self.form.conditional(tree.switch):
                raise ValueError(f"{wrong}needs a checkbox {tree.switch!r} in the form, outside of When.")
        if item := self.form.named(tree.parent):
            if item.options or item.kind not in ("", "select", "display"):
                raise ValueError(f"{wrong}chooses the options of {tree.parent!r} itself: leave out kind and options.")
            if not item.kind:
                self.form.dynamic[tree.parent] = self._parents
        self.form.late.add(self.order)
        return tree

    def _editor(self, column: Column) -> tuple[str, list[Input]]:
        """The kind of input a column is changed with, and the form's inputs that check it."""
        group = _is_group(column)
        names, wanted = (list(column.edit), "switch") if group else ([column.name], column.edit)  # type: ignore[arg-type]
        wrong = f"Super Admin: {self.slug} can't edit {column.name!r} in the list: "
        if self.read_only:
            raise ValueError(wrong + "it is read_only.")
        if wanted == "order":
            if self.source.fields[column.name].kind != "integer":
                raise ValueError(wrong + "the order needs a whole number field.")
            return "order", []
        inputs, kind = [], ""
        for name in names:
            item = self.form.named(name)
            if item is None or self.form.conditional(name):
                raise ValueError(wrong + f"the form needs an input {name!r}, outside of When, to check the value.")
            inputs.append(item)
            own = self.form.kind(item)
            relation, several = self.source.fields[name].kind == "relation", own in ("multiselect", "checkboxes", "listbox")
            fits = (
                ("switch",) if own in ("checkbox", "switch")
                else ("radio", "select") if own == "radio"
                else ("checkboxes",) if several
                else ("select", "radio") if relation or self.form.options(item) and own != "tags"
                else ("textarea", "text") if own == "textarea"
                else () if own in ("password", "display", "hidden", "tags", "list", "keyvalue", "file", "image", "files", "images")
                else ("text", "textarea")
            )
            kind = fits[0] if wanted is True and fits else str(wanted)
            if kind not in fits:
                raise ValueError(wrong + f"{name!r} is a {own} in the form.")
        return ("switches" if group else kind), inputs

    # Rows with an owner

    def visit(self, user: Any, owners: Iterable[Any] | None, people: Callable[[], Pairs]) -> Resource:
        """The resource as an admin reaches it: only the rows of ``owners``, or every row when it is None. ``people`` are the
        admins a row can be given to."""
        one, name = copy(self), self.owner
        one.source, one._people = Owned(self.source, name, owners, user), cache(people)
        one.form = copy(self.form)
        one.form.text = one._display
        one.form.dynamic, one.form.starts = {**self.form.dynamic}, {name: user}
        if self.tree and self.tree.parent in self.form.dynamic:
            one.form.dynamic[self.tree.parent] = one._parents
        item = self.form.named(name)
        if item and not item.kind and not item.options:
            nobody = [("", "Nobody")] if owners is None and self.source.fields[name].nullable else []
            one.form.dynamic[name] = lambda row: [*nobody, *one.options_of(name)]
        return one

    # Labels and text

    def _display(self, name: str, row: Row) -> Any:
        return self.text(Column(name), row, self.labels([Column(name)], [row]))

    def label(self, name: str) -> str:
        item, field = self.form.named(name), self.source.fields.get(name)
        return (item.label if item else "") or (field.label if field else "") or headline(name)

    def options_of(self, name: str) -> list[tuple[Any, str]]:
        """The fixed options of a field, from its input or its model."""
        item = self.form.named(name)
        if item and item.options:
            return [*item.options]
        return self._people() if self._people and name == self.owner else [*self.source.fields[name].options]

    def text(self, column: Column, row: Row, labels: dict[str, dict[Any, str]], url: Url = str) -> Any:
        """The content of a cell. ``url`` gives the address of an uploaded file."""
        if column.show:
            return self._looks(column, row, labels, url)
        if column.display:
            shown = column.display(row)
            return "" if shown is None else shown
        value = row.get(column.name)
        field = self.source.fields[column.name]
        if field.kind == "relation":
            return "" if value is None else labels.get(column.name, {}).get(value, str(value))
        if field.kind == "many":
            return ", ".join(labels.get(column.name, {}).get(v, str(v)) for v in value or [])
        if value is None:
            return ""
        if field.kind == "boolean":
            return "Yes" if value else "No"
        if column.name in self.form.nested and isinstance(value, (dict, list)):
            return self._objects(column.name, value if isinstance(value, list) else [value])
        item = self.form.named(column.name)
        kind = self.form.kind(item) if item else field.kind
        if kind in ("file", "image", "files", "images"):
            return _file_links(value if isinstance(value, list) else [value], kind.startswith("image"), url)
        options = {str(option): label for option, label in self.options_of(column.name)}
        if item and isinstance(value, list) and not any(isinstance(one, (dict, list)) for one in value):
            return ", ".join(options.get(str(one), str(one)) for one in value)
        if kind == "keyvalue" and isinstance(value, dict):
            return ", ".join(f"{key}: {to_text(one)}" for key, one in value.items())
        return options.get(str(value)) or to_text(value)

    def _looks(self, column: Column, row: Row, labels: dict[str, dict[Any, str]], url: Url) -> Any:
        """The content of a cell with the looks of its column."""
        content, parts = self.text(replace(column, show=()), row, labels, url), []
        value = row.get(column.name)
        if column.display:
            value = content
        elif isinstance(value, list) and not any(isinstance(one, (dict, list)) for one in value):
            known = labels.get(column.name) or {option: label for option, label in self.options_of(column.name)}
            parts = [str(known.get(one, one)) for one in value]
        html = Markup(content.__html__()) if hasattr(content, "__html__") else None
        text = _without_tags(html) if html is not None else to_text(content)
        looks = (column.show,) if callable(column.show) else column.show
        return apply_looks(looks, Shown(row, value, text, url, parts, html))

    def _objects(self, name: str, values: list[Any]) -> Markup:
        """The objects of an Embeds or Rows field, one per line."""
        form, lines = self.form.nested[name][1], []
        for one in values:
            parts = []
            for item in form.inputs:
                value = one.get(item.name) if isinstance(one, dict) else None
                if value not in (None, ""):
                    chosen = {str(option): label for option, label in item.options}.get(str(value))
                    shown = chosen or (("Yes" if value else "No") if isinstance(value, bool) else to_text(value))
                    parts.append(f"{item.label or form.label(item.name)}: {shown}")
            lines.append(Markup("<div>{}</div>").format(", ".join(parts)))
        return Markup("").join(lines)

    def plain(self, column: Column, row: Row, labels: dict[str, dict[Any, str]], url: Url = str) -> str:
        """The content of a cell as text, for an export."""
        item = self.form.named(column.name)
        if _is_group(column) and not column.display:
            return ", ".join(self.label(name) for name in column.edit if row.get(name))  # type: ignore[union-attr]
        if not (column.display or column.show) and item and self.form.kind(item) in ("file", "image", "files", "images"):
            value = row.get(column.name)
            return ", ".join(url(str(path)) for path in (value if isinstance(value, list) else [value]) if path)
        shown = self.text(column, row, labels, url)
        if isinstance(shown, Cell):
            return shown.plain
        if hasattr(shown, "__html__"):
            return _without_tags(shown.__html__())
        return to_text(shown)

    def cell(
        self, n: int, row: Row, labels: dict[str, dict[Any, str]], choices: dict[str, list[tuple[Any, str]]], url: Url, link: str,
    ) -> Row:
        """What the template needs for the cell of the column at this position. ``link`` is where a change is sent, if it may be."""
        column = self.columns[n]
        kind, inputs = self.editors.get(n, ("", []))
        shown = "" if kind == "switches" and not column.display else self.text(column, row, labels, url)
        cell: Row = {"shown": shown if hasattr(shown, "__html__") else to_text(shown), "kind": ""}
        if not kind or not link:
            if kind == "switches" and not column.display:
                cell["shown"] = self.plain(column, row, labels, url)
            return cell
        name = inputs[0].name if len(inputs) == 1 else column.name
        cell.update(kind=kind, name=name, n=n, url=link, value="", type="text", options=[], switches=[])
        if kind in ("switch", "switches"):
            cell["switches"] = [{"name": i.name, "label": self.label(i.name), "on": bool(row.get(i.name))} for i in inputs]
        elif kind in ("select", "radio", "checkboxes"):
            value, field = row.get(column.name), self.source.fields[column.name]
            chosen = [to_param(one) for one in (value if isinstance(value, list) else [] if value is None else [value])]
            options = choices[column.name]
            cell["options"] = [{"value": to_param(one), "label": label, "selected": to_param(one) in chosen} for one, label in options]
            if kind != "checkboxes" and (not chosen or (field.nullable and not self.form.required(inputs[0], False))):
                cell["options"].insert(0, {"value": "", "label": "" if kind == "select" else "None", "selected": not chosen})
            cell["value"] = chosen[0] if chosen else ""
        elif kind != "order":
            of = element(self.form.kind(inputs[0]))
            cell.update(value=to_input(row.get(column.name), self.source.fields[column.name]), type=of if of in _INPUT_TYPES else "text")
        return cell

    def choices(self, columns: Iterable[int], rows: Sequence[Row]) -> dict[str, list[tuple[Any, str]]]:
        """The choices of the inputs in these columns."""
        found = {}
        for n in columns:
            kind, inputs = self.editors.get(n, ("", []))
            if kind in ("select", "radio", "checkboxes"):
                found[inputs[0].name] = self.form.choices(inputs[0], rows)
        return found

    def related(self, columns: Iterable[Column], rows: Sequence[Row]) -> list[Row]:
        """The rows with the ``many`` fields that these columns show."""
        pk, result = self.source.pk, [*rows]
        for column in columns:
            if not column.display and not _is_group(column) and self.source.fields[column.name].kind == "many":
                found = self.source.related(column.name, [row[pk] for row in rows])
                result = [{**row, column.name: found.get(row[pk], [])} for row in result]
        return result

    def labels(self, columns: Iterable[Column], rows: Sequence[Row]) -> dict[str, dict[Any, str]]:
        """The labels of every relation shown, with one query per column."""
        found = {}
        for column in columns:
            field = self.source.fields.get(column.name)
            if column.display or _is_group(column) or not field or field.kind not in ("relation", "many"):
                continue
            ids: set[Any] = set()
            for row in rows:
                value = row.get(column.name)
                ids.update(value or [] if field.kind == "many" else [] if value is None else [value])
            found[column.name] = self.source.labels(column.name, ids) if ids else {}
        return found

    # The tree

    def rows(self) -> list[Row]:
        """Every row, in order."""
        return self.source.list(Query(sort=self.order, per_page=100_000, counted=False))[0]

    def _parents(self, row: Row | None) -> list[tuple[Any, str]]:
        assert self.tree is not None
        top = "" if self.source.fields[self.tree.parent].nullable else 0
        return [(top, "None (at the top)"), *self.tree.parents(self.rows(), self.source.pk, row)]

    def arrange(self, backend: Backend, sent: str) -> None:
        """Saves the tree as the admin dragged it."""
        assert self.tree is not None
        tree, pk = self.tree, self.source.pk
        top = None if self.source.fields[tree.parent].nullable else 0
        with backend.transaction():
            rows = self.rows()
            known = {str(row[pk]) for row in rows}
            for number, (row, above) in enumerate(tree.arrange(rows, pk, sent), 1):
                values = {} if row[self.order] == number else {self.order: number}
                hidden = above is None and tree.above(row) not in known  # At the top only because its parent doesn't show.
                if not hidden and tree.above(row) != (str(above[pk]) if above else ""):
                    values[tree.parent] = above[pk] if above else top
                if values:
                    self.source.update(row[pk], values)

    def _with_below(self, rows: Iterable[Row]) -> list[Row]:
        """The rows and all below them, the deepest first."""
        if self.tree is None:
            return [*rows]
        pk, every = self.source.pk, self.form.source
        chosen, found = {str(row[pk]) for row in rows}, {}
        for node in walk(self.tree.nest(every.list(Query(per_page=100_000, counted=False))[0], pk)):  # type: ignore[union-attr]
            if str(node["row"][pk]) in chosen:
                found.update({str(one["row"][pk]): None for one in walk([node])})
        reached = [row for row in map(self.source.get, found) if row]
        if len(reached) < len(found):
            raise Invalid("Rows of other admins stand below this one, so you can't delete it.")
        return reached

    # Changing rows

    def save(
        self, backend: Backend, storage: Storage | None, raw: dict[str, list[str]], files: dict[str, list[Upload]], row: Row | None,
        only: Iterable[str] | None = None,
    ) -> tuple[Any, Row]:
        """Reads a sent form and saves it with its files and its rows of other models. Returns the ID and the values.
        ``only`` are the fields that were sent, when it wasn't the whole form: the hooks get the row's values for the others."""
        values = self.form.read(raw, files, row, only)
        if only is not None and row is not None:
            kept = [item.name for item in self.form.inputs if self.form.kind(item) not in ("password", "display")]
            values = {**{name: row.get(name) for name in kept}, **values}
        batch = Batch(storage)
        try:
            values = {name: batch.store(value) for name, value in values.items()}
            had = {}
            for name, (item, _) in self.form.nested.items():
                if isinstance(item, HasMany) and name in values:
                    had[name], values[name] = values[name]["had"], values[name]["rows"]
            with backend.transaction():
                if self.saving:
                    values = self.saving(values, row) or values
                own = {
                    name: value for name, value in values.items()
                    if name not in had and (only is None or row is None or name in only or name not in row or row[name] != value)
                }
                if row is None:
                    if self.order and self.order not in own:
                        own[self.order] = self._after_last()
                    pk = self.source.create(own)
                else:
                    pk = row[self.source.pk]
                    self.source.update(pk, own)
                for name in had:
                    self._save_rows(name, pk, values.get(name, []), had[name])
                if self.saved:
                    self.saved(pk, values)
        except BaseException:
            batch.undo()
            raise
        if row is not None:
            batch.retire(self._unused(row, values))
        return pk, values

    def _save_rows(self, name: str, pk: Any, rows: list[Row], had: list[str]) -> None:
        """``had`` are the rows the form showed: of those, the ones that weren't sent back are deleted."""
        item, form = self.form.nested[name]
        source: Any = form.source
        stored, _ = source.list(Query(filters=((item.key, pk),), sort=source.pk, per_page=100_000))
        known = {str(one[source.pk]): one for one in stored}
        kept = {row.get("_key") for row in rows if row.get("_key")}
        if not kept <= known.keys():
            raise Invalid({name: "One of these rows doesn't exist any more. Reload the page and try again."})
        for key in had:
            if key in known and key not in kept:
                source.delete(known[key][source.pk])
        for number, row in enumerate(rows):
            values = {field: value for field, value in row.items() if field != "_key"}
            old = known.get(row.get("_key") or "")
            try:
                if old is None:
                    source.create({**values, item.key: pk})
                elif any(old.get(field) != value for field, value in values.items()):
                    source.update(old[source.pk], values)
            except Invalid as invalid:
                raise Invalid({
                    f"{name}.{number}.{field}" if form.shows(field) else name: text for field, text in invalid.errors.items()
                }) from invalid

    def delete(self, backend: Backend, storage: Storage | None, rows: Iterable[Row]) -> int:
        """Deletes all of the rows, or none when one is refused. Returns how many."""
        with backend.transaction():
            rows = self._with_below(rows)
            for row in rows:
                if self.locked and (reason := self.locked(row)):
                    raise Invalid(reason)
                if self.deleting:
                    self.deleting(row)
                self.source.delete(row[self.source.pk])
                if self.deleted:
                    self.deleted(row)
        for row in rows:
            Batch(storage).retire(self._unused(row, {item.name: None for item in self.form.uploads}))
        return len(rows)

    def _after_last(self) -> int:
        """The number that puts a new row last."""
        every: Any = self.form.source  # Those of other owners too.
        rows, _ = every.list(Query(filters=((self.order, ">=", 0),), sort=self.order, descending=True, per_page=1, counted=False))
        return (rows[0][self.order] + 1) if rows else 1

    def reorder(self, backend: Backend, rows: list[Row], ids: list[str]) -> None:
        """Saves the order the admin dragged these rows into."""
        with backend.transaction():
            for pk, number in new_order(rows, self.source.pk, self.order, ids):
                self.source.update(pk, {self.order: number})

    def move(self, backend: Backend, row: Row, name: str, up: bool) -> None:
        """Swaps the number of the row with that of the row before or after it."""
        with backend.transaction():
            here = row[name] or 0
            rows, _ = self.source.list(Query(
                filters=((name, "<" if up else ">", here),), sort=name, descending=up, per_page=1, counted=False,
            ))
            for other in rows:
                self.source.update(row[self.source.pk], {name: other[name]})
                self.source.update(other[self.source.pk], {name: here})

    def _unused(self, row: Row, values: Row) -> list[str]:
        """The files of the row that aren't in the new values, nor in another row."""
        every: Any = self.form.source
        unused = []
        for item in self.form.uploads:
            if item.name not in values:
                continue
            old, new = (one if isinstance(one, list) else [one] for one in (row.get(item.name), values[item.name]))
            for path in old:
                if path and path not in new and (isinstance(row.get(item.name), list) or not every.find(item.name, path)):
                    unused.append(str(path))
        return unused


def _is_group(column: Column) -> bool:
    """Whether the column shows switches of several fields, and its name is no field."""
    return not isinstance(column.edit, (bool, str))


_LINK = '<a href="{}" target="_blank" rel="noopener" class="text-primary-600 hover:underline">{}</a>'
_PICTURE = '<img src="{}" alt="{}" class="h-10 w-auto rounded-md">'


def _file_links(paths: Iterable[Any], pictures: bool, url: Url) -> Markup:
    links = []
    for path in filter(None, paths):
        name = str(path).rsplit("/", 1)[-1]
        inside = Markup(_PICTURE).format(url(path), name) if pictures else escape(name)
        links.append(Markup(_LINK).format(url(path), inside))
    return Markup('<div class="flex flex-wrap gap-2">{}</div>').format(Markup("").join(links)) if len(links) > 1 else Markup("").join(links)


def _without_tags(html: str) -> str:
    return Markup(re.sub(r"</(div|p|li)>|<br\s*/?>", r" \g<0>", str(html))).striptags()


def to_text(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
