import re

from conftest import PASSWORD
from super_admin import Invalid, system
from super_admin.admin import MASK


def make(browser, slug, /, **data):
    page = browser.post(f"/{slug}", **data)
    assert page.status == 303, page.words
    return browser.admin.resources[slug].source.list(system.Query(sort="id", descending=True))[0][0]["id"]


def test_the_login(browser):
    page = browser.get("/posts")
    assert (page.status, page.headers["location"]) == (303, "/admin/auth/login")
    assert browser.login(password="wrong").status == 422
    assert browser.login(username="nobody").status == 422
    page = browser.login()
    assert page.status == 303 and page.headers["location"].rstrip("/") == "/admin"
    page = browser.get("/")
    assert page.status == 200 and "Dashboard" in page.words and "Posts" in page.words
    assert browser.post("/auth/logout").status == 303
    assert browser.get("/").status == 303


def test_failed_logins_are_limited(browser):
    for _ in range(5):
        assert browser.login(password="wrong").status == 422
    assert browser.login().status == 429


def test_a_form_needs_the_token(browser):
    browser.login()
    browser.token = "other"
    page = browser.post("/categories", name="News")
    assert page.status == 419
    assert browser.admin.resources["categories"].source.count() == 0


def test_rows_are_created_shown_changed_and_deleted(browser):
    browser.login()
    news = make(browser, "categories", name="News")
    sport = make(browser, "categories", name="Sport")
    post = make(browser, "posts", title="<b>One</b>", slug="one", body="Text", status="live", price="12.50",
                featured="1", published_at="2026-12-24T10:30", category_id=str(news))
    listed = browser.get("/posts")
    assert "&lt;b&gt;One&lt;/b&gt;" in listed.text and "<b>One</b>" not in listed.text
    assert "News" in listed.words and "Live" in listed.words

    shown = browser.get(f"/posts/{post}")
    assert "12.50" in shown.words and "2026-12-24 10:30:00" in shown.words

    form = browser.get(f"/posts/{post}/edit")
    assert 'value="2026-12-24T10:30:00"' in form.text and f'value="{news}" selected' in form.text
    page = browser.post(f"/posts/{post}", _method="PUT", title="Two", slug="one", body="", status="draft", price="", category_id=str(sport))
    assert page.status == 303, page.words
    row = browser.admin.resources["posts"].source.get(post)
    assert (row["title"], row["status"], row["price"], row["featured"], row["category_id"]) == ("Two", "draft", None, False, sport)

    page = browser.post(f"/categories/{sport}", _method="DELETE")
    assert page.status == 303
    assert browser.admin.resources["categories"].source.get(sport), "a post still needs it"
    assert "row" in browser.get("/categories").words
    assert browser.post(f"/posts/{post}", _method="DELETE").status == 303
    assert browser.post(f"/categories/{sport}", _method="DELETE").status == 303
    assert browser.admin.resources["categories"].source.get(sport) is None


def test_a_new_form_starts_with_the_defaults(browser):
    browser.login()
    form = browser.get("/posts/create").text
    assert 'value="draft" selected' in form and not re.search(r'name="featured"[^>]* checked', form)
    assert re.search(r'name="is_visible"[^>]* checked', browser.get("/auth/menu/create").text)
    assert "keep the password" not in browser.get("/auth/users/create").words


def test_many_rows_are_linked(browser):
    from importlib import import_module

    browser.login()
    source = browser.admin.resources["posts"].source
    if browser.shop == "django":
        tag = import_module("project.shop.models").Tag
        ids = [tag.objects.create(name=n).pk for n in ("Red", "Blue")]
    else:
        shop = import_module("shop")
        with browser.admin.backend.transaction() as session:
            tags = [shop.Tag(name="Red"), shop.Tag(name="Blue")]
            session.add_all(tags)
            session.flush()
            ids = [t.id for t in tags]
    news = make(browser, "categories", name="News")
    post = make(browser, "posts", title="One", slug="one", status="draft", category_id=str(news), tags=[str(i) for i in ids])
    assert source.get(post)["tags"] == ids
    assert "Red, Blue" in browser.get("/posts").words
    base = {"_method": "PUT", "title": "One", "slug": "one", "status": "draft", "category_id": str(news)}
    assert browser.post(f"/posts/{post}", **base, tags=["999"]).status == 422
    assert browser.post(f"/posts/{post}", **base, tags=[str(ids[1])]).status == 303
    assert source.get(post)["tags"] == [ids[1]]


def test_a_form_with_errors_is_shown_again(browser):
    browser.login()
    page = browser.post("/posts", title="Kept", slug="x" * 101, status="other", price="abc", category_id="999", published_at="soon")
    assert page.status == 422
    for message in ("Use at most 100 characters.", "Choose from the list.", "Enter a number.", "Enter a date and time."):
        assert message in page.words
    assert 'value="Kept"' in page.text and 'value="abc"' in page.text
    make(browser, "categories", name="News")
    assert browser.post("/categories", name="News").status == 422
    assert browser.post("/categories", name=" ").status == 422
    assert browser.admin.resources["categories"].source.count() == 1


def test_the_list_searches_filters_sorts_and_pages(browser):
    browser.login()
    source = browser.admin.resources["categories"].source
    ids = [source.create({"name": f"Name {n:02}"}) for n in range(25)]
    other = source.create({"name": "100%"})
    page = browser.get("/categories?sort=name&per_page=10&page=2")
    rows = re.findall(r"<td>(Name \d\d)</td>", page.text)
    assert rows == [f"Name {n:02}" for n in range(9, 19)]
    assert "(26)" in page.words
    assert "Name 24" in browser.get("/categories?page=999&sort=name").text
    assert "(1)" in browser.get("/categories?q=name+07").words
    assert "(1)" in browser.get("/categories?q=%25").words, "a % is text, not a wildcard"
    assert browser.get("/categories?sort=nothing&per_page=7&page=-1").status == 200

    posts = browser.admin.resources["posts"].source
    for n, (status, category) in enumerate([("draft", ids[0]), ("live", ids[0]), ("live", other)]):
        posts.create({"title": f"Post {n}", "slug": f"post-{n}", "status": status, "category_id": category, "featured": n == 2})
    assert "(2)" in browser.get("/posts?status=live").words
    assert "(1)" in browser.get(f"/posts?status=live&category_id={other}").words
    assert "(1)" in browser.get("/posts?featured=1").words


def test_missing_pages_and_odd_ids(browser):
    browser.login()
    for path in ("/nothing", "/posts/999", "/posts/abc", "/posts/" + "9" * 23, "/posts/1/other", "/auth/logs/create", "/posts/%00"):
        assert browser.get(path).status == 404, path


def test_permissions_limit_pages_buttons_and_menu(browser):
    backend = browser.admin.backend
    editor = backend.system("permissions").create({"name": "Read", "slug": "read", "http_method": "", "http_path": "GET:/categories*\r\n/"})
    role = backend.system("roles").create({"name": "Reader", "slug": "reader", "permissions": [editor]})
    user = system.create_user(browser.admin, "rima", PASSWORD)
    backend.system("users").update(user, {"roles": [role]})
    category = browser.admin.resources["categories"].source.create({"name": "News"})
    item = backend.system("menu").find("title", "Posts")
    backend.system("menu").update(item["id"], {"roles": [backend.system("roles").find("slug", "administrator")["id"]]})
    browser.login("rima")
    page = browser.get("/categories")
    assert page.status == 200 and "News" in page.words
    assert "/categories/create" not in page.text and 'value="DELETE"' not in page.text
    assert "Posts" not in page.words, "the menu item belongs to another role"
    assert browser.get("/posts").status == 403
    assert browser.get("/auth/users").status == 403
    assert browser.post(f"/categories/{category}", _method="DELETE").status == 403
    assert browser.post("/categories", name="Other").status == 403


def test_the_users_page(browser):
    browser.login()
    role = browser.admin.backend.system("roles").find("slug", "administrator")["id"]
    users = browser.admin.backend.system("users")
    assert browser.post("/auth/users", username="rima", name="Rima").status == 422, "a new account needs a password"
    assert browser.post("/auth/users", username="rima", name="Rima", password=PASSWORD, roles=str(role)).status == 303
    rima, me = users.find("username", "rima"), users.find("username", "admin")
    assert rima["password"].startswith("scrypt$")
    for path in ("/auth/users", f"/auth/users/{rima['id']}", f"/auth/users/{rima['id']}/edit"):
        assert "scrypt$" not in browser.get(path).text
    assert browser.post(f"/auth/users/{rima['id']}", _method="PUT", username="rima", name="R", password="").status == 303
    assert users.get(rima["id"])["password"] == rima["password"]
    assert browser.post(f"/auth/users/{me['id']}", _method="PUT", username="admin", name="A").status == 422, "the last administrator"
    browser.post(f"/auth/users/{me['id']}", _method="DELETE")
    assert "can't delete your own account" in browser.get("/auth/users").words
    assert users.get(me["id"])


def test_a_new_password_ends_other_sessions(browser):
    browser.login()
    me = browser.admin.backend.system("users").find("username", "admin")
    assert browser.post("/auth/setting", _method="PUT", name="Boss", password="new one").status == 422
    assert browser.post("/auth/setting", _method="PUT", name="Boss", password="new one", current_password=PASSWORD).status == 303
    assert "Boss" in browser.get("/").words, "this session goes on"
    system.reset_password(browser.admin, "admin", "another")
    assert browser.get("/").status == 303
    assert browser.login(password="another").status == 303
    assert browser.admin.backend.system("users").get(me["id"])["name"] == "Boss"


def test_the_log_masks_passwords(browser):
    browser.login()
    browser.post("/auth/users", username="rima", name="Rima", password="hunter2")
    log = browser.admin.backend.system("operation_log").list(system.Query())[0]
    assert any(MASK in row["input"] for row in log)
    assert not any("hunter2" in row["input"] or "_token" in row["input"] for row in log)
    assert "auth/users" in browser.get("/auth/logs").words


def test_hooks_change_and_refuse(browser):
    browser.login()
    resource = browser.admin.resources["categories"]

    def saving(values, row):
        if values["name"] == "Bad":
            raise Invalid({"name": "Not this one."})
        return {**values, "name": values["name"].upper()}

    def deleting(row):
        raise Invalid("Categories stay.")

    resource.saving, resource.deleting = saving, deleting
    try:
        page = browser.post("/categories", name="Bad")
        assert page.status == 422 and "Not this one." in page.words
        news = make(browser, "categories", name="news")
        assert resource.source.get(news)["name"] == "NEWS"
        browser.post(f"/categories/{news}", _method="DELETE")
        assert "Categories stay." in browser.get("/categories").words
    finally:
        resource.saving = resource.deleting = None


def test_the_menu_page_refuses_loops_and_scripts(browser):
    browser.login()
    menu = browser.admin.backend.system("menu")
    admin, users = menu.find("title", "Admin"), menu.find("title", "Users")
    sent = {"_method": "PUT", "title": "Admin", "icon": "icon-server", "order": "2", "is_visible": "1"}
    assert browser.post(f"/auth/menu/{admin['id']}", **sent, parent_id=str(users["id"])).status == 422
    assert browser.post(f"/auth/menu/{admin['id']}", **sent, uri="javascript:alert(1)").status == 422
    assert browser.post(f"/auth/menu/{admin['id']}", **sent).status == 303


def test_assets_and_headers(browser):
    page = browser.get("/auth/login")
    assert page.headers["x-frame-options"] == "SAMEORIGIN" and "HttpOnly" in page.headers["set-cookie"]
    page = browser.get("/_assets/super-admin.css")
    assert page.status == 200 and page.headers["content-type"].startswith("text/css")
    assert browser.get("/_assets/../admin.py").status in (303, 404)
    assert browser.get("/_assets/nothing.css").status == 404


def test_install_can_run_again(browser):
    assert system.install(browser.admin, password="other") == []
