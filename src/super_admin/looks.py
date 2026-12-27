"""The templates an admin can choose for the whole panel: views, stylesheets and scripts over the panel's own."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jinja2 import BaseLoader, ChoiceLoader, Environment, FileSystemLoader, PackageLoader

from .source import headline

BASE = "tailwind-light"
BUILT_IN = Path(__file__).parent / "looks"
SWATCHES = {"sidebar": "#1f2937", "header": "#ffffff", "background": "#f3f4f6", "primary": "#3b82f6"}


def _elsewhere(address: str) -> bool:
    return address.startswith(("https://", "http://"))


class Look:
    """One template. Its folder has a ``template.json`` and any of: views with the names of the panel's own, such as
    ``login.html``, which replace them, and a folder ``assets`` with the files that template.json lists under css and js."""

    def __init__(self, name: str, folder: Path | None, others: Mapping[str, Look]) -> None:
        self.name, self.folder = name, folder
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise self._wrong("the name has lowercase letters, digits and dashes, such as dark-blue")
        if name in others:
            raise self._wrong("there is one with this name already")
        about: dict[str, Any] = {
            "label": "Tailwind Light", "framework": "tailwind",
            "description": "Frosted-glass cards and a dark sidebar, built with Tailwind CSS.",
            "swatches": {"sidebar": "#0f172a", "header": "#ffffff", "background": "#eef2ff", "primary": "#3b82f6"},
        }
        if folder:
            try:
                about = json.loads((folder / "template.json").read_text("utf-8"))
            except (OSError, ValueError) as error:
                raise self._wrong(f"its template.json can't be read: {error}") from error
        self.label: str = about.get("label") or headline(name.replace("-", "_"))
        self.description: str = about.get("description", "")
        self.framework: str = about.get("framework", "")
        self.swatches = {**SWATCHES, **about.get("swatches", {})}
        for part, color in self.swatches.items():
            if not re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", str(color)):
                raise self._wrong(f"the swatch {part} is a color such as #3b82f6, not {color!r}")

        parent = about.get("extends")
        if parent and parent not in others:
            raise self._wrong(f"it extends {parent!r}, which was not added before it")
        above = others[parent].line if parent else ()
        self.line: tuple[Look, ...] = (*above, self) if folder else ()
        """The template after the ones it extends, without the panel's own."""
        self.css, self.js = (self._links(about.get(kind, [])) for kind in ("css", "js"))
        loaders: list[BaseLoader] = [FileSystemLoader(one.folder) for one in reversed(self.line) if one.folder]
        self.views = Environment(
            loader=ChoiceLoader([*loaders, PackageLoader("super_admin", "templates")]),
            autoescape=True, trim_blocks=True, lstrip_blocks=True,
        )

    def _wrong(self, text: str) -> ValueError:
        return ValueError(f"Super Admin: the template {self.name!r}: {text}.")

    def _links(self, files: list[str]) -> list[str]:
        links = []
        for file in files:
            if _elsewhere(file):
                links.append(file)
                continue
            data = self.asset(file)
            if data is None:
                raise self._wrong(f"template.json lists {file!r}, which isn't in its folder assets")
            links.append(f"/{self.name}/{file}?v={hashlib.sha256(data).hexdigest()[:10]}")
        return links

    def asset(self, path: str) -> bytes | None:
        """A file of the folder ``assets``."""
        if not self.folder or not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) for part in path.split("/")):
            return None
        file = self.folder / "assets" / path
        return file.read_bytes() if file.is_file() else None

    def urls(self, kind: str, assets: str) -> list[str]:
        """The addresses of the ``css`` or ``js`` files, those of the templates it extends first."""
        return [url if _elsewhere(url) else assets + url for one in self.line for url in getattr(one, kind)]
