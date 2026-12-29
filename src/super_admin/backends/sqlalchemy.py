"""SQLAlchemy 2 models, for FastAPI, Flask and every framework without an ORM of its own."""

from __future__ import annotations

import datetime as dt
import operator
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, StatementError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from ..helpers import Answer, time_limit
from ..source import MAX_CHOICES, Backend, Field, Invalid, Query, Row, Source, headline

REFUSED = "The database refused this: a value is already in use, or other rows need this row."


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


class Base(DeclarativeBase):
    """The panel's tables. Add ``Base.metadata`` to Alembic's ``target_metadata`` to manage them with migrations."""


def _pivot(table: str, first: str, first_table: str, second: str, second_table: str) -> sa.Table:
    return sa.Table(
        table,
        Base.metadata,
        sa.Column(first, sa.ForeignKey(f"{first_table}.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(second, sa.ForeignKey(f"{second_table}.id", ondelete="CASCADE"), primary_key=True),
    )


class _Times:
    created_at: Mapped[dt.datetime | None] = mapped_column(default=_now)
    updated_at: Mapped[dt.datetime | None] = mapped_column(default=_now, onupdate=_now)


class AdminPermission(_Times, Base):
    __tablename__ = "admin_permissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50), unique=True)
    slug: Mapped[str] = mapped_column(sa.String(50), unique=True)
    http_method: Mapped[str | None] = mapped_column(sa.String(255))
    http_path: Mapped[str | None] = mapped_column(sa.Text)


class AdminRole(_Times, Base):
    __tablename__ = "admin_roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50), unique=True)
    slug: Mapped[str] = mapped_column(sa.String(50), unique=True)
    level: Mapped[int] = mapped_column(default=0)
    permissions: Mapped[list[AdminPermission]] = relationship(
        secondary=_pivot("admin_role_permissions", "role_id", "admin_roles", "permission_id", "admin_permissions")
    )


class AdminUser(_Times, Base):
    __tablename__ = "admin_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(sa.String(190), unique=True)
    password: Mapped[str] = mapped_column(sa.String(255))
    name: Mapped[str] = mapped_column(sa.String(255))
    avatar: Mapped[str | None] = mapped_column(sa.String(255))
    two_factor_secret: Mapped[str | None] = mapped_column(sa.Text)
    two_factor_recovery_codes: Mapped[str | None] = mapped_column(sa.Text)
    two_factor_confirmed_at: Mapped[dt.datetime | None] = mapped_column()
    two_factor_step: Mapped[int | None] = mapped_column()
    parent_id: Mapped[int | None] = mapped_column(index=True)
    inherit_permissions: Mapped[bool | None] = mapped_column()
    inherit_rows: Mapped[bool | None] = mapped_column()
    limit_users: Mapped[bool | None] = mapped_column()
    roles: Mapped[list[AdminRole]] = relationship(
        secondary=_pivot("admin_role_users", "role_id", "admin_roles", "user_id", "admin_users")
    )
    permissions: Mapped[list[AdminPermission]] = relationship(
        secondary=_pivot("admin_user_permissions", "user_id", "admin_users", "permission_id", "admin_permissions")
    )


class AdminMenu(_Times, Base):
    __tablename__ = "admin_menu"
    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int] = mapped_column(default=0)
    order: Mapped[int] = mapped_column(default=0)
    title: Mapped[str] = mapped_column(sa.String(50))
    icon: Mapped[str] = mapped_column(sa.String(50))
    uri: Mapped[str | None] = mapped_column(sa.String(255))
    permission: Mapped[str | None] = mapped_column(sa.String(255))
    is_visible: Mapped[bool] = mapped_column(default=True)
    roles: Mapped[list[AdminRole]] = relationship(
        secondary=_pivot("admin_role_menu", "role_id", "admin_roles", "menu_id", "admin_menu")
    )


class AdminOperationLog(_Times, Base):
    __tablename__ = "admin_operation_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    path: Mapped[str] = mapped_column(sa.String(255))
    method: Mapped[str] = mapped_column(sa.String(10))
    ip: Mapped[str] = mapped_column(sa.String(255))
    input: Mapped[str] = mapped_column(sa.Text)


class AdminSetting(_Times, Base):
    __tablename__ = "admin_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(sa.String(190), unique=True)
    value: Mapped[str | None] = mapped_column(sa.Text)


class AdminConfig(_Times, Base):
    __tablename__ = "admin_config"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(190), unique=True)
    value: Mapped[str | None] = mapped_column(sa.Text)
    description: Mapped[str | None] = mapped_column(sa.Text)


_Big = sa.BigInteger().with_variant(sa.Integer, "sqlite")
_LongText = sa.Text().with_variant(LONGTEXT, "mysql", "mariadb")


class AdminChange(Base):
    __tablename__ = "admin_change_history"
    __table_args__ = (sa.Index("admin_change_history_subject_index", "subject_type", "subject_id"),)
    id: Mapped[int] = mapped_column(_Big, primary_key=True)
    batch: Mapped[str] = mapped_column(sa.String(36), index=True)
    user_id: Mapped[int | None] = mapped_column(_Big, index=True)
    user_name: Mapped[str | None] = mapped_column(sa.String(255))
    ip: Mapped[str | None] = mapped_column(sa.String(45))
    path: Mapped[str | None] = mapped_column(sa.String(255))
    action: Mapped[str] = mapped_column(sa.String(20))
    subject_type: Mapped[str] = mapped_column(sa.String(190))
    subject_id: Mapped[str | None] = mapped_column(sa.String(190))
    relation: Mapped[str | None] = mapped_column(sa.String(100))
    old_values: Mapped[str | None] = mapped_column(_LongText)
    new_values: Mapped[str | None] = mapped_column(_LongText)
    rollback_of: Mapped[int | None] = mapped_column(_Big)
    rolled_back_at: Mapped[dt.datetime | None] = mapped_column()
    created_at: Mapped[dt.datetime | None] = mapped_column(default=_now, index=True)


_SYSTEM = {
    "users": AdminUser,
    "roles": AdminRole,
    "permissions": AdminPermission,
    "menu": AdminMenu,
    "operation_log": AdminOperationLog,
    "settings": AdminSetting,
    "history": AdminChange,
    "config": AdminConfig,
}


def _kind(column: sa.Column[Any]) -> str:
    kinds = [
        (sa.Boolean, "boolean"), (sa.Integer, "integer"), (sa.Numeric, "decimal"), (sa.DateTime, "datetime"),
        (sa.Date, "date"), (sa.Time, "time"), (sa.JSON, "json"), (sa.Enum, "string"), (sa.Text, "text"),
    ]
    return next((kind for type_, kind in kinds if isinstance(column.type, type_)), "string")


def _label_column(model: type[Any]) -> Any:
    mapper = sa.inspect(model)
    for name in ("name", "title", "label", "username", "email", "slug"):
        if name in mapper.columns:
            return mapper.columns[name]
    return mapper.primary_key[0]


class SQLAlchemySource(Source):
    def __init__(self, backend: SQLAlchemyBackend, model: type[Any]) -> None:
        self.backend, self.model = backend, model
        mapper = sa.inspect(model)
        if len(mapper.primary_key) != 1:
            raise ValueError(f"Super Admin: {model.__name__} needs a primary key of one column.")
        self.pk = mapper.get_property_by_column(mapper.primary_key[0]).key
        self._pk = getattr(model, self.pk)
        self.title = headline(model.__name__.lower()) if model.__name__.isupper() else _words(model.__name__)
        self.table = mapper.local_table.name
        self.slug = mapper.local_table.name.replace(".", "_").lower()
        self.fields: dict[str, Field] = {}
        self._targets: dict[str, type[Any]] = {}

        targets = {}
        for rel in mapper.relationships:
            if rel.direction.name == "MANYTOONE" and len(rel.local_columns) == 1 and len(rel.mapper.primary_key) == 1:
                local, remote = rel.local_remote_pairs[0]
                if remote is rel.mapper.primary_key[0]:
                    targets[local] = rel.mapper.class_
        for prop in mapper.column_attrs:
            column = prop.columns[0]
            if not isinstance(column, sa.Column):
                continue
            kind = _kind(column)
            if column in targets:
                kind, self._targets[prop.key] = "relation", targets[column]
            options: tuple[tuple[str, str], ...] = ()
            if isinstance(column.type, sa.Enum):
                options = tuple((value, headline(str(value).lower())) for value in column.type.enums)
            self.fields[prop.key] = Field(
                prop.key,
                kind,
                nullable=bool(column.nullable),
                has_default=column.default is not None or column.server_default is not None,
                max_length=getattr(column.type, "length", None) if kind in ("string", "text") else None,
                editable=not column.primary_key and column.onupdate is None and column.computed is None
                and not (prop.key == "created_at" and column.default is not None),
                options=options,
                default=column.default.arg if column.default is not None and column.default.is_scalar else None,
            )
        for rel in mapper.relationships:
            if rel.secondary is not None and not rel.viewonly and len(rel.mapper.primary_key) == 1:
                self.fields[rel.key] = Field(rel.key, "many", nullable=True)
                self._targets[rel.key] = rel.mapper.class_

    def target(self, name: str) -> Source:
        return self.backend.source(self._targets[name])

    def sibling(self, model: type[Any]) -> Source:
        return self.backend.source(model)

    def _id(self, value: Any, column: Any = None) -> Any:
        """The value as the column's Python type, or None when it can't be one."""
        column = self._pk if column is None else column
        try:
            wanted = column.type.python_type
            return value if isinstance(value, wanted) else wanted(value)
        except (NotImplementedError, TypeError, ValueError, ArithmeticError):
            return None

    def _row(self, item: Any) -> Row:
        return {name: self._out(name, getattr(item, name)) for name, field in self.fields.items() if field.kind != "many"}

    def _out(self, name: str, value: Any) -> Any:
        # An Enum class is stored, shown and chosen by the name of its member.
        return value.name if self.fields[name].options and hasattr(value, "name") else value

    def _in(self, name: str, value: Any) -> Any:
        type_ = sa.inspect(self.model).columns[name].type if self.fields[name].options else None
        enum_class = getattr(type_, "enum_class", None)
        return enum_class[value] if enum_class and isinstance(value, str) else value

    def _select(self, query: Query) -> Any:
        statement = sa.select(self.model)
        if query.search and query.search_fields:
            statement = statement.where(
                sa.or_(*(getattr(self.model, name).icontains(query.search, autoescape=True) for name in query.search_fields))
            )
        for name, op, value in query.conditions():
            statement = statement.where(self._condition(name, op, value))
        return statement

    def _condition(self, name: str, op: str, value: Any) -> Any:
        column = getattr(self.model, name)
        value = [self._in(name, one) for one in value] if op in ("in", "not in") else self._in(name, value)
        if name == self.pk and op == "in":
            value = [key for key in map(self._id, value) if key is not None]  # The IDs may come from a form.
        if op in ("contains", "starts", "ends"):
            method = {"contains": column.icontains, "starts": column.istartswith, "ends": column.iendswith}[op]
            return method(value, autoescape=True)
        if op == "in":
            return column.in_(value)
        if op == "not in":
            return sa.or_(column.not_in(value), column.is_(None))
        if op == "!=":
            return column.is_not(None) if value is None else sa.or_(column != value, column.is_(None))
        return {"=": operator.eq, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}[op](column, value)

    def list(self, query: Query) -> tuple[list[Row], int]:
        statement = ordered = self._select(query)
        if query.sort:
            column = getattr(self.model, query.sort)
            ordered = ordered.order_by(column.desc() if query.descending else column.asc())
        if query.sort != self.pk:
            ordered = ordered.order_by(self._pk)
        with self._reading() as session:
            total = session.scalar(sa.select(sa.func.count()).select_from(statement.subquery())) or 0 if query.counted else 0
            found = session.scalars(ordered.offset((query.page - 1) * query.per_page).limit(query.per_page))
            return [self._row(item) for item in found], total

    def sum(self, name: str, query: Query) -> Any:
        with self._reading() as session:
            return session.scalar(self._select(query).with_only_columns(sa.func.sum(getattr(self.model, name))))

    def values(self, *names: str) -> list[tuple[Any, ...]]:
        columns = [getattr(self.model, name) for name in names]
        with self.backend.session() as session:
            return [tuple(row) for row in session.execute(sa.select(*columns).order_by(self._pk))]

    def cast(self, name: str, value: Any) -> Any:
        column = sa.inspect(self.model).columns[name]
        if value is None or self.fields[name].options:
            return value
        if (found := self._id(value, column)) is None:
            raise ValueError(value)
        return found

    def purge(self, ids: Iterable[Any]) -> None:
        with self.backend.session() as session:
            session.execute(sa.delete(self.model).where(self._pk.in_([*ids])), execution_options={"synchronize_session": False})

    @contextmanager
    def _reading(self) -> Iterator[Session]:
        try:
            with self.backend.session() as session:
                yield session
        except (DataError, OverflowError, StatementError) as error:
            if isinstance(error, DBAPIError) and not isinstance(error, DataError):  # Not about the value.
                raise
            raise Invalid("The database can't compare with this value.") from error

    def get(self, pk: Any) -> Row | None:
        key = self._id(pk)
        if key is None:
            return None
        with self.backend.session() as session:
            try:
                item = session.get(self.model, key)
            except (DataError, OverflowError, StatementError):
                session.rollback()
                return None
            if item is None:
                return None
            row = self._row(item)
            for name, field in self.fields.items():
                if field.kind == "many":
                    row[name] = [sa.inspect(other).identity[0] for other in getattr(item, name)]
            return row

    def _fill(self, session: Session, item: Any, values: Row) -> None:
        for name, value in values.items():
            if self.fields[name].kind == "many":
                target = self._targets[name]
                key = sa.inspect(target).primary_key[0]
                value = [*session.scalars(sa.select(target).where(key.in_(value)))] if value else []
            else:
                value = self._in(name, value)
            setattr(item, name, value)

    def _create(self, values: Row) -> Any:
        with self.backend.session() as session:
            item = self.model()
            self._fill(session, item, values)
            session.add(item)
            self._flush(session)
            return getattr(item, self.pk)

    def _update(self, pk: Any, values: Row) -> None:
        with self.backend.session() as session:
            if item := session.get(self.model, self._id(pk)):
                self._fill(session, item, values)
                self._flush(session)

    def _swap(self, pk: Any, name: str, old: Any, new: Any) -> bool:
        column = getattr(self.model, name)
        with self.backend.session() as session:
            changed = session.execute(
                sa.update(self.model).where(self._pk == pk, column.is_(None) if old is None else column == old).values({name: new}),
                execution_options={"synchronize_session": False},
            )
            return changed.rowcount == 1  # type: ignore[attr-defined]

    def _delete(self, pk: Any) -> None:
        with self.backend.session() as session:
            if item := session.get(self.model, self._id(pk)):
                session.delete(item)
                self._flush(session)

    @staticmethod
    def _flush(session: Session) -> None:
        try:
            session.flush()
        except (IntegrityError, DataError) as error:
            raise Invalid(REFUSED) from error

    def choices(self, name: str) -> list[tuple[Any, str]]:
        return self._pairs(name, None)

    def labels(self, name: str, ids: Iterable[Any]) -> dict[Any, str]:
        key = sa.inspect(self._targets[name]).primary_key[0]
        wanted = [value for value in (self._id(i, key) for i in ids) if value is not None]
        return dict(self._pairs(name, wanted)) if wanted else {}

    def _pairs(self, name: str, ids: list[Any] | None) -> list[tuple[Any, str]]:
        target = self._targets[name]
        key, label = sa.inspect(target).primary_key[0], _label_column(target)
        statement = sa.select(key, label).order_by(label)
        statement = statement.limit(MAX_CHOICES) if ids is None else statement.where(key.in_(ids))
        with self.backend.session() as session:
            return [(value, str(text)) for value, text in session.execute(statement)]

    def related(self, name: str, ids: Iterable[Any]) -> dict[Any, list[Any]]:
        key = sa.inspect(self._targets[name]).primary_key[0]
        statement = sa.select(self._pk, key).join(getattr(self.model, name)).where(self._pk.in_([*ids])).order_by(key)
        found: dict[Any, list[Any]] = {}
        with self.backend.session() as session:
            for row, other in session.execute(statement):
                found.setdefault(row, []).append(other)
        return found


class SQLAlchemyBackend(Backend):
    style = "sqlalchemy"

    def __init__(self, engine: sa.Engine) -> None:
        self.engine = engine
        self._current: ContextVar[Session | None] = ContextVar("super_admin_session", default=None)
        self._sources: dict[str, Source] = {}
        self._registries: dict[int, Any] = {}

    def source(self, model: type[Any]) -> Source:
        registry = sa.inspect(model).registry
        self._registries[id(registry)] = registry
        return SQLAlchemySource(self, model)

    def system(self, name: str) -> Source:
        if name not in self._sources:
            self._sources[name] = self.source(_SYSTEM[name])
        return self._sources[name]

    @contextmanager
    def session(self) -> Iterator[Session]:
        """The session of the open transaction, or a new one that commits at the end."""
        if (session := self._current.get()) is not None:
            yield session
            return
        with Session(self.engine) as session, session.begin():
            yield session

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        if (session := self._current.get()) is not None:
            yield session
            return
        with Session(self.engine) as session, session.begin():
            token = self._current.set(session)
            try:
                yield session
            finally:
                self._current.reset(token)

    def create_tables(self) -> None:
        Base.metadata.create_all(self.engine)
        # Tables of an older version get their new columns, which are all nullable.
        found, quote = sa.inspect(self.engine), self.engine.dialect.identifier_preparer
        with self.engine.begin() as connection:
            for table in Base.metadata.sorted_tables:
                known = {column["name"] for column in found.get_columns(table.name)}
                for column in table.columns:
                    if column.name not in known:
                        name, kind = quote.format_column(column), column.type.compile(self.engine.dialect)
                        connection.exec_driver_sql(f"ALTER TABLE {quote.format_table(table)} ADD COLUMN {name} {kind}")

    def databases(self) -> dict[str, Any]:
        return {"default": self.engine}

    def run_sql(self, database: sa.Engine, sql: str, limit: int, timeout: float) -> Answer:
        with database.connect() as connection, connection.begin():
            kind = "mariadb" if getattr(connection.dialect, "is_mariadb", False) else connection.dialect.name
            with time_limit(kind, connection.exec_driver_sql, connection.connection.driver_connection, timeout):
                # Without parameters, a % in the statement is only a letter.
                result = connection.exec_driver_sql(sql, execution_options={"no_parameters": True})
                if result.returns_rows:
                    return Answer([*result.keys()], [*result.fetchmany(limit)])
                return Answer(changed=result.rowcount)

    def models(self) -> dict[str, Any]:
        registries = dict(self._registries)
        bases = [*DeclarativeBase.__subclasses__()]
        for base in bases:
            if "registry" in vars(base):
                registries[id(base.registry)] = base.registry
        registries.pop(id(Base.registry), None)
        return {
            f"{mapper.class_.__module__}:{mapper.class_.__name__}": mapper.class_
            for registry in registries.values() for mapper in registry.mappers if len(mapper.primary_key) == 1
        }


def _words(name: str) -> str:
    """``BlogPost`` becomes ``Blog post``."""
    text = "".join(" " + c.lower() if c.isupper() else c for c in name).strip()
    return text[:1].upper() + text[1:]
