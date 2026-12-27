"""Rows that stand below each other, such as the categories of a shop or the panel's menu."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .source import Invalid, Row

MAX_ROWS = 5000
"""The most rows a tree page shows."""
MAX_DEPTH = 50
_CHANGED = "The rows have changed since you opened this page, so the order wasn't saved. Try again."

Node = dict[str, Any]
"""A row and the nodes below it: ``row`` and ``children``."""


@dataclass(frozen=True)
class Tree:
    """Shows the rows of a resource as a tree in place of its list. The resource needs ``order=`` too."""

    parent: str = "parent_id"
    """The field with the ID of the row above: a nullable one, or a whole number that is 0 at the top."""
    title: str = ""
    """The field that names a row. Default: title or name."""
    branch: Callable[[Row], Any] | None = None
    """Gets the row and returns what the tree shows for it. Text is escaped; return ``markupsafe.Markup`` for HTML."""
    max_depth: int = 0
    """The most levels. 1 keeps every row at the top. Default: 50."""
    switch: str = ""
    """A boolean field of the form, which gets a switch in each row."""
    form: bool = False
    """Shows the form for a new row beside the tree."""

    @property
    def levels(self) -> int:
        return self.max_depth or MAX_DEPTH

    def above(self, row: Row) -> str:
        """The ID of the row above, as text, or nothing at the top."""
        return str(row[self.parent] or "")

    def nest(self, rows: list[Row], pk: str) -> list[Node]:
        """The rows as nodes. One whose parent is missing stands at the top, and so does one of a circle of rows."""
        known, below = {str(row[pk]) for row in rows}, {}
        for row in rows:
            above = self.above(row)
            below.setdefault(above if above in known else "", []).append(row)
        seen: set[str] = set()

        def build(row: Row) -> Node:
            key = str(row[pk])
            seen.add(key)
            return {"row": row, "children": [build(one) for one in below.get(key, ()) if str(one[pk]) not in seen]}

        top = [build(row) for row in below.get("", ())]
        return top + [build(row) for row in rows if str(row[pk]) not in seen]

    def arrange(self, rows: list[Row], pk: str, sent: str) -> list[tuple[Row, Row | None]]:
        """The rows in the order the page sent, each with the row above it. Every row must have one place."""
        try:
            places = json.loads(sent)
        except (ValueError, RecursionError) as error:
            raise Invalid("The order isn't valid.") from error
        left, result = {str(row[pk]): row for row in rows}, []

        def place(places: Any, above: Row | None, depth: int) -> None:
            if not isinstance(places, list):
                raise Invalid("The order isn't valid.")
            if places and depth > self.levels:
                raise Invalid(f"The tree can be at most {self.levels} levels deep.")
            for one in places:
                row = left.pop(str(one.get("id")), None) if isinstance(one, dict) else None
                if row is None:
                    raise Invalid(_CHANGED)
                result.append((row, above))
                place(one.get("children", []), row, depth + 1)

        place(places, None, 1)
        if left:
            raise Invalid(_CHANGED)
        return result

    def parents(self, rows: list[Row], pk: str, row: Row | None) -> list[tuple[Any, str]]:
        """The rows that ``row`` can stand below: not itself, nor one below it, nor one so deep that the tree gets too deep."""
        nodes, own = self.nest(rows, pk), str(row[pk]) if row else ""
        height = max((depth(node) for node in walk(nodes) if own and str(node["row"][pk]) == own), default=1)
        found: list[tuple[Any, str]] = []

        def add(nodes: list[Node], level: int) -> None:
            for node in nodes:
                if str(node["row"][pk]) == own or level + height > self.levels:
                    continue
                found.append((node["row"][pk], "— " * (level - 1) + str(node["row"][self.title])))
                add(node["children"], level + 1)

        add(nodes, 1)
        return found


def walk(nodes: Iterable[Node]) -> Iterable[Node]:
    """The nodes and all below them, the deepest first."""
    for node in nodes:
        yield from walk(node["children"])
        yield node


def depth(node: Node) -> int:
    return 1 + max((depth(child) for child in node["children"]), default=0)
