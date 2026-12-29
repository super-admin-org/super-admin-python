"""What an extension adds to the panel: pages that answer to every method, with a permission and a menu item."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from .http import Response, Stop

if TYPE_CHECKING:
    from .admin import Admin, Context

Permission = tuple[str, str, str]
"""The name, slug and paths of a permission."""


@dataclass(frozen=True)
class Tool:
    slug: str
    title: str
    icon: str
    open: Callable[[Admin, Context, list[str]], Response]
    """Gets the parts of the path after the slug."""
    permission: Permission
    """The one that opens it."""
    group: tuple[str, str] | None = None
    """The title and icon of the menu item it stands below."""


class Extension(Protocol):
    """Its class attributes ``title`` and ``description`` show on the page Extensions, when it has them."""

    def register(self, admin: Admin) -> None: ...


@dataclass(frozen=True)
class Installed:
    """An extension of the panel."""

    name: str
    title: str
    description: str
    slugs: list[str] = field(default_factory=list)
    """Its resources, pages and tools."""


def installed(admin: Admin, extension: Extension) -> Installed:
    """Registers an extension and notes what it added."""
    kind = type(extension).__name__
    title = str(getattr(extension, "title", "") or re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", kind))
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "extension"
    name, known = base, {one.name for one in admin.extensions}
    number = 2
    while name in known:
        name, number = f"{base}-{number}", number + 1
    before = {*admin.resources, *admin.pages, *admin.tools}
    extension.register(admin)
    slugs = [slug for slug in (*admin.resources, *admin.pages, *admin.tools) if slug not in before]
    return Installed(name, title, str(getattr(extension, "description", "")), slugs)


def missing() -> Stop:
    return Stop(404, "Page not found", "The panel has no page with this address.")


def took(milliseconds: float) -> str:
    """``1.5 s`` or ``2 min 5 s``."""
    seconds = milliseconds / 1000
    if seconds < 1:
        return f"{milliseconds:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f}".removesuffix(".0") + " s"
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"


def tail(text: str, limit: int) -> str:
    """The end of a long text."""
    return text if len(text) <= limit else "…" + text[-limit:]
