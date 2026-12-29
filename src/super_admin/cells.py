"""Ways to show the value of a column, in a list and on the detail page::

    from super_admin import cells

    Column("status", show=cells.badge({"live": "success"}))
    Column("body", show=[cells.limit(40), cells.copy()])

Each function returns a look. A column applies its looks one after another. An export has the value as text, without them. A look of
your own is a function that gets a ``Shown`` and changes it.
"""

from __future__ import annotations

import datetime as dt
import json as json_
import re
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from jinja2 import Environment, PackageLoader
from markupsafe import Markup, escape

from .source import headline

_views = Environment(loader=PackageLoader("super_admin", "templates"), autoescape=True)

# The class names are written out: the stylesheet has only these.
_BADGES = {
    "primary": "glass-badge-primary", "success": "glass-badge-success", "info": "glass-badge-info", "warning": "glass-badge-warning",
    "danger": "glass-badge-danger", "default": "glass-badge bg-gray-200/80 text-gray-700",
}
_SCRIPT = re.compile(r"[\s\x00-\x1f]*(javascript|data|vbscript):", re.IGNORECASE)


class Cell(Markup):
    """HTML with the text that an export shows in its place."""

    plain: str


@dataclass
class Shown:
    """The content of a cell while the looks change it."""

    row: dict[str, Any]
    value: Any
    """The value itself, or what ``display`` returned."""
    text: str
    """The value as text."""
    url: Callable[[str], str]
    """Gives the address of an uploaded file."""
    parts: list[str] = field(default_factory=list)
    """The texts of a value that is a list."""
    html: Markup | None = None
    """What shows in place of the text."""
    plain: str = ""
    """What an export has."""

    @property
    def content(self) -> Any:
        return self.text if self.html is None else self.html

    @property
    def empty(self) -> bool:
        return not self.content

    def render(self, kind: str, **values: Any) -> None:
        self.html = Markup(_views.get_template("look.html").render(c={"kind": kind, "content": self.content, **values}).strip())


Look = Callable[[Shown], Any]


def apply(looks: Iterable[Look], shown: Shown) -> Any:
    shown.plain = shown.plain or shown.text
    for look in looks:
        look(shown)
    if shown.html is None and shown.plain == shown.text:
        return shown.text
    cell = Cell(escape(shown.content))
    cell.plain = shown.plain
    return cell


def _unless_empty(look: Look) -> Look:
    return lambda shown: None if shown.empty else look(shown)


def _id() -> str:
    return "cell-" + secrets.token_hex(5)


def _as_key(value: Any) -> str:
    return "1" if value is True else "0" if value is False else str(value)


# Text


def using(words: Mapping[Any, str], other: str | None = None) -> Look:
    """Shows each value as its text in ``words``, such as a code as its name. ``other`` is the text of the values that aren't there."""
    known = {_as_key(key): text for key, text in words.items()}

    def look(shown: Shown) -> None:
        text = known.get(_as_key(shown.value), shown.text if other is None else other)
        shown.text = shown.plain = text

    return look


def limit(characters: int) -> Look:
    """Cuts a long text. Exports, and ``copy``, have all of it."""
    def look(shown: Shown) -> None:
        if shown.html is None and len(shown.text) > characters:
            shown.text = shown.text[:characters].rstrip() + "…"

    return look


def date(pattern: str) -> Look:
    """Shows a date or a time in a pattern of ``strftime``, such as ``%d %b %Y``."""
    def look(shown: Shown) -> None:
        if isinstance(shown.value, (dt.date, dt.time)):
            shown.text = shown.plain = shown.value.strftime(pattern)

    return look


def size() -> Look:
    """Shows a number of bytes as ``1.5 MB``."""
    def look(shown: Shown) -> None:
        number = _number(shown.value)
        if number is None:
            return
        unit = 0
        while abs(number) >= 1024 and unit < 4:
            number, unit = number / 1024, unit + 1
        shown.text = shown.plain = f"{number:.2f}".rstrip("0").rstrip(".") + " " + ("B", "KB", "MB", "GB", "TB")[unit]

    return look


def prefix(text: str) -> Look:
    """Shows a text before the value, such as a currency. Exports leave it out."""
    return _unless_empty(lambda shown: shown.render("affix", before=text, after=""))


def suffix(text: str) -> Look:
    """Shows a text after the value, such as a unit. Exports leave it out."""
    return _unless_empty(lambda shown: shown.render("affix", before="", after=text))


# Looks


def badge(colors: Mapping[Any, str] | None = None) -> Look:
    """Shows the value as a badge, or each value of a list. ``colors`` gives values a color: primary, success, info, warning, danger
    or default. Without it every badge is primary."""
    known = {_as_key(key): color for key, color in (colors or {}).items()}
    if wrong := set(known.values()) - _BADGES.keys():
        raise ValueError(f"Super Admin: a badge can't be {', '.join(sorted(wrong))}. Use {', '.join(_BADGES)}.")

    def look(shown: Shown) -> None:
        texts = shown.parts or [shown.text]
        values = shown.value if isinstance(shown.value, list) and len(shown.value) == len(texts) else [shown.value]
        shown.render("badge", badges=[
            {"text": text, "style": _BADGES["primary" if not known else known.get(_as_key(value), known.get(text, "default"))]}
            for text, value in zip(texts, [*values, *texts])
        ])

    return _unless_empty(look)


def progress(max: float = 100) -> Look:
    """Shows a number as a bar, which is full at ``max``."""
    if max <= 0:
        raise ValueError("Super Admin: a progress bar needs a max above 0.")

    def look(shown: Shown) -> None:
        number = _number(shown.value)
        if number is not None:
            shown.render("progress", percent=f"{sorted((0.0, number / max * 100, 100.0))[1]:.1f}")

    return look


def link(url: Callable[[dict[str, Any]], str | None], new_tab: bool = False) -> Look:
    """Makes the value a link to the URL that the function returns for the row. Without a URL there is no link."""
    def look(shown: Shown) -> None:
        address = url(shown.row)
        if address and not _SCRIPT.match(address):
            shown.render("link", url=address, new_tab=new_tab)

    return _unless_empty(look)


def copy(text: Callable[[dict[str, Any]], str] | None = None) -> Look:
    """Adds a button that copies the value, or what ``text`` returns for the row."""
    return _unless_empty(lambda shown: shown.render("copy", text=text(shown.row) if text else shown.plain))


def secret() -> Look:
    """Hides the value behind dots until the admin clicks them. It is in the page all the same, and in exports: don't use this for
    what the admin may not see."""
    return _unless_empty(lambda shown: shown.render("secret"))


def qrcode() -> Look:
    """Adds a button that shows the value as a QR code."""
    def look(shown: Shown) -> None:
        from .qrcode import svg

        try:
            picture = svg(shown.plain)
        except ValueError:  # Too long for a code.
            return
        shown.render("qrcode", id=_id(), title=shown.plain[:80], inside=picture)

    return _unless_empty(look)


# Files


def _paths(shown: Shown) -> list[str]:
    value = shown.value if isinstance(shown.value, (list, tuple)) else [shown.value]
    return [one for one in value if isinstance(one, str) and one and not _SCRIPT.match(one)]


def image() -> Look:
    """Shows the picture at a URL or at the path of an upload."""
    def look(shown: Shown) -> None:
        for path in _paths(shown)[:1]:
            shown.plain = shown.url(path)
            shown.render("image", url=shown.url(path), text=path.rsplit("/", 1)[-1])

    return look


def download() -> Look:
    """Shows a link that downloads the file."""
    def look(shown: Shown) -> None:
        for path in _paths(shown)[:1]:
            shown.plain = shown.url(path)
            shown.render("download", url=shown.url(path), text=path.rsplit("/", 1)[-1])

    return look


def carousel() -> Look:
    """Shows a picture or a list of them as small pictures that open larger."""
    def look(shown: Shown) -> None:
        if urls := [shown.url(path) for path in _paths(shown)]:
            shown.plain = ", ".join(urls)
            shown.render("carousel", urls=urls)

    return look


# Objects and lists


def json() -> Look:
    """Shows the value as indented JSON."""
    def look(shown: Shown) -> None:
        value = shown.value
        if value is None:
            return
        if isinstance(value, str):
            try:
                value = json_.loads(value)
            except ValueError:
                return
        shown.render("json", text=json_.dumps(value, ensure_ascii=False, indent=2, default=str))

    return look


def table() -> Look:
    """Shows a list of objects, an object or a list as a small table."""
    def look(shown: Shown) -> None:
        value, headers = shown.value, []
        if isinstance(value, dict):
            headers, rows = ["Key", "Value"], [[key, _word(one)] for key, one in value.items()]
        elif isinstance(value, (list, tuple)):
            names = [*dict.fromkeys(str(name) for one in value if isinstance(one, dict) for name in one)]
            headers = [headline(name) for name in names]
            rows = [[_word(one.get(name)) for name in names] if isinstance(one, dict) else [_word(one)] for one in value]
        else:
            return
        shown.plain = "; ".join(" ".join(row) for row in rows)
        shown.render("table", headers=headers, rows=rows)

    return look


# Content behind a button


def expand(content: Callable[[dict[str, Any]], Any], label: str = "Show") -> Look:
    """Makes the value a button that opens what ``content`` returns for the row below it: a widget, a list of widgets, text or HTML.
    ``label`` is the button when the value is empty."""
    def look(shown: Shown) -> None:
        from .widgets import html

        if shown.empty:
            shown.text = label
        shown.render("expand", id=_id(), inside=html(content(shown.row)))

    return look


def modal(title: str, content: Callable[[dict[str, Any]], Any], label: str = "Show") -> Look:
    """Makes the value a button that opens what ``content`` returns for the row in a dialog. See ``expand``."""
    def look(shown: Shown) -> None:
        from .widgets import html

        if shown.empty:
            shown.text = label
        shown.render("modal", id=_id(), title=title, inside=html(content(shown.row)))

    return look


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) else None


def _word(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return json_.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list)) else str(value)
