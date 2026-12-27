"""The list page: filters, scopes, inline editing, actions, order, quick create, batch edit and exports."""

import csv
import datetime as dt
import io
import re
import zipfile

import pytest

import tasks
from conftest import PASSWORD, sqlalchemy_admin
from super_admin import Action, Column, Filter, Scope, export, system
from super_admin.admin import MASK


@pytest.fixture
def panel(browser):
    """Four tasks: Ant, Bee, Cat and =Dog, in this order."""
    browser.login()
    browser.news = browser.admin.resources["categories"].source.create({"name": "News"})
    tags = browser.admin.resources["posts"].source
    browser.tags = [make_tag(browser, tags, name) for name in ("red", "blue")]
    source = browser.admin.resources["tasks"].source
    day = dt.datetime(2026, 12, 24)
    browser.ids = [source.create({"position": n, **row}) for n, row in enumerate((
        {"title": "Ant", "points": 10, "hours": "1.50", "made_at": day, "due": dt.date(2025, 1, 1), "note": "small"},
        {"title": "Bee", "points": 60, "hours": "2.25", "made_at": day.replace(hour=23, minute=59), "status": "busy", "done": True},
        {"title": "Cat", "points": 70, "made_at": dt.datetime(2026, 11, 30, 12), "category_id": browser.news, "tags": browser.tags},
        {"title": "=Dog", "points": -5, "status": "closed", "due": dt.date(2026, 3, 1)},
    ), 1)]
    tasks.seen.clear()
    browser.get("/tasks")
    return browser


def make_tag(browser, posts, name):
    if browser.shop == "django":
        from project.shop.models import Tag

        return Tag.objects.create(name=name).pk
    import shop

    return posts.sibling(shop.Tag).create({"name": name})


def row(panel, n):
    return panel.admin.resources["tasks"].source.get(panel.ids[n])


def titles(page):
    """The titles of the rows, by the inputs that change them."""
    assert page.status in (200, 422), page.words
    return re.findall(r'<input type="text" name="title" value="([^"]*)" aria-label="New value"', page.text)


def order(panel):
    rows = panel.admin.resources["tasks"].source.list(system.Query(sort="position"))[0]
    return [one["title"] for one in rows]


FILTERS = [
    ("", "Ant Bee Cat =Dog"),
    ("title=a", "Ant Cat"),
    ("name=ee&name.op=has", "Bee"), ("name=a&name.op=starts", "Ant"), ("name=t&name.op=ends", "Ant Cat"),
    ("name=Ant&name.op=eq", "Ant"), ("name=Ant&name.op=ne", "Bee Cat =Dog"), ("name=Ant&name.op=wrong", "Ant"),
    ("points.from=10&points.to=60", "Ant Bee"), ("points.from=61", "Cat"), ("points.to=0", "=Dog"),
    ("score=60&score.op=gt", "Cat"), ("score=60&score.op=ge", "Bee Cat"), ("score=60&score.op=lt", "Ant =Dog"),
    ("score=60&score.op=le", "Ant Bee =Dog"), ("score=60&score.op=ne", "Ant Cat =Dog"), ("score=60", "Bee"),
    ("hours=2", "Bee"), ("most=2", "Ant"),
    ("status=open&status=closed", "Ant Cat =Dog"), ("status[]=busy", "Bee"), ("status=unknown", "Ant Bee Cat =Dog"),
    ("state=busy", "Bee"), ("not=busy&not=closed", "Ant Cat"),
    ("category_id={news}", "Ant Bee =Dog"),
    ("made_at.from=2026-12-24&made_at.to=2026-12-24", "Ant Bee"), ("made_at.to=2026-12-23", "Cat"),
    ("month=2026-11", "Cat"), ("month=2026-12", "Ant Bee"), ("due=2025", "Ant"), ("day=2026-03-01", "=Dog"),
    ("done=1", "Bee"), ("done=0", "Ant Cat =Dog"),
    ("sort_=60", "Bee Cat"),
    ("scope=open-ones", "Ant Cat =Dog"), ("scope=big", "Bee Cat"), ("scope=big&done=0", "Cat"), ("scope=none", "Ant Bee Cat =Dog"),
    ("sort=-points", "Cat Bee Ant =Dog"), ("sort=points", "=Dog Ant Bee Cat"), ("sort=unknown", "Ant Bee Cat =Dog"),
    ("q=small", "Ant"), ("title=%25", ""),
]


def test_filters(panel):
    wrong = {}
    for query, found in FILTERS:
        shown = titles(panel.get("/tasks?" + query.format(news=panel.news)))
        if shown != found.split():
            wrong[query] = shown
    assert not wrong


def test_a_wrong_filter_is_shown_and_not_used(panel):
    for query, text in (
        ("points.from=many", "many"), ("month=2026-13", "Enter a month"), ("due=26", "Enter a year"), ("day=tomorrow", "tomorrow"),
        ("sort_=x", "Enter another value."),
    ):
        page = panel.get("/tasks?" + query)
        assert len(titles(page)) == 4 and "A filter wasn't used" in page.words and text in page.text, query
    for query in ("points.from=99999999999999999999999999", "ids[]=x", "page=99999999999", "per_page=x", "title=%00", "q=%00a", "made_at.to=9999-12-31"):
        assert panel.get("/tasks?" + query).status == 200, query


def test_the_list_keeps_what_was_chosen(panel):
    page = panel.get("/tasks?status=open&status=closed&points.from=-9&scope=open-ones&per_page=10&columns=title&columns=due&name=o&name.op=ends")
    kept = "scope=open-ones&per_page=10&columns=title&columns=due&name.op=ends&name=o&points.from=-9&status=open&status=closed"
    assert f'href="/admin/tasks?sort=title&{kept}"' in page.text.replace("&amp;", "&")
    assert page.text.count("<th") == 6  # The line itself, the handle, the box to select, two columns and the actions.
    assert 'name="columns" value="due" form="grid-form" checked' in page.text
    assert not re.search(r'value="points" form="grid-form" checked', page.text)


def test_the_parts_of_the_list(panel):
    page = panel.get("/tasks")
    for part in (
        "data-grid-hotkeys", "grid-fixed-header", 'data-grid-fix="1 1"', "&lt;4&gt; here", "<b>Foot</b>", 'data-sa-tooltip="What to do"',
        f'data-grid-open="/admin/tasks/{panel.ids[0]}/edit"', 'data-inline-move="up"', "data-column-filter", "data-grid-batch-edit",
        'class="grid-selector-choice', "Open ones", "Quick create", "Go away", 'data-grid-confirm="Really?"', "data-grid-drag",
        'form="grid-order"', 'name="csrf-token"', "<i>Bee</i><br>big",
    ):
        assert part in page.text, part
    assert ">None<" not in page.text.replace("> None<", "") and "undefined" not in page.text
    total = re.sub(r"<[^>]+>|\s", " ", page.text.split("<tfoot>")[1].split("</tfoot>")[0]).split()
    assert total == ["Total", "135", "3.75"]
    page = panel.get("/tasks?done=1")
    assert "60" in page.text.split("<tfoot>")[1].split("</tfoot>")[0] and "<tfoot>" not in panel.get("/tasks?title=zz").text
    page = panel.get("/tasks?sort=title")
    assert "data-grid-row" not in page.text and "sort=position" in page.text


def test_values_are_changed_in_the_list(panel):
    one = f"/tasks/{panel.ids[0]}"

    def change(cell, name, *values, **more):
        return panel.fetch(one, **{"_inline": name, "_cell": str(cell), name: list(values), **more})

    page = change(1, "title", "Ape <b>")
    assert page.status == 200 and "Ape &lt;b&gt;" in page.data["cell"] and 'data-inline="title"' in page.data["cell"]
    page = change(2, "status", "busy")
    assert 'data-value="busy"' in page.data["cell"]
    assert change(3, "points", "11").status == 200
    assert change(5, "urgent", "1").status == change(5, "done", "1").status == change(5, "done", "0").status == 200
    assert change(7, "category_id", str(panel.news)).status == 200
    assert "News" in change(7, "category_id", str(panel.news)).data["cell"]
    page = change(8, "tags", *map(str, panel.tags))
    assert "red, blue" in page.data["cell"] and "data-inline-list" in page.data["cell"]
    assert change(9, "due", "2026-05-06").status == 200 and change(10, "note", "a\r\nb").status == 200
    now = row(panel, 0)
    assert (now["title"], now["status"], now["points"], now["urgent"], now["done"]) == ("Ape <b>", "busy", 11, True, False)
    assert (now["category_id"], sorted(now["tags"]), now["due"], str(now["hours"])) == (panel.news, sorted(panel.tags), dt.date(2026, 5, 6), "1.50")
    assert now["note"].split() == ["a", "b"] and now["made_at"] == dt.datetime(2026, 12, 24)
    assert change(7, "category_id", "").status == change(8, "tags").status == 200
    assert row(panel, 0)["category_id"] is None and row(panel, 0)["tags"] == []


def test_a_wrong_value_isnt_saved(panel):
    one, before = f"/tasks/{panel.ids[0]}", row(panel, 0)
    for cell, name, value in (
        (1, "title", ""), (1, "title", "x" * 51), (2, "status", "unknown"), (3, "points", "many"), (3, "points", "13"),
        (4, "hours", "3"), (1, "points", "3"), (99, "title", "New"), (-1, "title", "New"), (6, "position", "3"), (7, "category_id", "999"),
        (11, "size", "3"), (0, "id", "3"),
    ):
        page = panel.fetch(one, _inline=name, _cell=str(cell), **{name: value})
        assert page.status == 422 and page.data["message"], (name, value)
    assert "Unlucky." in panel.fetch(one, _inline="points", _cell="3", points="13").data["message"]
    assert row(panel, 0) == before
    assert panel.fetch(one, token="other", _inline="title", _cell="1", title="New").status == 419
    assert panel.fetch("/tasks/0", _inline="title", _cell="1", title="New").status == 404
    panel.post("/auth/logout")
    assert panel.fetch(one, token="other", _inline="title", _cell="1", title="New").status == 419
    panel.get("/auth/login")
    assert panel.fetch(one, _inline="title", _cell="1", title="New").status == 401


def test_the_hooks_get_the_whole_row(panel):
    page = panel.fetch(f"/tasks/{panel.ids[0]}", _inline="title", _cell="1", title="auto")
    assert page.status == 200 and row(panel, 0)["note"] == "By the hook"
    (first, values, pk), (second, saved, saved_pk) = tasks.seen
    assert (first, second, pk, saved_pk) == ("saving", "saved", panel.ids[0], panel.ids[0])
    assert (values["title"], values["points"], values["note"], saved["note"]) == ("auto", 10, "small", "By the hook")


def test_rows_are_moved(panel):
    move = {"_inline": "position", "_cell": "6"}
    page = panel.fetch(f"/tasks/{panel.ids[0]}", _move="down", **move)
    assert page.data == {"reload": True} and order(panel) == ["Bee", "Ant", "Cat", "=Dog"]
    panel.fetch(f"/tasks/{panel.ids[3]}", _move="up", **move)
    assert order(panel) == ["Bee", "Ant", "=Dog", "Cat"]
    assert panel.fetch(f"/tasks/{panel.ids[1]}", _move="up", **move).status == 200, "the first row stays"
    assert order(panel) == ["Bee", "Ant", "=Dog", "Cat"]
    assert panel.fetch(f"/tasks/{panel.ids[1]}", _move="left", **move).status == 422


def test_rows_are_dragged(panel):
    ids = [str(panel.ids[n]) for n in (2, 0, 3, 1)]
    panel.referer = "http://localhost/admin/tasks?per_page=10"
    page = panel.post("/tasks", _method="PUT", **{"ids[]": ids})
    assert (page.status, page.headers["location"]) == (303, "/admin/tasks?per_page=10")
    assert order(panel) == ["Cat", "Ant", "=Dog", "Bee"] and "The order is saved." in panel.get("/tasks").words
    panel.post("/tasks", _method="PUT", **{"ids[]": ids[1:3][::-1]})
    assert order(panel) == ["Cat", "=Dog", "Ant", "Bee"], "a part of the list keeps its places"
    for wrong in ([ids[0], ids[0]], [ids[0], "999"], ["x"], []):
        panel.post("/tasks", _method="PUT", **{"ids[]": wrong})
        assert "The order is saved." not in panel.get("/tasks").words, wrong
    source = panel.admin.resources["tasks"].source
    for one in panel.ids:
        source.update(one, {"position": 5})
    panel.post("/tasks", _method="PUT", **{"ids[]": ids})
    assert order(panel) == ["Cat", "Ant", "=Dog", "Bee"], "rows with the same number are told apart"


def test_actions(panel):
    ids = [str(one) for one in panel.ids]
    panel.referer = "http://localhost/admin/tasks?scope=big"
    page = panel.post("/tasks/actions/finish", **{"ids[]": ids[:3]})
    assert (page.status, page.headers["location"]) == (303, "/admin/tasks?scope=big")
    assert "Finished 3." in panel.get("/tasks").words and [row(panel, n)["done"] for n in range(4)] == [True, True, True, False]
    page = panel.post("/tasks/actions/away")
    assert page.headers["location"] == "/elsewhere" and "Bye." in panel.get("/tasks").words

    page = panel.post("/tasks/actions/rename", **{"ids[]": ids[0], "rename.title": "Asp", "rename.password": "hidden-1"})
    assert page.status == 303 and row(panel, 0)["title"] == "Asp" and "Rename: done." in panel.get("/tasks").words
    for sent, text in (("", "This field is required."), ("taken", "This title is taken.")):
        page = panel.post("/tasks/actions/rename", **{"ids[]": ids[1], "rename.title": sent, "title": "Other"})
        assert page.status == 422 and "data-grid-action-reopen" in page.text and "Bee" in page.text, page.words
        assert f'<input type="hidden" name="ids[]" value="{ids[1]}">' in page.text
        assert text in page.words
    assert row(panel, 1)["title"] == "Bee"

    panel.post("/tasks/actions/half", **{"ids[]": ids[1]})
    assert "The robot is out of order." in panel.get("/tasks").words and row(panel, 1)["title"] == "Bee", "it was undone"
    for data in ({}, {"ids[]": ["999"]}, {"ids[]": ids[:2]}, {"ids[]": [str(n) for n in range(1001)]}):
        panel.post("/tasks/actions/half", **data)
        words = panel.get("/tasks").words
        assert "Select the rows first." in words or "one row at a time" in words or "at most 1000" in words, data
    assert panel.post("/tasks/actions/unknown").status == 404 and panel.get("/tasks/actions/finish").status == 404
    logged = panel.admin.system()["auth/logs"].source.list(system.Query(per_page=100))[0]
    assert not any("hidden-1" in one["input"] for one in logged) and any(MASK in one["input"] for one in logged)


def test_an_action_on_the_detail_page(panel):
    one = f"/tasks/{panel.ids[0]}"
    page = panel.get(one)
    assert 'form="action-rename"' in page.text and "action-finish" not in page.text and "action-half" not in page.text
    panel.referer = "http://localhost/admin" + one
    page = panel.post("/tasks/actions/rename", **{"ids[]": str(panel.ids[0]), "rename.title": "Asp"})
    assert page.headers["location"] == "/admin" + one


def test_many_rows_are_deleted_or_none(panel):
    ids = [str(one) for one in panel.ids]
    panel.post("/tasks", _method="DELETE", **{"ids[]": ids[:2]})
    assert "Deleted 2 rows." in panel.get("/tasks").words and order(panel) == ["Cat", "=Dog"]
    other = panel.admin.resources["categories"].source.create({"name": "Unused"})
    panel.post("/categories", _method="DELETE", **{"ids[]": [str(other), str(panel.news)]})
    assert panel.admin.resources["categories"].source.count() == 2, "a task needs one of them"
    assert "Select the rows first." in (panel.post("/tasks", _method="DELETE"), panel.get("/tasks"))[1].words
    user = panel.admin.system()["auth/users"].source.list(system.Query())[0][0]["id"]
    panel.post("/auth/users", _method="DELETE", **{"ids[]": str(user)})
    assert "your own account" in panel.get("/auth/users").words


def test_quick_create(panel):
    page = panel.post("/tasks", _quick="1", title="Eel", points="4")
    assert page.status == 303 and order(panel)[-1] == "Eel", "a new row goes last"
    page = panel.post("/tasks", _quick="1", title="", points="4")
    assert page.status == 422 and len(titles(page)) == 5 and 'aria-expanded="true"' in page.text
    page = panel.post("/tasks", _quick="1", title="Fox", points="13")
    assert page.status == 422 and "Unlucky." in page.words and 'value="Fox"' in page.text


def test_several_rows_are_edited_one_after_another(panel):
    ids = [str(one) for one in panel.ids]
    page = panel.get(f"/tasks/{ids[0]}/edit?ids[]={ids[1]}&ids[]=999&ids[]={ids[2]}")
    assert "3 left" in page.words and page.text.count('name="_next"') + page.text.count('name="_next[]"') == 3
    data = {"title": "Ape", "status": "open", "points": "1", "position": "1"}
    wrong = panel.post(f"/tasks/{ids[0]}", _method="PUT", **{**data, "title": "", "_next[]": [ids[1], "999", ids[2]]})
    assert wrong.status == 422 and "3 left" in wrong.words
    page = panel.post(f"/tasks/{ids[0]}", _method="PUT", **{**data, "_next[]": [ids[1], "999", ids[2]]})
    assert page.headers["location"].startswith(f"/admin/tasks/{ids[1]}/edit?ids") and page.headers["location"].endswith(f"=999&ids%5B%5D={ids[2]}")
    page = panel.post(f"/tasks/{ids[1]}", _method="PUT", **{**data, "_next[]": ["999", ids[2]]})
    assert page.headers["location"] == f"/admin/tasks/{ids[2]}/edit"
    assert panel.post(f"/tasks/{ids[2]}", _method="PUT", **data).headers["location"] == "/admin/tasks"


def lines(page):
    assert page.status == 200, page.text
    return list(csv.reader(io.StringIO(page.text.removeprefix("\ufeff"))))


def test_exports(panel):
    page = panel.get("/tasks?export=all&format=csv")
    assert page.headers["content-type"].startswith("text/csv") and "attachment" in page.headers["content-disposition"]
    head, *rows = lines(page)
    assert head[:6] == ["ID", "Title", "Status", "Points", "Hours", "Flags"] and "Due" not in head
    assert [one[1] for one in rows] == ["Ant", "Bee", "Cat", "'=Dog"] and rows[3][3] == "-5"
    assert rows[1][2:6] == ["Busy", "60", "2.25", "Done"] and rows[1][-1].split() == ["Bee", "big"]
    assert rows[2][7:9] == ["News", "red, blue"] and rows[0][-1] == ""
    assert lines(panel.get("/tasks?export=all&format=csv&columns=title&columns=due&sort=-points&scope=big")) == [["Title", "Due"], ["Cat", ""], ["Bee", ""]]
    assert len(lines(panel.get("/tasks?export=all&format=csv&points.from=60"))) == 3
    only = f"/tasks?export=selected&format=csv&columns=title&ids[]={panel.ids[0]}&ids[]={panel.ids[2]}"
    assert lines(panel.get(only)) == [["Title"], ["Ant"], ["Cat"]]
    assert lines(panel.get("/tasks?export=selected&format=csv&columns=title")) == [["Title"]]
    assert len(lines(panel.get("/tasks?export=page&format=csv&page=2"))) == 1
    assert panel.get("/tasks?export=all&format=pdf").status == 404 and panel.get("/tasks?export=other").status == 404
    panel.admin.resources["tasks"].export_limit = 3
    try:
        page = panel.get("/tasks?export=all&format=csv")
        assert page.status == 422 and "at most 3" in page.words
        assert len(lines(panel.get("/tasks?export=all&format=csv&scope=big"))) == 3
    finally:
        panel.admin.resources["tasks"].export_limit = 100_000
    assert panel.get("/tasks?export=all&format=xlsx").status == 200


def test_an_export_reads_every_page(panel):
    source = panel.admin.resources["categories"].source
    with panel.admin.backend.transaction():
        for n in range(510):
            source.create({"name": f"Group {n}"})
    rows = lines(panel.get("/categories?export=all&format=csv"))
    assert len(rows) == 512 and len({one[0] for one in rows}) == 512


def test_permissions(panel):
    source = panel.admin.backend.system
    right = source("permissions").create({"name": "Look", "slug": "look", "http_method": "GET", "http_path": "/tasks*"})
    act = source("permissions").create({"name": "Act", "slug": "act", "http_method": "POST", "http_path": "/tasks/actions/finish"})
    source("users").create({"username": "guest", "name": "Guest", "password": system.hash_password(PASSWORD), "permissions": [right, act]})
    panel.post("/auth/logout")
    panel.login("guest")
    page = panel.get("/tasks")
    for part in ("data-inline", "data-grid-row", "Quick create", "Rename", "Go away", "grid-order", "data-grid-batch-edit", 'value="DELETE"'):
        assert part not in page.text, part
    assert "Finish" in page.words and "Export" in page.words and "Done" in page.words
    one = f"/tasks/{panel.ids[0]}"
    page = panel.fetch(one, _inline="title", _cell="1", title="New")
    assert page.status == 403 and "permission" in page.data["message"]
    assert panel.post("/tasks", _method="PUT", **{"ids[]": "1"}).status == panel.post("/tasks", _method="DELETE").status == 403
    assert panel.post("/tasks/actions/rename", **{"ids[]": "1"}).status == 403
    assert panel.post("/tasks/actions/finish", **{"ids[]": str(panel.ids[0])}).status == 303 and row(panel, 0)["done"]


def test_the_panels_own_lists_can_be_exported(panel):
    page = panel.get("/auth/users?export=all&format=csv")
    assert page.status == 200 and "admin" in page.text and "scrypt" not in page.text


def test_a_workbook():
    data = export.write("xlsx", "A/B: [x] & a title that is much too long", [["Name", "N"], ["<b>\x01", "12.5"], ["=1+1", "007"], ["", "-3"]])
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        assert book.testzip() is None
        assert 'name="A B   x  &amp; a title that is much' in book.read("xl/workbook.xml").decode()
        sheet = book.read("xl/worksheets/sheet1.xml").decode()
    assert "&lt;b&gt;</t>" in sheet and '<c r="B2"><v>12.5</v></c>' in sheet and '<c r="B4"><v>-3</v></c>' in sheet
    assert ">=1+1</t>" in sheet and ">007</t>" in sheet and 'r="A4"' not in sheet and 'r="A1" s="1"' in sheet


def test_a_csv_runs_no_formula():
    data = export.write("csv", "", [["=1", "+a", "-5", "+4.2", "@x", "a,b", 'c"d', "\tx"]]).decode("utf-8-sig")
    assert next(csv.reader(io.StringIO(data))) == ["'=1", "'+a", "-5", "+4.2", "'@x", "a,b", 'c"d', "'\tx"]


@pytest.mark.parametrize("options", [
    {"list": [Column("id", edit=True)]}, {"list": [Column("hours", edit="switch")]}, {"list": [Column("title", edit="order")]},
    {"list": [Column("title", edit=True)], "read_only": True}, {"list": [Column("title", total=True)]},
    {"list": [Column("x", edit=["title"])]}, {"list": [Column("title", edit=True)], "form": ["points"]},
    {"order": "title"}, {"order": "unknown"}, {"order": "position", "read_only": True},
    {"filters": ["unknown"]}, {"filters": ["tags"]}, {"filters": [Filter("title", "min")]}, {"filters": [Filter("title", "in")]},
    {"filters": [Filter("title", "unknown")]}, {"filters": [Filter("title", look="links")]}, {"filters": ["points", "points"]},
    {"filters": [Filter("points", "month")]}, {"filters": [Filter("done", "compare")]},
    {"scopes": [Scope("Bad", [("unknown", 1)])]}, {"scopes": [Scope("Bad", [("title", "~", 1)])]},
    {"quick_create": ["points"]}, {"quick_create": ["unknown"]},
    {"actions": [Action("a", "A", print), Action("a", "B", print)]},
])
def test_wrong_options_are_refused(options):
    import shop

    admin, _ = sqlalchemy_admin()
    with pytest.raises(ValueError, match="Super Admin: "):
        admin.resource(shop.Task, slug="more", **options)


def test_wrong_actions_are_refused():
    for options in ({"key": "Two Words"}, {"key": "a", "kind": "other"}):
        with pytest.raises(ValueError, match="action"):
            Action(**{"label": "A", "run": print, **options})
    assert Filter("page").param == "page_" and Filter("title", key="q").param == "q_"


def test_two_scopes_need_two_names():
    import shop

    admin, _ = sqlalchemy_admin()
    with pytest.raises(ValueError, match="scope"):
        admin.resource(shop.Task, slug="more", scopes=[Scope("One", []), Scope("one", [])])


def test_conditions_of_a_source():
    admin, _ = sqlalchemy_admin()
    source = admin.resources["tasks"].source
    for title, hours in (("100%", None), ("a_b", 1), ("ab", 2)):
        source.create({"title": title, "hours": hours})

    def found(*filters):
        return [one["title"] for one in source.list(system.Query(filters=filters, sort="id"))[0]]

    assert found(("title", "contains", "%")) == ["100%"] and found(("title", "contains", "_")) == ["a_b"]
    assert found(("hours", "!=", 1)) == found(("hours", "not in", [1])) == ["100%", "ab"]
    assert found(("hours", None)) == ["100%"] and found(("title", ["ab", "a_b"])) == ["a_b", "ab"] and found(("title", [])) == []
    assert source.sum("hours", system.Query(filters=(("title", "x"),))) is None and int(source.sum("hours", system.Query())) == 3
