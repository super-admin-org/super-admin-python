"""The user hierarchy, rows with an owner, and the change history with its rollback."""

import json
import re

import pytest

from conftest import PASSWORD, Browser, django_send, fastapi_send, flask_send
from super_admin import system
from super_admin.cli import argparse, run
from super_admin.sensitive import MASK, Mask
from super_admin.source import Query
from test_forms import PNG

HIERARCHY = "/auth/users/hierarchy"


def rows(b, name):
    return b.admin.backend.system(name).list(Query(sort="id", per_page=1000))[0]


def find(b, name, **where):
    pk = b.admin.backend.system(name).list(Query(filters=tuple(where.items()), per_page=1))[0][0]["id"]
    return b.admin.backend.system(name).get(pk)


def user(b, username):
    return find(b, "users", username=username)


def user_row(b, username, **changes):
    """The whole form of an account."""
    row = user(b, username)
    kept = {"username": username, "name": row["name"], "password": "", "parent_id": row["parent_id"] or ""}
    return {**kept, "roles[]": row["roles"], "permissions[]": row["permissions"], **changes}


def change(b, table, action=""):
    """The newest change of a table. Django's names are in the singular."""
    found = [one for one in rows(b, "history") if one["subject_type"].rstrip("s").endswith(table.rstrip("s")) and action in ("", one["action"])]
    return found[-1]


def kept(one, which="new_values"):
    return json.loads(one[which])


def undo(b, one, scope="entry", **data):
    b.get(f"/auth/history/{one['id']}")
    return b.post(f"/auth/history/{one['id']}/rollback", scope=scope, **data)


def undone(b, one, scope="entry", **data):
    page = undo(b, one, scope, **data)
    assert page.status == 303, page.words
    page = b.get(f"/auth/history/{one['id']}")
    assert "Rolled back." in page.text
    return page


class Company:
    """root (admin) > lead > worker, and other beside lead."""

    def __init__(self, b):
        self.root = b
        b.login()
        permissions, roles = b.admin.backend.system("permissions"), b.admin.backend.system("roles")
        ids = {
            slug: permissions.create({"name": slug.title(), "slug": slug, "http_method": "", "http_path": path})
            for slug, path in (("notes", "/notes*\n/outline*"), ("people", "/auth/users*\n/auth/roles*\n/auth/permissions*"), ("logs", "/auth/logs*"))
        }
        self.leads = roles.create({"name": "Leads", "slug": "leads", "level": 50, "permissions": [ids["notes"], ids["people"]]})
        self.workers = roles.create({"name": "Workers", "slug": "workers", "level": 10, "permissions": [ids["notes"], ids["logs"]]})
        self.lead = self.add("lead", 1, self.leads)
        self.worker = self.add("worker", user(b, "lead")["id"], self.workers)
        self.other = self.add("other", 1, self.workers)

    def add(self, name, parent, role):
        page = self.root.post("/auth/users", username=name, name=name.upper(), password=PASSWORD, parent_id=parent, **{"roles[]": role})
        assert page.status == 303, page.words
        return self.browser(name)

    def browser(self, name):
        b = self.root
        send = django_send() if b.shop == "django" else flask_send(b.admin) if "flask" in b.send.__qualname__ else fastapi_send(b.admin)
        one = Browser(send, b.admin, b.shop)
        assert one.login(name).status == 303
        return one

    def note(self, b, title, **data):
        b.get("/notes/create")
        assert b.post("/notes", title=title, **data).status == 303
        return b.admin.resources["notes"].source.find("title", title)


@pytest.fixture
def company(browser):
    return Company(browser)


def test_secrets_are_masked_everywhere():
    mask = Mask(["iban"])
    assert mask.clean("password", "x") == MASK and mask.clean("Customer_IBAN", 5) == MASK
    assert mask.clean("password", "") == "" and mask.clean("has_password", True) is True
    assert mask.clean("extra", {"a": [{"api_token": "x", "b": 1}]}) == {"a": [{"api_token": MASK, "b": 1}]}
    assert mask.clean("", {"name": "smtp_password", "value": "x"}) == {"name": "smtp_password", "value": MASK}
    assert mask.clean("note", '{"token": "x"}') == f'{{"token":"{MASK}"}}'
    for same in ('{"title": "password tips"}', "{broken", "[1, 2]", "password"):
        assert mask.clean("note", same) == same


# The user hierarchy


def test_permissions_flow_up(company):
    lead, worker, root = company.lead, company.worker, company.root
    assert lead.get("/auth/logs").status == 200
    assert "Operation log" in lead.get("/notes").text
    assert worker.get("/auth/users").status == 403
    page = root.get(f"/auth/users/{user(root, 'lead')['id']}/edit")
    assert "Inherited permissions" in page.text and "Logs (WORKER)" in page.words and "Default (on)" in page.text

    # The account's own switch wins.
    path = f"/auth/users/{user(root, 'lead')['id']}"
    assert root.post(path, _method="PUT", **user_row(root, "lead", inherit_permissions="0")).status == 303
    assert user(root, "lead")["inherit_permissions"] is False
    assert lead.get("/auth/logs").status == 403
    assert '<option value="0" selected' in root.get(path + "/edit").text
    assert root.post(path, _method="PUT", **user_row(root, "lead", inherit_permissions="")).status == 303
    assert user(root, "lead")["inherit_permissions"] is None

    # The Administrator role never flows up.
    root.get("/auth/users/create")
    role = find(root, "roles", slug="administrator")["id"]
    root.post("/auth/users", username="boss", name="Boss", password=PASSWORD, parent_id=user(root, "lead")["id"], **{"roles[]": role})
    assert lead.get("/auth/panel").status == 403


def test_rows_belong_to_their_owner(company):
    lead, worker, other, root = company.lead, company.worker, company.other, company.root
    ids = {name: user(root, name)["id"] for name in ("admin", "lead", "worker", "other")}
    mine, works, others = company.note(lead, "Leads"), company.note(worker, "Works"), company.note(other, "Others")
    assert [one["admin_user_id"] for one in (mine, works, others)] == [ids["lead"], ids["worker"], ids["other"]]

    def seen(b):
        return [title for title in ("Leads", "Works", "Others") if title in b.get("/notes").text]

    assert (seen(root), seen(lead), seen(worker), seen(other)) == (["Leads", "Works", "Others"], ["Leads", "Works"], ["Works"], ["Others"])
    assert "WORKER" in lead.get("/notes").words and "(2)" in lead.get("/notes").words
    assert "Others" not in lead.get("/notes?export=all").text and "Works" in lead.get("/notes?export=all").text
    assert "Works" not in lead.get(f"/notes?admin_user_id={ids['lead']}").text

    path = f"/notes/{others['id']}"
    for page in (
        lead.get(path), lead.get(path + "/edit"), lead.post(path, _method="PUT", title="Hacked"), lead.post(path, _method="DELETE"),
        lead.fetch(path, _inline="title", _cell="1", title="Hacked"),
    ):
        assert page.status == 404
    for page in (lead.post("/notes", _method="DELETE", **{"ids[]": others["id"]}),
                 lead.post("/notes/actions/rename", **{"ids[]": others["id"], "rename.title": "Hacked"})):
        assert page.status == 303
    assert "Others" in root.get("/notes").text and "Hacked" not in root.get("/notes").text

    # Nobody gives a row to an account they don't reach.
    form = lead.get(f"/notes/{mine['id']}/edit").text
    assert ">WORKER</option>" in form and ">OTHER</option>" not in form
    assert lead.post(f"/notes/{mine['id']}", _method="PUT", title="Leads", admin_user_id=ids["other"]).status == 422
    assert lead.post(f"/notes/{mine['id']}", _method="PUT", title="Leads", admin_user_id=ids["worker"]).status == 303
    assert seen(worker) == ["Leads", "Works"]
    source = root.admin.resources["notes"].source
    assert source.get(mine["id"])["admin_user_id"] == ids["worker"]

    # The dashboard counts what the admin reaches.
    root.admin.backend.system("permissions").create({"name": "Home", "slug": "home", "http_method": "GET", "http_path": "/"})
    home = find(root, "permissions", slug="home")["id"]
    root.admin.backend.system("roles").update(company.workers, {"permissions": [*find(root, "roles", slug="workers")["permissions"], home]})
    assert re.search(r"\b1 Notes|Notes 1\b", other.get("/").words)

    # Without the hierarchy, everyone reaches every row.
    root.get("/auth/users")
    root.post(HIERARCHY, _method="PUT", enable="0", permissions="1", rows="1", users="1")
    assert seen(other) == ["Leads", "Works", "Others"]


def test_a_tree_of_rows_with_owners(company):
    lead, other, root = company.lead, company.other, company.root
    source = root.admin.resources["notes"].source
    top = company.note(other, "Top")
    company.note(lead, "Below")
    child = source.find("title", "Below")
    source.update(child["id"], {"parent_id": top["id"]})
    page = lead.get("/outline")
    assert "Below" in page.text and ">Top<" not in page.text
    # Saving the order leaves the parent that doesn't show.
    assert lead.post("/outline", _method="PUT", _order=json.dumps([{"id": child["id"]}])).status == 303
    assert source.get(child["id"])["parent_id"] == top["id"]
    other.get("/outline")
    other.post(f"/outline/{top['id']}", _method="DELETE")
    assert "Rows of other admins stand below this one" in other.get("/outline").text
    assert source.get(top["id"]) and source.get(child["id"])


def test_admins_manage_only_those_below(company):
    lead, root = company.lead, company.root
    ids = {name: user(root, name)["id"] for name in ("admin", "lead", "worker", "other")}
    page = lead.get("/auth/users")
    assert "WORKER" in page.text and "OTHER" not in page.text and 'data-manual="hierarchy"' not in page.text
    page = root.get("/auth/users")
    assert 'data-manual="hierarchy"' in page.text and "User tree" in page.text
    for name in ("admin", "other"):
        for answer in (lead.get(f"/auth/users/{ids[name]}/edit"), lead.post(f"/auth/users/{ids[name]}", _method="DELETE")):
            assert answer.status == 404
    lead.get("/auth/users/create")
    administrator = find(root, "roles", slug="administrator")["id"]
    path = f"/auth/users/{ids['worker']}"
    edit = lead.get(path + "/edit").text
    assert ">Leads</option>" in edit or "Leads" in edit
    assert "Administrator</option>" not in edit and "inherit_rows" not in edit
    page = lead.post(path, _method="PUT", **user_row(root, "worker", **{"roles[]": administrator}))
    assert page.status == 422 and "roles below your level" in page.text
    page = lead.post(path, _method="PUT", **user_row(root, "worker", **{"permissions[]": 1}))
    assert page.status == 422 and "permissions you have yourself" in page.text
    assert lead.post(path, _method="PUT", **user_row(root, "worker", parent_id=ids["other"])).status == 422
    assert lead.post(path, _method="PUT", **user_row(root, "worker", name="Renamed")).status == 303
    assert user(root, "worker")["name"] == "Renamed"

    # A link that the admin may not give stays.
    peers = root.admin.backend.system("roles").create({"name": "Peers", "slug": "peers", "level": 50})
    root.admin.backend.system("users").update(ids["worker"], {"roles": [company.workers, peers]})
    assert lead.post(path, _method="PUT", **user_row(root, "worker", **{"roles[]": []})).status == 303
    assert user(root, "worker")["roles"] == [peers]
    root.admin.backend.system("users").update(ids["worker"], {"roles": [company.workers]})

    # Nobody changes their own rank.
    page = lead.post(f"/auth/users/{ids['lead']}", _method="PUT", **user_row(root, "lead", **{"roles[]": [company.leads, company.workers]}))
    assert page.status == 422 and "your own roles" in page.words
    assert lead.post(f"/auth/users/{ids['lead']}", _method="PUT", **user_row(root, "lead", **{"roles[]": []})).status == 303
    assert user(root, "lead")["roles"] == [company.leads]

    # A new account stands below the one who creates it.
    lead.get("/auth/users/create")
    assert lead.post("/auth/users", username="fresh", name="Fresh", password=PASSWORD, **{"roles[]": company.workers}).status == 303
    assert user(root, "fresh")["parent_id"] == ids["lead"]
    assert lead.post("/auth/users", username="sly", name="Sly", password=PASSWORD, parent_id=ids["admin"]).status == 422

    # Roles: only those below the own level.
    for data in ({"slug": "boss", "name": "Boss", "level": 50}, {"slug": "administrator", "name": "Boss", "level": 1}):
        page = lead.post("/auth/roles", **data)
        assert page.status == 422 and "below your own level" in page.text
    assert lead.post("/auth/roles", slug="junior", name="Junior", level=49).status == 303
    assert lead.get(f"/auth/roles/{company.leads}/edit").status == 403
    assert lead.post(f"/auth/roles/{company.leads}", _method="PUT", slug="leads", name="Leads", level=1).status == 403
    lead.post("/auth/roles", _method="DELETE", **{"ids[]": [administrator]})
    assert find(root, "roles", slug="administrator")
    root.get("/auth/roles/create")
    assert root.post("/auth/roles", slug="big", name="Big", level=1_000_001).status == 422

    # Permissions: not those of their own, which would widen them.
    own = find(root, "permissions", slug="notes")["id"]
    assert lead.post(f"/auth/permissions/{own}", _method="PUT", slug="notes", name="Notes", http_path="*").status == 403

    # Someone of a higher level is out of reach, even below.
    root.admin.backend.system("roles").update(company.workers, {"level": 60})
    assert "WORKER" not in lead.get("/auth/users").text and "Renamed" in lead.get("/auth/users").text
    assert lead.get(path + "/edit").status == 403
    assert lead.post("/auth/users/actions/reset-two-factor", **{"ids[]": ids["worker"]}).status == 303
    assert "only change the users below you" in lead.get("/auth/users").text


def test_the_tree_of_users(company):
    root = company.root
    ids = {name: user(root, name)["id"] for name in ("admin", "lead", "worker", "other")}
    assert user(root, "admin")["parent_id"] is None and ids["admin"] == 1

    # Nobody can stand below themselves.
    root.get("/auth/users")
    assert root.post(f"/auth/users/{ids['lead']}", _method="PUT", **user_row(root, "lead", parent_id=ids["worker"])).status == 422
    root.post(f"/auth/users/{ids['admin']}", _method="PUT", **user_row(root, "admin", parent_id=ids["lead"]))
    assert user(root, "admin")["parent_id"] is None

    # The accounts below a deleted one move up, and come back with it.
    root.post(f"/auth/users/{ids['lead']}", _method="DELETE")
    assert user(root, "worker")["parent_id"] == ids["admin"]
    page = undone(root, change(root, "admin_users", "deleted"), "batch")
    assert "random password" in page.text
    assert user(root, "worker")["parent_id"] == ids["lead"] and user(root, "lead")["roles"] == [company.leads]
    assert Browser(root.send, root.admin, root.shop) and user(root, "lead")["parent_id"] == ids["admin"]

    # The top user stays.
    role = find(root, "roles", slug="administrator")["id"]
    root.get("/auth/users/create")
    root.post("/auth/users", username="boss", name="Boss", password=PASSWORD, **{"roles[]": role})
    assert user(root, "boss")["parent_id"] == ids["admin"]
    boss = company.browser("boss")
    boss.get("/auth/users")
    boss.post(f"/auth/users/{ids['admin']}", _method="DELETE")
    assert "top of the tree" in boss.get("/auth/users").text


def test_the_hierarchy_switches(company):
    lead, root = company.lead, company.root
    lead.get("/auth/users")
    data = {"enable": "1", "permissions": "0", "rows": "1", "users": "0"}
    assert lead.post(HIERARCHY, _method="PUT", **data).status == 403
    root.get("/auth/users")
    root.post(HIERARCHY, _method="PUT", **{**data, "enable": "2"})
    assert "Choose On or Off" in root.get("/auth/users").text
    root.post(HIERARCHY, _method="PUT", **data)
    assert "Hierarchy settings saved." in root.get("/auth/users").text
    stored = {row["key"]: row["value"] for row in rows(root, "settings")}
    assert (stored["hierarchy.enable"], stored["hierarchy.permissions"]) == ("1", "0")
    assert lead.get("/auth/logs").status == 403
    page = lead.get("/auth/users")
    assert "OTHER" in page.text  # Without the limit, all users show.
    assert lead.get(f"/auth/users/{user(root, 'admin')['id']}/edit").status == 403

    def command(**options):
        given = {"enable": None, "permissions": None, "rows": None, "users": None, **options}
        return run(root.admin, argparse.Namespace(action="hierarchy", **given))

    assert command(permissions="on") == [
        "User hierarchy: on", "Inherit permissions: on", "Inherit list rows: on", "Limit users page: off", "Top user: admin", "Users: 4",
    ]
    assert lead.get("/auth/logs").status == 200
    command(enable="off")
    assert lead.get("/auth/logs").status == 403
    assert lead.get(f"/auth/users/{user(root, 'admin')['id']}/edit").status == 200


# The change history


def test_changes_are_kept_and_rolled_back(browser):
    b, source = browser, browser.admin.resources["notes"].source
    b.login()
    b.get("/notes/create")
    sent = {"title": "Launch", "price": "19.95", "made_at": "2026-12-01T10:30", "api_token": "hush-hush", "extra._keys[]": ["a", "pin_token"], "extra[]": ["1", "hush-hush"]}
    assert b.post("/notes", **sent).status == 303
    first = source.find("title", "Launch")
    pk, created = first["id"], change(b, "notes", "created")
    assert created["subject_id"] == str(pk) and created["old_values"] is None and created["user_name"] == "admin"
    assert created["path"] == "POST admin/notes" and kept(created)["price"] == "19.95"
    assert kept(created)["api_token"] == MASK and kept(created)["extra"] == {"a": "1", "pin_token": MASK}
    assert "hush-hush" not in json.dumps([rows(b, "history"), rows(b, "operation_log")], default=str)

    b.get(f"/notes/{pk}/edit")
    changed = {**sent, "title": "Renamed", "price": "9", "api_token": "", "admin_user_id": 1}
    assert b.post(f"/notes/{pk}", _method="PUT", **changed).status == 303
    updated = change(b, "notes", "updated")
    assert kept(updated, "old_values") == {"title": "Launch", "price": "19.95"}
    assert kept(updated)["title"] == "Renamed"
    page = b.get("/auth/history")
    assert f"Notes #{pk}" in page.text and "title, price" in page.text and "data-grid-create" not in page.text and "icon-trash" not in page.text
    page = b.get(f"/auth/history?action=created&subject_type={created['subject_type']}")
    assert "Notes #" in page.text and "title, price" not in page.text
    page = b.get(f"/auth/history/{updated['id']}")
    assert all(text in page.text for text in ("Launch", "Renamed", "PUT admin/notes"))

    undone(b, updated)
    row = source.get(pk)
    assert (row["title"], str(row["price"])) == ("Launch", "19.95") and row["api_token"] == "hush-hush"
    back = change(b, "notes", "updated")
    assert back["rollback_of"] == updated["id"] and "Rollback of #" in b.get("/auth/history").text
    page = undo(b, updated)
    assert page.status == 422 and "already rolled back" in page.text
    undone(b, back)  # The rollback can be undone too.
    assert source.get(pk)["title"] == "Renamed"

    b.get("/notes")
    b.post(f"/notes/{pk}", _method="DELETE")
    page = undone(b, change(b, "notes", "deleted"))
    row = source.get(pk)
    assert row["title"] == "Renamed" and row["made_at"] == first["made_at"] and row["admin_user_id"] == first["admin_user_id"]
    assert row["api_token"] is None and "is a secret and was never stored" in page.words

    # Undoing the creation deletes the row; its values changed since.
    page = undo(b, created)
    assert page.status == 200 and "changed again later" in page.text and f"Notes #{pk}: title" in page.text and source.get(pk)
    assert undo(b, created, confirmed="1").status == 303 and source.get(pk) is None
    page = undo(b, back, confirmed="1")
    assert page.status == 422 and "already rolled back" in page.text


def test_a_rollback_asks_before_it_overwrites(browser):
    b, source = browser, browser.admin.resources["notes"].source
    b.login()
    b.get("/notes/create")
    b.post("/notes", title="First", price="1")
    pk = source.find("title", "First")["id"]
    for title in ("Second", "Third"):
        b.post(f"/notes/{pk}", _method="PUT", title=title, price="2", admin_user_id=1)
        if title == "Second":
            second = change(b, "notes", "updated")
    page = undo(b, second)
    assert "data-history-conflicts" in page.text and f"Notes #{pk}: title" in page.text and ": price" not in page.text
    assert source.get(pk)["title"] == "Third"
    undone(b, second, confirmed="1")
    assert source.get(pk)["title"] == "First" and int(source.get(pk)["price"]) == 1
    source.delete(pk)
    page = undo(b, change(b, "notes", "updated"), confirmed="1")
    assert page.status == 422 and "Nothing was rolled back." in page.text and "no longer exists" in page.text
    assert undo(b, second, scope="all").status == 422
    assert b.get("/auth/history/999999").status == 404 and b.get("/auth/history/x").status == 404


def test_what_fails_is_not_kept(browser):
    b = browser
    b.login()
    b.get("/notes/create")
    before = len(rows(b, "history"))
    assert b.post("/notes", title="fails late").status == 422
    assert len(rows(b, "history")) == before
    b.post("/notes", title="Plain")
    b.post("/notes/actions/rename", **{"ids[]": b.admin.resources["notes"].source.find("title", "Plain")["id"], "rename.title": "By hand"})
    assert kept(change(b, "notes")) == {"title": "By hand"}
    assert not any("tag" in one["subject_type"] for one in rows(b, "history"))  # Not tracked.


def test_locked_rows(browser):
    b, source = browser, browser.admin.resources["notes"].source
    b.login()
    b.get("/notes/create")
    b.post("/notes", title="finished")
    pk = source.find("title", "finished")["id"]
    page = b.get("/notes")
    assert f"/notes/{pk}/edit" not in page.text and 'title="View"' in page.text
    assert f"/notes/{pk}/edit" not in b.get(f"/notes/{pk}").text
    for page in (b.get(f"/notes/{pk}/edit"), b.post(f"/notes/{pk}", _method="PUT", title="x"), b.post(f"/notes/{pk}", _method="DELETE")):
        assert page.status == 403 and "This one is finished." in page.text
    b.post("/notes", _method="DELETE", **{"ids[]": pk})
    assert "This one is finished." in b.get("/notes").text and source.get(pk)


def test_users_and_roles_come_back(company):
    root, lead = company.root, company.lead
    worker = user(root, "worker")
    text = json.dumps(rows(root, "history"), default=str)
    assert PASSWORD not in text and "scrypt" not in text

    # A deleted role takes the links of its users along, and brings them back.
    root.get("/auth/roles")
    root.post(f"/auth/roles/{company.workers}", _method="DELETE")
    assert user(root, "worker")["roles"] == []
    deleted = change(root, "admin_roles", "deleted")
    assert "Changed in the same request" in root.get(f"/auth/history/{deleted['id']}").text
    undone(root, deleted, "batch")
    assert user(root, "worker")["roles"] == [company.workers] and user(root, "other")["roles"] == [company.workers]
    assert len(find(root, "roles", slug="workers")["permissions"]) == 2

    # A deleted user has a random password.
    root.get("/auth/users")
    root.post(f"/auth/users/{worker['id']}", _method="DELETE")
    assert "random password" in undone(root, change(root, "admin_users", "deleted")).text
    again = user(root, "worker")
    assert again["id"] == worker["id"] and again["password"] != worker["password"] and again["roles"] == worker["roles"]
    assert str(again["created_at"]) == str(worker["created_at"])

    # A password isn't put back.
    root.get("/auth/users")
    root.post(f"/auth/users/{worker['id']}", _method="PUT", **user_row(root, "worker", password=PASSWORD, name="New"))
    assert "keeps its current value" in undone(root, change(root, "admin_users", "updated")).text
    assert user(root, "worker")["name"] == "WORKER"
    company.browser("worker")

    # Only administrators see the history, whatever their permissions are.
    roles = root.admin.backend.system("roles")
    roles.update(company.leads, {"permissions": [1]})
    assert lead.get("/auth/menu").status == 200 and "Change history" not in lead.get("/auth/menu").text.split("<main")[0]
    for page in (lead.get("/auth/history"), lead.get(f"/auth/history/{deleted['id']}"), undo(lead, deleted), lead.get("/auth/history?export=all")):
        assert page.status == 403


def test_a_rollback_keeps_an_administrator(company):
    root = company.root
    role = find(root, "roles", slug="administrator")["id"]
    root.get("/auth/users/create")
    root.post("/auth/users", username="boss", name="Boss", password=PASSWORD, **{"roles[]": role})
    created = change(root, "admin_users", "created")
    boss = company.browser("boss")
    page = undo(boss, created, "batch", confirmed="1")
    assert page.status == 422 and "your own account" in page.words
    # The first administrator loses the role, and then the second one's creation can't be undone.
    boss.get("/auth/users")
    boss.post("/auth/users/1", _method="PUT", **user_row(root, "admin", **{"roles[]": company.leads}))
    lost = change(root, "admin_users", "updated")
    boss.get("/auth/users")
    boss.post(f"/auth/users/{user(root, 'other')['id']}", _method="PUT", **user_row(root, "other", **{"roles[]": role}))
    undone(boss, lost)
    undone(root, created, "batch", confirmed="1")
    assert not any(one["username"] == "boss" for one in rows(root, "users"))


def test_deleted_files_come_back(browser):
    b, source = browser, browser.admin.resources["events"].source
    b.login()
    b.get("/events/create")
    page = b.upload("/events", [("cover", "a.png", PNG)], name="Fair", place="online", link="https://a.example", **{"address.zip": "1"})
    assert page.status == 303, page.words
    event = source.find("name", "Fair")
    cover, storage = event["cover"], b.admin.storage
    b.get(f"/events/{event['id']}/edit")
    b.upload(f"/events/{event['id']}", [("cover", "b.png", PNG + b"2")], _method="PUT", name="Fair 2", place="online", link="https://a.example", **{"address.zip": "1"})
    newer = source.get(event["id"])["cover"]
    assert storage.read(cover) is None and storage.read(newer) == PNG + b"2"
    trashed = kept(change(b, "file", "file"), "old_values")
    assert trashed["path"] == cover and b.get("/_files/" + trashed["trash_path"]).status == 404
    assert b.get("/_files/x/../" + trashed["trash_path"]).status == 404

    # Rolling back only the row brings its own file back too, and the newer file goes to the trash.
    undone(b, change(b, "events", "updated"))
    assert source.get(event["id"])["cover"] == cover and storage.read(cover) == PNG and storage.read(newer) is None
    b.get("/events")
    b.post(f"/events/{event['id']}", _method="DELETE")
    assert storage.read(cover) is None
    undone(b, change(b, "events", "deleted"))
    assert source.get(event["id"])["cover"] == cover and storage.read(cover) == PNG

    def command(**options):
        return run(b.admin, argparse.Namespace(action="history", **{"prune": None, "force": False, **options}))

    assert command()[0] == "Recording: on"
    assert command(prune=1, force=True) == ["Deleted 0 history entries."]
    kept_paths = [kept(one, "old_values")["trash_path"] for one in rows(b, "history") if one["action"] == "file"]
    count = len(rows(b, "history"))
    from super_admin import history

    assert history.prune(b.admin, -1) == count and rows(b, "history") == []
    assert not any(storage.read(path) for path in kept_paths)


def test_the_rows_of_a_form_are_rolled_back(browser):
    b = browser
    b.login()
    categories, posts = b.admin.resources["categories"].source, b.admin.resources["posts"].source
    category = categories.create({"name": "News"})
    b.get("/posts/create")
    form = {"title": "One", "slug": "one", "status": "draft", "category_id": category}
    page = b.post("/posts", **form, **{"comments._key[]": ["", ""], "comments.author[]": ["Ann", "Bob"], "comments.approved[]": ["1", "0"]})
    assert page.status == 303, page.words
    pk = posts.find("title", "One")["id"]
    comments = b.admin.resources["posts"].form.nested["comments"][1].source
    had = [row["id"] for row in comments.list(Query(sort="id"))[0]]
    b.get(f"/posts/{pk}/edit")
    b.post(f"/posts/{pk}", _method="PUT", **{**form, "title": "Two"}, **{
        "comments._had[]": had, "comments._key[]": [had[0]], "comments.author[]": ["Cid"], "comments.approved[]": ["1"],
    })
    assert [row["author"] for row in comments.list(Query(sort="id"))[0]] == ["Cid"]
    undone(b, change(b, "comments", "deleted"), "batch")
    assert [(row["id"], row["author"], row["approved"]) for row in comments.list(Query(sort="id"))[0]] == [(had[0], "Ann", True), (had[1], "Bob", False)]
    assert posts.get(pk)["title"] == "One"


def test_the_history_can_be_off(browser, monkeypatch):
    b = browser
    b.login()
    monkeypatch.setattr(b.admin, "keeps_history", False)
    b.get("/notes/create")
    b.post("/notes", title="Quiet")
    monkeypatch.setattr(b.admin, "keeps_history", True)
    monkeypatch.setattr(b.admin.resources["categories"], "history", False)
    b.post("/categories", name="Quiet")
    assert rows(b, "history") == [] and b.get("/auth/history").status == 200


def test_the_menu_has_the_history(browser):
    assert [row["uri"] for row in rows(browser, "menu")].count("auth/history") == 1
    assert system.install(browser.admin) == []
