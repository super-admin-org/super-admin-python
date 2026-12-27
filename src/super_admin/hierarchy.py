"""The user hierarchy: a tree of the accounts. Permissions and rows flow up from an account to those above it, never down, and the
Administrator role never flows up. The levels of the roles rank the accounts."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from math import inf
from typing import TYPE_CHECKING, Any

from .http import Response, Stop
from .permissions import ADMINISTRATOR, Permission, User
from .source import Backend, Invalid, Query, Row

if TYPE_CHECKING:
    from .admin import Admin, Context
    from .settings import Settings

ROOT = 1
"""The account at the top, when it has no parent. Else the first one without a parent is."""
MAX_SHOWN = 500
"""The most accounts in the tree on the page Users."""
INVALID_PARENT = "This user can't be the parent: it doesn't exist or is below this user."


@dataclass(frozen=True)
class Switch:
    name: str
    label: str
    help: str
    column: str = ""
    """The account's own value, for a switch that has one."""

    @property
    def key(self) -> str:
        """Its name in the settings."""
        return "hierarchy." + self.name


SWITCHES = (
    Switch("enable", "User hierarchy", "Off: the panel ignores the tree, the role levels and the switches below."),
    Switch(
        "permissions", "Inherit permissions",
        "A parent also has the permissions of the users below. The Administrator role never flows up.", "inherit_permissions",
    ),
    Switch(
        "rows", "Inherit list rows", "A parent also sees the rows of the users below, on pages whose rows have an owner.", "inherit_rows",
    ),
    Switch(
        "users", "Limit users page", "Users who are not administrators manage only themselves and the users below them.", "limit_users",
    ),
)


class UserTree:
    """The place of every account."""

    def __init__(self, backend: Backend) -> None:
        rows = backend.system("users").values("id", "parent_id", "name")
        self.names: dict[Any, str] = {pk: name for pk, _, name in rows}
        self.parents: dict[Any, Any] = {pk: parent for pk, parent, _ in rows}
        self._children: dict[Any, list[Any]] = {}
        for pk, parent, _ in rows:
            self._children.setdefault(parent, []).append(pk)

    @property
    def root(self) -> Any:
        """The account at the top, or None."""
        if ROOT in self.parents and not self.parents[ROOT]:
            return ROOT
        return next((pk for pk, parent in self.parents.items() if not parent), None)

    def below(self, pk: Any) -> list[Any]:
        """The accounts below this one, at any depth."""
        found, queue = {pk: None}, [*self._children.get(pk, ())]
        for one in queue:
            if one not in found:
                found[one] = None
                queue += self._children.get(one, ())
        return [*found][1:]

    def fits(self, pk: Any) -> bool:
        """Whether the account's parent exists and isn't below it."""
        parent = self.parents.get(pk)
        return parent is None or (parent in self.parents and parent != pk and parent not in self.below(pk))

    def shown(self) -> list[Row]:
        """The accounts in the order of the tree. One whose parent is missing stands at the top."""
        rows: dict[Any, Row] = {}

        def walk(pk: Any, depth: int) -> None:
            if pk not in rows:
                rows[pk] = {"id": pk, "name": self.names[pk], "depth": depth, "indent": depth * 1.25}
                for child in self._children.get(pk, ()):
                    walk(child, depth + 1)

        for pk, parent in self.parents.items():
            if parent not in self.parents:
                walk(pk, 0)
        for pk in self.parents:  # Those of a circle.
            walk(pk, 0)
        return [*rows.values()]


class Hierarchy:
    """What the signed-in admin may do with accounts, roles, permissions and rows that have an owner."""

    def __init__(self, backend: Backend, settings: Settings, actor: User, account: Row) -> None:
        self.backend, self.settings, self.actor, self.account = backend, settings, actor, account
        self.enabled = settings["hierarchy.enable"] == "1"
        self.restricts = self.enabled and not actor.is_administrator
        """Whether the ranks and the tree limit this admin: everyone but administrators."""

    @cached_property
    def tree(self) -> UserTree:
        return UserTree(self.backend)

    def allows(self, name: str, row: Row) -> bool:
        """Whether a switch is on for the account of the row: its own value, or that of the panel."""
        own = next(row[one.column] for one in SWITCHES if one.name == name)
        return self.enabled and (self.settings["hierarchy." + name] == "1" if own is None else bool(own))

    # What flows up

    def inherited(self, pk: Any) -> tuple[dict[Any, list[str]], set[Any]]:
        """The IDs of the permissions of the accounts below, each with the names of those accounts, and the IDs of their roles."""
        below, users, roles = self.tree.below(pk), self.backend.system("users"), self.backend.system("roles")
        if not below:
            return {}, set()
        administrator = roles.find("slug", ADMINISTRATOR)
        skipped = administrator["id"] if administrator else None
        held = {one: [role for role in ids if role != skipped] for one, ids in users.related("roles", below).items()}
        flowing = {role for ids in held.values() for role in ids}
        of_role = roles.related("permissions", flowing) if flowing else {}
        own, found = users.related("permissions", below), {}
        for one in below:
            for permission in dict.fromkeys([*own.get(one, ()), *(p for role in held.get(one, ()) for p in of_role.get(role, ()))]):
                found.setdefault(permission, []).append(self.tree.names[one])
        return found, flowing

    def inherit(self) -> None:
        """Gives the signed-in admin what flows up from the accounts below."""
        if not self.restricts or not self.allows("permissions", self.account):
            return
        found, self.actor.inherited_roles = self.inherited(self.actor.id)
        missing = found.keys() - self.actor.permission_ids
        if missing:
            self.actor.permissions += permissions_of(self.backend, missing)
            self.actor.permission_ids |= missing

    @cached_property
    def owners(self) -> list[Any] | None:
        """The accounts whose rows the admin reaches, or None for every row."""
        if not self.restricts:
            return None
        return [self.actor.id, *(self.tree.below(self.actor.id) if self.allows("rows", self.account) else ())]

    def people(self) -> list[tuple[Any, str]]:
        """The choices for the owner of a row."""
        return by_name((pk, self.tree.names[pk]) for pk in (self.tree.parents if self.owners is None else self.owners))

    # The ranks

    @cached_property
    def _levels(self) -> dict[Any, float]:
        users, roles = self.backend.system("users"), self.backend.system("roles")
        rows, _ = roles.list(Query(per_page=10_000, counted=False))
        level = {row["id"]: inf if row["slug"] == ADMINISTRATOR else row["level"] or 0 for row in rows}
        held = users.related("roles", self.tree.parents)
        return {pk: max((level.get(one, 0) for one in ids), default=0) for pk, ids in held.items()}

    def manageable(self) -> list[Any] | None:
        """The accounts that the admin sees on the page Users, or None for all."""
        if not self.restricts or not self.allows("users", self.account):
            return None
        return [self.actor.id, *self.tree.below(self.actor.id)]

    def can_manage(self, pk: Any) -> bool:
        if not self.restricts or pk == self.actor.id:
            return True
        ids, level = self.manageable(), self._levels.get(pk, 0)
        return level < inf and level <= self.actor.level and (ids is None or pk in ids)

    def can_manage_role(self, slug: str, level: int) -> bool:
        """A role below the admin's level."""
        return not self.restricts or (slug != ADMINISTRATOR and level < self.actor.level)

    def may_give_role(self, row: Row) -> bool:
        """A role below the admin's level, or one of their own."""
        return self.can_manage_role(row["slug"], row["level"] or 0) or row["id"] in self.actor.role_ids

    def may_give_permission(self, pk: Any) -> bool:
        """One that the admin has."""
        return not self.restricts or pk in self.actor.permission_ids

    # The place of an account

    def can_move(self, pk: Any) -> bool:
        """Those who aren't administrators move only the accounts below them, because a parent gains the permissions of its children."""
        return pk is None or (pk != self.tree.root and (not self.restricts or pk in self.tree.below(self.actor.id)))

    def possible_parents(self, row: Row | None) -> list[tuple[Any, str]]:
        tree, pk = self.tree, row["id"] if row else None
        if row and not self.can_move(pk):
            parent = row["parent_id"]
            return [(parent or "", tree.names.get(parent, "None (at the top)"))]
        ids = [self.actor.id, *tree.below(self.actor.id)] if self.restricts else [*tree.parents]
        hidden = {pk, *tree.below(pk)} if row else set()
        return by_name((one, tree.names[one]) for one in ids if one not in hidden)

    def usual_parent(self) -> Any:
        """The parent of a new account."""
        return self.actor.id if self.restricts else self.tree.root


def permissions_of(backend: Backend, ids: Iterable[Any]) -> list[Permission]:
    rows, _ = backend.system("permissions").list(Query(filters=(("id", sorted(ids)),), per_page=10_000, counted=False))
    return [Permission(p["slug"], p["http_method"] or "", p["http_path"] or "") for p in rows]


def by_name(pairs: Iterable[tuple[Any, str]]) -> list[tuple[Any, str]]:
    return sorted(pairs, key=lambda pair: pair[1].lower())


def keep_links(chosen: list[Any], current: list[Any], may_give: Callable[[Any], bool], name: str, refused: str) -> list[Any]:
    """The links to save: the chosen ones, and those that are there and that the admin may not take away."""
    if any(one not in current and not may_give(one) for one in chosen):
        raise Invalid({name: refused})
    return [*dict.fromkeys([*chosen, *(one for one in current if not may_give(one))])]


def move_up(backend: Backend, row: Row) -> None:
    """Puts the accounts below one that is about to be deleted one level up."""
    users, tree = backend.system("users"), UserTree(backend)
    parent = row["parent_id"] or (tree.root if tree.root != row["id"] else None)
    for pk, above in tree.parents.items():
        if above == row["id"]:
            users.update(pk, {"parent_id": None if parent == pk else parent})


# The settings above the list of users


def panel(ctx: Context) -> Row | None:
    """What the template shows administrators above the list of users."""
    if ctx.user is None or not ctx.user.is_administrator:
        return None
    tree = ctx.hierarchy.tree
    large = len(tree.parents) > MAX_SHOWN
    return {
        "action": ctx.request.url("/auth/users/hierarchy"), "users": ctx.request.url("/auth/users"), "large": large,
        "switches": [{"name": s.name, "label": s.label, "help": s.help, "on": ctx.settings[s.key] == "1"} for s in SWITCHES],
        "tree": [] if large else tree.shown(),
    }


def save(admin: Admin, ctx: Context) -> Response:
    if ctx.user is None or not ctx.user.is_administrator:
        raise Stop(403, "Permission denied", "Only administrators change these settings.")
    values = {one.key: ctx.request.value(one.name) for one in SWITCHES}
    if any(value not in ("0", "1") for value in values.values()):
        ctx.session.problem = "Choose On or Off for each setting."
    else:
        with admin.backend.transaction():
            for key, value in values.items():
                ctx.settings.save(key, value)
        ctx.session.notice = "Hierarchy settings saved."
    ctx.dirty = True
    return Response.redirect(ctx.request.url("/auth/users"))
