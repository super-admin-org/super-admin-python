import re

import pytest

from conftest import PASSWORD, sqlalchemy_admin
from super_admin import HasMany, Input, Invalid, LocalStorage, Rows, When, system
from super_admin.files import parse_multipart

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
GIF = b"GIF89a" + b"\0" * 20


def last(browser, slug):
    source = browser.admin.resources[slug].source
    rows = source.list(system.Query(sort="id", descending=True))[0]
    return source.get(rows[0]["id"])


def stored(browser, path):
    return browser.admin.storage.read(path)


def event(browser, _files=(), **data):
    browser.login()
    page = browser.upload("/events", _files, **{"name": "Fair", **data})
    assert page.status == 303, page.words
    return last(browser, "events")


def refused(browser, _files=(), **data):
    page = browser.upload("/events", _files, **{"name": "Fair", **data})
    assert page.status == 422
    return page.words


def test_the_form_has_every_part(browser):
    browser.login()
    page = browser.get("/events/create")
    for part in (
        'data-form-tabs', 'enctype="multipart/form-data"', "novalidate", 'data-when="place" data-when-value="online" hidden',
        'type="radio" name="place" value="hall"', 'data-slider', 'id="ends_on"', "<b>Bold help</b>", "data-tags", "data-color",
        'name="days[]" value="1"', 'name="extra._keys"', 'name="address.city"', 'name="steps._key"', "super-admin-form.js",
    ):
        assert part in page.text, part
    assert ">None<" not in page.text.replace("<span>None</span>", "") and "undefined" not in page.text
    for script in ("super-admin-form.js", "super-admin-icon-picker.js"):
        assert browser.get("/_assets/" + script).status == 200
    assert "data-icon-picker" in browser.get("/auth/menu/create").text


def test_lists_and_objects_are_saved(browser):
    data = {
        "words[]": ["red", " blue ", "red", ""], "days[]": ["2", "1"], "extra._keys": ["a", "", "b"], "extra": ["1", "lost", "2"],
        "address.city": "Dhaka", "address.zip": "1205", "steps._key": ["", ""], "steps.title": ["Cut", "Glue"],
        "steps.minutes": ["5", "2.5"], "steps.done": ["0", "1"], "color": "#fff",
    }
    row = event(browser, **data)
    assert (row["words"], row["days"], row["extra"]) == (["red", "blue"], [2, 1], {"a": "1", "b": "2"})
    assert row["address"] == {"city": "Dhaka", "zip": "1205"}
    assert row["steps"] == [{"title": "Cut", "minutes": 5, "done": False}, {"title": "Glue", "minutes": 2.5, "done": True}]
    listed = browser.get("/events").words
    assert "red, blue" in listed and "Tuesday, Monday" in listed
    shown = browser.get(f"/events/{row['id']}").words
    assert "City: Dhaka, Zip: 1205" in shown and "Title: Glue, Minutes: 2.5, Done: Yes" in shown
    form = browser.get(f"/events/{row['id']}/edit").text
    assert 'name="steps.title" value="Glue"' in form and 'name="address.zip" value="1205"' in form and 'value="blue"' in form
    assert re.search(r'name="days\[\]" value="2" checked', form)


def test_wrong_input_is_refused(browser):
    browser.login()
    words = refused(browser, **{
        "address.zip": "", "steps._key": ["", ""], "steps.title": ["Cut", ""], "steps.minutes": ["x", "1"], "steps.done": ["0", "0"],
        "color": "#000000", "days[]": "9", "starts_on": "2026-05-02", "ends_on": "2026-05-01", "extra._keys": ["a", "a"], "extra": ["1", "2"],
    })
    for message in (
        "Not black.", "Choose from the list.", "The end must not be before the start.", "Use each key once.",
        "This field is required.", "Enter a number.",
    ):
        assert message in words, message
    assert "at least 2026-01-01" in refused(browser, starts_on="2025-05-02", **{"address.zip": "1"})
    assert "didn't arrive complete" in refused(browser, **{"address.zip": "1", "steps._key": ["", ""], "steps.title": "one"})
    assert browser.admin.resources["events"].source.count() == 0


def test_hidden_fields_are_neither_checked_nor_saved(browser):
    row = event(browser, place="hall", seats="20", link="not a url", **{"address.zip": "1"})
    assert (row["place"], row["seats"], row["link"]) == ("hall", 20, None)
    base = {"place": "online", "address.zip": "1"}
    assert "This field is required." in refused(browser, **base)
    assert "http://" in refused(browser, link="javascript:alert(1)", **base)
    assert "at most 500" in refused(browser, place="hall", seats="501", **{"address.zip": "1"})
    row = event(browser, link="https://example.com/a", seats="20", **base)
    assert (row["link"], row["seats"]) == ("https://example.com/a", None)


def test_files_are_stored_shown_replaced_and_deleted(browser):
    zip_ = {"address.zip": "1"}
    row = event(browser, [("cover", "..\\a.exe", PNG), ("guide", "a.pdf", b"%PDF"), ("gallery", "1.gif", GIF), ("gallery", "2.png", PNG)], **zip_)
    assert re.fullmatch(r"events/[0-9a-f]{32}\.png", row["cover"]), "the content gives the type"
    folder = "manuals" if browser.shop == "django" else "events"
    assert re.fullmatch(folder + r"/[0-9a-f]{32}\.pdf", row["guide"])
    assert [path[-4:] for path in row["gallery"]] == [".gif", ".png"] and stored(browser, row["cover"]) == PNG

    listed = browser.get("/events").text
    assert f'<img src="/admin/_files/{row["cover"]}"' in listed and f'href="/admin/_files/{row["guide"]}"' in listed
    page = browser.get("/_files/" + row["cover"])
    assert (page.status, page.headers["content-type"]) == (200, "image/png") and "sandbox" in page.headers["content-security-policy"]
    assert browser.get("/_files/" + row["guide"]).headers["content-type"] == "application/pdf"

    one = f"/events/{row['id']}"
    form = browser.get(one + "/edit").text
    assert f'name="cover._remove[]" value="{row["cover"]}"' in form
    keep = {"_method": "PUT", "name": "Fair", **zip_}
    assert browser.upload(one, [], **keep).status == 303
    assert last(browser, "events")["gallery"] == row["gallery"] and last(browser, "events")["cover"] == row["cover"]
    page = browser.upload(one, [("cover", "b", GIF), ("gallery", "3.png", PNG)], **keep, **{"gallery._remove[]": row["gallery"][0]})
    assert page.status == 303, page.words
    new = last(browser, "events")
    assert new["cover"].endswith(".gif") and new["gallery"][0] == row["gallery"][1] and len(new["gallery"]) == 2
    assert stored(browser, row["cover"]) is None and stored(browser, row["gallery"][0]) is None and stored(browser, row["gallery"][1])
    assert browser.upload(one, [], **keep, **{"cover._remove[]": new["cover"], "guide._remove[]": "other"}).status == 303
    assert not last(browser, "events")["cover"] and last(browser, "events")["guide"] == row["guide"]
    assert browser.post(one, _method="DELETE").status == 303
    assert stored(browser, row["guide"]) is None and stored(browser, new["gallery"][1]) is None


def test_bad_files_are_refused(browser):
    browser.login()
    zip_ = {"address.zip": "1"}
    assert "Choose a JPEG" in refused(browser, [("cover", "a.png", b"<script>")], **zip_)
    assert "of the type pdf, txt" in refused(browser, [("guide", "a.html", b"x")], **zip_)
    assert "too large" in refused(browser, [("guide", "a.txt", b"x" * 1001)], **zip_)
    kept = []
    real = browser.admin.storage.save

    def save(path, data):
        kept.append(real(path, data))
        return kept[-1]

    def fail(pk, values):
        raise Invalid("No.")

    resource = browser.admin.resources["events"]
    browser.admin.storage.save, resource.saved = save, fail
    try:
        assert "No." in refused(browser, [("cover", "a.png", PNG)], **zip_)
        assert len(kept) == 1 and stored(browser, kept[0]) is None, "the file of a refused form goes away"
        assert resource.source.count() == 0
    finally:
        resource.saved = None
        del browser.admin.storage.save


def test_files_are_for_admins_and_stay_in_the_folder(browser):
    row = event(browser, [("cover", "a.png", PNG)], **{"address.zip": "1"})
    for path in ("events/nothing.png", "../forms.py", "%2e%2e/%2e%2e/forms.py", "events", "..%5cforms.py", "%00"):
        assert browser.get("/_files/" + path).status in (303, 400, 404), path
    browser.post("/auth/logout")
    assert browser.get("/_files/" + row["cover"]).status == 303


def test_a_large_body_is_refused(browser):
    browser.login()
    browser.admin.max_body = 5000
    try:
        assert browser.upload("/events", [("guide", "a.txt", b"x" * 6000)], name="Fair").status == 413
    finally:
        browser.admin.max_body = 20 * 1024 * 1024


@pytest.mark.parametrize("read_before", [False, True])
def test_django_takes_large_files_and_forms_a_middleware_has_read(django_database, read_before):
    from django.test import override_settings

    from conftest import Browser, django_send
    from project.panel import admin
    from project.settings import MIDDLEWARE

    admin.throttle.__init__()
    if admin.backend.system("users").count():
        system.reset_password(admin, "admin", PASSWORD)
    system.install(admin, password=PASSWORD)
    with override_settings(MIDDLEWARE=[*MIDDLEWARE, *["project.middleware.reads_the_form"] * read_before]):
        browser = Browser(django_send(), admin, "django")
        large = PNG + b"\0" * 3_000_000
        row = event(browser, [("cover", "a.png", large)], **{"address.zip": "1", "words[]": ["a", "b"]})
    assert stored(browser, row["cover"]) == large and row["words"] == ["a", "b"]


def comments(browser, post):
    source = browser.admin.resources["posts"].form.nested["comments"][1].source
    return source.list(system.Query(filters=(("post_id", post),), sort="id"))[0]


def test_rows_of_another_model(browser):
    browser.login()
    category = browser.admin.resources["categories"].source.create({"name": "News"})
    post = {"title": "One", "slug": "one", "status": "draft", "category_id": str(category)}
    rows = {"comments._key": ["", ""], "comments.author": ["Rima", "Karim"], "comments.approved": ["0", "1"]}
    page = browser.post("/posts", **post, **rows)
    assert page.status == 303, page.words
    one = last(browser, "posts")["id"]
    first, second = comments(browser, one)
    assert (first["author"], first["approved"], second["author"], second["approved"]) == ("Rima", False, "Karim", True)
    form = browser.get(f"/posts/{one}/edit").text
    assert f'name="comments._had" value="{first["id"]}"' in form and 'name="comments.author" value="Karim"' in form

    keys = [str(first["id"]), str(second["id"])]
    change = {"_method": "PUT", **post, "comments._had": keys}
    page = browser.post(f"/posts/{one}", **change, **{"comments._key": [keys[1], ""], "comments.author": ["Karim B", "New"], "comments.approved": ["1", "0"]})
    assert page.status == 303, page.words
    assert [c["author"] for c in comments(browser, one)] == ["Karim B", "New"] and comments(browser, one)[0]["id"] == second["id"]

    # Nothing is saved when one row is wrong.
    page = browser.post(f"/posts/{one}", **{**change, "title": "Changed"}, **{"comments._key": keys[1], "comments.author": "x" * 21, "comments.approved": "1"})
    assert page.status == 422 and "at most 20 characters" in page.words and "x" * 21 in page.text
    assert last(browser, "posts")["title"] == "One" and len(comments(browser, one)) == 2

    # A row of another post can't be taken over.
    assert browser.post("/posts", **{**post, "slug": "two"}).status == 303
    other = last(browser, "posts")["id"]
    page = browser.post(f"/posts/{other}", _method="PUT", **{**post, "slug": "two"}, **{"comments._key": keys[1], "comments.author": "Mine", "comments.approved": "1"})
    assert page.status == 422 and "exist any more" in page.words
    browser.post(f"/posts/{other}", _method="PUT", **{**post, "slug": "two"}, **{"comments._had": keys[1]})
    assert len(comments(browser, one)) == 2


def test_a_choice_that_must_be_made_cant_be_emptied(browser):
    browser.login()
    category = browser.admin.resources["categories"].source.create({"name": "News"})
    post = {"title": "One", "slug": "one", "category_id": str(category)}
    assert browser.post("/posts", **post, status="").status == 303
    row = last(browser, "posts")
    assert row["status"] == "draft", "a new row gets the default"
    select = re.search(r'<select id="status".*?</select>', browser.get(f"/posts/{row['id']}/edit").text, re.DOTALL)[0]
    assert 'value=""' not in select
    assert browser.post(f"/posts/{row['id']}", _method="PUT", **post, status="").status == 422


def test_where_a_saved_form_goes(browser):
    browser.login()
    page = browser.post("/categories", name="A", _after="edit")
    one = last(browser, "categories")["id"]
    assert page.headers["location"] == f"/admin/categories/{one}/edit"
    assert browser.post("/categories", name="B", _after="create").headers["location"] == "/admin/categories/create"
    assert browser.post("/categories", name="C", _after="view").headers["location"].startswith("/admin/categories/")
    assert browser.post("/categories", name="D", _after="//evil.test").headers["location"] == "/admin/categories"
    backend = browser.admin.backend
    may = backend.system("permissions").create({"name": "Write", "slug": "write", "http_method": "POST", "http_path": "/categories"})
    user = system.create_user(browser.admin, "rima", PASSWORD)
    backend.system("users").update(user, {"permissions": [may]})
    browser.post("/auth/logout")
    browser.login("rima")
    assert browser.post("/categories", name="E", _after="edit").headers["location"] == "/admin/categories"


def test_the_hooks_after_a_change(browser):
    browser.login()
    seen, resource = [], browser.admin.resources["categories"]
    resource.saved, resource.deleted = (lambda pk, values: seen.append((pk, values["name"]))), (lambda row: seen.append(row["name"]))
    try:
        browser.post("/categories", name="A")
        one = last(browser, "categories")["id"]
        browser.post(f"/categories/{one}", _method="DELETE")
        assert seen == [(one, "A"), "A"]
    finally:
        resource.saved = resource.deleted = None


def test_mistakes_in_a_form_are_found_at_the_start():
    import shop

    admin, engine = sqlalchemy_admin()
    for wrong in (
        ["nothing"], ["title", "title"], [Input("title", kind="odd")], [Input("title", kind="tags")], [When("status", "live", "title")],
        [Input("title", end="slug")], [Rows("title", ["a"])], [HasMany(shop.Comment, "nothing")], [HasMany(shop.Comment, "post_id", name="title")], [7],
    ):
        with pytest.raises(ValueError):
            admin.resource(shop.Post, slug="other", form=wrong)
    admin.storage = None
    with pytest.raises(ValueError, match="storage"):
        admin.resource(shop.Event, slug="other", form=[Input("cover", kind="image")])
    engine.dispose()


def test_multipart_bodies():
    kind = 'multipart/form-data; boundary="a b"'
    body = b'--a b\r\ncontent-disposition: form-data; name="x"\r\n\r\n1\r\n2\r\n--a b\r\nContent-Disposition: form-data; name="f"; filename="C:\\d\\e.txt"\r\n\r\n\x00\xff\r\n--a b--\r\n'
    fields, files = parse_multipart(body, kind, 10)
    assert fields == {"x": ["1\r\n2"]} and (files["f"][0].name, files["f"][0].data) == ("e.txt", b"\x00\xff")
    for broken in (b"", b"--a b", b"--a b\r\nnothing", body[:60]):
        parse_multipart(broken, kind, 10)
    with pytest.raises(ValueError):
        parse_multipart(b"\r\n--a b" * 20, kind, 10)


def test_a_public_folder_has_addresses(tmp_path):
    storage = LocalStorage(tmp_path, "https://cdn.test/up/")
    storage.save("a/b.png", PNG)
    assert storage.url("a/b.png") == "https://cdn.test/up/a/b.png" and (tmp_path / "a/b.png").read_bytes() == PNG
    storage.delete("../" + tmp_path.name)
    assert tmp_path.exists()
