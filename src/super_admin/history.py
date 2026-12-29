"""The change history: the old and new values of every row that admins change in the panel, and putting the old ones back."""

from __future__ import annotations

import datetime as dt
import json
import logging
import secrets
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from markupsafe import Markup

from . import system
from .files import Storage, is_link
from .forms import Form, HasMany, parse
from .hierarchy import INVALID_PARENT, UserTree
from .http import Response, Stop
from .lists import Filter
from .resource import Column, Resource
from .security import hash_password
from .sensitive import MASK, masked
from .source import Invalid, Query, Row, Source

if TYPE_CHECKING:
    from .admin import Admin, Context

log = logging.getLogger("super_admin")

CREATED, UPDATED, DELETED, FILE = "created", "updated", "deleted", "file"
LABELS = {CREATED: "Created", UPDATED: "Changed", DELETED: "Deleted", FILE: "File deleted"}
COLORS = {CREATED: "success", UPDATED: "info", DELETED: "danger", FILE: "warning"}
NEVER = frozenset(("updated_at", "remember_token", "two_factor_confirmed_at", "two_factor_step"))
"""Fields that change by themselves, or that mean nothing without a secret."""
TRASH = "admin-trash/"
"""The folder of the deleted uploads in the trash."""
_SYSTEM = {"users": "User", "roles": "Role", "permissions": "Permission", "menu": "Menu item", "settings": "Panel setting"}


@dataclass
class Tracked:
    """A table whose changes the history keeps."""

    source: Source
    title: str
    secrets: set[str] = field(default_factory=set)
    """Fields with a password input."""
    resource: Resource | None = None
    page: str = ""
    """The slug of the panel's own page for the table."""


def tracked(admin: Admin) -> dict[str, Tracked]:
    """By table: the panel's own, those of the resources and of the rows in their forms, and those of ``Admin.track``."""
    found: dict[str, Tracked] = {}
    for name, title in _SYSTEM.items():
        source = admin.backend.system(name)
        own = system.users_page(admin.backend, None, True) if name == "users" and admin.storage else None  # For the avatars.
        found[source.table] = Tracked(source, title, {"password"} if name == "users" else set(), own, f"auth/{name}")
    for resource in admin.resources.values():
        if not resource.history:
            continue
        parts: list[tuple[Any, str, Form, Resource | None]] = [(resource.source, resource.title, resource.form, resource)]
        for item, form in resource.form.nested.values():
            if isinstance(item, HasMany):
                source: Any = form.source
                parts.append((source, item.label or source.title, form, None))
        for source, name, form, own in parts:
            one = found.setdefault(source.table, Tracked(source, name, resource=own))
            one.resource = one.resource or own
            one.secrets |= {item.name for item in form.inputs if form.kind(item) == "password"}
    for source in admin.more_tracked:
        found.setdefault(source.table, Tracked(source, source.title))
    return found


def encode(value: Any) -> Any:
    """The value as JSON holds it. One that JSON can't hold counts as a secret."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): encode(one) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode(one) for one in value]
    return str(value) if isinstance(value, (Decimal, uuid.UUID)) else MASK


def _decode(source: Source, values: Row) -> Row:
    """The kept values as the source takes them. Fields that the model no longer has are left out."""
    found: Row = {}
    for name, value in values.items():
        if name not in source.fields:
            continue
        kind = source.fields[name].kind
        try:
            if kind == "many":
                value = [*source.labels(name, value or [])]  # Without rows that are gone.
            elif value is not None and kind in ("integer", "decimal", "date", "datetime", "time"):
                value = parse(kind, str(value))
            elif value is not None and kind not in ("json", "boolean"):
                value = source.cast(name, value)
        except ValueError as error:
            raise Invalid(f'The old value of "{name}" no longer fits its field.') from error
        found[name] = value
    return found


class Recorder:
    """Writes what one request changes to the history, in the same transaction: a change that can't be kept isn't saved."""

    def __init__(self, admin: Admin, ctx: Context) -> None:
        self.admin, self.ctx, self.backend = admin, ctx, admin.backend
        self.log, self.tables = admin.backend.system("history"), tracked(admin)
        self.batch, self.rollback_of = str(uuid.uuid4()), None
        self.keeps_files = admin.trash is not None

    def _kept(self, table: str, values: Row, row: Row) -> str:
        """The values as JSON, without secrets. ``row`` is the whole row."""
        mask, secret, kept = self.admin.mask_secrets, self.tables[table].secrets, {}
        for name, value in values.items():
            hide = value not in (None, "") and (name in secret or (name == "value" and mask.names_secret(row)))
            kept[name] = MASK if hide else mask.clean(name, encode(value))
        return json.dumps(kept, ensure_ascii=False)

    def write(self, action: str, table: str, pk: Any, old: str | None, new: str | None) -> None:
        request, user = self.ctx.request, self.ctx.user
        assert user is not None
        self.log._create({
            "batch": self.batch, "user_id": user.id, "user_name": user.name[:255], "ip": request.ip[:45],
            "path": f"{request.method} {(request.base + request.path).strip('/')}"[:255], "action": action, "subject_type": table[:190],
            "subject_id": str(pk)[:190], "old_values": old, "new_values": new, "rollback_of": self.rollback_of,
        })

    def create(self, source: Source, values: Row) -> Any:
        source = getattr(source, "inner", source)
        if source.table not in self.tables:
            return source._create(values)
        with self.backend.transaction():
            pk = source._create(values)
            self._added(source, pk)
        return pk

    def restore(self, source: Source, values: Row) -> None:
        with self.backend.transaction():
            source._restore(values)
            self._added(source, values[source.pk])

    def _added(self, source: Source, pk: Any) -> None:
        row = _get(source, pk) or {}
        self.write(CREATED, source.table, pk, None, self._kept(source.table, _usual(row), row))

    def update(self, source: Source, pk: Any, values: Row) -> None:
        source = getattr(source, "inner", source)
        if source.table not in self.tables:
            return source._update(pk, values)
        with self.backend.transaction():
            before = _get(source, pk)
            source._update(pk, values)
            after = _get(source, pk)
            if before and after:
                self._changed(source, pk, before, after, values)
        return None

    def _changed(self, source: Source, pk: Any, before: Row, after: Row, names: Iterable[str]) -> None:
        changed = [name for name in names if name not in NEVER and before.get(name) != after.get(name)]
        if changed:
            old, new = (self._kept(source.table, {name: row[name] for name in changed}, row) for row in (before, after))
            self.write(UPDATED, source.table, pk, old, new)

    def swap(self, source: Source, pk: Any, name: str, old: Any, new: Any) -> bool:
        source = getattr(source, "inner", source)
        with self.backend.transaction():
            done = source._swap(pk, name, old, new)
            if done and source.table in self.tables:
                self._changed(source, pk, {name: old}, {name: new}, [name])
        return done

    def delete(self, source: Source, pk: Any) -> None:
        source = getattr(source, "inner", source)
        if source.table not in self.tables:
            return source._delete(pk)
        with self.backend.transaction():
            row = _get(source, pk)
            source._delete(pk)
            if row:
                self.write(DELETED, source.table, pk, self._kept(source.table, _usual(row), row), None)
        return None

    def trash(self, storage: Storage, path: str) -> None:
        """Moves a deleted upload to the trash, so that a rollback can put it back."""
        trash = self.admin.trash
        assert trash is not None
        data = storage.read(path)
        if data is not None:
            kept = trash.save(f"{TRASH}{secrets.token_hex(16)}-{path.rsplit('/', 1)[-1]}", data)
            self.write(FILE, "file", path, json.dumps({"path": path, "trash_path": kept}, ensure_ascii=False), None)
        storage.delete(path)


def _get(source: Source, pk: Any) -> Row | None:
    """The row, with the IDs of its links in one order."""
    row = source.get(pk)
    for name, field_ in source.fields.items() if row else ():
        if field_.kind == "many":
            row[name] = sorted(row[name], key=lambda one: (len(str(one)), str(one)))  # type: ignore[index]
    return row


def _usual(row: Row) -> Row:
    return {name: value for name, value in row.items() if name not in NEVER}


def values_of(text: str | None) -> Row:
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


# Rolling back


def same(now: Any, then: Any) -> bool:
    """Whether a field still has the value that the history kept. A database may drop the fraction of a second, or add zeros."""
    if now == then:
        return True
    if isinstance(now, list) and isinstance(then, list):
        return sorted(map(str, now)) == sorted(map(str, then))
    if any(isinstance(one, (bool, dict, list)) or one is None for one in (now, then)):
        return False
    left, right = str(now), str(then)
    try:
        return abs(dt.datetime.fromisoformat(left) - dt.datetime.fromisoformat(right)) < dt.timedelta(seconds=1)
    except (ValueError, TypeError):
        pass
    try:
        return "." in left + right and Decimal(left) == Decimal(right)
    except ArithmeticError:
        return False


class Rollback:
    """Puts the old values of some changes back: all of them, or none."""

    def __init__(self, admin: Admin, ctx: Context, recorder: Recorder, changes: Iterable[Row]) -> None:
        self.admin, self.ctx, self.recorder = admin, ctx, recorder
        self.changes = sorted(changes, key=lambda one: one["id"], reverse=True)
        self.notes: list[str] = []
        """What couldn't be put back, such as a password."""
        self.unused: list[str] = []

    def _table(self, change: Row) -> Tracked:
        found = self.recorder.tables.get(change["subject_type"])
        if found is None:
            raise Invalid(f'The panel doesn\'t keep changes of "{change["subject_type"]}" now.')
        return found

    def conflicts(self) -> list[str]:
        """What changed again after the changes, which a rollback would overwrite."""
        found: list[str] = []
        seen: set[tuple[str, ...]] = set()
        """The rows and fields that a newer change of the same rollback puts back first."""
        for change in self.changes:
            row = (change["subject_type"], change["subject_id"])
            if change["action"] == DELETED:
                seen.add(row)
            if change["action"] == FILE or row in seen:
                continue
            table, label = self._table(change), title(self.recorder.tables, change)
            now = table.source.get(change["subject_id"])
            if now is None:
                found.append(f"{label} no longer exists.")
                seen.add(row)
                continue
            for name, value in values_of(change["new_values"]).items():
                known = name in now and name not in NEVER and not masked(value)
                if known and (*row, name) not in seen and not same(encode(now[name]), value):
                    found.append(f"{label}: {name}")
                seen.add((*row, name))
        return found

    def run(self) -> None:
        put: list[str] = []
        storage, trash, recorder = self.admin.storage, self.admin.trash, self.recorder
        try:
            with self.admin.backend.transaction():
                for change in self.changes:
                    # Of two rollbacks at the same time, one stops here.
                    if not recorder.log.swap(change["id"], "rolled_back_at", None, self.admin.backend.now()):
                        raise Invalid("This was already rolled back.")
                    recorder.rollback_of = change["id"]
                    if change["action"] == FILE:
                        self._put_file(change, put)
                    else:
                        self._put_row(change)
                if not system.administrators(self.admin.backend):
                    raise Invalid("No administrator would be left.")
        except BaseException:
            for path in put:
                assert storage is not None
                storage.delete(path)
            raise
        finally:
            recorder.rollback_of = None
        for path in dict.fromkeys(self.unused):
            if storage and trash and path not in put and not is_link(path):
                try:
                    recorder.trash(storage, path)
                except Exception:
                    log.warning("Super Admin: the file %s wasn't moved to the trash.", path, exc_info=True)

    def _put_file(self, change: Row, put: list[str]) -> None:
        kept = values_of(change["old_values"])
        path, storage, trash = str(kept.get("path")), self.admin.storage, self.admin.trash
        data = trash.read(str(kept.get("trash_path"))) if trash else None
        if storage is None or data is None:
            raise Invalid(f"The deleted file {path} is no longer in the trash.")
        if storage.read(path) is not None:
            raise Invalid(f"Another file is now at {path}.")
        saved = storage.save(path, data)
        put.append(saved)
        if saved != path:
            raise Invalid(f"The storage can't put a file back at {path}.")

    def _put_row(self, change: Row) -> None:
        table, label, pk = self._table(change), title(self.recorder.tables, change), change["subject_id"]
        source, old, new = table.source, values_of(change["old_values"]), values_of(change["new_values"])
        users = source.table == self.admin.backend.system("users").table
        now = source.get(pk)
        if change["action"] not in (CREATED, UPDATED, DELETED):
            raise Invalid(f'The panel can\'t roll back a change of the kind "{change["action"]}".')
        if change["action"] == DELETED:
            if now is not None:
                raise Invalid(f"{label} already exists again.")
            for name in [name for name in old if masked(old[name])]:
                del old[name]
                if users and name == "password":
                    old[name] = hash_password(secrets.token_urlsafe(32))
                    self.notes.append(f"{label} has a random password now. Set a new one before the user logs in.")
                else:
                    self.notes.append(f'{label}: "{name}" is a secret and was never stored, so it is empty now.')
            self._check_files(table, label, old)
            self.recorder.restore(source, _decode(source, old))
        elif now is None:
            raise Invalid(f"{label} no longer exists.")
        elif change["action"] == CREATED:
            assert self.ctx.user is not None
            if users and pk == str(self.ctx.user.id):
                raise Invalid("You can't roll back the creation of your own account.")
            own = system.PLACED.get(table.page)
            if own and (deleting := own(self.admin.backend, self.ctx.hierarchy).deleting):
                deleting(now)
            source.delete(now[source.pk])
            self._unused(table, now, {})
        else:
            for name in [name for name in old if masked(old[name]) or masked(new.get(name))]:
                del old[name]
                self.notes.append(f'{label}: "{name}" is a secret and was never stored, so it keeps its current value.')
            self._check_files(table, label, old)
            if old:
                source.update(now[source.pk], _decode(source, old))
            self._unused(table, now, old)
        if users and "parent_id" in old and not UserTree(self.admin.backend).fits(now["id"] if now else old["id"]):
            raise Invalid(INVALID_PARENT)

    def _unused(self, table: Tracked, before: Row, after: Row) -> None:
        """Remembers the files that the row had and nothing needs now."""
        if table.resource:
            every = {item.name: None for item in table.resource.form.uploads}
            self.unused += table.resource._unused(before, after or every)

    def _check_files(self, table: Tracked, label: str, values: Row) -> None:
        uploads = {item.name for item in table.resource.form.uploads} if table.resource else set()
        if self.admin.trash is None and any(values.get(name) for name in uploads):
            self.notes.append(f"{label}: this panel has no trash, so a file that was deleted is gone.")


# The pages


def title(tables: dict[str, Tracked], change: Row) -> str:
    """Names the row of a change, such as ``Posts #3``."""
    if change["action"] == FILE:
        return str(values_of(change["old_values"]).get("path") or change["subject_id"])
    known = tables.get(change["subject_type"])
    return f"{known.title if known else change['subject_type']} #{change['subject_id']}"


def _text(value: Any) -> str:
    if value is None or value == []:
        return "—"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _rows(change: Row, source: Source | None) -> list[Row]:
    """The values before and after, for the page of a change."""
    if change["action"] == FILE:
        return [{"field": "file", "old": title({}, change), "new": "—"}]
    old, new = values_of(change["old_values"]), values_of(change["new_values"])

    def text(values: Row, name: str) -> str:
        value = values.get(name)
        if isinstance(value, list) and value and source and name in source.fields and source.fields[name].kind == "many":
            known = {str(pk): label for pk, label in source.labels(name, value).items()}
            return ", ".join(known.get(str(pk), f"#{pk}") for pk in value)
        return _text(value)

    return [{"field": name, "old": text(old, name), "new": text(new, name)} for name in {**old, **new}]


def resource(admin: Admin) -> Resource:
    """The list of the changes."""
    tables = tracked(admin)

    def state(row: Row) -> str:
        return "Rolled back" if row["rolled_back_at"] else f"Rollback of #{row['rollback_of']}" if row["rollback_of"] else ""

    def fields(row: Row) -> str:
        if row["action"] != UPDATED:  # A new or deleted row has every field.
            return ""
        names = ", ".join(values_of(row["new_values"]))
        return names if len(names) <= 60 else names[:59] + "…"

    return Resource(
        admin.backend.system("history"), slug="auth/history", title="Change history", read_only=True,
        list=[
            "id", Column("created_at", "When"), Column("user_name", "Who"),
            Column("action", "Change", display=lambda row: Markup('<span class="badge bg-{}">{}</span>').format(
                COLORS.get(row["action"], "primary"), LABELS.get(row["action"], row["action"]),
            )),
            Column("record", "Record", display=lambda row: title(tables, row)), Column("fields", "Changed fields", display=fields),
            Column("ip", "IP"), Column("state", "State", display=state),
        ],
        show=["id"], search=["user_name", "subject_id", "ip"],
        filters=[
            Filter("user_name", label="Who"), Filter("action", "equal", label="Change", options=[*LABELS.items()]),
            Filter("subject_type", "equal", label="Model", options=[(table, one.title) for table, one in tables.items()]),
            Filter("subject_id", "equal", label="Record ID"), Filter("created_at", label="When"),
        ],
    )


def page(admin: Admin, ctx: Context, pk: str, rest: list[str]) -> Response:
    """One change, and its rollback."""
    history = admin.backend.system("history")
    change = history.get(pk)
    if change is None:
        raise Stop(404, "Change not found", "It may have been deleted.")
    if not rest and ctx.request.method == "GET":
        return _show(admin, ctx, change)
    if rest != ["rollback"] or ctx.request.method != "POST":
        raise Stop(404, "Page not found", "The panel has no page with this address.")
    scope, batch = ctx.request.value("scope"), _batch(history, change)
    if scope == "entry":
        changes = [change, *_files(change, batch)] if change["rolled_back_at"] is None else []
    elif scope == "batch":
        changes = [one for one in batch if one["rolled_back_at"] is None]
    else:
        return _show(admin, ctx, change, "Choose what to roll back.")
    if not changes:
        return _show(admin, ctx, change, "This was already rolled back.")
    rollback = Rollback(admin, ctx, ctx.recorder or Recorder(admin, ctx), changes)
    try:
        if ctx.request.value("confirmed") != "1" and (conflicts := rollback.conflicts()):
            return _show(admin, ctx, change, conflicts=conflicts, scope=scope)
        rollback.run()
    except Invalid as invalid:
        return _show(admin, ctx, change, f"Nothing was rolled back. {invalid}")
    ctx.session.notice, ctx.dirty = " ".join(["Rolled back.", *rollback.notes])[:500], True
    return Response.redirect(ctx.request.url(f"/auth/history/{change['id']}"))


def _batch(history: Source, change: Row) -> list[Row]:
    """The changes of the same request, oldest first."""
    return history.list(Query(filters=(("batch", change["batch"]),), sort="id", per_page=10_000, counted=False))[0]


def _files(change: Row, batch: list[Row]) -> list[Row]:
    """The uploads that the same request deleted and that the change names, so that rolling back a row brings its files back too."""
    old = change["old_values"] or ""
    return [
        one for one in batch if one["action"] == FILE and one["rolled_back_at"] is None and one["id"] != change["id"]
        and json.dumps(title({}, one), ensure_ascii=False)[1:-1] in old
    ]


def _show(
    admin: Admin, ctx: Context, change: Row, error: str = "", conflicts: Iterable[str] = (), scope: str = "",
) -> Response:
    tables, address = tracked(admin), ctx.request.url("/auth/history")
    history = admin.backend.system("history")
    batch = _batch(history, change)
    known = tables.get(change["subject_type"])

    def when(value: dt.datetime | None) -> str:
        return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""

    name = f"{LABELS.get(change['action'], change['action'])}: {title(tables, change)}"
    return admin.render(ctx, "history.html", {
        "title": name, "error": error, "back": address, "action": f"{address}/{change['id']}/rollback",
        "when": when(change["created_at"]), "who": change["user_name"] or "—", "ip": change["ip"], "path": change["path"],
        "rolled_back": when(change["rolled_back_at"]), "rollback_of": change["rollback_of"] or "",
        "undone": f"{address}/{change['rollback_of']}", "rows": _rows(change, known.source if known else None),
        "batch": [
            {
                "name": f"{LABELS.get(one['action'], one['action'])}: {title(tables, one)}", "url": f"{address}/{one['id']}",
                "current": one["id"] == change["id"],
            }
            for one in batch
        ],
        "all": any(one["rolled_back_at"] is None for one in batch), "conflicts": [*conflicts], "scope": scope,
    }, 422 if error else 200, manual="auth/history/show")


# The command


def prune(admin: Admin, days: int) -> int:
    """Deletes the changes older than this many days, with their files in the trash. Those can't be rolled back any more."""
    history, before, count = admin.backend.system("history"), admin.backend.now() - dt.timedelta(days=days), 0
    while True:
        rows, _ = history.list(Query(filters=(("created_at", "<", before),), sort="id", per_page=500, counted=False))
        if not rows:
            return count
        for row in rows:
            path = values_of(row["old_values"]).get("trash_path") if row["action"] == FILE else None
            if path and admin.trash:
                try:
                    admin.trash.delete(str(path))
                except Exception:
                    log.warning("Super Admin: the file %s stays in the trash.", path, exc_info=True)
        history.purge([row["id"] for row in rows])
        count += len(rows)
