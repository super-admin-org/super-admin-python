"""The panels below a detail page: the row that a field points at, a table of rows that belong to the row, or a widget."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from copy import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

from .lists import Listing, page_links
from .source import Invalid, Row

if TYPE_CHECKING:
    from .admin import Admin, Context
    from .resource import Column, Resource

Panel = Callable[[Row], Any]
"""Gets the row and returns a widget, a list of widgets, text, HTML as ``markupsafe.Markup``, or None for no panel."""


@dataclass(frozen=True)
class One:
    """The row that a relation points at: ``One("category_id", ["name"])``."""

    field: str
    list: Sequence[str | Column] = ()
    """The fields to show. Default: all but those that look like secrets."""
    title: str = ""


@dataclass(frozen=True)
class Many:
    """A table of rows that belong to the row. ``Many("tags")`` has the rows of a many-to-many field, and
    ``Many(Comment, key="post_id")`` the rows of a model whose field ``key`` points at the row."""

    of: Any
    list: Sequence[str | Column] = ()
    """The columns. Default: the first eight fields."""
    key: str = ""
    title: str = ""
    sort: str = ""
    """A field, with a minus for the highest first. Default: the newest first."""
    per_page: int = 10


@dataclass(frozen=True)
class Planned:
    """A panel, checked, with a resource that shows its rows."""

    name: str
    title: str
    rows: Resource | None = None
    one: One | None = None
    many: Many | None = None
    content: Panel | None = None


class _Part(Listing):
    """One of the tables of a page. Its names in the URL start with that of the table."""

    def __init__(self, name: str, resource: Resource, args: dict[str, list[str]], address: str) -> None:
        self.before = name + "."
        self.others = {key: values for key, values in args.items() if not key.startswith(self.before)}
        super().__init__(resource, {key[len(self.before):]: v for key, v in args.items() if key.startswith(self.before)}, address)

    def url(self, **changes: Any) -> str:
        own = {self.before + key: value for key, value in {**self.kept, **changes}.items() if value}
        pairs = urlencode({**self.others, **own}, doseq=True)
        return f"{self.address}{'?' + pairs if pairs else ''}#related-{self.before[:-1]}"


def planned(resource: Resource, panels: Iterable[Any]) -> list[Planned]:
    """The panels of a resource. Raises ValueError for a mistake."""
    from .resource import Resource

    found: list[Planned] = []
    fields, wrong = resource.source.fields, f"Super Admin: {resource.slug} can't have the panel "
    for panel in panels:
        if isinstance(panel, One):
            if panel.field not in fields or fields[panel.field].kind != "relation":
                raise ValueError(f"{wrong}One({panel.field!r}): it needs a relation field.")
            source = resource.source.target(panel.field)
            shown = Resource(source, list=panel.list or _open(source), read_only=True)
            found.append(Planned(panel.field, panel.title or resource.label(panel.field), shown, one=panel))
        elif isinstance(panel, Many):
            if isinstance(panel.of, str):
                if panel.of not in fields or fields[panel.of].kind != "many" or panel.key:
                    raise ValueError(f"{wrong}Many({panel.of!r}): it needs a many-to-many field, or a model with key=.")
                source, name = resource.source.target(panel.of), panel.of
            else:
                source = resource.source.sibling(panel.of)
                name = source.slug.replace("/", "-")
                if panel.key not in source.fields:
                    raise ValueError(f"{wrong}Many of {source.slug}: its field key={panel.key!r} doesn't exist. There are: "
                                     f"{', '.join(source.fields)}.")
            usual = [one for one in _open(source) if one != panel.key and source.fields[one].kind not in ("many", "text", "json")][:8]
            shown = Resource(source, list=panel.list or usual, sort=panel.sort, per_page=panel.per_page, read_only=True)
            title = panel.title or (resource.label(panel.of) if isinstance(panel.of, str) else source.title)
            found.append(Planned(name, title, shown, many=panel))
        elif callable(panel):
            found.append(Planned("", "", content=panel))
        else:
            raise ValueError(f"{wrong}{panel!r}. Use One, Many or a function.")
    names = [one.name for one in found if one.name]
    for name in names:
        if names.count(name) > 1:
            raise ValueError(f"{wrong}{name!r} twice.")
    return found


def _open(source: Any) -> list[str]:
    from .source import is_secret

    return [name for name in source.fields if not is_secret(name)]


def view(admin: Admin, ctx: Context, resource: Resource, row: Row, address: str) -> list[Row]:
    """The panels for the template. ``address`` is the URL of the detail page."""
    from .widgets import html

    shown = []
    for panel in resource.panels:
        if panel.content:
            if (content := panel.content(row)) is not None:
                shown.append({"kind": "content", "content": html(content)})
            continue
        assert panel.rows is not None
        page, rows = _page_of(admin, ctx, panel.rows)
        if panel.one:
            shown.append(_one(admin, ctx, panel, page, rows, row))
        else:
            shown.append(_many(admin, ctx, panel, page, rows, row[resource.source.pk], row, address))
    return shown


def _page_of(admin: Admin, ctx: Context, rows: Resource) -> tuple[Resource | None, Resource]:
    """The resource with the pages of these rows, if the panel has one. The admin then sees only the rows they reach there."""
    page = next((one for one in admin.resources.values() if one.source.table == rows.source.table), None)
    if page and page.owner:
        rows = copy(rows)
        rows.source = admin.reached(ctx, page).source
    return page, rows


def _link(ctx: Context, page: Resource | None, pk: Any) -> str:
    return ctx.link("GET", f"/{page.slug}/{quote(str(pk), safe='')}") if page else ""


def _one(admin: Admin, ctx: Context, panel: Planned, page: Resource | None, rows: Resource, row: Row) -> Row:
    assert panel.one is not None
    value, url = row.get(panel.one.field), admin.file_url(ctx)
    found = rows.source.get(value) if value is not None else None
    labels = rows.labels(rows.columns, [found]) if found else {}
    return {
        "kind": "one", "title": panel.title, "found": found is not None, "url": _link(ctx, page, value) if found else "",
        "fields": [
            {"label": column.label or rows.label(column.name), "value": rows.text(column, found, labels, url)} for column in rows.columns
        ] if found else [],
    }


def _many(
    admin: Admin, ctx: Context, panel: Planned, page: Resource | None, rows: Resource, pk: Any, row: Row, address: str,
) -> Row:
    assert panel.many is not None
    source = rows.source
    only = ((source.pk, "in", row.get(panel.name) or []),) if isinstance(panel.many.of, str) else ((panel.many.key, "=", pk),)
    listing = _Part(panel.name, rows, ctx.request.query, address)
    number, error, found, total, last = listing.page, "", [], 0, 1
    try:
        found, total = listing.rows(number, only=only)
        last = max(1, -(-total // listing.per_page))
        if number > last:
            number = last
            found, total = listing.rows(number, only=only)
    except Invalid as invalid:
        error = str(invalid)
    columns = [rows.columns[n] for n in listing.columns]
    found = rows.related(columns, found)
    labels, url = rows.labels(columns, found), admin.file_url(ctx)
    return {
        "kind": "many", "name": panel.name, "title": panel.title, "total": total, "error": error,
        "headers": admin.headers(listing, columns), "linked": page is not None, "span": len(columns) + 1,
        "rows": [
            {"cells": [rows.text(column, one, labels, url) for column in columns], "show": _link(ctx, page, one[source.pk])}
            for one in found
        ],
        "links": page_links(number, last, lambda n: listing.url(page=str(n))),
    }
