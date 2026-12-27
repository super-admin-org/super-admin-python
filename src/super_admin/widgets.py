"""Pieces of a page: each function returns HTML for the dashboard, a page of your own, the top bar or a column.

Text is escaped. Pass ``markupsafe.Markup`` for HTML of your own, such as a rendered template::

    from super_admin import widgets as w

    w.row(w.info_box("Orders", 12, icon="icon-list"), w.box("News", "Nothing new."))
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from jinja2 import Environment, PackageLoader
from markupsafe import Markup, escape

from .resource import to_text

_views = Environment(loader=PackageLoader("super_admin", "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True)

# The class names are written out: the stylesheet has only these.
_EQUAL = {
    1: "grid-cols-1", 2: "grid-cols-1 lg:grid-cols-2", 3: "grid-cols-1 lg:grid-cols-3", 4: "grid-cols-1 sm:grid-cols-2 xl:grid-cols-4",
    5: "grid-cols-1 sm:grid-cols-2 xl:grid-cols-5", 6: "grid-cols-1 sm:grid-cols-2 xl:grid-cols-6",
}
_COLORS = {
    "primary": "bg-primary-100 text-primary-600", "success": "bg-emerald-100 text-emerald-600", "info": "bg-sky-100 text-sky-600",
    "warning": "bg-amber-100 text-amber-600", "danger": "bg-red-100 text-red-600",
}
_ICONS = {
    "success": "icon-check-circle", "info": "icon-info-circle", "warning": "icon-exclamation-triangle", "danger": "icon-exclamation-circle",
}


@dataclass(frozen=True)
class Span:
    width: int
    content: Any


@dataclass(frozen=True)
class Tab:
    title: str
    content: Any = None
    url: str = ""
    active: bool = False


def _render(kind: str, **widget: Any) -> Markup:
    return Markup(_views.get_template("widget.html").render(w={"kind": kind, **widget}).strip())


def value(content: Any) -> Markup:
    """HTML as it is, and anything else as text."""
    if isinstance(content, bool):
        content = "Yes" if content else "No"
    return Markup("") if content is None else escape(content if hasattr(content, "__html__") else to_text(content))


def html(content: Any) -> Markup:
    """The HTML of a widget, of a list of widgets below each other, or of a text, which becomes a paragraph."""
    if isinstance(content, Span):
        content = content.content
    if isinstance(content, (list, tuple)):
        return stack(*content)
    return _render("text", text=content) if isinstance(content, str) and not hasattr(content, "__html__") else value(content)


def stack(*items: Any) -> Markup:
    """Widgets below each other."""
    return _render("row", style="space-y-4", cells=[{"style": "", "content": html(item)} for item in items])


def row(*items: Any) -> Markup:
    """Widgets beside each other, and below each other on a phone. Those outside a ``span`` share what is left of the width."""
    if not items:
        return Markup("")
    spans = [item.width for item in items if isinstance(item, Span)]
    if not spans:
        style, share = _EQUAL[min(len(items), 6)], ""
    else:
        style = "grid-cols-1 lg:grid-cols-12"
        share = f"lg:col-span-{max((12 - sum(spans)) // max(len(items) - len(spans), 1), 1)}"
    return _render("row", style=f"grid gap-4 {style}", cells=[
        {"style": f"lg:col-span-{item.width}" if isinstance(item, Span) else share, "content": html(item)} for item in items
    ])


def span(width: int, content: Any) -> Span:
    """Gives a widget in a row a width of 1 to 12 twelfths."""
    if width not in range(1, 13):
        raise ValueError(f"Super Admin: a span is 1 to 12 wide, not {width!r}.")
    return Span(width, content)


def box(title: str, content: Any, footer: Any = None, *, collapsible: bool = False, collapsed: bool = False) -> Markup:
    """A card. A ``collapsible`` one folds when its title is clicked; ``collapsed`` shows it folded."""
    return _render(
        "box", title=title, content=html(content), footer=value(footer), collapsible=(collapsible or collapsed) and bool(title),
        collapsed=collapsed,
    )


def info_box(title: str, number: Any, *, icon: str = "", color: str = "primary", url: str = "", link: str = "More") -> Markup:
    """One number with an icon and a link. ``color`` is primary, success, info, warning or danger."""
    return _render("info_box", title=title, value=value(number), icon=icon, style=_style(_COLORS, color), url=url, link=link)


def table(headers: Sequence[Any], rows: Iterable[Iterable[Any]], *, empty: str = "No rows yet.") -> Markup:
    cells = [[value(cell) for cell in one] for one in rows]
    widest = max([1, len(headers), *map(len, cells)])
    return _render("table", headers=[value(header) for header in headers], rows=cells, empty=empty, span=widest)


def tab(title: str, content: Any = None, *, url: str = "", active: bool = False) -> Tab:
    """A part of ``tabs`` or ``collapse``. One with a ``url`` is a link."""
    return Tab(title, content, url, active)


def tabs(*items: Tab) -> Markup:
    """Shows one of its parts at a time: at first the active one, or else the first."""
    own = [n for n, item in enumerate(items) if not item.url]
    chosen = next((n for n in own if items[n].active), own[0] if own else -1)
    name = _id("tab")
    return _render("tabs", tabs=[
        {"id": f"{name}-{n}", "title": item.title, "url": item.url, "content": html(item.content), "active": n == chosen}
        for n, item in enumerate(items)
    ])


def collapse(*items: Tab) -> Markup:
    """Titles that open to show their content, one at a time. An active one is open at first."""
    parts = [{"title": item.title, "content": html(item.content), "active": item.active} for item in items]
    return _render("collapse", id=_id("collapse"), tabs=parts)


def alert(text: str, title: str = "", *, style: str = "info", dismissible: bool = False) -> Markup:
    """A colored message. ``style`` is info, success, warning or danger."""
    icon = _style(_ICONS, style)
    return _render("alert", text=text, title=title, style=f"glass-alert-{style}", icon=icon, dismissible=dismissible)


def callout(text: str, title: str = "", *, style: str = "info") -> Markup:
    """A note with a colored edge."""
    _style(_ICONS, style)
    return _render("callout", text=text, title=title, style=f"callout-{style}")


def carousel(slides: Iterable[tuple[str, str]], title: str = "", *, height: int = 300) -> Markup:
    """Pictures, one at a time: pairs of URL and caption. ``height`` is in pixels."""
    shown = [{"image": image, "caption": caption} for image, caption in slides]
    return _render("carousel", id=_id("carousel"), title=title, slides=shown, height=int(height))


def _id(name: str) -> str:
    return f"{name}-{secrets.token_hex(5)}"


def _style(known: dict[str, str], name: str) -> str:
    if name not in known:
        raise ValueError(f"Super Admin: a widget can't be {name!r}. Use {', '.join(known)}.")
    return known[name]
