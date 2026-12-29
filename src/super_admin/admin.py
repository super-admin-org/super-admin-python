"""The panel: it turns a Request into a Response, whatever framework serves it."""

from __future__ import annotations

import json
import logging
import mimetypes
import pkgutil
import platform
import posixpath
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from functools import cached_property
from hmac import compare_digest
from importlib import import_module, resources
from math import inf
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urlencode, urlsplit

from markupsafe import Markup

from . import account, export, extensions, hierarchy, history, looks, manuals, related, security, system, widgets
from .files import IMAGES, Storage, is_link
from .formpages import FormPage, Step, StepsPage
from .hierarchy import Hierarchy
from .http import MAX_BODY, Request, Response, Stop, parse_pairs, plain_names
from .lists import Action, Listing, Redirect, page_links, whole
from .permissions import ADMINISTRATOR, User
from .resource import SLUG, Column, Resource
from .security import REMEMBER_SECONDS, SESSION_COOKIE, Session, Signer, Throttle, hash_password, verify_password
from .sensitive import MASK, Mask, hidden_in
from .settings import Settings, check
from .source import Backend, Invalid, Query, Row, Source, recording
from .tools import Extension, Installed, Tool, installed, missing
from .tree import MAX_ROWS
from .version import __version__

if TYPE_CHECKING:
    from .scheduling import Scheduling

MAX_SELECTED = 1000
_RESERVED = {"auth", "_assets", "_files"}
_AFTER = (("list", "List"), ("view", "View"), ("edit", "Continue editing"), ("create", "Create another"))


class Context:
    """One request with its session and its signed-in admin."""

    def __init__(self, request: Request, session: Session, admin: Admin) -> None:
        self.request, self.session, self._admin = request, session, admin
        self.user: User | None = None
        self.account: Row = {}
        """The row of the signed-in admin."""
        self.recorder: history.Recorder | None = None
        self.dirty = False
        self.notice, self.problem = session.notice, session.problem
        if self.notice or self.problem:
            session.notice = session.problem = ""
            self.dirty = True

    @cached_property
    def settings(self) -> Settings:
        """Read once for each request."""
        return Settings(self._admin.backend, self._admin.defaults)

    @cached_property
    def hierarchy(self) -> Hierarchy:
        """What the signed-in admin's place in the user hierarchy allows."""
        assert self.user is not None
        return Hierarchy(self._admin.backend, self.settings, self.user, self.account)

    def may(self, method: str, path: str) -> bool:
        return self.user is not None and self.user.may_open(method, path)

    def link(self, method: str, path: str) -> str:
        """The URL of the page, or nothing when the admin may not open it."""
        return self.request.url(path) if self.may(method, path) else ""

    def create_link(self, resource: Resource) -> str:
        path = "/" + resource.slug
        return self.link("GET", path + "/create") if resource.can_create and self.may("POST", path) else ""

    def edit_link(self, resource: Resource, one: str) -> str:
        return self.link("GET", one + "/edit") if not resource.read_only and self.may("PUT", one) else ""


class Visit:
    """What the function of a page, the dashboard or the top bar gets: who opened it, and with what query."""

    def __init__(self, ctx: Context) -> None:
        assert ctx.user is not None
        self._ctx = ctx
        self.user = ctx.user
        self.query: dict[str, list[str]] = ctx.request.query

    def arg(self, name: str, default: str = "") -> str:
        """The last query value with this name."""
        return self._ctx.request.arg(name, default)

    def url(self, path: str = "/") -> str:
        """The URL of a page of the panel, such as ``/products``."""
        return self._ctx.request.url("/" + path.lstrip("/"))

    def source(self, slug: str) -> Source:
        """The rows of a resource that the admin reaches: all, unless they have an owner."""
        return self._ctx._admin.reached(self._ctx, self._ctx._admin.resources[slug]).source

    def may(self, method: str, path: str) -> bool:
        """Whether the admin's permissions allow a request to this path of the panel."""
        return self._ctx.may(method, "/" + path.strip("/"))


Content = Callable[[Visit], Any]
"""Returns a widget, a list of widgets, text, or HTML as ``markupsafe.Markup``."""


@dataclass(frozen=True)
class Page:
    """A page of your own."""

    slug: str
    title: str
    icon: str
    content: Content

    def open(self, admin: Admin, ctx: Context) -> Response:
        if ctx.request.method != "GET":
            raise missing()
        return admin._own(ctx, self.title, self.content)


class Admin:
    def __init__(
        self, backend: Backend, *, secret: str, title: str = "Super Admin", secure_cookie: bool | None = None,
        storage: Storage | None = None, max_body: int = MAX_BODY, template: str = looks.BASE, two_factor: str = "optional",
        two_factor_issuer: str = "", operation_log: str = "changes", manual: str = "show", manual_language: str = "english",
        manual_super_admin: str = "show", manual_project: str = "hide", hierarchy: bool = True, inherit_permissions: bool = True,
        inherit_rows: bool = True, limit_users: bool = True, history: bool = True, trash: Storage | None = None,
        sensitive: Iterable[str] = (),
    ) -> None:
        """``secret`` signs the session cookie: a random text of at least 32 characters that stays the same.
        ``secure_cookie`` is set from the request's scheme when it is None; pass True behind a proxy that ends HTTPS.
        ``storage`` keeps uploaded files, such as ``LocalStorage("uploads")``. ``max_body`` is the largest request in bytes.

        The other options and ``title`` are defaults, which an admin can change on the pages Panel settings and Templates:
        ``template`` is the look of the panel; ``two_factor`` is off, optional or required; ``operation_log`` keeps all requests, the
        changes, or is off; ``manual`` and the two for the panel's own pages and for yours are show or hide; ``manual_language`` is
        english, bangla or both. ``two_factor_issuer`` is the panel's name in authenticator apps, by default its title.

        ``hierarchy`` and the three after it are the defaults of the Hierarchy settings on the page Users: whether an admin also has
        the permissions and reaches the rows of the users below, and whether the page Users shows only those.

        ``history`` keeps the old and new values of what admins change, so that they can be put back. ``trash`` keeps the uploads they
        delete, for the same reason. By default, that is a folder in ``storage`` when its files have no public address; else pass a
        private one, or deleted files are gone. ``sensitive`` are words that make a field secret in the operation log and the history,
        besides password, secret, token and the like."""
        self.backend = backend
        self.defaults = check({
            "title": title, "template": template, "two_factor": two_factor, "operation_log": operation_log, "manual": manual,
            "manual_language": manual_language, "manual_super_admin": manual_super_admin, "manual_project": manual_project,
        })
        for name, on in (("enable", hierarchy), ("permissions", inherit_permissions), ("rows", inherit_rows), ("users", limit_users)):
            self.defaults["hierarchy." + name] = "1" if on else "0"
        self.keeps_history, self._trash, self.mask_secrets = history, trash, Mask(sensitive)
        self.more_tracked: list[Source] = []
        self.two_factor_issuer = two_factor_issuer
        self.secure_cookie = secure_cookie
        self.storage, self.max_body = storage, max_body
        self.signer = Signer(secret)
        self.throttle, self.code_throttle, self.confirm_throttle = Throttle(), Throttle(5, 15 * 60), Throttle()
        self.resources: dict[str, Resource] = {}
        self.pages: dict[str, Page | FormPage | StepsPage] = {}
        self.tools: dict[str, Tool] = {}
        self.guards: dict[str, tuple[str, str, str]] = {}
        """The permissions of the resources and pages that extensions added, by slug."""
        self.extensions: list[Installed] = []
        self.scheduling: Scheduling | None = None
        self.loaded: list[str] = []
        self._home: Content | None = None
        self._navbar: dict[str, Content] = {}
        self.manuals: dict[str, manuals.Manual] = {}
        self.looks: dict[str, looks.Look] = {}
        self._add_look(looks.BASE, None)
        for folder in sorted(looks.BUILT_IN.iterdir()):
            self._add_look(folder.name, folder)
        self._system: dict[str, Resource] | None = None

    def resource(self, model: Any, **options: Any) -> Resource:
        """Adds the pages of a model. The options are those of Resource."""
        return self.add(Resource(self.backend.source(model), **options))

    def add(self, resource: Resource) -> Resource:
        """Adds the pages of a Resource that is made already, as an extension does."""
        self._free(resource.slug)
        if resource.form.uploads and self.storage is None:
            raise ValueError(f"Super Admin: {resource.slug} has file fields, so Admin needs a storage=.")
        self.resources[resource.slug] = resource
        return resource

    def track(self, *models: Any) -> None:
        """Keeps the changes of models without a resource in the change history, when an action changes them with
        ``admin.backend.source(Model)``."""
        self.more_tracked += [self.backend.source(model) for model in models]

    @cached_property
    def trash(self) -> Storage | None:
        """Where deleted uploads are kept."""
        private = self.storage is not None and not self.storage.url(history.TRASH + "file")
        return self._trash or (self.storage if private else None)

    def _free(self, slug: str) -> None:
        if slug.split("/")[0] in _RESERVED:
            raise ValueError(f"Super Admin: the panel uses the path {slug!r} itself.")
        if slug in self.resources or slug in self.pages or slug in self.tools:
            raise ValueError(f"Super Admin: the slug {slug!r} is taken.")

    def page(self, slug: str, title: str, content: Content | None = None, *, icon: str = "icon-file-alt") -> Any:
        """Adds a page of your own, which shows what ``content`` returns. Without ``content``, it decorates the function."""
        def add(content: Content) -> Content:
            self._add_page(Page(slug, title, icon, content))
            return content

        return add if content is None else add(content)

    def _add_page(self, page: Page | FormPage | StepsPage) -> None:
        if not SLUG.fullmatch(page.slug):
            raise ValueError(f"Super Admin: {page.slug!r} can't be a slug.")
        self._free(page.slug)
        self.pages[page.slug] = page

    def form(
        self, slug: str, title: str, items: Iterable[Any], handle: Callable[[Visit, Row], str | Redirect | None] | None = None, *,
        icon: str = "icon-edit", fill: Callable[[Visit], Row] | None = None, description: str = "", submit: str = "Save", confirm: str = "",
    ) -> Any:
        """Adds a page with a form that isn't a resource's. ``items`` are inputs with a kind, and any layout. ``handle`` gets the
        Visit and the values, in a transaction. It returns the message the admin sees, or a Redirect, and raises Invalid to refuse.
        ``fill`` returns what the form starts with. ``confirm`` is a question to answer first. Without ``handle``, it decorates the
        function. Opening the page takes a permission for GET, and sending the form one for POST."""
        def add(handle: Callable[[Visit, Row], str | Redirect | None]) -> Any:
            page = FormPage(slug, title, icon, [*items], handle, fill, description, submit, confirm)
            if page.inputs.uploads and self.storage is None:
                raise ValueError(f"Super Admin: {slug} has file fields, so Admin needs a storage=.")
            self._add_page(page)
            return handle

        return add if handle is None else add(handle)

    def steps(
        self, slug: str, title: str, steps: Iterable[Step], done: Callable[[Visit, Row], str | Redirect | None] | None = None, *,
        icon: str = "icon-list-ol", description: str = "", submit: str = "Finish",
    ) -> Any:
        """Adds a page with a form in steps. ``done`` gets the Visit and the values of every step by its key, once all of them are
        right, and returns what the function of ``form`` does. Until then nothing is stored: the page carries what was filled in,
        encrypted. Without ``done``, it decorates the function."""
        def add(done: Callable[[Visit, Row], str | Redirect | None]) -> Any:
            self._add_page(StepsPage(slug, title, icon, [*steps], done, description, submit))
            return done

        return add if done is None else add(done)

    def extend(self, *new: Extension) -> None:
        """Adds extensions: ``Helpers()``, ``LogViewer("logs")``, ``Scheduling()``, or one of your own with a method ``register(admin)``.
        The command ``menu`` then adds their pages to the menu, and their permissions."""
        for one in new:
            self.extensions.append(installed(self, one))

    def guard(self, slug: str, permission: tuple[str, str, str]) -> None:
        """Gives a resource or page of an extension a permission: its name, slug and paths. The menu item then asks for it."""
        if slug not in self.resources and slug not in self.pages:
            raise ValueError(f"Super Admin: there is no resource or page {slug!r} to guard.")
        self.guards[slug] = permission

    def tool(self, tool: Tool) -> None:
        """Adds a page of an extension."""
        self._free(tool.slug)
        self.tools[tool.slug] = tool

    def load(self, package: str) -> None:
        """Imports each module of a package, such as ``shop.resources``, and calls its function ``register(admin)``. The scaffold and
        the command ``make`` write such modules."""
        folder = getattr(import_module(package), "__path__", None)
        if folder is None:
            raise ValueError(f"Super Admin: {package} is a module, and not a package with modules.")
        for name in sorted(one.name for one in pkgutil.iter_modules(folder)):
            if register := getattr(import_module(f"{package}.{name}"), "register", None):
                register(self)
        self.loaded.append(package)

    def dashboard(self, content: Content) -> Content:
        """Shows what ``content`` returns on the dashboard, in place of the number of rows of each resource. A decorator too."""
        self._home = content
        return content

    def navbar(self, *, left: Content | None = None, right: Content | None = None) -> None:
        """Shows widgets in the top bar of every page. One that fails is left out and logged."""
        self._navbar = {side: content for side, content in (("left", left), ("right", right)) if content}

    def template(self, name: str, folder: str | Path) -> None:
        """Adds a look that admins can choose on the page Templates. ``folder`` has a ``template.json``, and any views with the names
        of the panel's own and a folder ``assets``. A mistake raises ValueError."""
        self._add_look(name, Path(folder))

    def _add_look(self, name: str, folder: Path | None) -> None:
        self.looks[name] = looks.Look(name, folder, self.looks)

    def look(self, ctx: Context) -> looks.Look:
        """The template an admin chose, or else the one of the options."""
        chosen, default = ctx.settings.stored.get("template", ""), self.defaults["template"]
        if default not in self.looks:
            raise ValueError(f"Super Admin: template={default!r} isn't installed. There are: {', '.join(self.looks)}.")
        return self.looks.get(chosen) or self.looks[default]

    def manual(
        self, page: str, english: str, bangla: str = "", *, title: str = "", steps: Iterable[Sequence[str]] = (),
        needs: Iterable[Sequence[str]] = (), docs: str = "",
    ) -> None:
        """Sets the text under a page: what it is for. ``page`` is its path, such as ``posts``; a resource also has ``posts/form`` and
        ``posts/show``, and the first page is ``dashboard``. ``steps`` are a CSS selector of the part of the page, the English and the
        Bangla text; ``needs`` the pages to fill in first, with the reason in both languages; ``docs`` the URL of a longer manual."""
        self.manuals[page] = manuals.build(page, english, bangla, title, steps, needs, docs)

    # Adapters

    def wsgi(self) -> Callable[..., Any]:
        """A WSGI application, for Flask, Pyramid, Bottle, Falcon and others."""
        from .adapters import wsgi

        return wsgi(self)

    def asgi(self) -> Callable[..., Any]:
        """An ASGI application, for FastAPI, Starlette, Litestar, Quart and others."""
        from .adapters import asgi

        return asgi(self)

    # The request

    def handle(self, request: Request) -> Response:
        if request.path.startswith("/_assets/"):
            return self._asset(request)
        cookie = request.cookie(SESSION_COOKIE)
        session = self.signer.load(cookie)
        ctx = Context(request, session or Session(), self)
        try:
            response = self._dispatch(ctx)
        except Stop as stop:
            wants_json = "application/json" in request.headers.get("accept", "")
            response = Response.json({"message": stop.text}, stop.status) if wants_json else self._message(ctx, stop)
        now = datetime.now(timezone.utc).timestamp()
        if session is None or ctx.dirty or now - ctx.session.issued > 300:
            response.headers.append(("Set-Cookie", self._cookie(ctx)))
        response.headers += [
            ("Cache-Control", "no-store"),
            ("X-Frame-Options", "SAMEORIGIN"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "same-origin"),
        ]
        return response

    def _cookie(self, ctx: Context) -> str:
        parts = [f"{SESSION_COOKIE}={self.signer.dump(ctx.session)}", f"Path={ctx.request.base or '/'}", "HttpOnly", "SameSite=Lax"]
        if ctx.session.remember:
            parts.append(f"Max-Age={REMEMBER_SECONDS}")
        if ctx.request.secure if self.secure_cookie is None else self.secure_cookie:
            parts.append("Secure")
        return "; ".join(parts)

    def _dispatch(self, ctx: Context) -> Response:
        request = ctx.request
        if request.method == "HEAD":
            request.method = "GET"
        if request.method != "GET":
            token = request.value("_token") or request.headers.get("x-csrf-token", "")
            if not compare_digest(token.encode(), ctx.session.csrf.encode()):
                raise Stop(419, "Page expired", "Go back, reload the page and try again.")
            if request.method == "POST":
                wanted = request.value("_method").upper()
                request.method = wanted if wanted in ("PUT", "DELETE") else "POST"
        self._load_user(ctx)

        if request.path == "/auth/login":
            return self._login(ctx)
        if request.path == "/auth/two-factor/challenge" and request.method in ("GET", "POST"):
            return account.challenge(self, ctx)
        if ctx.user is None:
            if "application/json" in request.headers.get("accept", ""):
                raise Stop(401, "Signed out", "You are signed out. Reload the page and log in.")
            return Response.redirect(request.url("/auth/login"))
        if request.method == "GET" or not self.keeps_history:
            return self._signed_in(ctx)
        ctx.recorder = history.Recorder(self, ctx)
        token = recording.set(ctx.recorder)
        try:
            return self._signed_in(ctx)
        finally:
            recording.reset(token)

    def _signed_in(self, ctx: Context) -> Response:
        request = ctx.request
        if request.path == "/auth/logout" and request.method == "POST":
            ctx.session, ctx.dirty = Session(), True
            return Response.redirect(request.url("/auth/login"))
        if request.path == "/auth/two-factor" or request.path.startswith("/auth/two-factor/"):
            self._log(ctx)
            return account.two_factor(self, ctx)
        if ctx.settings["two_factor"] == "required" and not account.protected(ctx.account):
            if "application/json" in request.headers.get("accept", ""):
                raise Stop(403, "Two-factor login", "Set up two-factor login first.")
            return Response.redirect(request.url("/auth/two-factor"))
        if request.path.startswith("/_files/") and request.method == "GET":
            return self._file(unquote(request.path.removeprefix("/_files/")))
        if not ctx.may(request.method, request.path):
            raise Stop(403, "Permission denied", "Your account doesn't have a permission for this page.")
        self._log(ctx)
        return self._page(ctx)

    def _page(self, ctx: Context) -> Response:
        path, method = ctx.request.path, ctx.request.method
        if path == "/" and method == "GET":
            return self._dashboard(ctx)
        if path == "/auth/setting" and method in ("GET", "PUT"):
            return self._setting(ctx)
        if path == "/auth/panel" and method in ("GET", "PUT"):
            return account.panel_settings(self, ctx)
        if path == "/auth/templates" and method in ("GET", "PUT", "DELETE"):
            return account.templates(self, ctx)
        if path == "/auth/extensions" or path.startswith("/auth/extensions/"):
            return extensions.page(self, ctx, path.split("/")[3:])
        if path == "/auth/users/hierarchy" and method == "PUT":
            return hierarchy.save(self, ctx)
        if path == "/auth/history" or path.startswith("/auth/history/"):
            assert ctx.user is not None
            if not ctx.user.is_administrator:
                raise Stop(403, "Permission denied", "Only administrators open this page.")
            if (rest := path.split("/")[3:]) not in ([], [""]):
                return history.page(self, ctx, rest[0], rest[1:])
        parts = path.strip("/").split("/")
        for size in range(len(parts), 0, -1):
            if tool := self.tools.get("/".join(parts[:size])):
                return tool.open(self, ctx, parts[size:])
        if own := self.pages.get(path.strip("/")):
            return own.open(self, ctx)
        resource, rest = self._find(path)
        if resource is None:
            raise missing()
        resource, writes = self.reached(ctx, resource), not resource.read_only
        if not rest:
            if method == "GET":
                if ctx.request.arg("export"):
                    return self._export(ctx, resource)
                return self._tree(ctx, resource) if resource.tree else self._list(ctx, resource)
            if method == "POST" and resource.can_create:
                return self._save(ctx, resource, None)
            if method == "PUT" and resource.order and writes:
                return self._reorder(ctx, resource)
            if method == "DELETE" and writes:
                return self._delete(ctx, resource)
        elif rest[0] == "actions" and len(rest) == 2 and method == "POST":
            if rest[1] in resource.actions:
                return self._act(ctx, resource, resource.actions[rest[1]])
        elif rest == ["create"]:
            if method == "GET" and resource.can_create:
                return self._form(ctx, resource, None)
        else:
            row = resource.source.get(unquote(rest[0])) if len(rest) < 3 else None
            if row is None:
                raise Stop(404, "Row not found", "It may have been deleted.")
            if resource.locked and (method != "GET" or len(rest) == 2) and (reason := resource.locked(row)):
                raise Stop(403, "Permission denied", reason)
            if len(rest) == 2:
                if rest[1] == "edit" and method == "GET" and writes:
                    return self._form(ctx, resource, row)
                if rest[1] == "switch" and method == "PUT" and writes and resource.tree and resource.tree.switch:
                    return self._switch(ctx, resource, row)
            elif method == "GET":
                return self._show(ctx, resource, row)
            elif method == "PUT" and writes:
                return self._inline(ctx, resource, row) if "_inline" in ctx.request.form else self._save(ctx, resource, row)
            elif method == "DELETE" and writes:
                return self._delete(ctx, resource, [row])
        raise missing()

    def system(self) -> dict[str, Resource]:
        if self._system is None:
            self._system = {**system.resources(self.backend, self.storage is not None), "auth/history": history.resource(self)}
        return self._system

    def _find(self, path: str) -> tuple[Resource | None, list[str]]:
        """The resource with the longest slug that starts the path, and the rest of the path."""
        parts = path.strip("/").split("/")
        known = {**self.resources, **self.system()}
        for size in range(len(parts), 0, -1):
            if resource := known.get("/".join(parts[:size])):
                return resource, parts[size:]
        return None, []

    def reached(self, ctx: Context, resource: Resource) -> Resource:
        """The resource as the signed-in admin may use it, by their place in the user hierarchy."""
        assert ctx.user is not None
        if resource.slug in system.PLACED:
            return system.PLACED[resource.slug](self.backend, ctx.hierarchy, self.storage is not None)
        if resource.slug == "auth/history":
            return history.resource(self)
        return resource.visit(ctx.user.id, ctx.hierarchy.owners, ctx.hierarchy.people) if resource.owner else resource

    # The account

    def mark(self, row: Row) -> str:
        """What a session remembers of the account, so that it ends when the password or two-factor login changes."""
        return self.signer.mark(row["password"], row["two_factor_secret"] if account.protected(row) else "")

    def _load_user(self, ctx: Context) -> None:
        if not ctx.session.user:
            return
        row = self.backend.system("users").get(ctx.session.user)
        if row is None or not compare_digest(self.mark(row), ctx.session.mark):
            ctx.session, ctx.dirty = Session(csrf=ctx.session.csrf), True
            return
        ctx.user, ctx.account = self.user(row), row
        ctx.hierarchy.inherit()

    def user(self, row: Row) -> User:
        """The admin of a row of the users table, with roles and permissions."""
        roles, granted, level = [], set(row["permissions"]), 0.0
        if row["roles"]:
            source = self.backend.system("roles")
            found, _ = source.list(Query(filters=(("id", row["roles"]),), per_page=10_000))
            roles = [role["slug"] for role in found]
            level = inf if ADMINISTRATOR in roles else max((role["level"] or 0 for role in found), default=0)
            for ids in source.related("permissions", row["roles"]).values():
                granted.update(ids)
        permissions = hierarchy.permissions_of(self.backend, granted) if granted else []
        return User(row["id"], row["username"], row["name"], row["password"], row["roles"], roles, permissions, granted, level)

    def _login(self, ctx: Context) -> Response:
        request = ctx.request
        if ctx.user is not None:
            return Response.redirect(request.url())
        username, error, status = request.value("username").strip(), "", 200
        if request.method == "POST":
            key = f"{username.lower()}|{request.ip}"
            if self.throttle.blocked(key):
                error, status = "Too many attempts. Try again in a minute.", 429
            else:
                self.throttle.fail(key)  # Counted before the slow check, so that requests at the same time count too.
                row = self.backend.system("users").find("username", username)
                right = verify_password(request.value("password"), row["password"] if row else security.DUMMY_HASH)
                if row and right:
                    self.throttle.clear(key)
                    remember = bool(request.value("remember"))
                    if account.protected(row) and ctx.settings["two_factor"] != "off":
                        return account.pend(self, ctx, row, remember)
                    ctx.session = Session(user=str(row["id"]), mark=self.mark(row), remember=remember)
                    ctx.dirty = True
                    return Response.redirect(request.url())
                error, status = "These credentials do not match our records.", 422
        page = {"title": "Login", "action": request.url("/auth/login"), "username": username, "error": error or ctx.problem}
        return self.render(ctx, "login.html", page, status, manual="auth/login")

    def _setting(self, ctx: Context) -> Response:
        assert ctx.user is not None
        user = ctx.user

        def saving(values: Row, row: Row | None) -> Row:
            if "password" in values:
                if not verify_password(ctx.request.value("current_password"), user.password):
                    raise Invalid({"_form": "Enter your current password to change it."})
                values["password"] = hash_password(values["password"])
            return values

        users, resource = self.backend.system("users"), system.setting(self.backend, saving, self.storage is not None)
        errors: dict[str, str] = {}
        raw, row = None, users.get(ctx.user.id) or {}
        if ctx.request.method == "PUT":
            raw = ctx.request.form
            try:
                _, values = resource.save(self.backend, self.storage, raw, ctx.request.files, row)
                if "password" in values:
                    ctx.session.mark = self.mark({**ctx.account, **values})
                ctx.session.notice, ctx.dirty = "Saved.", True
                return Response.redirect(ctx.request.url("/auth/setting"))
            except Invalid as invalid:
                errors = invalid.errors
        nodes = resource.form.view(row, raw, errors, self.file_url(ctx))
        current = {
            **nodes[-1]["field"], "name": "current_password", "label": "Current password",
            "help": "Only needed for a new password.", "error": "",
        }
        page = {
            "title": "User setting", "action": ctx.request.url("/auth/setting"), "method": "PUT", "back": "", "after": [], "following": [],
            "nodes": [*nodes, {"node": "field", "field": current}], "error": errors.get("_form", ""),
            "uploads": bool(resource.form.uploads),
        }
        return self.render(ctx, "form.html", page, 422 if errors else 200, manual="auth/setting")

    # Pages

    def _own(self, ctx: Context, title: str, content: Content) -> Response:
        page = {"title": title, "content": widgets.html(content(Visit(ctx)))}
        return self.render(ctx, "page.html", page, manual=ctx.request.path.strip("/") or "dashboard")

    def _dashboard(self, ctx: Context) -> Response:
        if self._home:
            return self._own(ctx, "Dashboard", self._home)
        cards = [
            {"title": r.title, "url": ctx.request.url("/" + r.slug), "count": self.reached(ctx, r).source.count()}
            for r in self.resources.values()
            if ctx.may("GET", "/" + r.slug)
        ]
        page = {"title": "Dashboard", "cards": cards, "runtime": f"Python {platform.python_version()}"}
        return self.render(ctx, "dashboard.html", page, manual="dashboard")

    def _list(
        self, ctx: Context, resource: Resource, failed: tuple[Action, Invalid] | None = None, quick: Invalid | None = None
    ) -> Response:
        """``failed`` is an action whose form is wrong, and ``quick`` what is wrong with the row for quick create."""
        request, source, path = ctx.request, resource.source, "/" + resource.slug
        address = request.url(path)
        listing = Listing(resource, request.query if request.method == "GET" else self._came_from(ctx, address), address)
        rows, total, number, problem = [], 0, listing.page, listing.error
        try:
            rows, total = listing.rows(number)
            last = max(1, -(-total // listing.per_page))
            if number > last:
                number = last
                rows, total = listing.rows(number)
        except Invalid as invalid:
            last, problem = 1, str(invalid)

        columns = [resource.columns[n] for n in listing.columns]
        rows = resource.related(columns, rows)
        labels, choices = resource.labels(columns, rows), resource.choices(listing.columns, rows)
        file_url, actions = self.file_url(ctx), self._actions(ctx, resource, failed)
        shown = []
        for row in rows:
            pk = str(row[source.pk])
            one = f"{path}/{quote(pk, safe='')}"
            locked = bool(resource.locked and resource.locked(row))
            free = not resource.read_only and not locked
            show, edit = ctx.link("GET", one), ctx.edit_link(resource, one) if free else ""
            change = request.url(one) if free and ctx.may("PUT", one) else ""
            shown.append({
                "id": pk, "cells": [resource.cell(n, row, labels, choices, file_url, change) for n in listing.columns],
                "show": show, "edit": edit, "destroy": ctx.link("DELETE", one) if free else "", "locked": locked,
                "open": (edit or show) if resource.double_click else "",
            })
        may_order = bool(resource.order) and ctx.may("PUT", path)
        destroy = "" if resource.read_only else ctx.link("DELETE", path)
        batch_edit = ctx.edit_link(resource, path + "/0") if resource.batch_edit else ""
        select = resource.exports or bool(destroy or batch_edit) or any(one["kind"] == "batch" for one in actions)
        quick_nodes = []
        if resource.quick and ctx.may("POST", path):
            raw = request.form if quick else None
            for name in resource.quick:
                item = resource.form.named(name)
                assert item is not None
                quick_nodes.append(resource.form.show(item, None, raw, quick.errors if quick else {}, file_url))
        if quick:
            problem = " ".join(text for name, text in quick.errors.items() if name not in resource.quick)
        exports = [
            {"label": f"{what}, as {name}", "url": listing.url(export=which, format=kind, page=str(number) if which == "page" else "")}
            for kind, name in (("csv", "CSV"), ("xlsx", "Excel")) for which, what in (("all", "All"), ("page", "This page"))
        ] if resource.exports else []
        dragging = may_order and listing.dragging
        return self.render(ctx, "list.html", {
            "title": resource.title, "total": total, "url": address, "error": problem, "q": listing.search,
            "sort": listing.kept["sort"], "scope": listing.kept["scope"], "create": ctx.create_link(resource),
            "searchable": bool(resource.search), "filters": listing.filters,
            "panel": [one for one in listing.filters if one["look"] != "links" and not self._in_heading(one, columns)],
            "opened": any(one["active"] for one in listing.filters if one["look"] != "links" and not self._in_heading(one, columns)),
            "tabs": [
                {"label": label, "url": listing.url(scope=key), "active": key == listing.kept["scope"]}
                for key, label in (("", "All"), *((one.key, one.label) for one in resource.scopes))
            ] if resource.scopes else [],
            "headers": self.headers(listing, columns), "rows": shown,
            "span": len(columns) + 1 + select + dragging, "select": select, "dragging": dragging,
            "drag": listing.url(sort=resource.order) if may_order and not dragging else "",
            "destroy": destroy, "batch_edit": batch_edit, "actions": actions, "exports": exports,
            "selected": [
                {"label": name, "icon": icon, "url": listing.url(export="selected", format=kind)}
                for kind, name, icon in (("csv", "CSV", "icon-download"), ("xlsx", "Excel", "icon-file-excel"))
            ] if resource.exports else [],
            "columns": [
                {"name": one.name, "label": one.label or resource.label(one.name), "shown": n in listing.columns}
                for n, one in enumerate(resource.columns)
            ] if len(resource.columns) > 1 else [],
            "quick": quick_nodes, "quick_open": quick is not None,
            "scripts": bool(quick_nodes) or any(one["cells"] for one in actions),
            "header": resource.header(rows) if resource.header else "", "footer": resource.footer(rows) if resource.footer else "",
            "totals": self._totals(listing, columns) if total else [],
            "fix_header": resource.fix_header, "fix": " ".join(map(str, resource.fix_columns)) if any(resource.fix_columns) else "",
            "hotkeys": resource.hotkeys, "sizes": [{"value": n, "selected": n == listing.per_page} for n in listing.sizes],
            "links": page_links(number, last, lambda n: listing.url(page=str(n))),
            "hierarchy": hierarchy.panel(ctx) if resource.slug == "auth/users" else None,
        }, 422 if failed or quick else 200, manual=resource.slug)

    def _tree(self, ctx: Context, resource: Resource) -> Response:
        tree, form, path = resource.tree, resource.form, "/" + resource.slug
        assert tree is not None
        source, rows, error = resource.source, resource.rows(), ""
        if len(rows) > MAX_ROWS:
            rows, error = [], f"There are {len(rows)} rows, and a tree shows at most {MAX_ROWS}."

        def shown(nodes: list[Row]) -> list[Row]:
            branches = []
            for node in nodes:
                row, pk = node["row"], str(node["row"][source.pk])
                one = f"{path}/{quote(pk, safe='')}"
                free = not resource.read_only and not (resource.locked and resource.locked(row))
                branches.append({
                    "id": pk, "name": str(row[tree.title]), "children": shown(node["children"]),
                    "title": widgets.value(tree.branch(row) if tree.branch else row[tree.title]),
                    "show": ctx.link("GET", one), "edit": ctx.edit_link(resource, one) if free else "",
                    "destroy": ctx.link("DELETE", one) if free else "",
                    "switch": ctx.link("PUT", one + "/switch") if tree.switch and free else "",
                    "on": bool(tree.switch and row[tree.switch]),
                })
            return branches

        create = ctx.create_link(resource)
        return self.render(ctx, "tree.html", {
            "title": resource.title, "url": ctx.request.url(path), "error": error, "branches": shown(tree.nest(rows, source.pk)),
            "save": "" if resource.read_only or error else ctx.link("PUT", path), "create": "" if tree.form else create,
            "label": resource.label(tree.switch) if tree.switch else "",
            "nodes": form.view(None, None, {}, self.file_url(ctx)) if tree.form and create else [],
            "uploads": bool(form.uploads), "folded": form.folded,
            "icons": tree.form and any(form.kind(item) == "icon" for item in form.inputs),
        }, manual=resource.slug)

    def _switch(self, ctx: Context, resource: Resource, row: Row) -> Response:
        """Turns the switch of a row in the tree. A script gets the sidebar too, which this may have changed."""
        assert resource.tree is not None
        name, path = resource.tree.switch, f"/{resource.slug}"
        on, title = ctx.request.value("visible") == "1", row[resource.tree.title]
        wants_json = "application/json" in ctx.request.headers.get("accept", "")
        try:
            resource.save(self.backend, self.storage, {name: ["1"] if on else []}, {}, row, only=(name,))
        except Invalid as invalid:
            if wants_json:
                return Response.json({"message": str(invalid)}, 422)
            ctx.session.problem, ctx.dirty = str(invalid), True
            return self._back(ctx, resource)
        menu, message = self._menu(ctx), f"{title}: {resource.label(name)} is {'on' if on else 'off'}."
        if resource.slug == "auth/menu":
            message = f"{title} is {'shown in' if on else 'hidden from'} the menu."
            address = ctx.request.url(path)
            if not on and not _leads_to(menu, address):
                message += f" Nothing in the menu leads to this page now: its address is {address}."
        if wants_json:
            items = self.look(ctx).views.get_template("menu.html").render(panel={"menu": menu})
            return Response.json({"visible": on, "message": message, "menu": items})
        ctx.session.notice, ctx.dirty = message, True
        return self._back(ctx, resource)

    @staticmethod
    def _in_heading(view: Row, columns: list[Column]) -> bool:
        return view["look"] == "heading" and any(column.name == view["name"] for column in columns)

    def headers(self, listing: Listing, columns: list[Column]) -> list[Row]:
        resource, headers = listing.resource, []
        for column in columns:
            field = resource.source.fields.get(column.name)
            header: Row = {"label": column.label or resource.label(column.name), "help": column.help, "url": "", "sorted": ""}
            if field and field.kind not in ("many", "text", "json"):
                down = listing.sort == column.name
                header["url"] = listing.url(sort=("-" if down else "") + column.name)
                header["sorted"] = "asc" if down else "desc" if listing.sort == "-" + column.name else ""
            header["filter"] = next((one for one in listing.filters if one["look"] == "heading" and one["name"] == column.name), None)
            headers.append(header)
        return headers

    @staticmethod
    def _totals(listing: Listing, columns: list[Column]) -> list[str]:
        source = listing.resource.source
        if not any(column.total for column in columns):
            return []
        return [_sum(source.sum(one.name, listing.base), source.fields[one.name].kind) if one.total else "" for one in columns]

    def _actions(self, ctx: Context, resource: Resource, failed: tuple[Action, Invalid] | None = None) -> list[Row]:
        """The actions this admin may run, for the template."""
        shown = []
        for action in resource.actions.values():
            path = f"/{resource.slug}/actions/{action.key}"
            if not ctx.may("POST", path):
                continue
            wrong = failed[1] if failed and failed[0] is action else None
            errors = wrong.errors if wrong else {}
            shown.append({
                "key": action.key, "label": action.label, "icon": action.icon, "confirm": action.confirm, "danger": action.danger,
                "kind": action.kind, "detail": action.detail, "url": ctx.request.url(path), "uploads": bool(action.inputs.uploads),
                "cells": action.view(action.own(ctx.request.form) if wrong else None, errors), "open": wrong is not None,
                "ids": ctx.request.form.get("ids", []) if wrong else [],
                "error": " ".join(text for name, text in errors.items() if not action.inputs.shows(name)),
            })
        return shown

    @staticmethod
    def _came_from(ctx: Context, address: str) -> dict[str, list[str]]:
        """The query of the page before, when it was this list."""
        came = urlsplit(ctx.request.headers.get("referer", ""))
        return plain_names(parse_pairs(came.query)) if came.path.rstrip("/") == address else {}

    def _back(self, ctx: Context, resource: Resource, one: str = "") -> Response:
        """To the list as it was, with its filters and page, or to the row's page ``one`` when the admin was there."""
        address, came = ctx.request.url("/" + resource.slug), urlsplit(ctx.request.headers.get("referer", ""))
        if one and came.path.rstrip("/") == ctx.request.url(one):
            return Response.redirect(ctx.request.url(one))
        return Response.redirect(address + ("?" + came.query if came.query and came.path.rstrip("/") == address else ""))

    def _export(self, ctx: Context, resource: Resource) -> Response:
        request, source = ctx.request, resource.source
        which, kind = request.arg("export"), request.arg("format", "csv")
        if not resource.exports or which not in ("all", "page", "selected") or kind not in export.TYPES:
            raise missing()
        listing, limit = Listing(resource, request.query), resource.export_limit
        only = ((source.pk, "in", request.query.get("ids", [])),) if which == "selected" else ()
        columns = [resource.columns[n] for n in listing.columns]

        def lines() -> Iterator[list[str]]:
            yield [column.label or resource.label(column.name) for column in columns]
            number = listing.page if which == "page" else 1
            size = listing.per_page if which == "page" else 500
            while True:
                rows, _ = listing.rows(number, size, only, counted=False)
                rows = resource.related(columns, rows)
                labels = resource.labels(columns, rows)
                for row in rows:
                    yield [resource.plain(column, row, labels, self.file_url(ctx)) for column in columns]
                if which == "page" or len(rows) < size:
                    return
                number += 1

        try:
            total = listing.rows(1, 1, only)[1]
            if which != "page" and total > limit:
                raise Stop(422, "Too many rows", f"The list has {total} rows, and an export takes at most {limit}. Filter the list first.")
            data = export.write(kind, resource.title, lines())
        except Invalid as invalid:
            raise Stop(422, "The export failed", str(invalid)) from invalid
        name = f"{resource.slug.replace('/', '-')}-{datetime.now(timezone.utc):%Y-%m-%d}.{kind}"
        return Response(data, 200, [("Content-Type", export.TYPES[kind]), ("Content-Disposition", f'attachment; filename="{name}"')])

    @staticmethod
    def _chosen(ctx: Context, resource: Resource) -> list[Row]:
        """The selected rows that still exist."""
        ids = [*dict.fromkeys(ctx.request.form.get("ids", []))]
        if len(ids) > MAX_SELECTED:
            raise Invalid(f"Select at most {MAX_SELECTED} rows.")
        rows = [row for row in map(resource.source.get, ids) if row]
        if not rows:
            raise Invalid("Select the rows first.")
        return rows

    def _act(self, ctx: Context, resource: Resource, action: Action) -> Response:
        one = ""
        try:
            rows = [] if action.kind == "grid" else self._chosen(ctx, resource)
            if action.kind == "row":
                if len(rows) > 1:
                    raise Invalid("This is for one row at a time.")
                one = f"/{resource.slug}/{quote(str(rows[0][resource.source.pk]), safe='')}"
            if reason := next(filter(None, map(resource.locked, rows)), None) if resource.locked else None:
                raise Invalid(reason)
            values = action.inputs.read(action.own(ctx.request.form), action.own(ctx.request.files), None)
            with self.backend.transaction():
                result = action.run(rows, values)
        except Invalid as invalid:
            if any(action.inputs.shows(name) for name in invalid.errors):
                return self._list(ctx, resource, failed=(action, invalid))
            ctx.session.problem, ctx.dirty = str(invalid), True
            return self._back(ctx, resource, one)
        go = result if isinstance(result, Redirect) else Redirect("", result or "")
        ctx.session.notice, ctx.dirty = go.message or f"{action.label}: done.", True
        return Response.redirect(go.url) if go.url else self._back(ctx, resource, one)

    def _reorder(self, ctx: Context, resource: Resource) -> Response:
        try:
            if resource.tree:
                resource.arrange(self.backend, ctx.request.value("_order"))
            else:
                resource.reorder(self.backend, self._chosen(ctx, resource), ctx.request.form.get("ids", []))
            ctx.session.notice = "The order is saved."
        except Invalid as invalid:
            ctx.session.problem = str(invalid)
        ctx.dirty = True
        return self._back(ctx, resource)

    def _inline(self, ctx: Context, resource: Resource, row: Row) -> Response:
        """Saves one value that was changed in the list, and answers with the new cell."""
        request, name = ctx.request, ctx.request.value("_inline")
        n = whole(request.value("_cell"), -1)
        kind, inputs = resource.editors.get(n, ("", []))
        try:
            if kind == "order" and name == resource.columns[n].name and request.value("_move") in ("up", "down"):
                resource.move(self.backend, row, name, request.value("_move") == "up")
                return Response.json({"reload": True})
            if name not in {item.name for item in inputs}:
                raise Invalid("This value can't be changed in the list.")
            sent = request.form.get(name, [])
            raw = {name: [] if kind in ("switch", "switches") and sent == ["0"] else sent}
            pk, _ = resource.save(self.backend, self.storage, raw, {}, row, only=(name,))
        except Invalid as invalid:
            return Response.json({"message": str(invalid)}, 422)
        now = resource.source.get(pk)
        if now is None:
            return Response.json({"reload": True})
        one = request.url(f"/{resource.slug}/{quote(str(pk), safe='')}")
        labels = resource.labels([resource.columns[n]], [now])
        cell = resource.cell(n, now, labels, resource.choices([n], [now]), self.file_url(ctx), one)
        return Response.json({"cell": self.look(ctx).views.get_template("cell.html").render(cell=cell)})

    def _show(self, ctx: Context, resource: Resource, row: Row) -> Response:
        path = "/" + resource.slug
        one = f"{path}/{quote(str(row[resource.source.pk]), safe='')}"
        labels = resource.labels(resource.details, [row])
        hidden = {i.name for i in resource.form.inputs if resource.form.kind(i) == "password"}
        free = not (resource.locked and resource.locked(row))
        actions = [one for one in self._actions(ctx, resource) if free and one["detail"] and one["kind"] == "row"]
        return self.render(ctx, "show.html", {
            "title": f"{resource.title} · {row[resource.source.pk]}", "back": ctx.request.url(path),
            "edit": ctx.edit_link(resource, one) if free else "", "id": str(row[resource.source.pk]), "actions": actions,
            "scripts": any(action["cells"] for action in actions),
            "fields": [
                {"label": c.label or resource.label(c.name), "value": resource.text(c, row, labels, self.file_url(ctx))}
                for c in resource.details if c.name not in hidden
            ],
            "panels": related.view(self, ctx, resource, row, ctx.request.url(one)),
        }, manual=resource.slug + "/show")

    def _form(self, ctx: Context, resource: Resource, row: Row | None, errors: dict[str, str] | None = None) -> Response:
        path, errors = "/" + resource.slug, errors or {}
        one = path if row is None else f"{path}/{quote(str(row[resource.source.pk]), safe='')}"
        raw, form = ctx.request.form if errors else None, resource.form
        shown = ctx.request.value("_after")
        following = (ctx.request.form.get("_next", []) if errors else ctx.request.query.get("ids", [])) if row else []
        choices = [
            {"value": value, "label": label, "selected": value == (shown or "list")}
            for value, label in _AFTER if value == "list" or self._after(ctx, resource, value, one if row else None)
        ]
        return self.render(ctx, "form.html", {
            "title": f"{'New' if row is None else 'Edit'} · {resource.title}", "action": ctx.request.url(one),
            "method": "" if row is None else "PUT", "back": ctx.request.url(path),
            "nodes": form.view(row, raw, errors, self.file_url(ctx)),
            "error": " ".join(text for name, text in errors.items() if not form.shows(name)),
            "uploads": bool(form.uploads), "folded": form.folded, "after": choices if len(choices) > 1 and not following else [],
            "following": following,
            "icons": any(form.kind(item) == "icon" for item in form.inputs),
        }, 422 if errors else 200, manual=resource.slug + "/form")

    def _after(self, ctx: Context, resource: Resource, wanted: str, one: str | None) -> str:
        """The page a saved form goes on to, or nothing when the admin may not open it. A new row has no path yet."""
        if wanted == "create":
            return ctx.create_link(resource)
        path = one or f"/{resource.slug}/0"
        return ctx.link("GET", path) if wanted == "view" else ctx.edit_link(resource, path) if wanted == "edit" else ""

    def _save(self, ctx: Context, resource: Resource, row: Row | None) -> Response:
        request = ctx.request
        quick = resource.quick if row is None and resource.quick and request.value("_quick") else None
        try:
            pk, values = resource.save(self.backend, self.storage, request.form, request.files, row, quick)
        except Invalid as invalid:
            return self._list(ctx, resource, quick=invalid) if quick else self._form(ctx, resource, row, invalid.errors)
        ctx.session.notice, ctx.dirty = "Saved.", True
        assert ctx.user is not None
        if row is not None and resource.slug == "auth/users" and row["id"] == ctx.user.id and "password" in values:
            ctx.session.mark = self.mark({**row, **values})  # Their own password: stay signed in.
        if quick:
            return self._back(ctx, resource)
        path, following = "/" + resource.slug, request.form.get("_next", []) if row else []
        for number, other in enumerate(following, 1):
            link = ctx.edit_link(resource, f"{path}/{quote(other, safe='')}")
            if link and resource.source.get(other):
                left = urlencode([("ids[]", one) for one in following[number:]])
                return Response.redirect(link + ("?" + left if left else ""))
        after = self._after(ctx, resource, request.value("_after"), f"{path}/{quote(str(pk), safe='')}")
        return Response.redirect(after or request.url(path))

    def _delete(self, ctx: Context, resource: Resource, rows: list[Row] | None = None) -> Response:
        """Without ``rows``, deletes the selected ones."""
        assert ctx.user is not None
        try:
            rows = rows or self._chosen(ctx, resource)
            if resource.slug == "auth/users" and any(row["id"] == ctx.user.id for row in rows):
                raise Invalid("You can't delete your own account.")
            count = resource.delete(self.backend, self.storage, rows)
            ctx.session.notice = f"Deleted {count} rows." if count > 1 else "Deleted."
        except Invalid as invalid:
            ctx.session.problem = str(invalid)
        ctx.dirty = True
        return self._back(ctx, resource)

    # Files

    def file_url(self, ctx: Context) -> Callable[[str], str]:
        def url(path: str) -> str:
            if is_link(path):
                return path
            return (self.storage.url(path) if self.storage else "") or ctx.request.url("/_files/" + quote(path))

        return url

    def _file(self, path: str) -> Response:
        """An uploaded file without a public address, for admins only. What a browser could run is downloaded."""
        try:
            hidden = posixpath.normpath(path.replace("\\", "/")).lower().startswith(history.TRASH.rstrip("/"))
            data = self.storage.read(path) if self.storage and not hidden else None
        except (OSError, ValueError):
            data = None
        if data is None:
            raise Stop(404, "File not found", "It may have been deleted.")
        name = path.rsplit("/", 1)[-1]
        extension = name.rpartition(".")[2].lower()
        kind = {**IMAGES, "jpeg": "image/jpeg", "pdf": "application/pdf"}.get(extension)
        headers = [
            ("Content-Type", kind or "application/octet-stream"),
            ("Content-Disposition", f"{'inline' if kind else 'attachment'}; filename*=UTF-8''{quote(name, safe='')}"),
        ]
        if extension != "pdf":  # Browsers don't show a PDF in a sandbox.
            headers.append(("Content-Security-Policy", "default-src 'none'; sandbox"))
        return Response(data, 200, headers)

    # Parts of every page

    def _log(self, ctx: Context) -> None:
        """Keeps the request in the operation log, when the settings want it."""
        assert ctx.user is not None
        keep, reads = ctx.settings["operation_log"], ctx.request.method == "GET"
        if keep == "off" or (reads and keep != "all"):
            return
        resource, hidden = self._find(ctx.request.path)[0], set()
        if ctx.request.path.startswith("/auth/two-factor"):
            hidden = {"code", "recovery_code"}
        if resource:
            hidden = {item.name for item in resource.form.inputs if resource.form.kind(item) == "password"}
            for action in resource.actions.values():
                hidden |= {f"{action.key}.{item.name}" for item in action.inputs.inputs if action.inputs.kind(item) == "password"}
        if isinstance(own := self.pages.get(ctx.request.path.strip("/")), (FormPage, StepsPage)):
            hidden = own.secrets
        form = ctx.request.query if reads else ctx.request.form
        sent: Row = {}
        for name, values in form.items():
            if name in ("_token", "_method", "_state"):
                continue
            keys = form.get(f"{name}._keys")  # The names in a field with keys and values.
            if keys:
                values = [self.mask_secrets.clean(key, value) for key, value in zip(keys, values)]
            shown = values if len(values) != 1 else values[0]
            sent[name] = MASK if name in hidden else self.mask_secrets.clean(name, shown)
            if name in ("sql", "command") and isinstance(sent[name], str):
                sent[name] = hidden_in(sent[name])
        if sent.get("value") and self.mask_secrets.names_secret(sent):
            sent["value"] = MASK
        sent.update({name: ", ".join(one.name for one in files) for name, files in ctx.request.files.items()})
        self.backend.system("operation_log").create({
            "user_id": ctx.user.id, "path": ctx.request.path[:255], "method": ctx.request.method[:10],
            "ip": ctx.request.ip[:255], "input": json.dumps(sent, ensure_ascii=False)[:60_000],
        })

    def _menu(self, ctx: Context) -> list[Row]:
        user = ctx.user
        assert user is not None
        source = self.backend.system("menu")
        rows, _ = source.list(Query(sort="order", per_page=10_000))
        roles = source.related("roles", [row["id"] for row in rows])

        def visible(row: Row) -> bool:
            if not row["is_visible"] or (row["permission"] and not user.can(row["permission"])):
                return False
            if (row["uri"] or "").strip("/") == "auth/history" and not user.is_administrator:
                return False
            limit = roles.get(row["id"])
            return user.is_administrator or not limit or any(role in user.role_ids or role in user.inherited_roles for role in limit)

        def level(parent: int, above: frozenset[int]) -> list[Row]:
            items = []
            for row in rows:
                if row["parent_id"] != parent or row["id"] in above or not visible(row):
                    continue
                children = level(row["id"], above | {row["id"]})
                uri = row["uri"] or ""
                if not uri and not children:
                    continue
                external = uri.startswith(("http://", "https://"))
                items.append({
                    "title": row["title"], "icon": row["icon"], "children": children,
                    "url": uri if external else ctx.request.url("/" + uri.strip("/")),
                })
            return items

        return level(0, frozenset())

    def _bar(self, ctx: Context) -> Row:
        """The widgets of the top bar."""
        bar: Row = {"left": "", "right": ""}
        for side, content in self._navbar.items() if ctx.user else ():
            try:
                shown = content(Visit(ctx))
                bar[side] = Markup("").join(map(widgets.value, shown)) if isinstance(shown, (list, tuple)) else widgets.value(shown)
            except Exception:
                logging.getLogger("super_admin").exception("The top bar failed.")
        return bar

    def render(self, ctx: Context, view: str, page: Row, status: int = 200, manual: str = "") -> Response:
        """``manual`` is the key of the page's user manual."""
        url, look, assets = ctx.request.url, self.look(ctx), ctx.request.base + "/_assets"
        panel = {
            "title": ctx.settings["title"], "version": __version__, "assets": assets, "csrf": ctx.session.csrf,
            "styles": look.urls("css", assets), "scripts": look.urls("js", assets), "manual": manuals.shown(self, ctx, manual),
            "home": url(), "setting": url("/auth/setting"), "two_factor": url("/auth/two-factor"), "logout": url("/auth/logout"),
            "user": ctx.user.name if ctx.user else "", "avatar": self._avatar(ctx), "menu": self._menu(ctx) if ctx.user else [],
            "notice": ctx.notice, "problem": ctx.problem, "navbar": self._bar(ctx),
        }
        return Response.html(look.views.get_template(view).render(panel=panel, page=page), status)

    def _avatar(self, ctx: Context) -> str:
        path = ctx.account.get("avatar") if ctx.user and self.storage else None
        return self.file_url(ctx)(path) if path else ""

    def _message(self, ctx: Context, stop: Stop) -> Response:
        return self.render(ctx, "message.html", {"title": stop.title, "text": stop.text}, stop.status)

    def _asset(self, request: Request) -> Response:
        name = request.path.removeprefix("/_assets/")
        folder, (look, _, file) = resources.files("super_admin") / "static", name.partition("/")
        if file:
            data = self.looks[look].asset(file) if look in self.looks else None
        else:
            data = (folder / name).read_bytes() if name in {item.name for item in folder.iterdir()} else None
        if request.method not in ("GET", "HEAD") or data is None:
            return Response(b"Not found", 404, [("Content-Type", "text/plain")])
        known = {"js": "text/javascript", "css": "text/css", "woff": "font/woff", "woff2": "font/woff2", "ttf": "font/ttf"}
        kind = known.get(name.rsplit(".")[-1]) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        return Response(data, 200, [
            ("Content-Type", kind), ("Cache-Control", "public, max-age=86400"), ("X-Content-Type-Options", "nosniff"),
        ])


def _leads_to(menu: list[Row], url: str) -> bool:
    return any(item["url"] == url or _leads_to(item["children"], url) for item in menu)


def _sum(value: Any, kind: str) -> str:
    """A total as text. Databases differ in how many digits they give."""
    if kind == "integer":
        return str(int(value or 0))
    whole_part, _, digits = f"{Decimal(str(value or 0)):.6f}".partition(".")
    return f"{whole_part}.{digits.rstrip('0').ljust(2, '0')}"
