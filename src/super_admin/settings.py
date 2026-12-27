"""The settings of the whole panel: those an admin chose on the page Panel settings, over the options of Admin."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .forms import Form, Input, Keys
from .source import Backend, Query, Row


@dataclass(frozen=True)
class Choice:
    label: str
    help: str
    options: tuple[tuple[str, str], ...]


_SHOW = (("show", "Show"), ("hide", "Hide"))
CHOICES = {
    "two_factor": Choice("Two-factor login", "Asks for a code from an authenticator app after the password.", (
        ("off", "Off: never ask for a code"),
        ("optional", "Optional: ask the admins who turned it on"),
        ("required", "Required: every admin must set it up"),
    )),
    "operation_log": Choice("Operation log", "Which requests of admins the operation log keeps.", (
        ("all", "All: every page and every change"),
        ("changes", "Changes: only what saves or deletes something"),
        ("off", "Off: nothing"),
    )),
    "manual": Choice("User manual", "The box under each page that explains its steps.", (
        ("show", "Show: pages have their manual"),
        ("hide", "Hide: no page shows a manual"),
    )),
    "manual_language": Choice("Language of the user manual", "The language of the manuals' texts.", (
        ("english", "English"), ("bangla", "Bangla (বাংলা)"), ("both", "Both: English, then Bangla"),
    )),
    "manual_super_admin": Choice("Manuals of the panel's own pages", "Dashboard, users, roles, menu, logs and settings.", _SHOW),
    "manual_project": Choice("Manuals of the application's pages", "The resources and pages that the application added.", _SHOW),
}
HIERARCHY = tuple("hierarchy." + name for name in ("enable", "permissions", "rows", "users"))
"""Set above the list of users: "1" or "0"."""
_SWITCHES = {"manual_super_admin": {"1": "show", "0": "hide"}, "manual_project": {"1": "show", "0": "hide"}}
"""Stored as in the PHP edition."""


def check(options: Mapping[str, str]) -> dict[str, str]:
    """The options of Admin, which are the defaults of the settings."""
    for name, choice in CHOICES.items():
        known = [value for value, _ in choice.options]
        if options[name] not in known:
            raise ValueError(f"Super Admin: {name} is {', '.join(known)}, not {options[name]!r}.")
    return dict(options)


class Settings:
    def __init__(self, backend: Backend, defaults: Mapping[str, str]) -> None:
        self.source, self.defaults = backend.system("settings"), defaults
        rows, _ = self.source.list(Query(per_page=1000, counted=False))
        self.stored: dict[str, str] = {row["key"]: row["value"] or "" for row in rows}

    def chosen(self, name: str) -> str:
        """What an admin chose, or nothing."""
        value = self.stored.get(name, "")
        if name in HIERARCHY:
            return value if value in ("0", "1") else ""
        value = _SWITCHES[name].get(value, "") if name in _SWITCHES else value
        return value if name not in CHOICES or value in dict(CHOICES[name].options) else ""

    def __getitem__(self, name: str) -> str:
        return self.chosen(name) or self.defaults[name]

    @property
    def hidden(self) -> list[str]:
        """The pages without a manual."""
        return [one for one in self.stored.get("manual_hidden", "").split(",") if one]

    def save(self, name: str, value: str) -> None:
        """Nothing goes back to the default."""
        value = next((key for key, word in _SWITCHES.get(name, {}).items() if word == value), value)
        row = self.source.find("key", name)
        if not value:
            if row:
                self.source.delete(row["id"])
        elif row:
            self.source.update(row["id"], {"value": value})
        else:
            self.source.create({"key": name, "value": value})

    # The page Panel settings

    def form(self, pages: Iterable[tuple[str, str]]) -> Form:
        """``pages`` are those with a manual, as pairs of key and title."""
        items = [
            Input("title", "Name", placeholder=self.defaults["title"],
                  check=lambda text: "Use at most 60 characters." if len(text) > 60 else None,
                  help="Shown in the sidebar, on the login page and in the browser tab. Leave it empty for the default."),
            *(Input(name, choice.label, kind="select", help=choice.help) for name, choice in CHOICES.items()),
            Input("manual_hidden", "Pages without a manual", kind="checkboxes", options=[*pages],
                  help="The manual of a ticked page doesn't show, even when the manuals show."),
        ]
        form = Form(Keys(items), items)
        for name, choice in CHOICES.items():
            pairs = [("", f"Default ({self.defaults[name]})"), *choice.options]
            form.dynamic[name] = lambda row, pairs=pairs: pairs  # type: ignore[misc]
        return form

    def row(self) -> Row:
        values: dict[str, Any] = {name: self.chosen(name) for name in ("title", *CHOICES)}
        return {**values, "manual_hidden": self.hidden}
