"""``python -m super_admin <command> app:admin``. In Django: ``manage.py super_admin <command>``."""

from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import re
import signal
import sys
from collections.abc import Callable, Sequence

from . import history, make, seed, system
from .admin import Admin
from .hierarchy import SWITCHES, UserTree
from .sensitive import MASK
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
    ("permissions", "add permissions to list, view, create, edit and delete, for each resource and page"),
    ("template", "list the templates of the panel, or switch to one"),
    ("redact-log", "mask passwords and other secrets in the old entries of the operation log"),
    ("export-seed", "write the menu, roles and permissions to a file"),
    ("import-seed", "put the menu, roles and permissions of a file into the database"),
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
        if name == "permissions":
            command.add_argument("--resources", metavar="SLUGS", default="", help="only these, with commas between them")
        if name == "template":
            command.add_argument("name", nargs="?", help="the template to switch to")
            command.add_argument("--reset", action="store_true", help="go back to the template of the application's code")
        if name == "redact-log":
            command.add_argument("--dry-run", action="store_true", help="count the entries that hold a secret, and change none")
        if name in ("export-seed", "import-seed"):
            command.add_argument("path", help="the JSON file")
        if name == "export-seed":
            command.add_argument("--users", action="store_true", help="add the accounts, with the hashes of their passwords")
        if name == "import-seed":
            command.add_argument("--force", action="store_true", help="replace the menu without asking")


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
    if options.action == "permissions":
        return _permissions(admin, options.resources)
    if options.action == "template":
        return _template(admin, options)
    if options.action == "redact-log":
        return _redact(admin, options.dry_run)
    if options.action == "export-seed":
        return seed.export(admin, options.path, options.users)
    if options.action == "import-seed":
        data = seed.read(options.path)
        question = "Replace the menu, and change the roles, permissions and accounts that the file has too? [y/N] "
        if not options.force and ask(question).strip().lower() not in ("y", "yes"):
            return ["Nothing was changed."]
        return seed.restore(admin, data)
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


def _permissions(admin: Admin, only: str) -> list[str]:
    wanted = [slug.strip().strip("/") for slug in only.split(",") if slug.strip()]
    known = {**admin.resources, **admin.pages}
    if unknown := [slug for slug in wanted if slug not in known]:
        raise ValueError(f"The panel has no resource or page {unknown[0]!r}.")
    done: list[str] = []
    with admin.backend.transaction():
        for slug, one in known.items():
            if (wanted and slug not in wanted) or slug in admin.guards:
                continue
            path = f"/{slug}"
            if slug in admin.pages:
                system.add_permission(admin, one.title, slug, path, done)
                continue
            resource, kinds = admin.resources[slug], [("list", "GET", path), ("view", "GET", f"{path}/*")]
            if resource.can_create:
                kinds.append(("create", "POST", path))
            if not resource.read_only:
                kinds += [("edit", "PUT", f"{path}\r\n{path}/*"), ("delete", "DELETE", f"{path}\r\n{path}/*")]
            if resource.actions:
                kinds.append(("actions", "POST", f"{path}/actions/*"))
            for kind, method, paths in kinds:
                system.add_permission(admin, f"{resource.title}: {kind}", f"{slug}.{kind}", paths, done, method)
    return [*done, "Give them to roles on the page Roles."] if done else ["Every permission exists already."]


def _template(admin: Admin, options: argparse.Namespace) -> list[str]:
    settings = Settings(admin.backend, admin.defaults)
    if options.reset:
        settings.save("template", "")
        return [f"The template is {admin.defaults['template']} again."]
    if options.name:
        if options.name not in admin.looks:
            raise ValueError(f"There is no template {options.name!r}. There are: {', '.join(admin.looks)}.")
        settings.save("template", options.name)
        return [f"The template is {options.name} now."]
    stored = settings.stored.get("template", "")
    active = stored if stored in admin.looks else admin.defaults["template"]
    return [f"{one.name}: {one.label}, {one.framework}{' (active)' if one.name == active else ''}" for one in admin.looks.values()]


def _redact(admin: Admin, dry_run: bool) -> list[str]:
    source, last, count = admin.backend.system("operation_log"), 0, 0
    while rows := source.list(Query(filters=(("id", ">", last),), sort="id", per_page=500, counted=False))[0]:
        last = rows[-1]["id"]
        for row in rows:
            clean = _redacted(admin, row["path"], row["input"] or "")
            if clean != row["input"] and clean:
                count += 1
                if not dry_run:
                    source.update(row["id"], {"input": clean})
    return [f"{count} entries of the operation log hold a secret." if dry_run else f"Masked {count} entries of the operation log."]


def _redacted(admin: Admin, path: str, text: str) -> str:
    """The input of a log entry without secrets."""
    try:
        sent = json.loads(text) if text else {}
    except ValueError:  # A long entry was cut off.
        return json.dumps({"input": MASK}) if re.search(r"passw|secret|token|recovery_code", text, re.IGNORECASE) else text
    clean = admin.mask_secrets.clean("", sent)
    if isinstance(clean, dict) and path.startswith("/auth/two-factor"):
        clean = {name: MASK if name in ("code", "recovery_code") and value else value for name, value in clean.items()}
    return text if clean == sent else json.dumps(clean, ensure_ascii=False)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="super-admin", description="Super Admin")
    add_commands(parser, with_target=True)
    options = parser.parse_args(arguments)
    sys.path.insert(0, os.getcwd())
    try:
        print("\n".join(run(load(options.target), options)))
    except ValueError as error:
        raise SystemExit(str(error)) from error
