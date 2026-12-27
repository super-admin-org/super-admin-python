import json
import re

import pytest
from markupsafe import Markup

from conftest import PASSWORD
from super_admin import Tree, system
from super_admin import widgets as w


def grow(browser, *lines):
    """Makes shelves from names such as "A" and "A/B", and returns their IDs by name."""
    source, ids = browser.admin.resources["shelves"].source, {}
    for number, line in enumerate(lines, 1):
        above, _, name = line.rpartition("/")
        ids[name] = source.create({"name": name, "parent_id": ids.get(above), "position": number})
    return ids


def shape(browser):
    """The names of the rows in order, each below its parent."""
    tree, rows = browser.admin.resources["shelves"].tree, browser.admin.resources["shelves"].rows()

    def names(nodes):
        return [node["row"]["name"] if not node["children"] else {node["row"]["name"]: names(node["children"])} for node in nodes]

    return names(tree.nest(rows, "id"))


def order(*places):
    return json.dumps([{"id": str(p[0]), "children": json.loads(order(*p[1:]))} if isinstance(p, tuple) else {"id": str(p)} for p in places])


def test_the_tree_shows_and_moves_rows(browser):
    browser.login()
    assert "No rows yet." in browser.get("/shelves").words
    ids = grow(browser, "A", "A/B", "C", "B/D")
    page = browser.get("/shelves")
    assert page.status == 200 and "A &lt;shelf&gt;" in page.text and "super-admin-tree.js" in page.text
    assert re.findall(r'data-id="(\d+)"', page.text) == [str(ids[name]) for name in "ABDC"]
    assert "data-menu-save" in page.text and "/shelves/create" in page.text

    a, b, c, d = (ids[name] for name in "ABCD")
    assert browser.post("/shelves", _method="PUT", _order=order(c, (b, a), d)).status == 303
    assert "The order is saved." in browser.get("/shelves").words
    assert shape(browser) == ["C", {"B": ["A"]}, "D"]
    rows = {row["name"]: row for row in browser.admin.resources["shelves"].rows()}
    assert [rows[name]["position"] for name in "CBAD"] == [1, 2, 3, 4] and rows["B"]["parent_id"] is None

    for sent, message in (
        ("nonsense", "isn't valid"), ("{}", "isn't valid"), ("[" * 100_000, "isn't valid"), (order(a, b, c), "have changed"),
        (order(a, a, b, c, d), "have changed"), (order(a, b, c, d, 99999), "have changed"), ("[1]", "have changed"),
        (order((a, (b, (c, d)))), "at most 3 levels"),
    ):
        assert browser.post("/shelves", _method="PUT", _order=sent).status == 303
        assert message in browser.get("/shelves").words, sent[:50]
        assert shape(browser) == ["C", {"B": ["A"]}, "D"]


def test_the_form_offers_parents_that_fit(browser):
    browser.login()
    ids = grow(browser, "A", "A/B", "B/C", "D", "D/E")

    def offered(path):
        select = re.search(r'<select[^>]*name="parent_id".*?</select>', browser.get(path).text, re.DOTALL)[0]
        return re.findall(r'value="(\d*)"', select), re.findall(r'value="(\d*)" selected', select)

    every = [str(ids[name]) for name in "ABDE"]
    assert offered("/shelves/create") == (["", *every], [""]), "C is on the last level"
    assert 'name="position"' not in browser.get("/shelves/create").text, "a new row goes last"
    assert offered(f"/shelves/{ids['B']}/edit") == (["", str(ids["A"]), str(ids["D"])], [str(ids["A"])])
    assert offered(f"/shelves/{ids['A']}/edit") == ([""], [""])

    sent = {"name": "New", "lit": "1", "position": "1"}
    assert browser.post("/shelves", **sent, parent_id=str(ids["C"])).status == 422, "too deep"
    assert browser.post("/shelves", **sent, parent_id=str(ids["E"])).status == 303
    new = browser.admin.resources["shelves"].source.find("name", "New")
    assert (new["parent_id"], new["position"]) == (ids["E"], 6)
    for parent in (ids["A"], ids["C"], 99999, "x"):
        page = browser.post(f"/shelves/{ids['A']}", _method="PUT", name="A", position="1", parent_id=str(parent))
        assert page.status == 422 and "Choose from the list." in page.words
    assert browser.post(f"/shelves/{ids['B']}", _method="PUT", name="B", position="2", parent_id="").status == 303
    assert browser.admin.resources["shelves"].source.get(ids["B"])["parent_id"] is None


def test_deleting_a_row_deletes_those_below(browser):
    browser.login()
    ids = grow(browser, "A", "A/B", "B/C", "D", "D/Nailed")
    browser.post(f"/shelves/{ids['A']}", _method="DELETE")
    assert "Deleted 3 rows." in browser.get("/shelves").words
    browser.post(f"/shelves/{ids['D']}", _method="DELETE")
    assert "This shelf is nailed." in browser.get("/shelves").words
    assert shape(browser) == [{"D": ["Nailed"]}]


def test_rows_in_a_circle_still_show(browser):
    browser.login()
    ids = grow(browser, "A", "A/B", "C")
    source = browser.admin.resources["shelves"].source
    source.update(ids["A"], {"parent_id": ids["B"]})
    assert shape(browser) == ["C", {"A": ["B"]}]
    assert browser.get("/shelves").status == 200
    assert browser.get(f"/shelves/{ids['A']}/edit").status == 200
    assert browser.post("/shelves", _method="PUT", _order=order(ids["A"], ids["B"], ids["C"])).status == 303
    assert shape(browser) == ["A", "B", "C"]


def test_the_switch_of_a_row(browser):
    browser.login()
    ids = grow(browser, "A", "Fixed")
    source = browser.admin.resources["shelves"].source
    browser.get("/shelves")
    page = browser.fetch(f"/shelves/{ids['A']}/switch", visible="0")
    assert (page.status, page.data["visible"], page.data["message"]) == (200, False, "A: Lit is off.")
    assert "Dashboard" in page.data["menu"] and source.get(ids["A"])["lit"] is False
    assert browser.fetch(f"/shelves/{ids['A']}/switch", visible="1").data["visible"] and source.get(ids["A"])["lit"] is True
    page = browser.fetch(f"/shelves/{ids['Fixed']}/switch", visible="0")
    assert (page.status, page.data["message"]) == (422, "This one stays lit.")
    assert browser.post(f"/shelves/{ids['A']}/switch", _method="PUT", visible="0").status == 303, "without the script"
    assert "A: Lit is off." in browser.get("/shelves").words
    assert browser.get(f"/shelves/{ids['A']}/switch").status == 404


def test_permissions_limit_the_tree(browser):
    ids = grow(browser, "A")
    backend = browser.admin.backend
    look = backend.system("permissions").create({"name": "Look", "slug": "look", "http_method": "GET", "http_path": "/shelves*"})
    user = system.create_user(browser.admin, "rima", PASSWORD)
    backend.system("users").update(user, {"permissions": [look]})
    browser.get("/auth/login")
    browser.post("/auth/login", username="rima", password=PASSWORD)
    page = browser.get("/shelves")
    assert page.status == 200 and "dd-fixed" in page.text
    for part in ("data-menu-save", "data-menu-visibility", 'value="DELETE"', "/edit", "/create"):
        assert part not in page.text, part
    assert browser.post("/shelves", _method="PUT", _order=order(ids["A"])).status in (403, 419)
    assert browser.get("/stock/report").status == 403


def test_the_menu_is_a_tree(browser):
    browser.login()
    menu = browser.admin.backend.system("menu")
    page = browser.get("/auth/menu")
    assert page.status == 200 and 'name="parent_id"' in page.text and "data-icon-picker" in page.text
    group = menu.find("title", "Admin")
    sent = {"title": "Docs", "icon": "icon-list", "uri": "https://example.com", "is_visible": "1", "permission": ""}
    assert browser.post("/auth/menu", **sent, parent_id=str(group["id"])).status == 303
    docs = menu.find("title", "Docs")
    assert docs["parent_id"] == group["id"] and docs["order"] == max(row["order"] for row in browser.admin.system()["auth/menu"].rows())
    assert browser.post("/auth/menu", **{**sent, "permission": "nothing"}, parent_id="0").status == 422
    assert browser.post("/auth/menu", **sent, parent_id="99999").status == 422

    browser.get("/auth/menu")
    page = browser.fetch(f"/auth/menu/{docs['id']}/switch", visible="0")
    assert page.data["message"] == "Docs is hidden from the menu." and "https://example.com" not in page.data["menu"]
    page = browser.fetch(f"/auth/menu/{group['id']}/switch", visible="0")
    assert "Nothing in the menu leads to this page now: its address is /admin/auth/menu." in page.data["message"]
    assert "Users" not in page.data["menu"] and browser.get("/auth/menu").status == 200
    browser.post(f"/auth/menu/{group['id']}", _method="DELETE")
    assert menu.find("title", "Users") is None and menu.find("title", "Dashboard")


def test_own_pages(browser):
    browser.login()
    page = browser.get("/stock/report?month=may")
    assert page.status == 200 and "For &lt;" in page.text and "in may" in page.words
    assert "&lt;Box&gt;" in page.text and "<u>line</u>" in page.text and "&lt;b&gt;" in page.text and "Yes" in page.words
    assert 'href="/admin/shelves"' in page.text and "lg:col-span-8" in page.text and "lg:col-span-4" in page.text
    assert "Report" in browser.get("/").words, "it is in the menu"
    assert browser.post("/stock/report").status == 404 and browser.get("/stock/report/x").status == 404
    for slug in ("shelves", "stock/report", "auth/x", "A b"):
        with pytest.raises(ValueError):
            browser.admin.page(slug, "Again", lambda visit: "")


def test_the_dashboard_and_the_top_bar(browser):
    browser.login()
    admin = browser.admin

    def broken(visit):
        raise RuntimeError("no")

    try:
        admin.dashboard(lambda visit: w.box("Hello", Markup("<em>you</em>")))
        admin.navbar(left=lambda visit: ["<left>", Markup("<i>mark</i>")], right=broken)
        page = browser.get("/")
        assert "<em>you</em>" in page.text and "&lt;left&gt;<i>mark</i>" in page.text and page.status == 200
        browser.post("/auth/logout")
        assert "<i>mark</i>" not in browser.get("/auth/login").text
    finally:
        admin._home, admin._navbar = None, {}


def test_the_widgets():
    tabs = w.tabs(w.tab("One", "1"), w.tab("Two", ["2", "3"], active=True), w.tab("Away", url="/x?a=1&b=2"))
    assert re.findall(r'aria-selected="(\w+)"', tabs) == ["false", "true"] and 'href="/x?a=1&amp;b=2"' in tabs
    ids = re.findall(r'aria-controls="([^"]+)"', tabs)
    assert len(set(ids)) == 2 and all(f'id="{one}"' in tabs for one in ids)
    assert w.tabs(w.tab("One", "1")) != w.tabs(w.tab("One", "1")), "two on a page don't share IDs"
    assert "<details" in w.box("Folds", "x", "end", collapsed=True) and " open" not in w.box("Folds", "x", collapsed=True)
    assert "<details" not in w.box("", "x", collapsible=True)
    assert "glass-alert-danger" in w.alert("a", style="danger") and "Dismiss" in w.alert("a", dismissible=True)
    assert "callout-warning" in w.callout("<a>", "T", style="warning") and "&lt;a&gt;" in w.callout("<a>")
    pictures = w.carousel([("/a.png", "A"), ("/b.png", "")], "Shots", height=120)
    assert pictures.count("<figure") == 2 and pictures.count(" hidden") == 1 and "height: 120px" in pictures
    assert "No pictures yet." in w.carousel([])
    assert w.collapse(w.tab("A", "1", active=True), w.tab("B", "2")).count("<details") == 2
    assert 'colspan="3"' in w.table(["a", "b", "c"], []) and "None here." in w.table([], [], empty="None here.")
    assert w.row() == "" and w.stack("a").count("<p") == 1
    for wrong in (lambda: w.alert("a", style="pink"), lambda: w.info_box("a", 1, color="pink"), lambda: w.span(13, "a")):
        with pytest.raises(ValueError):
            wrong()


def test_a_wrong_tree_is_refused(browser):
    source = browser.admin.resources["shelves"].source
    from super_admin import Input, Resource

    for options in (
        {}, {"order": "position", "tree": Tree(parent="nothing")}, {"order": "position", "tree": Tree(title="nothing")},
        {"order": "position", "tree": Tree(switch="name")}, {"order": "position", "tree": Tree(parent="lit")},
        {"order": "position", "form": ["name", Input("parent_id", kind="radio")]},
    ):
        with pytest.raises(ValueError, match="tree"):
            Resource(source, **{"tree": Tree(), **options})
    assert Resource(source, tree=Tree(), order="position", read_only=True).tree
