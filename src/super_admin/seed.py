"""Copies the panel's menu, roles and permissions, and maybe its accounts, to another database, through a JSON file.

Rows are matched by their slug or username, and not by their ID, so the file fits a database that has rows already. The Python and the
Node edition read each other's files."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

from .hierarchy import SWITCHES
from .source import Query, Row, Source

if TYPE_CHECKING:
    from .admin import Admin

FORMAT = "super-admin-seed"
_PERMISSION = ("slug", "name", "http_method", "http_path")
_ROLE = ("slug", "name", "level")
_ITEM = ("title", "icon", "uri", "permission", "is_visible")
_USER = ("username", "name", "password", *(switch.column for switch in SWITCHES if switch.column))


def _rows(source: Source, sort: str = "id") -> list[Row]:
    return source.list(Query(sort=sort, per_page=100_000, counted=False))[0]


def _linked(source: Source, name: str, rows: list[Row], slugs: dict[Any, str]) -> dict[Any, list[str]]:
    """The slugs of the rows that each row is linked to."""
    found = source.related(name, [row["id"] for row in rows]) if rows else {}
    return {row["id"]: sorted(slugs[one] for one in found.get(row["id"], []) if one in slugs) for row in rows}


def export(admin: Admin, path: str, users: bool = False) -> list[str]:
    """Writes the file. ``users`` adds the accounts, with the hashes of their passwords and without their two-factor login."""
    system = admin.backend.system
    permissions, roles, menu = _rows(system("permissions")), _rows(system("roles")), _rows(system("menu"), "order")
    permission_slugs, role_slugs = ({row["id"]: row["slug"] for row in rows} for rows in (permissions, roles))
    given, seen = _linked(system("roles"), "permissions", roles, permission_slugs), _linked(system("menu"), "roles", menu, role_slugs)

    def level(parent: Any, above: tuple[Any, ...] = ()) -> list[Row]:
        return [
            {**{name: row[name] for name in _ITEM}, "roles": seen[row["id"]], "children": level(row["id"], (*above, row["id"]))}
            for row in menu if row["parent_id"] == parent and row["id"] not in above
        ]

    data: Row = {
        "format": FORMAT, "version": 1,
        "permissions": [{name: row[name] for name in _PERMISSION} for row in permissions],
        "roles": [{**{name: row[name] for name in _ROLE}, "permissions": given[row["id"]]} for row in roles],
        "menu": level(0),
    }
    done = [f"{len(permissions)} permissions, {len(roles)} roles and {len(menu)} menu items"]
    if users:
        accounts, source = _rows(system("users")), system("users")
        names = {row["id"]: row["username"] for row in accounts}
        held, own = _linked(source, "roles", accounts, role_slugs), _linked(source, "permissions", accounts, permission_slugs)
        data["users"] = [
            {
                **{name: row[name] for name in _USER}, "parent": names.get(row["parent_id"]),
                "roles": held[row["id"]], "permissions": own[row["id"]],
            }
            for row in accounts
        ]
        done = [f"{done[0]}, and {len(accounts)} accounts with the hashes of their passwords. Keep the file private"]
    # Only the owner may read the file, which can have password hashes.
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return [f"Wrote {path}: {done[0]}."]


def read(path: str) -> Row:
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError as error:
        raise ValueError(f"There is no file {path}.") from error
    except ValueError as error:
        raise ValueError(f"{path} isn't valid JSON.") from error
    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1:
        raise ValueError(f"{path} wasn't written by export-seed.")
    return data


def _save(source: Source, key: str, values: Row) -> Any:
    """Creates the row, or updates the one with the same slug or username. Returns its ID."""
    row = source.find(key, values[key])
    if row is None:
        return source.create(values)
    source.update(row["id"], values)
    return row["id"]


def restore(admin: Admin, data: Row) -> list[str]:
    """Puts the rows of a file into the database: all of them, or none when something is wrong."""
    system = admin.backend.system
    try:
        with admin.backend.transaction():
            permissions = {
                one["slug"]: _save(system("permissions"), "slug", {name: one[name] for name in _PERMISSION}) for one in data["permissions"]
            }
            roles = {
                one["slug"]: _save(system("roles"), "slug", {
                    **{name: one[name] for name in _ROLE}, "permissions": [permissions[slug] for slug in one["permissions"]],
                })
                for one in data["roles"]
            }
            menu = system("menu")
            for row in _rows(menu):
                menu.delete(row["id"])
            added = _add_menu(menu, data["menu"], roles, 0, 0)
            done = f"{len(permissions)} permissions, {len(roles)} roles and {added} menu items"
            if "users" in data:
                users = system("users")
                ids = {
                    one["username"]: _save(users, "username", {
                        **{name: one[name] for name in _USER}, "roles": [roles[slug] for slug in one["roles"]],
                        "permissions": [permissions[slug] for slug in one["permissions"]],
                    })
                    for one in data["users"]
                }
                for one in data["users"]:
                    users.update(ids[one["username"]], {"parent_id": ids.get(one["parent"])})
                done += f", and {len(ids)} accounts"
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"The file is damaged: {error!r}. Nothing was changed.") from error
    return [f"Restored {done}."]


def _add_menu(menu: Source, items: list[Row], roles: dict[str, Any], parent: Any, last: int) -> int:
    for one in items:
        last += 1
        pk = menu.create({
            **{name: one[name] for name in _ITEM}, "parent_id": parent, "order": last, "roles": [roles[slug] for slug in one["roles"]],
        })
        last = _add_menu(menu, one["children"], roles, pk, last)
    return last
