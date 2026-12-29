"""Tools for developers: a database terminal, the commands, the routes, and a scaffold that writes models and resources."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from .http import Response
from .tools import Tool, missing, tail, took

if TYPE_CHECKING:
    from .admin import Admin, Context

ROWS = 1000
CELL = 2000
OUTPUT = 100_000
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_COLORS = {"GET": "bg-success", "POST": "bg-primary", "PUT": "bg-warning", "PATCH": "bg-warning", "DELETE": "bg-danger"}


@dataclass
class Answer:
    """What a database says to a statement."""

    columns: list[str] = field(default_factory=list)
    rows: list[Iterable[Any]] = field(default_factory=list)
    changed: int = -1
    """The number of rows changed, or -1 when it isn't known."""


@dataclass
class CommandRun:
    """What the function of a command gets."""

    args: list[str]
    """The words after the command's name."""
    text: str = ""

    def write(self, text: str) -> None:
        self.text = tail(f"{self.text}{text}\n", OUTPUT)


@dataclass(frozen=True)
class Route:
    methods: tuple[str, ...]
    """Empty for every method."""
    path: str
    name: str = ""
    handler: str = ""


class Helpers:
    """``admin.extend(Helpers())``. Whoever has the permission ``ext.helpers`` runs any SQL and any command, and so can do everything:
    give it only to developers, and think twice before you install the helpers in production."""

    title = "Helpers"
    description = "A database terminal, the commands, the routes, and a scaffold. For developers."

    def __init__(
        self, *, databases: dict[str, Any] | None = None, routes: Callable[[], Any] | None = None, scaffold: str = "", models: str = "",
        timeout: float = 60, python: str = "",
    ) -> None:
        """``databases`` are more SQLAlchemy engines for the terminal, by name; Django's are there already. ``routes`` returns the
        application, or a list of ``Route``, for the page Routes; Django needs none.

        ``scaffold`` is the package that the scaffold writes resources to, such as ``shop.resources``. It writes code into the project,
        so set it only on a developer's computer. ``models`` lets it write models too: the declarative base such as ``shop.db:Base``
        with SQLAlchemy, or the label of an app with Django. ``timeout`` are the seconds that a statement or a command may take.
        ``python`` is the interpreter for Django's commands, when the server isn't one itself, as with mod_wsgi."""
        self.databases, self.routes, self.scaffold, self.models, self.timeout = databases or {}, routes, scaffold, models, timeout
        self.python = python
        self.commands: dict[str, tuple[str, Callable[[CommandRun], Any]]] = {}

    def command(self, name: str, help: str, work: Callable[[CommandRun], Any] | None = None) -> Any:
        """Adds a command of your own to the page Commands. Without ``work``, it decorates the function."""
        def add(work: Callable[[CommandRun], Any]) -> Callable[[CommandRun], Any]:
            if not name or name in self.commands or len(name.split()) > 1:
                raise ValueError(f"Super Admin: {name!r} can't be the name of a command, or is taken.")
            self.commands[name] = (help, work)
            return work

        return add if work is None else add(work)

    def register(self, admin: Admin) -> None:
        from .make import scaffold_page

        permission, group = ("Helpers", "ext.helpers", "/helpers\r\n/helpers/*"), ("Helpers", "icon-cogs")
        self.databases = {**admin.backend.databases(), **self.databases}
        if self.scaffold:
            admin.tool(Tool("helpers/scaffold", "Scaffold", "icon-keyboard", scaffold_page(self), permission, group))
        for slug, title, icon, page in (
            ("database", "Database terminal", "icon-database", self._database), ("commands", "Commands", "icon-terminal", self._commands),
            ("routes", "Routes", "icon-list", self._routes),
        ):
            if slug != "routes" or self.routes or admin.backend.has_routes:
                admin.tool(Tool(f"helpers/{slug}", title, icon, page, permission, group))

    # The database terminal

    def _database(self, admin: Admin, ctx: Context, rest: list[str]) -> Response:
        request, result = ctx.request, None
        if rest or request.method not in ("GET", "POST"):
            raise missing()
        name, sql = request.value("connection"), request.value("sql")
        if request.method == "POST":
            if name not in self.databases:
                result = {"error": "Choose a connection."}
            elif not sql.strip():
                result = {"error": "Type a statement, such as select 1."}
            else:
                result = self._run_sql(admin, self.databases[name], sql.strip())
        page = {"title": "Database terminal", "connections": [*self.databases], "connection": name, "sql": sql, "result": result,
                "action": ctx.link("POST", "/helpers/database")}
        return admin.render(ctx, "helpers-database.html", page, manual="helpers/database")

    def _run_sql(self, admin: Admin, database: Any, sql: str) -> dict[str, Any]:
        # As in the MySQL client: \G shows each row as a list of its columns.
        vertical = sql.endswith("\\G")
        sql, begun = sql.removesuffix("\\G").strip().rstrip(";"), time.monotonic()
        try:
            answer = admin.backend.run_sql(database, sql, ROWS + 1, self.timeout)
        except Exception as error:  # Whatever the driver says is the answer.
            return {"error": str(getattr(error, "orig", None) or error) or type(error).__name__}
        rows = [[_cell(value) for value in row] for row in answer.rows[:ROWS]]
        return {
            "error": "", "columns": answer.columns, "rows": rows, "more": len(answer.rows) > ROWS, "changed": answer.changed,
            "vertical": vertical, "took": took((time.monotonic() - begun) * 1000),
        }

    # Commands

    def _groups(self, admin: Admin) -> list[dict[str, Any]]:
        """The commands of the application, those of its framework, or else the panel's own."""
        own = [(name, help) for name, (help, _) in sorted(self.commands.items())]
        framework = admin.backend.commands()
        groups = [("The application", own), *([("Super Admin", _panel_commands())] if framework is None else framework.items())]
        return [{"name": name, "commands": [{"name": one, "help": help} for one, help in found]} for name, found in groups if found]

    def _commands(self, admin: Admin, ctx: Context, rest: list[str]) -> Response:
        request, result = ctx.request, None
        if rest or request.method not in ("GET", "POST"):
            raise missing()
        line = request.value("command").strip() if request.method == "POST" else request.arg("command")
        if request.method == "POST":
            begun = time.monotonic()
            code, output, error = self._run_command(admin, line)
            result = {"code": code, "output": output.strip("\n"), "error": error, "took": took((time.monotonic() - begun) * 1000)}
        page = {"title": "Commands", "groups": self._groups(admin), "command": line, "result": result,
                "action": ctx.link("POST", "/helpers/commands"), "address": request.url("/helpers/commands")}
        return admin.render(ctx, "helpers-commands.html", page, manual="helpers/commands")

    def _run_command(self, admin: Admin, line: str) -> tuple[int, str, str]:
        """The exit code, the output, and why it didn't run or end."""
        try:
            words = split(line)
        except ValueError as error:
            return 1, "", str(error)
        if not words:
            return 1, "", "Type a command."
        if words[0] in self.commands:
            run = CommandRun(words[1:])
            try:
                if (result := self.commands[words[0]][1](run)) is not None:
                    run.write(str(result))
            except (Exception, SystemExit):
                return 1, run.text + traceback.format_exc(), ""
            return 0, run.text, ""
        framework = admin.backend.commands()
        if framework is None:
            return _run_panel(admin, words)
        if not any(words[0] == name for found in framework.values() for name, _ in found):
            return 1, "", f"There is no command {words[0]}."
        command, variables = admin.backend.program(words)
        return run_program(([self.python or command[0], *command[1:]], variables), self.timeout)

    # Routes

    def _routes(self, admin: Admin, ctx: Context, rest: list[str]) -> Response:
        request = ctx.request
        if rest or request.method != "GET":
            raise missing()
        every = routes_of(self.routes()) if self.routes else admin.backend.routes() or []
        wanted = {name: request.arg(name).strip() for name in ("method", "path", "name", "handler", "sort")}
        found = [
            one for one in every
            if (not wanted["method"] or not one.methods or wanted["method"] in one.methods)
            and all(wanted[name].lower() in getattr(one, name).lower() for name in ("path", "name", "handler"))
        ]
        if wanted["sort"] in ("path", "-path"):
            found.sort(key=lambda one: one.path, reverse=wanted["sort"] == "-path")
        kept = {name: value for name, value in wanted.items() if value and name != "sort"}
        page = {
            "title": "Routes", "total": len(every), "wanted": wanted, "methods": METHODS,
            "routes": [
                {
                    "methods": [{"name": name, "badge": _COLORS.get(name, "bg-secondary")} for name in one.methods or ("ANY",)],
                    "path": one.path, "name": one.name, "handler": one.handler,
                } for one in found
            ],
            "sort_url": "?" + urlencode({**kept, "sort": "-path" if wanted["sort"] == "path" else "path"}),
        }
        return admin.render(ctx, "helpers-routes.html", page, manual="helpers/routes")


def _cell(value: Any) -> dict[str, Any]:
    return {"text": "NULL" if value is None else _text(value), "empty": value is None}


def _text(value: Any) -> str:
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        return "0x" + data[:64].hex() + (f"… ({len(data)} bytes)" if len(data) > 64 else "")
    if isinstance(value, dt.datetime):
        text = value.isoformat(" ")
    else:
        text = str(value)
    return text if len(text) <= CELL else text[:CELL] + "…"


@contextmanager
def time_limit(kind: str, execute: Callable[[str], Any], connection: Any, seconds: float) -> Iterator[None]:
    """Lets the database stop a statement that takes too long. ``kind`` is its dialect."""
    milliseconds = max(1, int(seconds * 1000))
    if kind == "sqlite":
        end = time.monotonic() + seconds
        connection.set_progress_handler(lambda: time.monotonic() > end, 10_000)
        try:
            yield
        finally:
            connection.set_progress_handler(None, 0)
    elif kind in ("mysql", "mariadb"):
        name, value = ("max_execution_time", milliseconds) if kind == "mysql" else ("max_statement_time", seconds)
        execute(f"SET SESSION {name} = {value}")
        try:
            yield
        finally:
            execute(f"SET SESSION {name} = DEFAULT")
    else:
        if kind == "postgresql":
            execute(f"SET LOCAL statement_timeout = {milliseconds}")
        yield


def split(line: str) -> list[str]:
    """The words of a line, as a shell splits it: ``'a b'`` and ``"a b"`` are one word. A backslash is only a letter."""
    words: list[str] = []
    word, quote, started = "", "", False
    for letter in line:
        if quote:
            if letter == quote:
                quote = ""
            else:
                word += letter
        elif letter in "\"'":
            quote, started = letter, True
        elif letter.isspace():
            if started:
                words.append(word)
            word, started = "", False
        else:
            word, started = word + letter, True
    if quote:
        raise ValueError("A quote isn't closed.")
    return [*words, word] if started else words


class _Parser(argparse.ArgumentParser):
    """Says what is wrong in an exception, where the command line ends the program."""

    def error(self, message: str) -> Any:
        raise ValueError(message)

    def exit(self, status: int = 0, message: str | None = None) -> Any:
        raise ValueError(message or "")

    def print_help(self, file: Any = None) -> None:
        raise ValueError(self.format_help())


_LEFT_OUT = ("install", "create-user", "reset-password", "make")
"""They ask for a password or show one, or write code."""


def _panel_commands() -> list[tuple[str, str]]:
    from .cli import COMMANDS

    return [(name, text) for name, text in COMMANDS if name not in _LEFT_OUT]


def _run_panel(admin: Admin, words: list[str]) -> tuple[int, str, str]:
    from . import cli

    if words[0] not in [name for name, _ in _panel_commands()]:
        return 1, "", f"There is no command {words[0]} here."
    if "--work" in words:
        return 1, "", "This command doesn't end. Run it in a terminal."

    def ask(question: str) -> str:
        raise ValueError(f"{question.strip()} Add --force to say yes.")

    parser = _Parser(prog="super-admin")
    cli.add_commands(parser, with_target=False)
    try:
        return 0, "\n".join(cli.run(admin, parser.parse_args(words), ask)), ""
    except ValueError as error:
        return 1, str(error), ""


def run_program(command: tuple[list[str], dict[str, str]], seconds: float) -> tuple[int, str, str]:
    """Runs a program without input, and stops it and what it started when it takes too long."""
    words, variables = command
    # Not a pipe: a program that a stopped one had started could keep it open for ever.
    with tempfile.TemporaryFile() as output:
        try:
            program = subprocess.Popen(
                words, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, env={**os.environ, **variables},
                start_new_session=os.name != "nt",
            )
        except OSError as error:
            return 1, "", str(error)
        problem = ""
        try:
            program.wait(seconds)
        except subprocess.TimeoutExpired:
            problem = f"The command was stopped after {seconds:g} seconds."
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(program.pid)], capture_output=True, check=False)
            else:
                os.killpg(program.pid, signal.SIGKILL)
            program.wait()
        output.seek(max(0, output.seek(0, os.SEEK_END) - OUTPUT))
        return program.returncode, output.read().decode("utf-8", "replace").replace("\r\n", "\n"), problem


def python_program(words: list[str], **variables: str) -> tuple[list[str], dict[str, str]]:
    """A Python program with the modules of this one."""
    path = os.pathsep.join(one or os.getcwd() for one in sys.path)
    return [sys.executable, *words], {"PYTHONPATH": path, "PYTHONIOENCODING": "utf-8", **variables}


def routes_of(application: Any) -> list[Route]:
    """The routes of a Flask, FastAPI or Starlette application, or a list of Route as it is."""
    if isinstance(application, (list, tuple)):
        return [*application]
    if hasattr(application, "url_map"):
        return [
            Route(_methods(rule.methods), rule.rule, rule.endpoint, name_of(application.view_functions.get(rule.endpoint)))
            for rule in application.url_map.iter_rules()
        ]
    if not hasattr(application, "routes"):
        raise ValueError("Super Admin: routes= of Helpers returns a Flask, FastAPI or Starlette application, or a list of Route.")
    return [*_starlette(application.routes, "")]


def _starlette(routes: Iterable[Any], prefix: str) -> Iterator[Route]:
    for route in routes:
        path, below = prefix + (getattr(route, "path", "") or ""), getattr(route, "routes", None)
        if below:
            yield from _starlette(below, path)
        elif hasattr(route, "app") and not hasattr(route, "endpoint"):  # An application of its own, such as the panel.
            yield Route((), path + "/*", getattr(route, "name", "") or "", name_of(route.app))
        else:
            handler = name_of(getattr(route, "endpoint", None))
            yield Route(_methods(getattr(route, "methods", None)), path, getattr(route, "name", "") or "", handler)


def _methods(names: Iterable[str] | None) -> tuple[str, ...]:
    found = {*(names or ())} - {"HEAD", "OPTIONS"}
    return tuple(sorted(found, key=lambda name: METHODS.index(name) if name in METHODS else 9))


def name_of(handler: Any) -> str:
    """``shop.views.home``"""
    if handler is None:
        return ""
    handler = getattr(handler, "view_class", None) or getattr(handler, "func", None) or handler
    named = handler if hasattr(handler, "__qualname__") else type(handler)
    return f"{named.__module__}.{named.__qualname__}"
