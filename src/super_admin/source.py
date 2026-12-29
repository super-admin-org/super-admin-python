"""What the panel needs from an ORM. A backend implements ``Backend`` and ``Source``."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from contextlib import AbstractContextManager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .helpers import Answer, Route
    from .history import Recorder

MAX_CHOICES = 1000

Row = dict[str, Any]
Condition = tuple[Any, ...]
"""A field and its value, or a field, one of OPERATORS and a value."""
OPERATORS = ("=", "!=", "<", "<=", ">", ">=", "in", "not in", "contains", "starts", "ends")

recording: ContextVar[Recorder | None] = ContextVar("super_admin_recording", default=None)
"""What keeps the changes of the running request in the change history."""


class Invalid(Exception):
    """Refuses a form. ``errors`` maps field names to messages; ``_form`` is the form as a whole."""

    def __init__(self, errors: dict[str, str] | str) -> None:
        self.errors = {"_form": errors} if isinstance(errors, str) else errors
        super().__init__("; ".join(self.errors.values()))


@dataclass(frozen=True)
class Field:
    name: str
    kind: str
    """string, text, integer, decimal, boolean, date, datetime, time, email, url, json,
    relation (one row of another table), many (rows of another table), file or image (the path of an upload)."""
    label: str = ""
    nullable: bool = False
    has_default: bool = False
    max_length: int | None = None
    editable: bool = True
    options: tuple[tuple[str, str], ...] = ()
    default: Any = None
    """What a new form starts with."""
    folder: str = ""
    """Where the uploads of a file field go."""


@dataclass(frozen=True)
class Query:
    search: str = ""
    search_fields: tuple[str, ...] = ()
    filters: tuple[Condition, ...] = ()
    """All must hold. In a pair, a list holds the values the field may have. ``!=`` and ``not in`` find empty fields too.
    ``contains``, ``starts`` and ``ends`` ignore case."""
    sort: str = ""
    descending: bool = False
    page: int = 1
    per_page: int = 20
    counted: bool = True
    """Whether the number of rows is needed."""

    def conditions(self) -> list[tuple[str, str, Any]]:
        """The filters, each with its operator."""
        return [
            (one[0], one[1], one[2]) if len(one) == 3 else (one[0], "in" if isinstance(one[1], (list, tuple)) else "=", one[1])
            for one in self.filters
        ]


class Source(ABC):
    """Reads and writes the rows of one model. Rows are dictionaries: a relation holds an ID, ``many`` a list of IDs."""

    pk: str
    title: str
    slug: str
    table: str
    fields: dict[str, Field]

    @abstractmethod
    def list(self, query: Query) -> tuple[list[Row], int]:
        """The rows of one page, without ``many`` fields, and the number of rows on all pages, or 0 when it isn't counted.
        Raises Invalid when a filter's value doesn't fit its field."""

    @abstractmethod
    def sum(self, name: str, query: Query) -> Any:
        """The sum of a number field over the rows of all pages, or None when there are none."""

    @abstractmethod
    def get(self, pk: Any) -> Row | None:
        """One row with its ``many`` fields, or None, also when ``pk`` can't be an ID."""

    @abstractmethod
    def values(self, *names: str) -> list[tuple[Any, ...]]:
        """These fields of every row, in the order of the IDs."""

    # A request's changes go through its recorder, which writes them to the change history. Backends have the methods with "_".

    def create(self, values: Row) -> Any:
        """Returns the new ID. Raises Invalid when the database refuses the row."""
        recorder = recording.get()
        return recorder.create(self, values) if recorder else self._create(values)

    def update(self, pk: Any, values: Row) -> None:
        recorder = recording.get()
        recorder.update(self, pk, values) if recorder else self._update(pk, values)

    def swap(self, pk: Any, name: str, old: Any, new: Any) -> bool:
        """Changes one value if it is still ``old``, in one statement: of two requests at the same time, one gets True."""
        recorder = recording.get()
        return recorder.swap(self, pk, name, old, new) if recorder else self._swap(pk, name, old, new)

    def delete(self, pk: Any) -> None:
        recorder = recording.get()
        recorder.delete(self, pk) if recorder else self._delete(pk)

    @abstractmethod
    def _create(self, values: Row) -> Any: ...

    @abstractmethod
    def _update(self, pk: Any, values: Row) -> None: ...

    @abstractmethod
    def _swap(self, pk: Any, name: str, old: Any, new: Any) -> bool: ...

    @abstractmethod
    def _delete(self, pk: Any) -> None: ...

    def _restore(self, values: Row) -> None:
        """Inserts a deleted row again, with its ID and the time it was created."""
        self._create(values)

    @abstractmethod
    def purge(self, ids: Iterable[Any]) -> None:
        """Deletes rows of a log in one statement. The change history doesn't keep this."""

    def cast(self, name: str, value: Any) -> Any:
        """A value from JSON, such as the text of a UUID, as the type of the field."""
        return value

    @abstractmethod
    def choices(self, name: str) -> list[tuple[Any, str]]:
        """At most MAX_CHOICES rows a relation can point at, as pairs of ID and label."""

    @abstractmethod
    def labels(self, name: str, ids: Iterable[Any]) -> dict[Any, str]:
        """The labels of these related rows. IDs that don't exist are left out."""

    @abstractmethod
    def related(self, name: str, ids: Iterable[Any]) -> dict[Any, list[Any]]:
        """For each of these rows, the IDs in its ``many`` field ``name``. Rows without any may be left out."""

    @abstractmethod
    def target(self, name: str) -> Source:
        """The source of the model that a relation or a ``many`` field points at."""

    @abstractmethod
    def sibling(self, model: Any) -> Source:
        """The source of another model of the same database."""

    def find(self, name: str, value: Any) -> Row | None:
        rows, _ = self.list(Query(filters=((name, value),), per_page=1))
        return rows[0] if rows else None

    def count(self) -> int:
        return self.list(Query(per_page=1))[1]


class Limited(Source):
    """The rows of a source whose field ``name`` has one of the values in ``allowed``. None allows every row."""

    def __init__(self, source: Source, name: str, allowed: Iterable[Any] | None) -> None:
        self.inner, self.name, self.allowed = source, name, None if allowed is None else [*allowed]
        self.pk, self.title, self.slug, self.table, self.fields = source.pk, source.title, source.slug, source.table, source.fields

    def _within(self, query: Query) -> Query:
        return query if self.allowed is None else replace(query, filters=(*query.filters, (self.name, "in", self.allowed)))

    def list(self, query: Query) -> tuple[list[Row], int]:
        return self.inner.list(self._within(query))

    def sum(self, name: str, query: Query) -> Any:
        return self.inner.sum(name, self._within(query))

    def get(self, pk: Any) -> Row | None:
        row = self.inner.get(pk)
        return row if row and (self.allowed is None or row[self.name] in self.allowed) else None

    def values(self, *names: str) -> list[tuple[Any, ...]]:
        at = len(names)
        return [one[:at] for one in self.inner.values(*names, self.name) if self.allowed is None or one[at] in self.allowed]

    def create(self, values: Row) -> Any:
        return self.inner.create(values)

    def update(self, pk: Any, values: Row) -> None:
        self.inner.update(pk, values)

    def swap(self, pk: Any, name: str, old: Any, new: Any) -> bool:
        return self.inner.swap(pk, name, old, new)

    def delete(self, pk: Any) -> None:
        self.inner.delete(pk)

    def _create(self, values: Row) -> Any:
        return self.inner._create(values)

    def _update(self, pk: Any, values: Row) -> None:
        self.inner._update(pk, values)

    def _swap(self, pk: Any, name: str, old: Any, new: Any) -> bool:
        return self.inner._swap(pk, name, old, new)

    def _delete(self, pk: Any) -> None:
        self.inner._delete(pk)

    def purge(self, ids: Iterable[Any]) -> None:
        self.inner.purge(ids)

    def choices(self, name: str) -> list[tuple[Any, str]]:
        return self.inner.choices(name)

    def labels(self, name: str, ids: Iterable[Any]) -> dict[Any, str]:
        return self.inner.labels(name, ids)

    def related(self, name: str, ids: Iterable[Any]) -> dict[Any, list[Any]]:
        return self.inner.related(name, ids)

    def target(self, name: str) -> Source:
        return self.inner.target(name)

    def sibling(self, model: Any) -> Source:
        return self.inner.sibling(model)


class Owned(Limited):
    """The rows an admin reaches: those of the owners in ``allowed``. A new row belongs to the admin who creates it."""

    def __init__(self, source: Source, name: str, allowed: Iterable[Any] | None, user: Any) -> None:
        super().__init__(source, name, allowed)
        self.user = user

    def create(self, values: Row) -> Any:
        if values.get(self.name) is None:
            values = {**values, self.name: self.user}
        return super().create(self._checked(values))

    def update(self, pk: Any, values: Row) -> None:
        super().update(pk, self._checked(values))

    def _checked(self, values: Row) -> Row:
        if self.allowed is not None and self.name in values and values[self.name] not in self.allowed:
            raise Invalid({self.name: "You may only give rows to yourself or to the users below you."})
        return values


class Backend(ABC):
    @abstractmethod
    def source(self, model: Any) -> Source: ...

    @abstractmethod
    def system(self, name: str) -> Source:
        """One of the panel's own tables: users, roles, permissions, menu, operation_log, settings or history."""

    @abstractmethod
    def transaction(self) -> AbstractContextManager[Any]: ...

    def now(self) -> datetime:
        """The time as the panel's tables hold it."""
        return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    @abstractmethod
    def create_tables(self) -> None:
        """Creates the panel's tables that don't exist yet."""

    def release(self) -> None:
        """Gives back the connections of this thread, which is about to end or to wait."""
        return

    # For the helpers and the generator

    style = ""
    """``django`` or ``sqlalchemy``: what the generator writes."""

    def shell(self, command: str) -> str:
        """The line for a terminal that runs a command of the panel."""
        return f"python -m super_admin {command} yourapp:admin"

    def databases(self) -> dict[str, Any]:
        """The databases of the terminal, by name."""
        return {}

    def run_sql(self, database: Any, sql: str, limit: int, timeout: float) -> Answer:
        """Runs one statement in a transaction, and reads at most ``limit`` rows."""
        raise NotImplementedError

    def models(self) -> dict[str, Any]:
        """The models of the application, by the name that ``model`` takes."""
        return {}

    def model(self, name: str) -> Any:
        """A model by its name in ``models``, or by its class name when only one has it."""
        known = self.models()
        fits = [known[name]] if name in known else [one for one in known.values() if one.__name__ == name]
        if len(fits) != 1:
            raise ValueError(f"There is {'more than one' if fits else 'no'} model {name}. There are: {', '.join(sorted(known)) or 'none'}.")
        return fits[0]

    def commands(self) -> dict[str, list[tuple[str, str]]] | None:
        """The names and help texts of the framework's commands, in groups, or None when it has none."""
        return None

    def program(self, words: list[str]) -> tuple[list[str], dict[str, str]]:
        """The arguments and environment variables of the program that runs a command of the framework."""
        raise NotImplementedError

    has_routes = False
    """Whether ``routes`` tells the routes of the application. They can't be read while the application still loads."""

    def routes(self) -> list[Route] | None:
        return None


def is_secret(name: str) -> bool:
    """Whether a field holds something the panel must not show or log."""
    return any(word in name.lower() for word in ("password", "secret", "token", "api_key", "private_key", "recovery_code"))


def headline(name: str) -> str:
    """``created_at`` becomes ``Created at``."""
    text = name.removesuffix("_id").replace("_", " ").strip()
    return "ID" if text == "id" else text[:1].upper() + text[1:]
