"""The panel's own pages: users, roles, permissions, menu and the operation log; and the rows a new panel starts with."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from markupsafe import Markup

from . import cells
from .account import OFF, protected
from .forms import Html, Input
from .hierarchy import SWITCHES, Hierarchy, UserTree, keep_links, move_up
from .lists import Action
from .permissions import ADMINISTRATOR
from .resource import Column, Resource
from .security import hash_password
from .source import Backend, Invalid, Limited, Query, Row, Source
from .tree import Tree

if TYPE_CHECKING:
    from .admin import Admin

METHODS = ("GET", "POST", "PUT", "DELETE")

PERMISSIONS = [
    ("All permission", "*", "", "*"),
    ("Dashboard", "dashboard", "GET", "/"),
    ("Login", "auth.login", "", "/auth/login\r\n/auth/logout"),
    ("User setting", "auth.setting", "GET,PUT", "/auth/setting"),
    ("Auth management", "auth.management", "", "/auth/roles*\r\n/auth/permissions*\r\n/auth/menu*\r\n/auth/logs*\r\n/auth/templates*"),
]
MENU = [
    ("Users", "icon-users", "auth/users"),
    ("Roles", "icon-user", "auth/roles"),
    ("Permission", "icon-ban", "auth/permissions"),
    ("Menu", "icon-bars", "auth/menu"),
    ("Operation log", "icon-history", "auth/logs"),
    ("Change history", "icon-undo", "auth/history"),
    ("Templates", "icon-paint-brush", "auth/templates"),
    ("Panel settings", "icon-cog", "auth/panel"),
    ("Extensions", "icon-cubes", "auth/extensions"),
]


def _all(source: Source) -> list[Row]:
    return source.list(Query(sort="id", per_page=100_000, counted=False))[0]


def administrators(backend: Backend) -> list[Any]:
    """The IDs of the accounts with the Administrator role."""
    users, role = backend.system("users"), backend.system("roles").find("slug", ADMINISTRATOR)
    held = users.related("roles", [pk for (pk,) in users.values("id")]) if role else {}
    return [user for user, ids in held.items() if role and role["id"] in ids]


def _unlink(source: Source, name: str, gone: Any) -> None:
    """Takes a row that is about to be deleted out of the links of others, so that the change history has them."""
    for pk, ids in source.related(name, [pk for (pk,) in source.values("id")]).items():
        if gone in ids:
            source.update(pk, {name: [one for one in ids if one != gone]})


def _offers(resource: Resource, h: Hierarchy | None, own: bool = True) -> Callable[[Row, Row | None], None]:
    """Offers only the roles and permissions that the admin may give, and returns the check of what was sent."""
    if h is None or not h.restricts:
        return lambda values, row: None
    given = {row["id"] for row in _all(h.backend.system("roles")) if h.may_give_role(row)}
    tests = {
        "roles": (given.__contains__, "You may only give roles below your level, or roles you have yourself."),
        "permissions": (h.may_give_permission, "You may only give permissions you have yourself."),
    }
    for name in ("roles", "permissions") if own else ("permissions",):
        resource.form.offers[name] = tests[name][0]

    def check(values: Row, row: Row | None) -> None:
        himself = own and row is not None and row["id"] == h.actor.id
        for name in resource.form.offers:
            may_give, refused = tests[name]
            refused = f"You can't change your own {name}." if himself else refused
            values[name] = keep_links(
                values[name], row[name] if row else [], lambda one, may_give=may_give: not himself and may_give(one), name, refused,
            )

    return check


def _avatar() -> Input:
    return Input("avatar", kind="image", folder="avatars", required=False, max_size=2 * 1024 * 1024)


def users_page(backend: Backend, h: Hierarchy | None = None, pictures: bool = False) -> Resource:
    """``h`` is what the signed-in admin may do. ``pictures`` is whether the panel can store avatars."""
    users, roles = backend.system("users"), backend.system("roles")
    ids = h.manageable() if h else None

    def save_user(values: Row, row: Row | None) -> Row:
        check(values, row)
        role = roles.find("slug", ADMINISTRATOR)
        if row and role and administrators(backend) == [row["id"]] and role["id"] not in values["roles"]:
            raise Invalid({"roles": "This is the last administrator."})
        if values.get("parent_id") is None:
            values["parent_id"] = row["parent_id"] if row else h.usual_parent() if h else None
        if "password" in values:
            values["password"] = hash_password(values["password"])
        return values

    def delete_user(row: Row) -> None:
        if administrators(backend) == [row["id"]]:
            raise Invalid("You can't delete the last administrator.")
        if h and h.enabled and row["id"] == h.tree.root:
            raise Invalid("The user at the top of the tree can't be deleted.")
        move_up(backend, row)

    def reset_two_factor(rows: list[Row], values: Row) -> str:
        if not rows[0]["two_factor_secret"]:
            raise Invalid(f"{rows[0]['name']} doesn't use two-factor login.")
        users.update(rows[0]["id"], OFF)
        return f"Two-factor login of {rows[0]['name']} is off."

    def locked(row: Row) -> str | None:
        return None if h is None or h.can_manage(row["id"]) else "You may only change the users below you, up to your own level."

    def inherited(row: Row | None) -> Markup:
        if row is None or h is None or not h.allows("permissions", row):
            return Markup()
        found, _ = h.inherited(row["id"])
        lines = [f"{one['name']} ({', '.join(found[one['id']])})" for one in _all(backend.system("permissions")) if one["id"] in found]
        return Markup('<div data-inherited><p class="text-sm font-medium text-gray-700">Inherited permissions</p>{}</div>').format(
            Markup("").join(Markup('<p class="text-xs text-gray-500 mt-1">{}</p>').format(line) for line in lines or ["None"])
        )

    switches = [one for one in SWITCHES if one.column] if h and h.enabled and h.actor.is_administrator else []
    avatar = [Column("avatar", show=cells.image())] if pictures else []
    page = Resource(
        users if ids is None else Limited(users, "id", ids), slug="auth/users", title="Users",
        list=[
            "id", *avatar, "username", "name",
            Column("parent_id", "Parent", display=lambda row: h.tree.names.get(row["parent_id"]) if h else None),
            "roles", Column("two_factor_confirmed_at", "Two-factor", display=_two_factor), "created_at",
        ],
        form=[
            "username", "name", *([_avatar()] if pictures else []),
            Input("password", kind="password", help="Leave it empty to keep the password."), "roles", "permissions",
            Input("parent_id", "Parent", kind="select", required=False, help=(
                "The user above this one. Permissions and rows flow up to the parent, never down."
            )),
            *(Input(one.column, one.label, kind="select", required=False, help=one.help) for one in switches), Html(inherited),
        ],
        show=[
            "id", *avatar, "username", "name",
            Column("parent_id", "Parent", display=lambda row: h.tree.names.get(row["parent_id"]) if h else None),
            "roles", "permissions", Column("inherited", "Inherited permissions", display=lambda row: inherited(row)),
            "created_at", "updated_at",
        ],
        search=["username", "name"], saving=save_user, deleting=delete_user, locked=locked,
        actions=[Action(
            "reset-two-factor", "Reset two-factor", reset_two_factor, icon="icon-shield-alt", detail=True,
            confirm="Turn off this user's two-factor login? The next login asks only for the password.",
        )],
    )
    check = _offers(page, h)
    page.form.dynamic["parent_id"] = lambda row: h.possible_parents(row) if h else []
    for one in switches:
        usual = "on" if h and h.settings["hierarchy." + one.name] == "1" else "off"
        page.form.dynamic[one.column] = lambda row, usual=usual: [("", f"Default ({usual})"), (True, "On"), (False, "Off")]  # type: ignore[misc]
    if h:
        page.form.starts["parent_id"] = h.usual_parent()
    return page


def roles_page(backend: Backend, h: Hierarchy | None = None, pictures: bool = False) -> Resource:
    refused = "You may only create and change roles below your own level."

    def save_role(values: Row, row: Row | None) -> None:
        if row and row["slug"] == ADMINISTRATOR and values["slug"] != ADMINISTRATOR:
            raise Invalid({"slug": "The panel needs this slug."})
        level = values.get("level", row["level"] if row else 0)
        if h and not h.can_manage_role(values["slug"], level):
            raise Invalid({"slug" if values["slug"] == ADMINISTRATOR else "level": refused})
        check(values, row)

    def delete_role(row: Row) -> None:
        if row["slug"] == ADMINISTRATOR:
            raise Invalid("You can't delete the Administrator role.")
        _unlink(backend.system("users"), "roles", row["id"])
        _unlink(backend.system("menu"), "roles", row["id"])

    page = Resource(
        backend.system("roles"), slug="auth/roles", title="Roles",
        list=["id", "slug", "name", Column("level", display=_level), "permissions", "created_at"],
        form=[
            "slug", "name",
            Input("level", kind="number", min=0, max=1_000_000, help=(
                "A higher number ranks higher. Nobody creates or changes users and roles above their own level. "
                "The Administrator role is always the highest."
            )),
            "permissions",
        ],
        show=["id", "slug", "name", Column("level", display=_level), "permissions", "created_at", "updated_at"],
        search=["slug", "name"], saving=save_role, deleting=delete_role,
        locked=lambda row: refused if h and not h.can_manage_role(row["slug"], row["level"] or 0) else None,
    )
    check = _offers(page, h, own=False)
    return page


def permissions_page(backend: Backend, h: Hierarchy | None = None, pictures: bool = False) -> Resource:
    def save_permission(values: Row, row: Row | None) -> None:
        methods = [m.strip().upper() for m in (values.get("http_method") or "").split(",") if m.strip()]
        if any(m not in (*METHODS, "PATCH", "OPTIONS", "HEAD") for m in methods):
            raise Invalid({"http_method": f"Use {', '.join(METHODS)}, with commas between them."})
        values["http_method"] = ",".join(methods)
        if not methods and not values.get("http_path"):
            raise Invalid({"http_path": "Enter a path. Without one the permission would allow everything."})

    def delete_permission(row: Row) -> None:
        _unlink(backend.system("roles"), "permissions", row["id"])
        _unlink(backend.system("users"), "permissions", row["id"])

    def locked(row: Row) -> str | None:
        own = h is not None and h.restricts and h.may_give_permission(row["id"])
        return "You may not change a permission that you have yourself." if own else None

    return Resource(
        backend.system("permissions"), slug="auth/permissions", title="Permission",
        list=["id", "slug", "name", "http_method", Column("http_path", "HTTP path")],
        form=[
            "slug", "name",
            Input("http_method", "HTTP method", help="GET, POST, PUT or DELETE, with commas between them. Empty allows every method."),
            Input("http_path", "HTTP path", kind="textarea", help=(
                "One path per line, below the panel's address, such as /posts*. "
                "A line may start with its own methods: GET:/posts*"
            )),
        ],
        search=["slug", "name"], saving=save_permission, deleting=delete_permission, locked=locked,
    )


PLACED = {"auth/users": users_page, "auth/roles": roles_page, "auth/permissions": permissions_page}
"""The pages that depend on the place of the signed-in admin in the user hierarchy."""


def resources(backend: Backend, pictures: bool = False) -> dict[str, Resource]:
    menu = backend.system("menu")

    def save_menu(values: Row, row: Row | None) -> None:
        uri = values.get("uri") or ""
        if ":" in uri and not uri.startswith(("http://", "https://")):
            raise Invalid({"uri": "Use a path of the panel, or a URL that starts with http:// or https://."})

    def permissions_of(row: Row | None) -> list[tuple[Any, str]]:
        """The permissions by slug, with the item's own, which may be deleted."""
        found = {"": "None", **{one["slug"]: one["name"] for one in _all(backend.system("permissions"))}}
        own = row["permission"] if row else None
        return [*(found if not own else {**{own: own}, **found}).items()]

    pages = {
        **{slug: page(backend, None, pictures) for slug, page in PLACED.items()},
        "auth/menu": Resource(
            menu, slug="auth/menu", title="Menu", order="order",
            tree=Tree(title="title", branch=_branch, switch="is_visible", form=True),
            form=[
                Input("parent_id", "Parent", required=False),
                "title", Input("icon", kind="icon"),
                Input("uri", "URI", help="A path of the panel, such as posts, or a full URL."),
                Input("order", help="Items stand from the lowest number to the highest."),
                Input("roles", help="Everyone sees the item when none is chosen."),
                Input("permission", help="Only admins with this permission see the item."), Input("is_visible", "Show in the menu"),
            ],
            saving=save_menu,
        ),
        "auth/logs": Resource(
            backend.system("operation_log"), slug="auth/logs", title="Operation log", read_only=True,
            list=["id", "user_id", "method", "path", "ip", "created_at"],
            show=["id", "user_id", "method", "path", "ip", "input", "created_at"], search=["path", "ip"],
        ),
    }
    pages["auth/menu"].form.dynamic["permission"] = permissions_of
    return pages


def _two_factor(row: Row) -> Any:
    return Markup('<span class="badge bg-success">On</span>') if protected(row) else ""


def _level(row: Row) -> Any:
    return "Highest" if row["slug"] == ADMINISTRATOR else row["level"]


def _branch(row: Row) -> Markup:
    uri = Markup(' <span class="text-xs text-gray-500">{}</span>').format(row["uri"]) if row["uri"] else ""
    return Markup('<i class="{}" aria-hidden="true"></i> <strong>{}</strong>{}').format(row["icon"], row["title"], uri)


def setting(backend: Backend, saving: Callable[[Row, Row | None], Row], pictures: bool = False) -> Resource:
    return Resource(
        backend.system("users"), slug="auth/setting", list=["id"], saving=saving,
        form=[
            "name", *([_avatar()] if pictures else []),
            Input("password", "New password", kind="password", help="Leave it empty to keep the password."),
        ],
    )


def install(admin: Admin, username: str = "admin", password: str = "") -> list[str]:
    """Creates the tables and the first rows, and adds missing menu items. It can run again. Returns what it did."""
    backend, done = admin.backend, []
    backend.create_tables()
    with backend.transaction():
        permissions, roles, users = (backend.system(n) for n in ("permissions", "roles", "users"))
        if not permissions.count():
            for name, slug, method, path in PERMISSIONS:
                permissions.create({"name": name, "slug": slug, "http_method": method, "http_path": path})
            done.append(f"Created {len(PERMISSIONS)} permissions.")
        if not roles.count():
            everything = permissions.find("slug", "*")
            roles.create({"name": "Administrator", "slug": ADMINISTRATOR, "permissions": [everything["id"]] if everything else []})
            done.append("Created the Administrator role.")
        if not users.count():
            made = password or secrets.token_urlsafe(12)
            create_user(admin, username, made, administrator=True)
            shown = "with the password you gave" if password else f"with the password {made}"
            done.append(f"Created the user {username} {shown}.")
        done += update_menu(admin)
    return done


@dataclass(frozen=True)
class Item:
    """What the menu has for a page."""

    slug: str
    title: str
    icon: str
    permission: tuple[str, str, str] | None = None
    group: tuple[str, str] | None = None


def items_of(admin: Admin, slugs: Iterable[str] | None = None) -> list[Item]:
    """The menu items of the resources, pages and tools, or of those with these slugs."""
    found = [Item(one.slug, one.title, one.icon, admin.guards.get(one.slug)) for one in (*admin.resources.values(), *admin.pages.values())]
    found += [Item(one.slug, one.title, one.icon, one.permission, one.group) for one in admin.tools.values()]
    return found if slugs is None else [one for one in found if one.slug in slugs]


def missing_items(admin: Admin, items: Iterable[Item]) -> tuple[list[Item], set[str]]:
    """Those that the menu doesn't have, and the slugs of the permissions that don't exist."""
    permissions = {row["slug"] for row in _all(admin.backend.system("permissions"))}
    known = {(row["uri"] or "").strip("/") for row in _all(admin.backend.system("menu"))}
    items = [*items]
    return [one for one in items if one.slug not in known], {one.permission[1] for one in items if one.permission} - permissions


def add_items(admin: Admin, items: Iterable[Item]) -> list[str]:
    """Adds the menu items and permissions that are missing. Returns what it did."""
    menu, done = _Menu(admin), []
    for one in items:
        if one.permission:
            add_permission(admin, *one.permission, done)
        if one.slug not in menu.known:
            parent = menu.group(*one.group) if one.group else 0
            menu.add(one.title, one.icon, one.slug, parent, one.permission[1] if one.permission else None)
            done.append(f"Added {one.title} to the menu.")
    return done


class _Menu:
    """The menu while items are added at its end."""

    def __init__(self, admin: Admin) -> None:
        self.source = admin.backend.system("menu")
        self.rows = self.source.list(Query(sort="order", per_page=10_000, counted=False))[0]
        self.known = {(row["uri"] or "").strip("/") for row in self.rows}
        self.last = max((row["order"] for row in self.rows), default=0)
        self.groups = {row["title"]: row["id"] for row in self.rows if not row["parent_id"] and not row["uri"]}

    def add(self, title: str, icon: str, uri: str, parent: int = 0, permission: str | None = None) -> Any:
        self.last += 1
        return self.source.create({
            "parent_id": parent, "order": self.last, "title": title[:50], "icon": icon, "uri": uri, "permission": permission,
            "is_visible": True,
        })

    def group(self, title: str, icon: str) -> Any:
        if title not in self.groups:
            self.groups[title] = self.add(title, icon, "")
        return self.groups[title]


def update_menu(admin: Admin) -> list[str]:
    """Adds a menu item for each resource and page that has none, the panel's own pages included."""
    menu, done = _Menu(admin), []
    if not menu.rows:
        menu.add("Dashboard", "icon-chart-bar", "/")
        parent = menu.add("Admin", "icon-server", "")
        for title, icon, uri in MENU:
            menu.add(title, icon, uri, parent)
        done.append("Created the menu.")
    else:
        parent = next((row["parent_id"] for row in menu.rows if row["uri"] == "auth/users"), 0)
        for title, icon, uri in MENU:
            if uri not in menu.known:
                menu.add(title, icon, uri, parent)
                done.append(f"Added {title} to the menu.")
    return done + add_items(admin, items_of(admin))


def add_permission(admin: Admin, name: str, slug: str, paths: str, done: list[str], method: str = "") -> None:
    permissions = admin.backend.system("permissions")
    if not permissions.find("slug", slug):
        if permissions.find("name", name):
            name = slug
        permissions.create({"name": name, "slug": slug, "http_method": method, "http_path": paths})
        done.append(f"Added the permission {name}.")


def create_user(admin: Admin, username: str, password: str, administrator: bool = False) -> Any:
    users, roles = admin.backend.system("users"), admin.backend.system("roles")
    if users.find("username", username):
        raise ValueError(f"The user {username} already exists.")
    role = roles.find("slug", ADMINISTRATOR) if administrator else None
    return users.create({
        "username": username, "name": username, "password": hash_password(password), "roles": [role["id"]] if role else [],
        "parent_id": UserTree(admin.backend).root,
    })


def reset_password(admin: Admin, username: str, password: str) -> None:
    users = admin.backend.system("users")
    row = users.find("username", username)
    if row is None:
        raise ValueError(f"There is no user {username}.")
    users.update(row["id"], {"password": hash_password(password)})


def reset_two_factor(admin: Admin, username: str) -> None:
    """For someone who lost the phone and the recovery codes."""
    users = admin.backend.system("users")
    row = users.find("username", username)
    if row is None:
        raise ValueError(f"There is no user {username}.")
    users.update(row["id"], OFF)
