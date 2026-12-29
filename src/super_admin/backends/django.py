"""Django models."""

from __future__ import annotations

import datetime as dt
import os
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command, get_commands
from django.db import DataError, IntegrityError, connections, models, router, transaction
from django.db.models.fields.files import FieldFile
from django.urls import URLResolver, get_resolver, get_script_prefix
from django.utils import timezone

from ..files import Storage
from ..helpers import METHODS, Answer, Route, name_of, python_program, time_limit
from ..source import MAX_CHOICES, Backend, Field, Invalid, Query, Row, Source

_KINDS = [
    (models.BooleanField, "boolean"), (models.IntegerField, "integer"), (models.DecimalField, "decimal"),
    (models.FloatField, "decimal"), (models.DateTimeField, "datetime"), (models.DateField, "date"),
    (models.TimeField, "time"), (models.JSONField, "json"), (models.EmailField, "email"), (models.URLField, "url"),
    (models.TextField, "text"), (models.ImageField, "image"), (models.FileField, "file"),
]
_LOOKUPS = {
    "=": "", "!=": "", "<": "__lt", "<=": "__lte", ">": "__gt", ">=": "__gte", "in": "__in", "not in": "__in",
    "contains": "__icontains", "starts": "__istartswith", "ends": "__iendswith",
}


@contextmanager
def _reading() -> Iterator[None]:
    try:
        yield
    except (DataError, ValidationError, ValueError, OverflowError, ArithmeticError) as error:
        raise Invalid("The database can't compare with this value.") from error


class DjangoSource(Source):
    def __init__(self, model: type[models.Model]) -> None:
        self.model = model
        meta = model._meta
        assert meta.pk is not None
        self.pk, self.table = meta.pk.attname, meta.db_table
        name = str(meta.verbose_name_plural)
        self.title = name[:1].upper() + name[1:]
        self.slug = name.lower().replace(" ", "-") if name.isascii() else meta.model_name or ""
        self.fields: dict[str, Field] = {}
        for field in meta.concrete_fields:
            relation = isinstance(field, models.ForeignKey) and field.target_field.primary_key
            kind = "relation" if relation else next((kind for type_, kind in _KINDS if isinstance(field, type_)), "string")
            own_storage = isinstance(field, models.FileField) and field.storage is not default_storage
            if own_storage:
                kind = "string"  # The panel only writes to the default storage.
            folder = getattr(field, "upload_to", "")
            label = str(field.verbose_name) if field.verbose_name != "id" else "ID"
            self.fields[field.attname] = Field(
                field.attname,
                kind,
                label=label[:1].upper() + label[1:],
                nullable=field.null or (field.blank and kind in ("string", "text", "email", "url", "file", "image")),
                has_default=field.has_default(),
                max_length=field.max_length if kind in ("string", "text", "email", "url") else None,
                editable=field.editable and not field.primary_key and not own_storage,
                options=tuple((value, str(text)) for value, text in field.flatchoices),
                default=field.default if field.has_default() and not callable(field.default) else None,
                folder=folder.strip("/") if isinstance(folder, str) and "%" not in folder else "",
            )
        for many in meta.many_to_many:
            if many.remote_field.through._meta.auto_created:
                label = str(many.verbose_name)
                self.fields[many.name] = Field(many.name, "many", label=label[:1].upper() + label[1:], nullable=many.blank)

    def target(self, name: str) -> Source:
        return DjangoSource(self.model._meta.get_field(_name(self.model, name)).related_model)  # type: ignore[arg-type]

    def sibling(self, model: type[models.Model]) -> Source:
        return DjangoSource(model)

    @property
    def _rows(self) -> models.QuerySet[Any]:
        return self.model._default_manager.all()

    def _row(self, item: models.Model) -> Row:
        return {name: self._out(getattr(item, name)) for name, field in self.fields.items() if field.kind != "many"}

    @staticmethod
    def _out(value: Any) -> Any:
        if isinstance(value, FieldFile):
            return value.name or None
        if isinstance(value, dt.datetime) and timezone.is_aware(value):
            return timezone.localtime(value).replace(tzinfo=None)
        return value

    def _filtered(self, query: Query) -> models.QuerySet[Any]:
        rows = self._rows
        if query.search and query.search_fields:
            found = models.Q()
            for name in query.search_fields:
                found |= models.Q((f"{name}__icontains", query.search))
            rows = rows.filter(found)
        for name, op, value in query.conditions():
            if isinstance(value, dt.datetime) and timezone.is_naive(value) and _aware():
                value = timezone.make_aware(value)
            condition = {name + _LOOKUPS[op]: value}
            rows = rows.exclude(**condition) if op in ("!=", "not in") else rows.filter(**condition)
        return rows

    def sum(self, name: str, query: Query) -> Any:
        with _reading():
            return self._filtered(query).aggregate(total=models.Sum(name))["total"]

    def list(self, query: Query) -> tuple[list[Row], int]:
        with _reading():
            return self._list(query)

    def _list(self, query: Query) -> tuple[list[Row], int]:
        rows = self._filtered(query)
        total = rows.count() if query.counted else 0
        if query.sort:
            rows = rows.order_by(("-" if query.descending else "") + query.sort, "pk")
        else:
            rows = rows.order_by("pk")
        start = (query.page - 1) * query.per_page
        return [self._row(item) for item in rows[start : start + query.per_page]], total

    def values(self, *names: str) -> list[tuple[Any, ...]]:
        return [*self._rows.order_by("pk").values_list(*names)]

    def purge(self, ids: Iterable[Any]) -> None:
        self._rows.filter(pk__in=[*ids]).delete()

    def _find(self, pk: Any) -> Any:
        try:
            return self._rows.filter(pk=pk).first()
        except (ValueError, TypeError, ValidationError, OverflowError):
            return None

    def get(self, pk: Any) -> Row | None:
        item = self._find(pk)
        if item is None:
            return None
        row = self._row(item)
        for name, field in self.fields.items():
            if field.kind == "many":
                row[name] = [*getattr(item, name).order_by("pk").values_list("pk", flat=True)]
        return row

    def _save(self, item: models.Model, values: Row) -> None:
        many = {name: value for name, value in values.items() if self.fields[name].kind == "many"}
        plain = {name: value for name, value in values.items() if name not in many}
        for name, value in plain.items():
            field = self.fields[name]
            if isinstance(value, dt.datetime) and timezone.is_naive(value) and _aware():
                value = timezone.make_aware(value)
            if value is None and not self.model._meta.get_field(_name(self.model, name)).null and field.kind != "relation":
                value = ""
            setattr(item, name, value)
        checked = {_name(self.model, name) for name in plain}
        try:
            item.full_clean(exclude=[f.name for f in self.model._meta.fields if f.name not in checked])
            with transaction.atomic(using=router.db_for_write(self.model)):
                item.save()
                for name, value in many.items():
                    getattr(item, name).set(value)
        except ValidationError as error:
            attnames = {_name(self.model, name): name for name in plain}
            raise Invalid({attnames.get(n, "_form"): " ".join(texts) for n, texts in error.message_dict.items()}) from error
        except (IntegrityError, DataError) as error:
            raise Invalid("The database refused this: a value is already in use, or doesn't fit.") from error

    def _create(self, values: Row) -> Any:
        item = self.model()
        self._save(item, values)
        return item.pk

    def _restore(self, values: Row) -> None:
        pk = self._create(values)
        # Django sets the times of a new row itself.
        times = {
            name: timezone.make_aware(value) if timezone.is_naive(value) and _aware() else value
            for name, value in values.items() if isinstance(value, dt.datetime)
        }
        if times:
            self._rows.filter(pk=pk).update(**times)

    def _update(self, pk: Any, values: Row) -> None:
        if item := self._find(pk):
            self._save(item, values)

    def _swap(self, pk: Any, name: str, old: Any, new: Any) -> bool:
        new = timezone.make_aware(new) if isinstance(new, dt.datetime) and timezone.is_naive(new) and _aware() else new
        return self._rows.filter(**{"pk": pk, name + ("__isnull" if old is None else ""): old is None or old}).update(**{name: new}) == 1

    def _delete(self, pk: Any) -> None:
        if item := self._find(pk):
            try:
                with transaction.atomic(using=router.db_for_write(self.model)):
                    item.delete()
            except (models.ProtectedError, models.RestrictedError, IntegrityError) as error:
                raise Invalid("Other rows need this row, so it can't be deleted.") from error

    def _target(self, name: str) -> models.QuerySet[Any]:
        field = self.model._meta.get_field(_name(self.model, name))
        return field.related_model._default_manager.all()  # type: ignore[union-attr]

    def choices(self, name: str) -> list[tuple[Any, str]]:
        return [(item.pk, str(item)) for item in self._target(name)[:MAX_CHOICES]]

    def labels(self, name: str, ids: Iterable[Any]) -> dict[Any, str]:
        rows, valid = self._target(name), []
        for value in ids:
            try:
                valid.append(rows.model._meta.pk.to_python(value))
            except ValidationError:
                continue
        return {item.pk: str(item) for item in rows.filter(pk__in=valid)}

    def related(self, name: str, ids: Iterable[Any]) -> dict[Any, list[Any]]:
        found: dict[Any, list[Any]] = {}
        pairs = self._rows.filter(pk__in=[*ids]).exclude(**{name: None}).order_by("pk", name).values_list("pk", name)
        for row, other in pairs:
            found.setdefault(row, []).append(other)
        return found


def _name(model: type[models.Model], attname: str) -> str:
    """The name of the field: ``author`` for ``author_id``."""
    return next((f.name for f in model._meta.concrete_fields if f.attname == attname), attname)


def _aware() -> bool:
    from django.conf import settings

    return bool(settings.USE_TZ)


class DjangoBackend(Backend):
    style = "django"

    def source(self, model: type[models.Model]) -> Source:
        return DjangoSource(model)

    def system(self, name: str) -> Source:
        from ..contrib.django import models as own

        tables = {
            "users": own.User, "roles": own.Role, "permissions": own.Permission, "menu": own.Menu,
            "operation_log": own.OperationLog, "settings": own.Setting, "history": own.Change,
            "config": own.Config,
        }
        return DjangoSource(tables[name])

    def transaction(self) -> AbstractContextManager[Any]:
        return transaction.atomic()

    def now(self) -> dt.datetime:
        return (timezone.localtime().replace(tzinfo=None) if _aware() else dt.datetime.now()).replace(microsecond=0)

    def create_tables(self) -> None:
        call_command("migrate", "super_admin", verbosity=0, interactive=False)

    def release(self) -> None:
        connections.close_all()

    def shell(self, command: str) -> str:
        return f"python manage.py super_admin {command}"

    def databases(self) -> dict[str, Any]:
        return {name: name for name in connections}

    def run_sql(self, database: str, sql: str, limit: int, timeout: float) -> Answer:
        connection: Any = connections[database]
        with transaction.atomic(using=database), connection.cursor() as cursor:
            kind = "mariadb" if connection.vendor == "mysql" and connection.mysql_is_mariadb else connection.vendor
            with time_limit(kind, cursor.execute, connection.connection, timeout):
                cursor.execute(sql)
                if cursor.description:
                    return Answer([one[0] for one in cursor.description], [*cursor.fetchmany(limit)])
                return Answer(changed=cursor.rowcount)

    def models(self) -> dict[str, Any]:
        from django.apps import apps

        return {
            model._meta.label: model for model in apps.get_models()
            if model._meta.app_label != "super_admin" and not getattr(model._meta, "is_composite_pk", False)
        }

    def commands(self) -> dict[str, list[tuple[str, str]]]:
        groups: dict[str, list[tuple[str, str]]] = {}
        for name, app in sorted(get_commands().items()):
            if name not in ("runserver", "testserver"):  # They don't end.
                label = "Django" if app == "django.core" else str(app).removeprefix("django.contrib.")
                groups.setdefault(label, []).append((name, ""))
        return dict(sorted(groups.items(), key=lambda pair: pair[0] == "Django"))

    def program(self, words: list[str]) -> tuple[list[str], dict[str, str]]:
        from django.conf import settings

        module = getattr(settings, "SETTINGS_MODULE", None) or os.environ.get("DJANGO_SETTINGS_MODULE", "")
        return python_program(["-m", "django", *words], DJANGO_SETTINGS_MODULE=module)

    has_routes = True

    def routes(self) -> list[Route]:
        return [*_routes(get_resolver().url_patterns, "/", "")]


def _routes(patterns: Iterable[Any], prefix: str, space: str) -> Iterator[Route]:
    for one in patterns:
        path = prefix + str(one.pattern)
        if isinstance(one, URLResolver):
            yield from _routes(one.url_patterns, path, f"{space}{one.namespace}:" if one.namespace else space)
            continue
        view = getattr(one.callback, "view_class", None)
        methods = tuple(name for name in METHODS if hasattr(view, name.lower())) if view else ()
        if one.name == "super-admin":
            path = prefix + "*"
        yield Route(methods, path, space + one.name if one.name else "", name_of(one.callback))


class DjangoStorage(Storage):
    """Django's default storage. Files have a public address when it gives one, as MEDIA_URL does."""

    def save(self, path: str, data: bytes) -> str:
        return default_storage.save(path, ContentFile(data))

    def read(self, path: str) -> bytes | None:
        if not default_storage.exists(path):
            return None
        with default_storage.open(path) as file:
            return file.read()

    def delete(self, path: str) -> None:
        default_storage.delete(path)

    def url(self, path: str) -> str:
        # Without MEDIA_URL a file system storage has no address: it gives the root of the site.
        private = getattr(default_storage, "base_url", "-") in (None, "", get_script_prefix())
        return "" if private else default_storage.url(path)
