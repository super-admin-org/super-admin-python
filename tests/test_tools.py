"""The extensions: helpers, scaffold, log viewer and scheduling."""

import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import extras
from super_admin import Admin, Helpers, LogFile, LogViewer, Scheduling, cli, system
from super_admin.cron import Cron
from super_admin.helpers import split
from super_admin.logs import entries, read_back
from super_admin.make import make_model, parse_fields, plural
from super_admin.sensitive import MASK, Mask, hidden_in

UTC = dt.timezone.utc
ROOT = Path(__file__).parent.parent


@pytest.fixture
def panel(browser):
    for folder in (extras.LOGS, extras.CODE / "written"):
        shutil.rmtree(folder, ignore_errors=True)
    extras.LOGS.mkdir()
    (extras.CODE / "written").mkdir()  # Else it would go to the working directory.
    browser.login()
    return browser


def limited(panel, *slugs):
    """Signs in as an admin with only these permissions."""
    backend = panel.admin.backend
    ids = [backend.system("permissions").find("slug", slug)["id"] for slug in ("dashboard", *slugs)]
    system.create_user(panel.admin, "ann", "correct horse")
    users = backend.system("users")
    users.update(users.find("username", "ann")["id"], {"permissions": ids})
    panel.post("/auth/logout")
    panel.login("ann")


# In the panel

def test_the_tools_are_in_the_menu_with_their_permissions(panel):
    menu = panel.admin.backend.system("menu")
    group = menu.find("title", "Helpers")
    for uri, permission, parent in (
        ("helpers/database", "ext.helpers", group["id"]), ("logs", "ext.log-viewer", 0), ("scheduling", "ext.scheduling", 0),
    ):
        row = menu.find("uri", uri)
        assert (row["permission"], row["parent_id"]) == (permission, parent)
    assert system.update_menu(panel.admin) == []
    limited(panel, "ext.log-viewer")
    page = panel.get("/")
    assert "Log viewer" in page.words and "Database terminal" not in page.words and "Scheduling" not in page.words
    assert panel.get("/logs").status == 200
    assert panel.get("/helpers/database").status == 403
    assert panel.post("/helpers/commands", command="greet").status == 403
    assert panel.post("/scheduling/run", task="x").status == 403


def test_a_tool_without_a_page_is_not_found(panel):
    for path in ("/helpers", "/helpers/database/more", "/logs/no.log", "/scheduling/run", "/logs/..%2f..%2fetc%2fpasswd"):
        assert panel.get(path).status == 404, path


def test_the_tools_need_free_paths(panel):
    with pytest.raises(ValueError, match="taken"):
        panel.admin.extend(Scheduling())


def test_tools_have_manuals(panel):
    page = panel.get("/helpers/database")
    assert "Run SQL on a database" in page.words
    assert "helpers/scaffold" in __import__("super_admin").manuals.collect(panel.admin)


# The database terminal

def query(panel, sql, connection="default"):
    return panel.post("/helpers/database", connection=connection, sql=sql)


def test_the_terminal_shows_rows(panel):
    page = query(panel, "select 1 as one, null as nil, '<b>%s ?</b>' as words;")
    assert "one nil words 1 NULL <b>%s ?</b> 1 row (" in page.words
    assert "<b>%s" not in page.text
    page = query(panel, "select username from admin_users where 1 = 2")
    assert "No rows" in page.words
    page = query(panel, "select username, id from admin_users \\G")
    assert "1. row" in page.words and "username: admin" in page.words


def test_the_terminal_changes_rows(panel):
    page = query(panel, "update admin_users set name = 'Ada' where username = 'admin'")
    assert "Done, 1 row changed" in page.words
    assert panel.admin.backend.system("users").find("username", "admin")["name"] == "Ada"


def test_the_terminal_shows_what_is_wrong(panel):
    assert "Type a statement" in query(panel, " ").words
    assert "Choose a connection" in query(panel, "select 1", "other").words
    page = query(panel, "select * from no_such_table")
    assert page.status == 200 and "no_such_table" in page.text.split("data-sql-result")[1]
    assert "1 row (" in query(panel, "select 1").words  # The connection still works.


def test_the_terminal_limits_rows_and_time(panel, monkeypatch):
    monkeypatch.setattr("super_admin.helpers.ROWS", 3)
    many = " union all ".join(f"select {n} as n" for n in range(5))
    page = query(panel, many)
    assert "3 rows (" in page.words and "the page shows the first 3" in page.words
    helpers = panel.admin.tools["helpers/database"].open.__self__
    monkeypatch.setattr(helpers, "timeout", 0.3)
    slow = {
        "sqlite": "with recursive c(n) as (select 1 union all select n + 1 from c) select count(*) from c",
        "postgresql": "select pg_sleep(5)",
    }
    kind = _kind(panel)
    sql = slow.get(kind, "select count(*) from information_schema.columns a, information_schema.columns b, information_schema.columns c")
    begun = dt.datetime.now()
    page = query(panel, sql)
    assert (dt.datetime.now() - begun).total_seconds() < 4
    assert 'role="alert"' in page.text.split("data-sql-result")[1]
    assert "1 row (" in query(panel, "select 1").words


def _kind(panel):
    if panel.shop == "django":
        from django.db import connection

        return connection.vendor
    return panel.admin.backend.engine.dialect.name


def test_the_operation_log_hides_secrets_in_statements(panel):
    query(panel, "update admin_users set name = 'x' where password = 'hunter2'")
    rows, _ = panel.admin.backend.system("operation_log").list(__import__("super_admin").source.Query(sort="id", descending=True))
    assert "hunter2" not in rows[0]["input"] and MASK in rows[0]["input"]


# Commands

def run(panel, command):
    page = panel.post("/helpers/commands", command=command)
    assert page.status == 200
    return page.words.split("in a terminal.")[1].split("All commands")[0]


def test_own_commands_run(panel):
    assert "Done" in (words := run(panel, "greet 'big world' <b>")) and "Hello big world <b> Bye" in words
    words = run(panel, "break")
    assert "Failed, exit code 1" in words and "Before" in words and "RuntimeError: It broke" in words
    assert "There is no command nothing" in run(panel, "nothing")
    assert "Type a command" in run(panel, " ")
    assert "A quote isn't closed" in run(panel, "greet 'a")
    assert 'value="greet"' in panel.get("/helpers/commands?command=greet").text


def test_the_commands_of_the_panel(panel):
    if panel.shop == "django":
        page = panel.get("/helpers/commands")
        assert "makemigrations" in page.words and "runserver" not in page.words
        assert "There is no command runserver" in run(panel, "runserver")
        assert "Exit code" not in (words := run(panel, "diffsettings --all")) and "ROOT_URLCONF" in words
        assert "Failed, exit code 1" in run(panel, "migrate --no-such-option") or "Failed, exit code 2" in run(panel, "migrate --no")
        return
    assert "Every page is in the menu." in run(panel, "menu")
    assert "--force" in run(panel, "history --prune 3")
    assert "Deleted 0 history entries." in run(panel, "history --prune 3 --force")
    assert "Count the posts" in run(panel, "schedule")
    assert "usage: super-admin menu" in run(panel, "menu --help")
    assert "unrecognized arguments: --what" in run(panel, "menu --what")
    assert "There is no command install here" in run(panel, "install")
    assert "This command doesn't end" in run(panel, "schedule --work")


def test_a_command_that_takes_too_long_is_stopped():
    from super_admin.helpers import python_program, run_program

    child = "import subprocess, sys, time; print('up', flush=True); subprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])"
    begun = dt.datetime.now()
    _, output, problem = run_program(python_program(["-c", child]), 2)
    assert "up" in output and problem == "The command was stopped after 2 seconds."
    assert (dt.datetime.now() - begun).total_seconds() < 15


def test_django_starts_with_the_panel_in_its_urls():
    path = os.pathsep.join(str(Path(__file__).parent.parent / one) for one in ("src", "tests"))
    done = subprocess.run(
        [sys.executable, "-m", "django", "makemigrations", "--check", "--dry-run"], capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONPATH": path, "DJANGO_SETTINGS_MODULE": "project.settings"},
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_words_of_a_command():
    assert split("a 'b c' \"d 'e\" f\\g '' h'i'") == ["a", "b c", "d 'e", "f\\g", "", "hi"]


# Routes

def test_routes(panel):
    page = panel.get("/helpers/routes")
    if panel.shop == "django":
        assert "/admin/*" in page.words and "super-admin" in page.words
        return
    if panel.admin.app.__class__.__name__ == "Flask":
        assert "/static/<path:filename>" in page.words
        assert "conftest.flask_send" in page.words
    else:
        assert "/admin/*" in page.words and "/openapi.json" in page.words
    page = panel.get("/helpers/routes?path=nothing-like-this")
    assert "No routes match" in page.words
    page = panel.get("/helpers/routes?method=GET&sort=-path")
    assert "sort=path" in page.text and "POST</span>" not in page.text


# The scaffold

def test_the_scaffold_writes_a_resource(panel):
    name = "shop.Comment" if panel.shop == "django" else "shop:Comment"
    page = panel.get("/helpers/scaffold")
    assert f"<option>{name}</option>" in page.text and "Post</option>" not in page.text
    page = panel.post("/helpers/scaffold", what="model", model=name, do="preview")
    assert "nothing is written yet" in page.words and "def register(admin: Admin)" in page.words
    assert not [*(extras.CODE / "written").iterdir()]
    page = panel.post("/helpers/scaffold", what="model", model=name, do="write")
    assert "Next steps" in page.words and 'admin.load("written")' in page.words
    slug = "comments" if panel.shop == "django" else "shop_comments"
    file = extras.CODE / "written" / f"{slug}.py"
    code = file.read_text()
    compile(code, "comments.py", "exec")
    page = panel.post("/helpers/scaffold", what="model", model=name, do="write")
    assert page.status == 422 and "exists already" in page.words
    assert panel.post("/helpers/scaffold", what="model", model=name, do="write", replace="1").status == 200
    assert panel.post("/helpers/scaffold", what="model", model="os:path", do="write").status == 422

    other = Admin(panel.admin.backend, secret="x" * 40)
    for module in [one for one in sys.modules if one.split(".")[0] == "written"]:
        del sys.modules[module]
    other.load("written")
    assert [*other.resources] == [slug] and other.loaded == ["written"]


FIELDS = """title string unique
body text?
price decimal?
status choice:draft,live
{relation}
size integer index
on_sale boolean
sold_at datetime?
email email?
extra json?"""


def test_the_scaffold_previews_a_new_model(panel):
    django = panel.shop == "django"
    page = panel.post("/helpers/scaffold", what="new", name="BlogPost", fields=FIELDS.format(relation="category_id relation:Category"), stamps="1")
    words = page.words
    assert page.status == 200 and "class BlogPost(" in words, words
    assert ('models.ForeignKey("shop.Category", on_delete=models.PROTECT)' if django else 'sa.ForeignKey("shop_categories.id")') in words
    assert 'slug="blog-posts"' in words and 'title="Blog posts"' in words
    for name, fields, error in (
        ("blog", "title string", "name of a class"), ("Post", "title string", "already"), ("New", "", "at least one field"),
        ("New", "title strin", "has the type strin"), ("New", "import string", "can't be the name"), ("New", "a string\na text", "taken"),
        ("New", "x_id relation:Nope", "no model Nope"), ("New", "state choice", "needs its choices"),
        ('New', 'a" string', "isn't a field"), ("New", "size integer:4", "Only choice and relation"),
    ):
        page = panel.post("/helpers/scaffold", what="new", name=name, fields=fields)
        assert page.status == 422 and error in page.words, (name, fields)


def test_plurals_and_fields():
    assert [plural(one) for one in ("post", "category", "box", "day", "bus")] == ["posts", "categories", "boxes", "days", "buses"]
    one, two = parse_fields("a: string?\nkind choice:x-y,z", False)
    assert one.nullable and two.options == ("x-y", "z")


def python(folder, *arguments):
    paths = os.pathsep.join([str(folder), str(ROOT / "src")])
    done = subprocess.run(
        [sys.executable, *arguments], cwd=folder, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONPATH": paths, "PYTHONIOENCODING": "utf-8", "DJANGO_SETTINGS_MODULE": "site_settings"},
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


SQLALCHEMY_APP = '''
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from super_admin import Admin, Helpers, Scheduling
from super_admin.backends.sqlalchemy import SQLAlchemyBackend

class Base(DeclarativeBase): pass

class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50))

engine = sa.create_engine("sqlite:///db.sqlite3")
from super_admin import LocalStorage
admin = Admin(SQLAlchemyBackend(engine), secret="x" * 40, storage=LocalStorage("up"))
scheduling = Scheduling()
scheduling.task("Say hi", "@daily", lambda run: run.write("hi"))
admin.extend(Helpers(), scheduling)
'''
MAKE = '''
{setup}
from super_admin.make import make_model
from {panel} import admin
made = make_model(admin, "BlogPost", {fields!r}, "pages", {models!r})
print(made.files[0][0], len(made.steps))
'''
USE = '''
{setup}
from {panel} import admin
admin.load("pages")
{create}
from super_admin import system
system.install(admin, password="x")
source = admin.resources["blog-posts"].source
category = admin.backend.source(admin.backend.model("Category")).create({{"name": "News"}})
values = {{"title": "A", "status": "live", "category_id": category, "size": 2, "on_sale": True}}
row = source.get(source.create(values))
print(row["title"], row["status"], row["on_sale"], row["created_at"] is not None)
'''


def test_a_new_sqlalchemy_model_works(tmp_path):
    (tmp_path / "app.py").write_text(SQLALCHEMY_APP)
    fields = FIELDS.format(relation="category_id relation:Category") + "\nphoto image?"
    python(tmp_path, "-c", MAKE.format(setup="", panel="app", fields=fields, models="app:Base"))
    use = USE.format(setup="", panel="app", create="from app import Base, engine; Base.metadata.create_all(engine)")
    assert python(tmp_path, "-c", use).strip() == "A live True True"
    assert "class CategoryResource" not in python(tmp_path, "-m", "super_admin", "make", "app:admin", "Category", "--package", "pages")
    assert (tmp_path / "pages" / "categories.py").exists()
    assert "Say hi" in python(tmp_path, "-m", "super_admin", "schedule", "app:admin")
    assert "hi\nFinished in" in python(tmp_path, "-m", "super_admin", "schedule", "app:admin", "--run", "say hi")


def test_a_new_django_model_works(tmp_path):
    (tmp_path / "news").mkdir()
    (tmp_path / "news" / "__init__.py").write_text("")
    (tmp_path / "news" / "models.py").write_text(
        "from django.db import models\n\n\nclass Category(models.Model):\n    name = models.CharField(max_length=50)\n"
    )
    (tmp_path / "site_settings.py").write_text(
        'SECRET_KEY = "x" * 40\nINSTALLED_APPS = ["super_admin.contrib.django", "news"]\nUSE_TZ = True\nMEDIA_ROOT = "up"\n'
        'DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"}}\nSUPER_ADMIN = "panel:admin"\n'
        'DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"\n'
    )
    (tmp_path / "panel.py").write_text("from super_admin.contrib.django import panel\nadmin = panel()\n")
    setup = "import django; django.setup()"
    fields = FIELDS.format(relation="category_id relation:Category") + "\nguide file?"
    python(tmp_path, "-c", MAKE.format(setup=setup, panel="panel", fields=fields, models="news"))
    python(tmp_path, "-m", "django", "makemigrations", "news")
    python(tmp_path, "-m", "django", "migrate")
    assert python(tmp_path, "-c", USE.format(setup=setup, panel="panel", create="")).strip() == "A live True True"
    shown = python(tmp_path, "-m", "django", "super_admin", "make", "news.Category", "--package", "pages", "--preview")
    assert "from news.models import Category" in shown


# The log viewer

LOG = """2026-12-27 09:00:00,123 [INFO] shop: Started
2026-12-27 09:00:01,000 [ERROR] shop.orders: Order 17 failed
Traceback (most recent call last):
  File "/app/shop/orders.py", line 12, in pay
    raise ValueError("bad card")
  File "/usr/lib/python3.12/site-packages/lib/x.py", line 3, in y
    z()
ValueError: bad card
2026-12-27 09:00:02,000 [ERROR] shop.orders: Order 18 failed
Traceback (most recent call last):
  File "/app/shop/orders.py", line 12, in pay
    raise ValueError("bad card")
  File "/usr/lib/python3.12/site-packages/lib/x.py", line 3, in y
    z()
ValueError: bad card
{"level": 40, "time": 1798362003000, "msg": "the kettle is dry", "token": "abc123", "user": {"name": "ann"}}
2026-12-27 09:00:04 INFO password=hunter2 for <b>ann</b>
"""


def write_log(name="app.log", text=LOG):
    (extras.LOGS / name).write_text(text, "utf-8", newline="\n")


def test_the_log_viewer_shows_entries_and_a_summary(panel):
    assert "No log files yet" in panel.get("/logs").words
    write_log()
    (extras.LOGS / "notes.txt").write_text("no log")
    page = panel.get("/logs")
    assert "notes.txt" not in page.text and "hunter2" not in page.text and "abc123" not in page.text and "<b>ann" not in page.text
    assert "all 5" in page.words and "error 2" in page.words and "warning 1" in page.words
    assert "3 errors and warnings in 2 different issues" in page.words
    assert "/app/shop/orders.py:12" in page.words and "Dry kettle" in page.words and "fill --kettle" in page.words
    assert "ValueError: bad card" in page.words
    page = panel.get("/logs/app.log?level=warning")
    assert page.text.count("data-log-entry") == 1
    page = panel.get("/logs/app.log?q=order+18")
    assert page.text.count("data-log-entry") == 1 and "No entry matches" in panel.get("/logs/app.log?q=zzz").words
    assert panel.get("/logs/app.log?before=x").status == 404


def test_older_entries_have_pages(panel):
    write_log(text="".join(f"2026-12-27 09:00:00 [INFO] a: entry {n} é\n" for n in range(120)))
    page = panel.get("/logs/app.log")
    seen = re.findall(r"entry (\d+) é</span>", page.text.split('id="entries"')[1])
    while older := re.search(r'href="/admin(/logs/app\.log\?before=\d+)"', page.text):
        page = panel.get(older[1])
        seen += re.findall(r"entry (\d+) é</span>", page.text.split('id="entries"')[1])
    assert [*map(int, seen)] == [*range(119, -1, -1)]


def test_logs_are_downloaded_emptied_and_deleted(panel):
    write_log()
    write_log("app-2020-01-01.log")
    page = panel.get("/logs/app.log/download")
    assert page.text.replace("\r\n", "\n") == LOG and "app.log" in page.headers["content-disposition"]
    assert "Empty this file?" in panel.get("/logs/app.log").text and "Delete this file?" in panel.get("/logs/app-2020-01-01.log").text
    assert panel.post("/logs/app.log", "DELETE").status == 303
    assert panel.post("/logs/app-2020-01-01.log", "DELETE").status == 303
    assert {one.name: one.stat().st_size for one in extras.LOGS.iterdir()} == {"app.log": 0}


def test_reading_across_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr("super_admin.logs.CHUNK", 64)
    path = tmp_path / "a.log"
    path.write_text("".join(f"2026-12-27 09:00:00 [ERROR] é number {n}\n  more of {n}\n" for n in range(30)), "utf-8", newline="\n")
    found, before = [], -1
    while True:
        part = read_back(path, before, Mask(), page=7)
        found += part.entries
        if not (before := part.next):
            break
    assert [one.message for one in found] == [f"é number {n}" for n in range(29, -1, -1)]
    assert [one.more for one in found] == [f"  more of {n}" for n in range(29, -1, -1)]


def test_formats_of_logs():
    text = "\n".join([
        "INFO:     127.0.0.1:5000 - \"GET / HTTP/1.1\" 200 OK", "[2026-12-27 09:00:00 +0000] [12] [WARNING] Worker slow",
        "2026-12-27T09:00:00.000Z error: from winston", "TypeError: x is not a function", "    at run (/app/a.js:3:4)",
        '{"levelname": "ERROR", "message": "json", "exc_info": "Traceback"}',
    ])
    assert [(one.level, one.message) for one in entries(text, Mask())] == [
        ("info", '127.0.0.1:5000 - "GET / HTTP/1.1" 200 OK'), ("warning", "Worker slow"), ("error", "from winston"), ("error", "json"),
    ]
    assert hidden_in("postgresql://me:pw@host/db") == f"postgresql://me:{MASK}@host/db"


def test_the_solutions_are_complete():
    rules = json.loads((ROOT / "src/super_admin/solutions.json").read_text("utf-8"))
    assert all(one["title"] and one["cause"] and one["steps"] and re.compile(one["match"]) for one in rules)


def test_log_files_are_written_by_day(tmp_path):
    for day in range(1, 6):
        (tmp_path / f"app-2020-01-0{day}.log").write_text("old")
    (tmp_path / "other.log").write_text("not ours")
    handler, logger = LogFile(tmp_path, keep=3), logging.getLogger("a.test")
    logger.addHandler(handler)
    logger.propagate = False
    logger.error("It failed é")
    logger.removeHandler(handler)
    today = dt.date.today().isoformat()
    assert sorted(one.name for one in tmp_path.iterdir()) == sorted([f"app-{today}.log", "app-2020-01-05.log", "app-2020-01-04.log", "other.log"])
    entry, = entries((tmp_path / f"app-{today}.log").read_text("utf-8"), Mask())
    assert (entry.level, entry.message) == ("error", "a.test: It failed é")


# Scheduling

def test_schedules():
    dhaka, new_york = ZoneInfo("Asia/Dhaka"), ZoneInfo("America/New_York")
    at = dt.datetime(2026, 12, 27, 10, 30, 30, tzinfo=UTC)
    for text, zone, wanted in (
        ("* * * * *", UTC, "2026-12-27 10:31"), ("0 3 * * *", dhaka, "2026-12-27 21:00"), ("*/15 9-17 * * mon-fri", UTC, "2026-12-28 09:00"),
        ("0 0 29 2 *", UTC, "2028-02-29 00:00"), ("0 0 1 * 1", UTC, "2026-12-28 00:00"), ("@monthly", UTC, "2027-01-01 00:00"),
        ("0 0 * * 7", UTC, "2027-01-03 00:00"),
    ):
        assert Cron(text).next(at, zone).strftime("%Y-%m-%d %H:%M") == wanted, text
    assert Cron("0 0 30 2 *").next(at, UTC) is None
    # The clock goes forward: 02:30 is missing on this day. It goes back: 01:30 comes twice, and runs once.
    spring = dt.datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert Cron("30 2 * * *").next(spring, new_york).isoformat() == "2026-03-09T06:30:00+00:00"
    autumn = Cron("30 1 * * *").next(dt.datetime(2026, 11, 1, 4, tzinfo=UTC), new_york)
    assert autumn.isoformat() == "2026-11-01T05:30:00+00:00"
    assert Cron("30 1 * * *").next(autumn, new_york).isoformat() == "2026-11-02T06:30:00+00:00"
    for wrong in ("* * * *", "60 * * * *", "5-1 * * * *", "*/0 * * * *", "x * * * *", "@often"):
        with pytest.raises(ValueError, match="Super Admin"):
            Cron(wrong)


def test_schedules_in_words():
    for text, words in (
        ("0 3 * * *", "Every day at 03:00"), ("*/5 * * * *", "Every 5 minutes"), ("0 9,17 * * 1-5", "On weekdays at 09:00 and 17:00"),
        ("15 * * * *", "Every hour at minute 15"), ("0 0 1 1 *", "On day 1 of January at 00:00"), ("0 0 1-7 * 1", ""),
    ):
        assert Cron(text).words() == words


def test_the_scheduling_page_runs_a_task(panel):
    scheduling = panel.admin.scheduling
    page = panel.get("/scheduling")
    assert "Every day at 03:00" in page.words and "Not yet" in page.words and "Times are in Asia/Dhaka" in page.words
    keys = {task.title: task.key for task in scheduling.tasks.values()}
    page = panel.post("/scheduling/run", task=keys["Count the posts"])
    assert page.status == 303
    scheduling.wait(20)
    page = panel.get("/scheduling")
    assert "Started Count the posts" in page.words and "OK" in page.words and "by admin" in page.words
    assert "Counting <b>posts</b> 3" in page.words and "<b>posts" not in page.text
    panel.post("/scheduling/run", task=keys["Fail at noon"])
    scheduling.wait(20)
    page = panel.get("/scheduling")
    assert "Failed" in page.words and "RuntimeError: No noon today" in page.words
    assert panel.post("/scheduling/run", task="none").status == 404
    limited(panel, "ext.scheduling")
    assert panel.get("/scheduling").status == 200


def test_a_due_run_is_claimed_once(panel):
    scheduling, settings = panel.admin.scheduling, panel.admin.backend.system("settings")
    due = dt.datetime(2026, 12, 27, 21, tzinfo=UTC)  # 03:00 in Dhaka.
    scheduling.tick(due - dt.timedelta(minutes=1))
    task = next(iter(scheduling.tasks.values()))
    assert settings.find("key", f"scheduling.{task.key}") is None
    scheduling.tick(due)
    scheduling.wait(20)
    first = settings.find("key", f"scheduling.{task.key}")["value"]
    scheduling.tick(due)  # As another server does.
    scheduling.wait(20)
    assert settings.find("key", f"scheduling.{task.key}")["value"] == first
    assert json.loads(first)["output"] == "Counting <b>posts</b>\n3" and json.loads(first)["by"] is None
    scheduling.tick(due + dt.timedelta(days=1))
    scheduling.wait(20)
    assert settings.find("key", f"scheduling.{task.key}")["value"] != first


def test_a_running_task_does_not_start_again(panel):
    scheduling, settings = panel.admin.scheduling, panel.admin.backend.system("settings")
    task = next(iter(scheduling.tasks.values()))
    note = scheduling._claim(task, "ann")
    assert note and scheduling._claim(task, "bob") is None
    with pytest.raises(ValueError, match="running already"):
        scheduling.run("count the posts")
    assert "Running" in panel.get("/scheduling").words
    row = settings.find("key", f"scheduling.{task.key}")
    settings.swap(row["id"], "value", row["value"], json.dumps({**json.loads(note), "started": "2020-01-01T00:00:00Z"}))
    assert "Not finished" in panel.get("/scheduling").words  # Its process has died.
    assert scheduling.run("count the posts")["failed"] is False


def test_the_schedule_starts_and_stops(panel):
    scheduling, begun = panel.admin.scheduling, threading.active_count()
    scheduling.start()
    scheduling.start()
    assert threading.active_count() == begun + 1
    scheduling.stop()
    scheduling._loop.join(5)
    assert not scheduling._loop.is_alive()


def test_extensions_say_what_is_wrong():
    with pytest.raises(ValueError, match="no time zone"):
        Scheduling(timezone="Moon/Base")
    scheduling = Scheduling()
    scheduling.task("A", "@daily", print)
    for title, timeout in (("a", 5), (" ", 5), ("B", 0)):
        with pytest.raises(ValueError, match="Super Admin"):
            scheduling.task(title, "@daily", print, timeout=timeout)
    with pytest.raises(ValueError, match="extend"):
        scheduling.start()
    with pytest.raises(ValueError, match="command"):
        Helpers().command("two words", "", print)
    assert LogViewer("no such folder").files() == [] and cli.COMMANDS and make_model
