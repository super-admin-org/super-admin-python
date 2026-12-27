"""Writes a resource for a model, and a new model with it: the command ``make`` and the page Scaffold."""

from __future__ import annotations

import importlib.util
import json
import keyword
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .http import Response
from .source import Backend, Field, Source, is_secret
from .tools import missing

if TYPE_CHECKING:
    from .admin import Admin, Context
    from .helpers import Helpers

KINDS = (
    "string", "text", "integer", "decimal", "boolean", "date", "datetime", "time", "email", "url", "json", "file", "image", "choice",
    "relation",
)
_NAMED = {"color": "color", "phone": "phone", "ip": "ip", "ip_address": "ip", "icon": "icon", "timezone": "timezone"}
"""Text fields whose name tells the input."""
_TAKEN = {
    "id", "pk", "objects", "metadata", "registry", "save", "delete", "clean", "full_clean", "check", "refresh_from_db", "validate_unique",
}


@dataclass(frozen=True)
class NewField:
    name: str
    kind: str
    nullable: bool = False
    unique: bool = False
    index: bool = False
    options: tuple[str, ...] = ()
    target: str = ""


@dataclass
class Output:
    files: list[tuple[str, str]] = field(default_factory=list)
    """The paths and the code to show."""
    steps: list[tuple[str, str]] = field(default_factory=list)
    """What to do next, with the code for it."""
    written: bool = False


def quoted(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def plural(word: str) -> str:
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    return word + ("es" if re.search(r"(s|x|z|ch|sh)$", word) else "s")


def snake(name: str) -> str:
    """``BlogPost`` becomes ``blog_post``."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()


# The code of a resource

def resource_code(model: tuple[str, str], pk: str, fields: Iterable[Field], slug: str, title: str, above: str = "") -> str:
    """``model`` is its module and name. ``above`` is code for the model itself, in place of its import."""
    shown = [one for one in fields if one.name != pk and not is_secret(one.name)]
    given = [one for one in shown if one.editable]
    short = [one for one in given if one.kind not in ("text", "json", "file")]
    times = [one.name for one in shown if one.name == "created_at"]
    columns = [pk, *[one.name for one in short][:7], *times]
    search = [one.name for one in given if one.kind in ("string", "text", "email", "url") and not one.options][:3]
    filters = [one.name for one in given if one.kind in ("relation", "boolean", "date", "datetime") or one.options][:5]
    form = [
        f"Input({quoted(one.name)}, kind={quoted(_NAMED[one.name])})" if one.kind == "string" and one.name in _NAMED else quoted(one.name)
        for one in given
    ]
    lines = [f"slug={quoted(slug)},", f"title={quoted(title)},", _list("list", map(quoted, columns))]
    lines += [_list(name, map(quoted, names)) for name, names in (("search", search), ("filters", filters)) if names]
    lines.append(_list("form", form))
    names = "Admin, Input" if any(one.startswith("Input") for one in form) else "Admin"
    imports = [f"from super_admin import {names}"]
    if not above:
        imports.append(f"from {model[0]} import {model[1]}")
    return "\n".join([
        f'"""The pages of {title.lower()} in the panel. The generator of Super Admin wrote them: change what you like."""', "",
        *([above.split("\0")[0].rstrip()] if above else []), *sorted(imports, key=lambda one: "super_admin" in one), "", "",
        *([above.split("\0")[1].strip("\n"), "", ""] if above else []),
        "def register(admin: Admin) -> None:", "    admin.resource(", f"        {model[1]},", *(f"        {line}" for line in lines),
        "    )", "",
    ])


def _list(name: str, items: Iterable[str]) -> str:
    items = [*items]
    line = f"{name}=[{', '.join(items)}],"
    return line if len(line) <= 110 else "\n            ".join([f"{name}=[", *(f"{item}," for item in items)]) + "\n        ],"


def folder_of(package: str) -> Path:
    """The folder of a package, which may not exist yet."""
    if not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", package):
        raise ValueError(f"{package!r} isn't the name of a package, such as shop.resources.")
    importlib.invalidate_caches()
    try:
        found = importlib.util.find_spec(package)
    except ModuleNotFoundError:
        found = None
    if found and found.submodule_search_locations:
        return Path([*found.submodule_search_locations][0])
    if found:
        raise ValueError(f"{package} is a module, and not a package with files.")
    above, _, name = package.rpartition(".")
    return (folder_of(above) if above else Path.cwd()) / name


def _short(path: Path) -> str:
    try:
        return path.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return path.as_posix()


def write(folder: Path, name: str, code: str, replace: bool) -> None:
    path = folder / name
    if path.exists() and not replace:
        raise ValueError(f"{_short(path)} exists already. Choose to replace it, or delete it first.")
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / "__init__.py").exists():
        (folder / "__init__.py").write_text("", "utf-8")
    path.write_text(code, "utf-8", newline="\n")


def make(admin: Admin, name: str, package: str, *, replace: bool = False, preview: bool = False) -> Output:
    """Writes the resource of a model that exists. ``name`` is ``shop.Product`` in Django, and else ``shop.models:Product``."""
    model = admin.backend.model(name)
    source = admin.backend.source(model)
    folder, file = folder_of(package), f"{_file_name(source)}.py"
    title = source.title if source.title.endswith("s") else plural(source.title)
    code = resource_code((model.__module__, model.__name__), source.pk, source.fields.values(), source.slug, title)
    if not preview:
        write(folder, file, code, replace)
    return Output([(_short(folder / file), code)], _steps(admin, package, []), not preview)


def _file_name(source: Source) -> str:
    return re.sub(r"\W+", "_", source.slug)


def _steps(admin: Admin, package: str, before: list[tuple[str, str]]) -> list[tuple[str, str]]:
    load = [] if package in admin.loaded else [("Load the package below your Admin, once:", f'admin.load("{package}")')]
    return [
        *before, *load,
        ("Restart the application, and add the page to the menu:", admin.backend.shell("menu")),
    ]


# A new model

_LINE = re.compile(r"(?P<name>\w+)\s*[\s:]\s*(?P<kind>[a-z]+)(?::(?P<more>[^?]*?))?(?P<empty>\?)?(?P<words>(?:\s+(?:unique|index))*)")


def parse_fields(text: str, stamps: bool) -> list[NewField]:
    """One field a line: a name and a type, such as ``price decimal?``, ``status choice:draft,live`` or
    ``category_id relation:Category``."""
    found: list[NewField] = []
    names = {*_TAKEN, *(("created_at", "updated_at") if stamps else ())}
    for line in filter(None, map(str.strip, text.splitlines())):
        parts = _LINE.fullmatch(line)
        if not parts:
            raise ValueError(f'"{line}" isn\'t a field. Write a name and a type, such as title string.')
        name, kind, more = parts["name"], parts["kind"], (parts["more"] or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*", name) or len(name) > 50 or keyword.iskeyword(name) or name in names:
            raise ValueError(f'"{name}" can\'t be the name of a field: it is taken, or not in the form of unit_price.')
        if kind not in KINDS:
            raise ValueError(f"{name} has the type {kind}. Use one of {', '.join(KINDS)}.")
        options = tuple(one.strip() for one in more.split(",")) if kind == "choice" else ()
        fits = len({*options}) == len(options) and all(re.fullmatch(r"[A-Za-z][\w-]{0,48}", one) for one in options)
        if kind == "choice" and not (more and fits):
            raise ValueError(f"{name} needs its choices, such as {name} choice:draft,live.")
        if kind == "relation" and (not re.fullmatch(r"\w+(\.\w+)?", more) or not name.endswith("_id") or name == "_id"):
            raise ValueError(f"A relation ends in _id and names its model, such as category_id relation:Category, and not {line}.")
        if more and kind not in ("choice", "relation"):
            raise ValueError(f'"{line}" isn\'t a field. Only choice and relation take something after a colon.')
        words, target = parts["words"].split(), more if kind == "relation" else ""
        names.add(name)
        found.append(NewField(name, kind, bool(parts["empty"]), "unique" in words, "index" in words, options, target))
    if not found:
        raise ValueError("Write at least one field, such as title string.")
    return found


def _as_fields(fields: list[NewField], stamps: bool) -> list[Field]:
    return [
        *(
            Field(
                one.name, "string" if one.kind == "choice" else one.kind, nullable=one.nullable, options=tuple((o, o) for o in one.options),
            )
            for one in fields
        ),
        *([Field("created_at", "datetime", editable=False), Field("updated_at", "datetime", editable=False)] if stamps else []),
    ]


def make_model(
    admin: Admin, name: str, text: str, package: str, models: str, *, stamps: bool = True, replace: bool = False, preview: bool = False
) -> Output:
    """Writes a new model and its resource."""
    if not re.fullmatch(r"[A-Z][A-Za-z0-9]{0,49}", name) or keyword.iskeyword(name):
        raise ValueError("The name must be the name of a class, such as BlogPost.")
    fields, known = parse_fields(text, stamps), admin.backend.models()
    if any(one.__name__ == name for one in known.values()):
        raise ValueError(f"There is a model {name} already.")
    targets = {}
    for one in fields:
        if one.target:
            fits = [model for key, model in known.items() if one.target in (key, model.__name__)]
            if len(fits) != 1:
                raise ValueError(f"{one.name}: there is {'more than one' if fits else 'no'} model {one.target}.")
            targets[one.name] = fits[0]
    folder, slug = folder_of(package), plural(snake(name))
    title, file = slug.replace("_", " ").capitalize(), f"{slug}.py"
    django = admin.backend.style == "django"
    if django:
        path, models_code, model = _django(name, models, fields, targets, stamps)
        code = resource_code(model, "id", _as_fields(fields, stamps), slug.replace("_", "-"), title)
        files = [(_short(path), models_code), (_short(folder / file), code)]
        before = [("Make the table:", f"python manage.py makemigrations {models}\npython manage.py migrate")]
    else:
        above = _sqlalchemy(name, slug, models, fields, targets, stamps)
        code = resource_code((package, name), "id", _as_fields(fields, stamps), slug.replace("_", "-"), title, above)
        files = [(_short(folder / file), code)]
        before = [("Make the table, with a migration or with create_all:", (
            f'alembic revision --autogenerate -m "Add {slug}"\nalembic upgrade head'
        ))]
    if not preview:
        write(folder, file, code, replace)
        if django:
            text = path.read_text("utf-8")
            path.write_text(f"{text.rstrip()}\n\n\n{models_code}" if text.strip() else models_code, "utf-8", newline="\n")
    return Output(files, _steps(admin, package, before), not preview)


_COLUMNS = {
    "string": ("str", "sa.String(255)"), "text": ("str", "sa.Text"), "integer": ("int", ""), "decimal": ("Decimal", "sa.Numeric(12, 2)"),
    "boolean": ("bool", ""), "date": ("dt.date", ""), "datetime": ("dt.datetime", ""), "time": ("dt.time", ""),
    "email": ("str", "sa.String(254)"), "url": ("str", "sa.String(500)"), "json": ("dict", "sa.JSON"), "file": ("str", "sa.String(255)"),
    "image": ("str", "sa.String(255)"), "choice": ("str", ""), "relation": ("int", ""),
}


def _sqlalchemy(name: str, table: str, base: str, fields: list[NewField], targets: dict[str, Any], stamps: bool) -> str:
    """The imports and the class, with a mark between them."""
    module, _, base_name = base.partition(":")
    if not re.fullmatch(r"[\w.]+", module) or not base_name.isidentifier():
        raise ValueError("Pass models= to Helpers: your declarative base, such as shop.db:Base.")
    lines = [f"class {name}({base_name}):", f"    __tablename__ = {quoted(table)}", ""]
    lines.append("    id: Mapped[int] = mapped_column(primary_key=True)")
    below: list[str] = []
    imports = {module: {base_name}}
    for one in fields:
        kind, column = _COLUMNS[one.kind]
        parts = [column] if column else []
        if one.kind == "choice":
            parts = [f"sa.Enum({', '.join(map(quoted, one.options))}, name={quoted(f'{table}_{one.name}')})"]
        if one.name in targets:
            target = targets[one.name]
            key = target.__mapper__.primary_key[0]
            kind = key.type.python_type.__name__ if key.type.python_type.__module__ == "builtins" else "int"
            parts = [f"sa.ForeignKey({quoted(f'{target.__table__.fullname}.{key.name}')})"]
            imports.setdefault(target.__module__, set()).add(target.__name__)
            other = target.__name__ + (" | None" if one.nullable else "")
            below.append(f"    {one.name.removesuffix('_id')}: Mapped[{other}] = relationship()")
        parts += [f"{word}=True" for word, on in (("unique", one.unique), ("index", one.index)) if on]
        if one.kind == "boolean" and not one.nullable:
            parts.append("default=False")
        kind += " | None" if one.nullable else ""
        lines.append(f"    {one.name}: Mapped[{kind}]" + (f" = mapped_column({', '.join(parts)})" if parts else ""))
    if stamps:
        lines += [
            "    created_at: Mapped[dt.datetime] = mapped_column(default=dt.datetime.now)",
            "    updated_at: Mapped[dt.datetime] = mapped_column(default=dt.datetime.now, onupdate=dt.datetime.now)",
        ]
    code = "\n".join([*lines, *([""] if below else []), *below])
    top = [line for line, word in (("import datetime as dt", "dt."), ("from decimal import Decimal", "Decimal")) if word in code]
    orm = "Mapped, mapped_column" + (", relationship" if below else "")
    third = [*(["import sqlalchemy as sa"] if "sa." in code else []), f"from sqlalchemy.orm import {orm}", "",
             *(f"from {where} import {', '.join(sorted(names))}" for where, names in sorted(imports.items()))]
    return "\n".join([*top, *([""] if top else []), *third]) + "\0" + code


def _django(name: str, app: str, fields: list[NewField], targets: dict[str, Any], stamps: bool) -> tuple[Path, str, tuple[str, str]]:
    from django.apps import apps

    try:
        config = apps.get_app_config(app)
    except LookupError:
        raise ValueError("Pass models= to Helpers: the label of your app, such as shop.") from None
    path = Path(config.path) / "models.py"
    if not path.exists():
        raise ValueError(f"{_short(path)} doesn't exist. The scaffold adds the model to that file.")
    text = path.read_text("utf-8")
    if not re.search(r"^from django\.db import (?:.*\b)?models\b", text, re.MULTILINE):
        raise ValueError(f"{_short(path)} needs the line: from django.db import models")
    if re.search(rf"^class {name}\b", text, re.MULTILINE):
        raise ValueError(f"{_short(path)} has a class {name} already.")
    calls = {
        "string": "CharField(max_length=255{})", "text": "TextField({})", "integer": "IntegerField({})",
        "decimal": "DecimalField(max_digits=12, decimal_places=2{})", "boolean": "BooleanField({})", "date": "DateField({})",
        "datetime": "DateTimeField({})", "time": "TimeField({})", "email": "EmailField({})", "url": "URLField({})", "json": "JSONField({})",
        "file": 'FileField(upload_to="{table}"{})', "image": 'ImageField(upload_to="{table}"{})',
    }
    lines, texts = [f"class {name}(models.Model):"], ("string", "text", "email", "url", "file", "image", "choice")
    for one in fields:
        more = [] if not one.nullable else ["blank=True"] if one.kind in texts and not one.unique else ["null=True", "blank=True"]
        more += [f"{word}=True" for word, on in (("unique", one.unique), ("db_index", one.index)) if on]
        if one.kind == "boolean" and not one.nullable:
            more.append("default=False")
        attribute = one.name
        if one.name in targets:
            attribute = one.name.removesuffix("_id")
            call = f"ForeignKey({', '.join([quoted(targets[one.name]._meta.label), 'on_delete=models.PROTECT', *more])})"
        elif one.kind == "choice":
            pairs = ", ".join(f"({quoted(o)}, {quoted(o.replace('_', ' ').replace('-', ' ').capitalize())})" for o in one.options)
            call = f"CharField({', '.join(['max_length=50', f'choices=[{pairs}]', *more])})"
        else:
            call = calls[one.kind].replace("{table}", plural(snake(name)))
            words = ", ".join(more)
            call = call.replace("{}", words if "({}" in call or not words else f", {words}")
        lines.append(f"    {attribute} = models.{call}")
    if stamps:
        lines += ["    created_at = models.DateTimeField(auto_now_add=True)", "    updated_at = models.DateTimeField(auto_now=True)"]
    label = next((one.name for one in fields if one.kind == "string"), "")
    if label:
        lines += ["", "    def __str__(self) -> str:", f"        return self.{label}"]
    module = config.models_module.__name__ if config.models_module else f"{config.name}.models"
    return path, "\n".join(lines) + "\n", (module, name)


# The page

def scaffold_page(helpers: Helpers) -> Any:
    def page(admin: Admin, ctx: Context, rest: list[str]) -> Response:
        request, output, error = ctx.request, None, ""
        if rest or request.method not in ("GET", "POST"):
            raise missing()
        models = _choices(admin.backend, admin)
        sent = {name: request.value(name).strip() for name in ("model", "name", "fields")}
        posted = request.method == "POST"
        stamps, replace = not posted or bool(request.value("stamps")), bool(request.value("replace"))
        preview = request.value("do") != "write"
        if posted:
            try:
                if request.value("what") == "model":
                    if sent["model"] not in models:
                        raise ValueError("Choose a model.")
                    output = make(admin, sent["model"], helpers.scaffold, replace=replace, preview=preview)
                else:
                    output = make_model(
                        admin, sent["name"], sent["fields"], helpers.scaffold, helpers.models, stamps=stamps, replace=replace,
                        preview=preview,
                    )
            except (ValueError, OSError) as wrong:
                error = str(wrong)
        return admin.render(ctx, "helpers-scaffold.html", {
            "title": "Scaffold", "action": ctx.link("POST", "/helpers/scaffold"), "error": error, "what": "model", "existing": "Model",
            "choices": models, "makes_new": bool(helpers.models), "sent": sent, "stamps": stamps, "replace": replace, "kinds": KINDS,
            "name_label": "Model", "name_hint": "BlogPost", "target": "category_id relation:Category", "new_title": "A new model",
            "files": [{"path": path, "code": code} for path, code in output.files] if output else [],
            "steps": [{"text": text, "code": code} for text, code in output.steps] if output else [],
            "written": bool(output and output.written),
        }, 422 if error else 200, manual="helpers/scaffold")

    return page


def _choices(backend: Backend, admin: Admin) -> list[str]:
    """The models without a resource."""
    used = {resource.source.table for resource in admin.resources.values()}
    return [name for name, model in sorted(backend.models().items()) if backend.source(model).table not in used]
