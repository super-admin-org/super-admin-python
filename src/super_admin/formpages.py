"""Pages with a form that isn't a resource's: one form, or a form in steps."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from .forms import Embeds, Form, HasMany, Input, Keys, _Group
from .http import Response
from .lists import Redirect
from .source import Invalid, Row
from .tools import missing

if TYPE_CHECKING:
    from .admin import Admin, Context, Visit

Handle = Callable[["Visit", Row], "str | Redirect | None"]
LASTS = 24 * 3600
"""How many seconds a form in steps can stay open."""


def _inputs(items: Iterable[Any], page: str) -> Iterator[Input]:
    """The inputs of a layout, for the fields that they stand for."""
    for item in items:
        if isinstance(item, HasMany):
            raise ValueError(f"Super Admin: {page} has no row, so its form can't have HasMany. Use Rows.")
        if isinstance(item, str):
            yield Input(item)
        elif isinstance(item, _Group):
            yield from _inputs(item.items, page)
        elif isinstance(item, Embeds):
            yield Input(item.name, item.label, kind="list")
        elif isinstance(item, Input):
            yield item
            if item.end:
                yield replace(item, name=item.end, end="", label="")


def _form(items: Sequence[Any], page: str) -> Form:
    return Form(Keys(_inputs(items, page)), items, folder=page)


def _secrets(form: Form) -> set[str]:
    return {item.name for item in form.inputs if form.kind(item) == "password"}


def _finish(admin: Admin, ctx: Context, slug: str, handle: Handle, values: Row) -> Response:
    from .admin import Visit

    with admin.backend.transaction():
        result = handle(Visit(ctx), values)
    go = result if isinstance(result, Redirect) else Redirect("", result or "")
    ctx.session.notice, ctx.dirty = go.message or "Saved.", True
    return Response.redirect(go.url or ctx.request.url("/" + slug))


def _render(
    admin: Admin, ctx: Context, page: FormPage | StepsPage, form: Form, row: Row | None, raw: Any, errors: dict[str, str], **more: Any,
) -> Response:
    return admin.render(ctx, "form-page.html", {
        "title": page.title, "action": ctx.request.url("/" + page.slug), "description": page.description, "submit": page.submit,
        "confirm": "", "nodes": form.view(row, raw, errors, admin.file_url(ctx)), "uploads": bool(form.uploads), "folded": form.folded,
        "error": " ".join(text for name, text in errors.items() if not form.shows(name)),
        "icons": any(form.kind(item) == "icon" for item in form.inputs), "steps": [], "state": "", "back": "", **more,
    }, 422 if errors else 200, manual=page.slug)


@dataclass(frozen=True)
class FormPage:
    slug: str
    title: str
    icon: str
    items: Sequence[Any]
    handle: Handle
    fill: Callable[[Visit], Row] | None = None
    description: str = ""
    submit: str = "Save"
    confirm: str = ""
    inputs: Form = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "inputs", _form(self.items, self.slug))

    @property
    def secrets(self) -> set[str]:
        return _secrets(self.inputs)

    def open(self, admin: Admin, ctx: Context) -> Response:
        from .admin import Visit

        request = ctx.request
        if request.method not in ("GET", "POST"):
            raise missing()
        row = self.fill(Visit(ctx)) if self.fill else None
        raw, errors = None, {}
        if request.method == "POST":
            raw = request.form
            try:
                return _finish(admin, ctx, self.slug, self.handle, self.inputs.read(raw, request.files, row))
            except Invalid as invalid:
                errors = invalid.errors
        return _render(admin, ctx, self, self.inputs, row, raw, errors, confirm=self.confirm)


@dataclass(frozen=True)
class Step:
    """One step of ``Admin.steps``: ``Step("address", "Address", [Input("city"), Input("street")])``."""

    key: str
    title: str
    items: Sequence[Any]
    description: str = ""
    inputs: Form = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.key):
            raise ValueError(f"Super Admin: the key {self.key!r} of a step must have letters, digits, dashes and underscores.")
        form = _form(self.items, self.key)
        if form.uploads:
            raise ValueError(f"Super Admin: the step {self.key!r} can't have file fields.")
        object.__setattr__(self, "inputs", form)


@dataclass(frozen=True)
class StepsPage:
    slug: str
    title: str
    icon: str
    steps: Sequence[Step]
    done: Handle
    description: str = ""
    submit: str = "Finish"

    def __post_init__(self) -> None:
        keys = [step.key for step in self.steps]
        if not keys or len({*keys}) < len(keys):
            raise ValueError(f"Super Admin: {self.slug} needs steps, each with a key of its own.")

    @property
    def secrets(self) -> set[str]:
        return {name for step in self.steps for name in _secrets(step.inputs)}

    def open(self, admin: Admin, ctx: Context) -> Response:
        request = ctx.request
        if request.method == "GET":
            return self._show(admin, ctx, 0, {}, {})
        if request.method != "POST":
            raise missing()
        state = self._load(admin, ctx, request.value("_state"))
        if state is None:
            ctx.session.problem, ctx.dirty = "This form was open for too long. Start again.", True
            return Response.redirect(request.url("/" + self.slug))
        now, sent = state
        step, go = self.steps[now], request.value("_go")
        raw = sent[step.key] = {name: values for name, values in request.form.items() if step.inputs.shows(name)}
        if go.isdecimal() and int(go) < len(self.steps) and all(one.key in sent for one in self.steps[:int(go)]):
            return self._show(admin, ctx, int(go), sent, {})
        try:
            step.inputs.read(raw, {}, None)
        except Invalid as invalid:
            return self._show(admin, ctx, now, sent, invalid.errors)
        if now + 1 < len(self.steps):
            return self._show(admin, ctx, now + 1, sent, {})
        values: Row = {}
        for number, one in enumerate(self.steps):  # An earlier step may have changed without a check.
            try:
                values[one.key] = one.inputs.read(sent.get(one.key, {}), {}, None)
            except Invalid as invalid:
                return self._show(admin, ctx, number, sent, invalid.errors)
        try:
            return _finish(admin, ctx, self.slug, self.done, values)
        except Invalid as invalid:
            return self._refused(admin, ctx, sent, invalid.errors)

    def _refused(self, admin: Admin, ctx: Context, sent: Row, errors: dict[str, str]) -> Response:
        """Shows the first step that has a field with one of the errors, which are named ``key.field``. Else the last step."""
        for number, step in enumerate(self.steps):
            own = {name[len(step.key) + 1:]: text for name, text in errors.items() if name.startswith(step.key + ".")}
            if any(step.inputs.shows(name) for name in own):
                return self._show(admin, ctx, number, sent, own)
        return self._show(admin, ctx, len(self.steps) - 1, sent, {"_form": " ".join(errors.values())})

    def _show(self, admin: Admin, ctx: Context, now: int, sent: Row, errors: dict[str, str]) -> Response:
        assert ctx.user is not None
        step = self.steps[now]
        state = json.dumps({"page": self.slug, "user": str(ctx.user.id), "at": int(time.time()), "now": now, "sent": sent})
        steps = []
        for number, one in enumerate(self.steps):
            reached = all(before.key in sent for before in self.steps[:number])
            steps.append({
                "number": number + 1, "title": one.title, "now": number == now, "done": one.key in sent,
                "go": str(number) if reached and number != now else "",
            })
        last = now + 1 == len(self.steps)
        return _render(
            admin, ctx, self, step.inputs, None, sent.get(step.key), errors, steps=steps, state=admin.signer.encrypt(state),
            back=str(now - 1) if now else "", submit=self.submit if last else "Next",
            description=step.description or self.description,
        )

    def _load(self, admin: Admin, ctx: Context, sealed: str) -> tuple[int, Row] | None:
        """The step and what was sent of each. None when the state is old, or of another page or admin."""
        assert ctx.user is not None
        try:
            state = json.loads(admin.signer.decrypt(sealed))
        except ValueError:
            return None
        if state.get("page") != self.slug or state.get("user") != str(ctx.user.id) or time.time() - state["at"] > LASTS:
            return None
        known = {step.key for step in self.steps}
        return min(state["now"], len(self.steps) - 1), {key: raw for key, raw in state["sent"].items() if key in known}
