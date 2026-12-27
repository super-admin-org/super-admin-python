"""The pages of two-factor login, Panel settings and Templates."""

from __future__ import annotations

import json
import time
from hmac import compare_digest
from typing import TYPE_CHECKING

from . import manuals, twofactor
from .http import Response, Stop
from .qrcode import svg
from .security import Session, verify_password
from .settings import CHOICES
from .source import Invalid, Query, Row

if TYPE_CHECKING:
    from .admin import Admin, Context

PENDING_SECONDS = 5 * 60
EXPIRED = "Your login expired. Sign in again."
WRONG_CODE = "The code is not valid. Check that the time on your phone is right and try again."
OFF = {"two_factor_secret": None, "two_factor_recovery_codes": None, "two_factor_confirmed_at": None, "two_factor_step": None}
"""The values that turn two-factor login off."""


def protected(row: Row) -> bool:
    """Whether the account finished setting up two-factor login."""
    return bool(row["two_factor_secret"]) and row["two_factor_confirmed_at"] is not None


def codes_left(row: Row) -> list[str]:
    return json.loads(row["two_factor_recovery_codes"] or "[]")


# The second step of a login


def pend(admin: Admin, ctx: Context, row: Row, remember: bool) -> Response:
    """Waits for the code of an account whose password was right."""
    ctx.session = Session(pending=str(row["id"]), mark=admin.mark(row), remember=remember, until=int(time.time()) + PENDING_SECONDS)
    ctx.dirty = True
    return Response.redirect(ctx.request.url("/auth/two-factor/challenge"))


def _waiting(admin: Admin, ctx: Context) -> Row | None:
    """The account that the session's login waits for. A new password ends the login, as it ends sessions."""
    session = ctx.session
    if not session.pending or time.time() >= session.until:
        return None
    row = admin.backend.system("users").get(session.pending)
    return row if row and protected(row) and compare_digest(admin.mark(row), session.mark) else None


def challenge(admin: Admin, ctx: Context) -> Response:
    request = ctx.request
    if ctx.user is not None:
        return Response.redirect(request.url())
    row = _waiting(admin, ctx)
    if row is None:
        problem = EXPIRED if ctx.session.pending or request.method == "POST" else ""
        return _to_login(ctx, problem)
    errors, status = {}, 200
    if request.method == "POST":
        key, code = str(row["id"]), request.value("code").strip()
        recovery = "" if code else request.value("recovery_code").strip().lower()
        if admin.code_throttle.blocked(key):
            minutes = -(-admin.code_throttle.wait(key) // 60)
            return _to_login(ctx, f"Too many wrong codes. Try again in {max(minutes, 1)} minutes.")
        admin.code_throttle.fail(key)
        if _use_recovery_code(admin, row, recovery) if recovery else _check_code(admin, row, code):
            admin.code_throttle.clear(key)
            left = f"You signed in with a recovery code. {len(codes_left(row))} left: create new ones under Two-factor login."
            ctx.session = Session(user=key, mark=ctx.session.mark, remember=ctx.session.remember, notice=left if recovery else "")
            ctx.dirty = True
            return Response.redirect(request.url())
        errors, status = {"recovery_code": "The recovery code is not valid."} if recovery else {"code": WRONG_CODE}, 422
    page = {
        "title": "Two-factor login", "account": row["username"], "action": request.url("/auth/two-factor/challenge"),
        "login": request.url("/auth/login"), "error": errors.get("code", ""), "recovery_error": errors.get("recovery_code", ""),
    }
    return admin.render(ctx, "two-factor-challenge.html", page, status, manual="auth/two-factor/challenge")


def _to_login(ctx: Context, problem: str) -> Response:
    ctx.session, ctx.dirty = Session(problem=problem), True
    return Response.redirect(ctx.request.url("/auth/login"))


def _check_code(admin: Admin, row: Row, code: str) -> bool:
    """Each code works once, so that someone who saw it can't use it again."""
    secret = admin.signer.decrypt(row["two_factor_secret"] or "")
    step, last = twofactor.match(secret, code) if secret else None, row["two_factor_step"]
    if step is None or (last is not None and step <= last):
        return False
    return admin.backend.system("users").swap(row["id"], "two_factor_step", last, step)


def _use_recovery_code(admin: Admin, row: Row, code: str) -> bool:
    """Checks a recovery code and removes it."""
    stored, digest = codes_left(row), admin.signer.digest(code)
    left = json.dumps([one for one in stored if not compare_digest(one, digest)])
    if len(json.loads(left)) == len(stored):
        return False
    if not admin.backend.system("users").swap(row["id"], "two_factor_recovery_codes", row["two_factor_recovery_codes"], left):
        return False
    row["two_factor_recovery_codes"] = left
    return True


# The admin's own two-factor login


def two_factor(admin: Admin, ctx: Context) -> Response:
    """Every admin may open it, whatever their permissions: the panel can require it."""
    path, method, row, mode = ctx.request.path, ctx.request.method, ctx.account, ctx.settings["two_factor"]
    if path == "/auth/two-factor/recovery-codes" and method == "POST":
        if not protected(row):
            return Response.redirect(ctx.request.url("/auth/two-factor"))
        if problem := _wrong_password(admin, ctx):
            return _own_page(admin, ctx, {"password": problem})
        return _with_new_codes(admin, ctx, {}, "New recovery codes created. The old ones no longer work.")
    if path != "/auth/two-factor":
        raise Stop(404, "Page not found", "The panel has no page with this address.")
    if method == "GET":
        return _own_page(admin, ctx)
    if method == "DELETE":
        if not protected(row):
            return _change(admin, ctx, OFF, "Setup canceled.")
        if mode == "required":
            return _own_page(admin, ctx, {"form": "This panel requires two-factor login, so it can't be turned off."})
        if problem := _wrong_password(admin, ctx):
            return _own_page(admin, ctx, {"password": problem})
        return _change(admin, ctx, OFF, "Two-factor login is off.")
    if mode == "off":
        return _own_page(admin, ctx, {"form": "Two-factor login is off for this panel."})
    if protected(row):
        return Response.redirect(ctx.request.url("/auth/two-factor"))
    if method == "POST":
        return _change(admin, ctx, {**OFF, "two_factor_secret": admin.signer.encrypt(twofactor.new_secret())}, "")
    if not row["two_factor_secret"]:
        return Response.redirect(ctx.request.url("/auth/two-factor"))
    if not _check_code(admin, row, ctx.request.value("code")):
        return _own_page(admin, ctx, {"code": WRONG_CODE})
    return _with_new_codes(admin, ctx, {"two_factor_confirmed_at": admin.backend.now()}, "Two-factor login is on.")


def _save(admin: Admin, ctx: Context, values: Row) -> None:
    """The account's other sessions end when two-factor login goes on or off. This one stays."""
    admin.backend.system("users").update(ctx.account["id"], values)
    ctx.account.update(values)
    ctx.session.mark, ctx.dirty = admin.mark(ctx.account), True


def _change(admin: Admin, ctx: Context, values: Row, notice: str) -> Response:
    _save(admin, ctx, values)
    ctx.session.notice = notice
    return Response.redirect(ctx.request.url("/auth/two-factor"))


def _with_new_codes(admin: Admin, ctx: Context, values: Row, notice: str) -> Response:
    """Shows the codes in the answer itself: the session cookie is not encrypted, so they can't wait there."""
    codes = twofactor.new_recovery_codes()
    _save(admin, ctx, {**values, "two_factor_recovery_codes": json.dumps([admin.signer.digest(code) for code in codes])})
    ctx.notice = notice
    return _own_page(admin, ctx, codes=codes)


def _wrong_password(admin: Admin, ctx: Context) -> str:
    key = str(ctx.account["id"])
    if admin.confirm_throttle.blocked(key):
        return "Too many attempts. Try again in a minute."
    admin.confirm_throttle.fail(key)
    if not verify_password(ctx.request.value("password"), ctx.account["password"]):
        return "The password is incorrect."
    admin.confirm_throttle.clear(key)
    return ""


def _own_page(admin: Admin, ctx: Context, errors: dict[str, str] | None = None, codes: list[str] | None = None) -> Response:
    row, mode, errors = ctx.account, ctx.settings["two_factor"], errors or {}
    enabled, secret = protected(row), ""
    if not enabled and mode != "off" and row["two_factor_secret"]:
        secret = admin.signer.decrypt(row["two_factor_secret"])
    issuer = admin.two_factor_issuer or ctx.settings["title"]
    address = ctx.request.url("/auth/two-factor")
    return admin.render(ctx, "two-factor.html", {
        "title": "Two-factor login", "mode": mode, "enabled": enabled, "action": address, "renew": address + "/recovery-codes",
        "secret": " ".join(secret[i : i + 4] for i in range(0, len(secret), 4)),
        "qr": svg(twofactor.setup_link(issuer, row["username"], secret)) if secret else "",
        "codes": codes or [], "left": len(codes_left(row)), "error": errors.get("form", ""),
        "code_error": errors.get("code", ""), "password_error": errors.get("password", ""),
    }, 422 if errors else 200, manual="auth/two-factor")


# The settings of the whole panel


def panel_settings(admin: Admin, ctx: Context) -> Response:
    settings, users = ctx.settings, admin.backend.system("users")
    form = settings.form((page, one["title"]) for page, one in manuals.collect(admin).items())
    errors: dict[str, str] = {}
    if ctx.request.method == "PUT":
        try:
            values = form.read(ctx.request.form, {}, None)
            with admin.backend.transaction():
                for name in ("title", *CHOICES):
                    settings.save(name, values[name] or "")
                settings.save("manual_hidden", ",".join(values["manual_hidden"]))
            ctx.session.notice, ctx.dirty = "Panel settings saved.", True
            return Response.redirect(ctx.request.url("/auth/panel"))
        except Invalid as invalid:
            errors = invalid.errors
    using = users.list(Query(filters=(("two_factor_confirmed_at", "!=", None),), per_page=1))[1]
    return admin.render(ctx, "form.html", {
        "title": "Panel settings", "action": ctx.request.url("/auth/panel"), "method": "PUT", "back": "", "after": [], "following": [],
        "nodes": form.view(settings.row(), ctx.request.form if errors else None, errors, str), "error": errors.get("_form", ""),
        "note": f"{using} of {users.count()} admins use two-factor login.",
    }, 422 if errors else 200, manual="auth/panel")


def templates(admin: Admin, ctx: Context) -> Response:
    settings, address, error = ctx.settings, ctx.request.url("/auth/templates"), ""
    if ctx.request.method != "GET":
        name = "" if ctx.request.method == "DELETE" else ctx.request.value("template")
        if name and name not in admin.looks or not name and ctx.request.method == "PUT":
            error = "This template isn't installed."
        else:
            settings.save("template", name)
            chosen = admin.looks[name or settings.defaults["template"]]
            ctx.session.notice, ctx.dirty = f"Template {'switched' if name else 'reset'} to {chosen.label}.", True
            return Response.redirect(address)
    active = admin.look(ctx)
    return admin.render(ctx, "templates.html", {
        "title": "Templates", "error": error, "action": address, "stored": settings.stored.get("template") in admin.looks,
        "change": ctx.may("PUT", "/auth/templates"), "reset": ctx.may("DELETE", "/auth/templates"),
        "templates": [
            {
                "name": one.name, "label": one.label, "description": one.description, "framework": one.framework, "swatches": one.swatches,
                "active": one is active, "default": one.name == settings.defaults["template"],
            }
            for one in admin.looks.values()
        ],
    }, 422 if error else 200, manual="auth/templates")
