"""The page Extensions: what the application added with ``admin.extend``, and a button that adds its menu items and permissions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import system
from .http import Response
from .tools import missing

if TYPE_CHECKING:
    from .admin import Admin, Context


def page(admin: Admin, ctx: Context, rest: list[str]) -> Response:
    address, method = "/auth/extensions", ctx.request.method
    if rest:
        found = next((one for one in admin.extensions if rest == [one.name]), None)
        if found is None or method != "POST":
            raise missing()
        with admin.backend.transaction():
            system.add_items(admin, system.items_of(admin, found.slugs))
        ctx.session.notice, ctx.dirty = f"Imported {found.title}. Give its permission to the roles that use it.", True
        return Response.redirect(ctx.request.url(address))
    if method != "GET":
        raise missing()
    shown = []
    for one in admin.extensions:
        items = system.items_of(admin, one.slugs)
        absent, permissions = system.missing_items(admin, items)
        shown.append({
            "title": one.title, "description": one.description, "menu": len(items),
            "permissions": len({item.permission[1] for item in items if item.permission}), "missing": len(absent) + len(permissions),
            "url": next(filter(None, (ctx.link("GET", "/" + item.slug) for item in items)), ""),
            "action": ctx.link("POST", f"{address}/{one.name}"),
        })
    return admin.render(ctx, "extensions.html", {"title": "Extensions", "extensions": shown}, manual="auth/extensions")
