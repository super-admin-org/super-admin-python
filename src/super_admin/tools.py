"""What an extension adds to the panel: pages that answer to every method, with a permission and a menu item."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from .http import Response, Stop

if TYPE_CHECKING:
    from .admin import Admin, Context


@dataclass(frozen=True)
class Tool:
    slug: str
    title: str
    icon: str
    open: Callable[[Admin, Context, list[str]], Response]
    """Gets the parts of the path after the slug."""
    permission: tuple[str, str, str]
    """The name, slug and paths of the permission that opens it."""
    group: tuple[str, str] | None = None
    """The title and icon of the menu item it stands below."""


class Extension(Protocol):
    def register(self, admin: Admin) -> None: ...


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
