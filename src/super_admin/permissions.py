"""Matches requests with permission rows, with the same rules as the PHP edition."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

ADMINISTRATOR = "administrator"


def path_matches(pattern: str, path: str) -> bool:
    """``*`` stands for any text, slashes included."""
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), path, re.DOTALL) is not None


@dataclass(frozen=True)
class Permission:
    slug: str
    http_method: str = ""
    http_path: str = ""

    def allows(self, method: str, path: str) -> bool:
        """``path`` is below the panel's mount point. A row with no method and no path allows everything."""
        if not self.http_method and not self.http_path:
            return True
        # The PHP edition puts the prefix before the rule, so a rule must start with a slash (or "*").
        wanted = "admin/" + path.strip("/")
        for line in self.http_path.replace("\r\n", "\n").split("\n"):
            methods, rule = self.http_method, line
            if ":" in line:
                methods, rule = line.split(":")[:2]
            allowed = [m.upper() for m in methods.split(",") if m]
            if (not allowed or method in allowed) and path_matches(("admin" + rule).strip("/"), wanted.strip("/")):
                return True
        return False


@dataclass
class User:
    """The signed-in admin."""

    id: Any
    username: str
    name: str
    password: str
    role_ids: list[Any] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)
    """Role slugs."""
    permissions: list[Permission] = field(default_factory=list)
    """Those of the account, of its roles, and of the accounts below it in the user hierarchy."""
    permission_ids: set[Any] = field(default_factory=set)
    level: float = 0
    """The highest level of the roles."""
    inherited_roles: set[Any] = field(default_factory=set)
    """The IDs of the roles of the accounts below, for the menu."""

    @property
    def is_administrator(self) -> bool:
        return ADMINISTRATOR in self.roles

    def can(self, slug: str) -> bool:
        return self.is_administrator or any(p.slug == slug for p in self.permissions)

    def may_open(self, method: str, path: str) -> bool:
        return any(p.allows(method, path) for p in self.permissions)
