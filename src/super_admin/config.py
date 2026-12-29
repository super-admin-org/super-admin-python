"""Settings of the application that admins change on the page Config."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import cells
from .forms import Input
from .resource import Column, Resource
from .sensitive import MASK
from .source import Query, Row, Source

if TYPE_CHECKING:
    from .admin import Admin


class Config:
    """``config = Config()``, ``admin.extend(config)``, and then ``config.get("site.title", "My site")`` in the application.

    Each call reads the database, so a change works at once, in every process."""

    title = "Config"
    description = "Settings of the application, which admins change here and the code reads."

    def __init__(self) -> None:
        self._admin: Admin | None = None

    @property
    def _source(self) -> Source:
        if self._admin is None:
            raise ValueError("Super Admin: call admin.extend(config) first.")
        return self._admin.backend.system("config")

    def get(self, name: str, default: str | None = None) -> str | None:
        """The value of a setting, or ``default`` when there is none. A setting without a value gives an empty text."""
        row = self._source.find("name", name)
        return default if row is None else row["value"] or ""

    def all(self) -> dict[str, str]:
        """Every setting by its name."""
        rows, _ = self._source.list(Query(sort="name", per_page=100_000, counted=False))
        return {row["name"]: row["value"] or "" for row in rows}

    def register(self, admin: Admin) -> None:
        def value(row: Row) -> str:
            """Lists, detail pages and exports leave secrets out. The form has them."""
            return MASK if row["value"] and admin.mask_secrets.names_secret(row) else row["value"] or ""

        admin.add(Resource(
            admin.backend.system("config"), slug="config", title="Config", icon="icon-toggle-on", sort="name",
            list=[
                "id",
                Column("name", show=cells.copy(lambda row: f'config.get("{row["name"]}")'), help="The button copies the code to read it"),
                Column("value", display=value, show=cells.limit(80)), Column("description", show=cells.limit(80)), "updated_at",
            ],
            show=["id", "name", Column("value", display=value), "description", "created_at", "updated_at"],
            form=[
                Input("name", required=True, help="Use dots for groups, such as site.title."), Input("value", kind="textarea"),
                Input("description", kind="textarea", help="What the setting is for."),
            ],
            search=["name", "description"], filters=["name", "value"],
        ))
        admin.guard("config", ("Admin Config", "ext.config", "/config\r\n/config/*"))
        self._admin = admin
