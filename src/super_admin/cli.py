"""``python -m super_admin <command> app:admin``. In Django: ``manage.py super_admin <command>``."""

from __future__ import annotations

import argparse
import getpass
import importlib
import os
import signal
import sys
from collections.abc import Callable, Sequence

from . import history, make, system
from .admin import Admin
from .hierarchy import SWITCHES, UserTree
from .settings import Settings
from .source import Query
from .tools import took


def load(target: str) -> Admin:
    """The Admin that ``module:name`` names."""
    module, _, name = target.partition(":")
    admin = getattr(importlib.import_module(module), name or "admin", None)
    if not isinstance(admin, Admin):
        raise SystemExit(f"{target} is not a super_admin.Admin.")
    return admin


COMMANDS = (
    ("install", "create the tables, the first account and the menu; it can run again"),
    ("menu", "add a menu item for each page that has none"),
    ("create-user", "create an account"),
    ("reset-password", "give an account a new password"),
    ("hierarchy", "show the switches of the user hierarchy, or change them"),
    ("history", "show the size of the change history, or delete its old entries"),
    ("reset-two-factor", "turn off the two-factor login of an account that lost its phone"),
    ("schedule", "list the scheduled tasks, run one, or run them all when they are due"),
    ("make", "write the resource of a model"),
)


def add_commands(parser: argparse.ArgumentParser, with_target: bool) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    for name, text in COMMANDS:
        command = commands.add_parser(name, help=text)
        if with_target:
            command.add_argument("target", help="module:name of your Admin, such as app:admin")
        if name in ("create-user", "reset-password", "reset-two-factor"):
            command.add_argument("username")
        if name == "install":
            command.add_argument("--username", default="admin")
        if name == "hierarchy":
            for switch, text in (
                ("enable", "the user hierarchy"), ("permissions", "inheriting permissions"), ("rows", "inheriting list rows"),
                ("users", "limiting the page Users"),
            ):
                command.add_argument(f"--{switch}", choices=("on", "off"), help=text)
        if name == "history":
            command.add_argument("--prune", type=int, metavar="DAYS", help="delete the entries older than this many days")
            command.add_argument("--force", action="store_true", help="delete without asking")
        if name == "create-user":
            command.add_argument("--administrator", action="store_true", help="give it the Administrator role")
        if name == "schedule":
            what = command.add_mutually_exclusive_group()
            what.add_argument("--run", metavar="TITLE", help="run this task now")
            what.add_argument("--work", action="store_true", help="run the tasks when they are due, until you stop it")
        if name == "make":
            command.add_argument("model", help="such as shop.Product in Django, and else shop.models:Product")
            command.add_argument("--package", required=True, help="where the file goes, such as shop.resources")
            command.add_argument("--preview", action="store_true", help="show the code, and write nothing")
            command.add_argument("--replace", action="store_true", help="replace a file that exists")


def run(admin: Admin, options: argparse.Namespace, ask: Callable[[str], str] = input) -> list[str]:
    """Runs a command. A password comes from SUPER_ADMIN_PASSWORD, or is asked for: never from the arguments."""
    password = os.environ.get("SUPER_ADMIN_PASSWORD", "")
    if options.action == "install":
        return system.install(admin, options.username, password) or ["Everything is there already."]
    if options.action == "menu":
        return system.update_menu(admin) or ["Every page is in the menu."]
    if options.action == "reset-two-factor":
        system.reset_two_factor(admin, options.username)
        return [f"Two-factor login of {options.username} is off."]
    if options.action == "hierarchy":
        return _hierarchy(admin, options)
    if options.action == "history":
        return _history(admin, options, ask)
    if options.action == "schedule":
        return _schedule(admin, options, ask is input)
    if options.action == "make":
        made = make.make(admin, options.model, options.package, replace=options.replace, preview=options.preview)
        if options.preview:
            return [code for _, code in made.files]
        return [*(f"Wrote {path}." for path, _ in made.files), *(f"\n{text}\n    {code}" for text, code in made.steps)]
    password = password or getpass.getpass("Password: ")
    if not password:
        raise ValueError("The password can't be empty.")
    if options.action == "create-user":
        system.create_user(admin, options.username, password, options.administrator)
        return [f"Created the user {options.username}."]
    system.reset_password(admin, options.username, password)
    return [f"Changed the password of {options.username}."]


def _schedule(admin: Admin, options: argparse.Namespace, in_terminal: bool) -> list[str]:
    scheduling = admin.scheduling
    if scheduling is None:
        raise ValueError("There is no schedule. Add one with admin.extend(Scheduling()).")
    if options.run:
        done = scheduling.run(options.run, echo=print if in_terminal else None)
        if done["failed"]:
            raise ValueError(done["error"])
        shown = [] if in_terminal or not done["output"] else [done["output"].rstrip("\n")]
        return [*shown, f"Finished in {took(done['ms'])}."]
    if not options.work:
        return scheduling.lines() or ["There are no scheduled tasks."]
    print(f"{len(scheduling.tasks)} scheduled tasks. Press Ctrl+C to stop.", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: scheduling.stop())
    try:
        scheduling.work()
    except KeyboardInterrupt:
        scheduling.stop()
    scheduling.wait()
    return ["Stopped."]


def _hierarchy(admin: Admin, options: argparse.Namespace) -> list[str]:
    settings = Settings(admin.backend, admin.defaults)
    with admin.backend.transaction():
        for switch in SWITCHES:
            if value := getattr(options, switch.name):
                settings.save(switch.key, "1" if value == "on" else "0")
    settings, tree = Settings(admin.backend, admin.defaults), UserTree(admin.backend)
    return [
        *(f"{switch.label}: {'on' if settings[switch.key] == '1' else 'off'}" for switch in SWITCHES),
        f"Top user: {tree.names.get(tree.root, '-')}", f"Users: {len(tree.parents)}",
    ]


def _history(admin: Admin, options: argparse.Namespace, ask: Callable[[str], str]) -> list[str]:
    source, days = admin.backend.system("history"), options.prune
    if days is None:
        first, count = source.list(Query(sort="id", per_page=1))
        oldest = first[0]["created_at"] if first else "-"
        return [f"Recording: {'on' if admin.keeps_history else 'off'}", f"Entries: {count}", f"Oldest: {oldest}"]
    if days < 0:
        raise ValueError("Give --prune a number of days.")
    question = f"Delete the history older than {days} days? Those changes can't be rolled back any more. [y/N] "
    if not options.force and ask(question).strip().lower() not in ("y", "yes"):
        return ["Nothing was deleted."]
    return [f"Deleted {history.prune(admin, days)} history entries."]


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="super-admin", description="Super Admin")
    add_commands(parser, with_target=True)
    options = parser.parse_args(arguments)
    sys.path.insert(0, os.getcwd())
    try:
        print("\n".join(run(load(options.target), options)))
    except ValueError as error:
        raise SystemExit(str(error)) from error
