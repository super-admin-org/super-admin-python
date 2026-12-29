"""Ready-made looks, related rows, form pages, avatars, the page Extensions, Config, and the commands for them."""

import datetime as dt
import json
import re

import pytest

import extras
from super_admin import Column, Many, One, Resource, Step, cells, cli, manuals
from test_forms import PNG


@pytest.fixture
def panel(browser):
    assert browser.login().status == 303
    return browser


def make(panel, slug, /, **values):
    return panel.admin.resources[slug].source.create(values)


def task(panel, **values):
    usual = {"status": "open", "points": 0, "done": False, "urgent": False, "position": 0, "tags": []}
    return make(panel, "looks", **{"title": "One", **usual, **values})


def story(panel, **values):
    category = panel.admin.resources["categories"].source.find("name", "Books")
    category = category["id"] if category else make(panel, "categories", name="Books")
    usual = {"slug": "a", "status": "draft", "featured": False, "category_id": category, "tags": []}
    return make(panel, "stories", **{"title": "A", **usual, **values})


def run(panel, *arguments, ask=lambda question: "n"):
    parser = cli.argparse.ArgumentParser()
    cli.add_commands(parser, with_target=False)
    return "\n".join(cli.run(panel.admin, parser.parse_args(arguments), ask))


# Looks


def test_looks_in_a_list(panel):
    tags = panel.admin.resources["looks"].source.target("tags")
    tag = tags.create({"name": "<Red>"})
    pk = task(
        panel, title="A title that is <long>", status="busy", points=20, hours="2.5", note="https://example.com/", due=dt.date(2026, 12, 5),
        done=True, tags=[tag],
    )
    page = panel.get("/looks")
    assert page.status == 200, page.words
    text = page.text
    assert "A title th… " in text and 'data-cell-copy="A title that is &lt;long&gt;"' in text
    assert re.search(r'<span class="glass-badge-warning[^"]*">Busy</span>|<span class="glass-badge-warning[^"]*">busy</span>', text)
    assert 'aria-valuenow="40.0"' in text and "width: 40.0%" in text
    assert re.search(r'~</span>2\.50?<span class="text-gray-500"> h</span>', text)
    assert "data-cell-secret" in text and "<span hidden>https://example.com/</span>" in text
    assert "05/12/2026" in text and "Finished" in text
    assert re.search(r'<span class="glass-badge-primary[^"]*">&lt;Red&gt;</span>', text)
    assert "data-cell-expand" in text and "More &lt;of&gt; A title" in text and "</i> Open</button>" in text
    assert "The card" in text and "data-cell-modal" in text and "<svg" in text and f"task-{pk}" in text
    assert '<a href="https://example.com/" class="text-primary-600 hover:underline">Site</a>' in text


def test_looks_in_an_export(panel):
    task(panel, title="A title that is long", points=20, note="secret", hours="2", due=dt.date(2026, 12, 5))
    text = panel.get("/looks?export=all&format=csv").text
    assert "A title that is long" in text and "glass-badge" not in text and "05/12/2026" in text
    assert "secret" in text and "To do" in text and ",Site" in text


def test_a_link_cannot_run_a_script(panel):
    task(panel, note=" JavaScript:alert(1)")
    assert 'href=" JavaScript' not in panel.get("/looks").text


def test_looks_of_files_and_objects(panel):
    pk = make(
        panel, "gallery", name="E", cover="events/a.png", guide="events/guide.pdf", gallery=["events/b.png", "javascript:alert(1)"],
        words=["x", "<y>"], extra={"size": 3, "deep": {"a": [1]}}, address={"city": "Dhaka"}, seats=1536,
    )
    text = panel.get("/gallery").text
    assert re.search(r'<img src="[^"]*events/a\.png" alt="a\.png"', text)
    assert re.search(r'<a href="[^"]*events/guide\.pdf"[^>]* download>', text)
    assert text.count("events/b.png") == 2 and "javascript:alert" not in text
    assert "<td>&lt;y&gt;</td>" in text and "<th>Key</th>" in text and "1.5 KB" in text
    assert '<pre class="cell-code">{\n  &#34;city&#34;: &#34;Dhaka&#34;\n}</pre>' in text
    assert panel.get(f"/gallery/{pk}").status == 200


def test_wrong_looks():
    with pytest.raises(ValueError, match="a badge can't be pink"):
        cells.badge({"a": "pink"})
    with pytest.raises(ValueError, match="above 0"):
        cells.progress(0)


# Related rows


def test_related_rows(panel):
    comments = panel.admin.resources["stories"].source.sibling(panel.admin.resources["stories"].panels[1].many.of)
    mine, other = story(panel, title="Mine", featured=True), story(panel, slug="b")
    for name in ("Ann", "Bob", "<Cid>"):
        comments.create({"post_id": mine, "author": name, "approved": False})
    comments.create({"post_id": other, "author": "Zed", "approved": False})
    page = panel.get(f"/stories/{mine}")
    assert page.status == 200, page.words
    assert "Its category" in page.words and "Books" in page.words and "About <Mine>" in page.words
    assert "(3)" in page.words and "<Cid>" in page.words and "Bob" in page.words and "Ann" not in page.words and "Zed" not in page.words
    assert "No rows yet." in page.words  # The tags.
    key = panel.admin.resources["stories"].panels[1].name
    second = re.search(rf'href="([^"]*{re.escape(key)}\.page=2[^"]*#related-{re.escape(key)})"', page.text)[1]
    assert "Ann" in panel.get(second.removeprefix("/admin").split("#")[0]).words
    page = panel.get(f"/stories/{mine}?{key}.sort=author&other=1")
    assert "Ann" in page.words and f"{key}.sort=-author" in page.text and "other=1" in page.text
    assert "About" not in panel.get(f"/stories/{other}").words


def test_related_rows_link_to_their_pages(panel):
    tags = panel.admin.resources["stories"].source.target("tags")
    pk = story(panel, tags=[tags.create({"name": "Red"}), tags.create({"name": "Blue"})])
    page = panel.get(f"/stories/{pk}")
    assert "Tags (2) Name Blue Red" in page.words
    category = panel.admin.resources["categories"].source.find("name", "Books")["id"]
    assert f'href="/admin/categories/{category}"' in page.text


def test_wrong_panels(panel):
    source = panel.admin.resources["stories"].source
    with pytest.raises(ValueError, match="needs a relation field"):
        Resource(source, panels=[One("title")])
    with pytest.raises(ValueError, match="many-to-many"):
        Resource(source, panels=[Many("title")])
    with pytest.raises(ValueError, match="twice"):
        Resource(source, panels=[Many("tags"), Many("tags")])
    with pytest.raises(ValueError, match="Use One, Many"):
        Resource(source, panels=["tags"])


# Form pages


def test_a_form_page(panel):
    panel.admin.sent.clear()
    page = panel.get("/tools/import")
    assert page.status == 200 and 'data-confirm="Start the import?"' in page.text and 'value="admin"' in page.text
    assert panel.post("/tools/import", url="", mode="all").status == 422
    page = panel.post("/tools/import", url="https://example.com/bad", mode="all", pin="1234")
    assert page.status == 422 and "Nothing is there." in page.words and "1234" not in page.text
    page = panel.post("/tools/import", url="https://example.com/worse", mode="all")
    assert 'role="alert">The import failed.' in page.text
    page = panel.post("/tools/import", url="https://example.com/x", mode="new", since="2026-12-02", until="2026-12-01")
    assert "The end must not be before the start." in page.words
    page = panel.post("/tools/import", **{"url": "https://example.com/x", "mode": "new", "since": "2026-12-01", "until": "", "extra.key": "k"})
    assert page.status == 303 and page.headers["location"] == "/admin/tools/import"
    assert panel.admin.sent[0]["since"] == dt.date(2026, 12, 1) and panel.admin.sent[0]["extra"] == {"key": "k"}
    assert "Imported https://example.com/x." in panel.get("/tools/import").words
    logs = panel.admin.backend.system("operation_log")
    entry = next(row for row in _all(logs) if "/bad" in row["input"])
    assert "1234" not in entry["input"]
    assert panel.post("/tools/import", "DELETE").status == 404


def _all(source):
    from super_admin.source import Query

    return source.list(Query(sort="id", per_page=1000))[0]


def state(page):
    return re.search(r'name="_state" value="([^"]+)"', page.text)[1]


def test_a_form_in_steps(panel):
    panel.admin.sent.clear()
    page = panel.get("/signup")
    assert "Who are you?" in page.words and 'aria-current="step"' in page.text and "Next" in page.words
    page = panel.post("/signup", _state=state(page), _go="next", name="")
    assert page.status == 422 and "This field is required." in page.words
    page = panel.post("/signup", _state=state(page), _go="next", name="Acme", tags=["a", "b"])
    assert page.status == 200 and 'name="email"' in page.text and "Acme" not in page.text
    page = panel.post("/signup", _state=state(page), _go="0", email="wrong", pin="77")
    assert 'value="Acme"' in page.text
    # Straight to the last step, over the wrong email.
    page = panel.post("/signup", _state=state(page), _go="2", name="Acme", tags=["a", "b"])
    assert 'name="size"' in page.text and "Finish" in page.words
    page = panel.post("/signup", _state=state(page), _go="next", size="2")
    assert page.status == 422 and 'name="email"' in page.text and "email address" in page.words
    page = panel.post("/signup", _state=state(page), _go="next", email="a@example.com", pin="77")
    page = panel.post("/signup", _state=state(page), _go="next", size="2")
    assert page.status == 303 and page.headers["location"] == "/admin/looks"
    assert panel.admin.sent == [{
        "company": {"name": "Acme", "tags": ["a", "b"]}, "person": {"email": "a@example.com", "pin": "77"}, "plan": {"size": 2},
    }]
    assert all('"77"' not in row["input"] and "_state" not in row["input"] for row in _all(panel.admin.backend.system("operation_log")))


def test_steps_that_are_refused(panel, monkeypatch):
    page = panel.get("/signup")
    first = state(page)
    assert panel.post("/signup", _state=first[:-3] + "abc", _go="next", name="A").status == 303
    assert "Start again." in panel.get("/signup").words
    page = panel.post("/signup", _state=first, _go="next", name="Taken")
    page = panel.post("/signup", _state=state(page), _go="next", email="a@example.com")
    page = panel.post("/signup", _state=state(page), _go="next", size="1")
    assert page.status == 422 and "This name is taken." in page.words and 'value="Taken"' in page.text
    monkeypatch.setattr("super_admin.formpages.LASTS", -1)
    assert panel.post("/signup", _state=first, _go="next", name="A").status == 303


def test_wrong_form_pages(panel):
    with pytest.raises(ValueError, match="needs steps"):
        panel.admin.steps("empty", "Empty", [], print)
    with pytest.raises(ValueError, match="file fields"):
        Step("a", "A", [__import__("super_admin").Input("f", kind="file")])
    with pytest.raises(ValueError, match="is taken"):
        panel.admin.form("signup", "Again", ["a"], print)


# Avatars


def test_an_avatar(panel):
    page = panel.get("/auth/setting")
    assert 'name="avatar"' in page.text and 'enctype="multipart/form-data"' in page.text
    assert panel.upload("/auth/setting", [("avatar", "me.txt", b"no picture")], "PUT", name="Ada").status == 422
    assert panel.upload("/auth/setting", [("avatar", "me.png", PNG)], "PUT", name="Ada").status == 303
    row = panel.admin.backend.system("users").find("username", "admin")
    assert row["avatar"].startswith("avatars/") and row["name"] == "Ada"
    page = panel.get("/")
    picture = re.search(r'<img src="([^"]+)" alt="" class="h-8 w-8', page.text)[1]
    assert panel.get("/auth/users").text.count(picture) == 2
    # It stays when the form is sent without a picture, and goes when the admin removes it.
    assert panel.post("/auth/setting", "PUT", name="Ada").status == 303
    assert panel.admin.backend.system("users").find("username", "admin")["avatar"] == row["avatar"]
    panel.post("/auth/setting", "PUT", **{"name": "Ada", "avatar._remove": row["avatar"]})
    assert not panel.admin.backend.system("users").find("username", "admin")["avatar"]
    assert "h-8 w-8 rounded-full" not in panel.get("/").text


def test_the_password_still_needs_the_current_one(panel):
    page = panel.upload("/auth/setting", [("avatar", "me.png", PNG)], "PUT", name="Ada", password="another long one", current_password="wrong")
    assert page.status == 422 and "Enter your current password" in page.words
    assert not panel.admin.backend.system("users").find("username", "admin")["avatar"]


# Extensions and Config


def test_the_page_extensions(panel):
    page = panel.get("/auth/extensions")
    assert "Config" in page.words and "Log viewer" in page.words and "Not imported" not in page.words
    system = panel.admin.backend.system
    system("menu").delete(system("menu").find("uri", "config")["id"])
    system("permissions").delete(system("permissions").find("slug", "ext.config")["id"])
    page = panel.get("/auth/extensions")
    assert "Not imported" in page.words and "Missing: 2" in page.words
    assert panel.post("/auth/extensions/config").status == 303
    item = system("menu").find("uri", "config")
    assert item["permission"] == "ext.config" and system("permissions").find("slug", "ext.config")["http_path"].startswith("/config")
    assert "Imported Config." in panel.get("/auth/extensions").words
    assert panel.post("/auth/extensions/nothing").status == 404 and panel.get("/auth/extensions/config").status == 404


def test_config(panel):
    config = extras.CONFIG
    config._admin = panel.admin  # The panels of the tests share it.
    assert config.get("site.title") is None and config.get("site.title", "Usual") == "Usual"
    assert panel.post("/config", name="site.title", value="My <shop>", description="").status == 303
    assert panel.post("/config", name="mail.password", value="hunter22").status == 303
    assert config.get("site.title") == "My <shop>" and config.all() == {"mail.password": "hunter22", "site.title": "My <shop>"}
    page = panel.get("/config")
    assert "hunter22" not in page.text and "data-cell-copy" in page.text and "Settings of the application" in page.words
    assert "hunter22" not in panel.get("/config?export=all&format=csv").text
    pk = panel.admin.backend.system("config").find("name", "mail.password")["id"]
    assert "hunter22" not in panel.get(f"/config/{pk}").text and "hunter22" in panel.get(f"/config/{pk}/edit").text
    for table in ("operation_log", "history"):
        assert "hunter22" not in str(_all(panel.admin.backend.system(table)))
    assert panel.post("/config", name="site.title", value="Twice").status == 422
    assert panel.post(f"/config/{pk}", "PUT", name="mail.password", value="").status == 303
    assert config.get("mail.password", "Usual") == ""


def test_config_needs_its_permission(panel):
    system = panel.admin.backend.system
    from super_admin.system import create_user

    pk = create_user(panel.admin, "eve", "a long password")
    system("users").update(pk, {"permissions": [system("permissions").find("slug", "dashboard")["id"]]})
    panel.post("/auth/logout")
    panel.login("eve", "a long password")
    assert panel.get("/config").status == 403 and "/admin/config" not in panel.get("/").text
    system("users").update(pk, {"permissions": [system("permissions").find("slug", "ext.config")["id"]]})
    assert panel.get("/config").status == 200 and panel.get("/config/create").status == 200


def test_manuals_of_the_new_pages(panel):
    found = manuals.collect(panel.admin)
    assert {"config", "config/form", "auth/extensions"} <= found.keys() and manuals.panels_own(panel.admin, "config/form")


# Commands


def test_permissions_command(panel):
    done = run(panel, "permissions", "--resources", "gallery,signup")
    assert "Gallery: list" in done and "Sign up" in done and "create" not in done
    assert "exists already" in run(panel, "permissions", "--resources", "gallery")
    run(panel, "permissions")
    found = {row["slug"]: row for row in _all(panel.admin.backend.system("permissions"))}
    assert found["posts.edit"]["http_method"] == "PUT" and found["posts.delete"]["http_path"] == "/posts\r\n/posts/*"
    assert "config.list" not in found
    with pytest.raises(ValueError, match="no resource or page 'nothing'"):
        run(panel, "permissions", "--resources", "nothing")


def test_template_command(panel):
    listed = run(panel, "template")
    names = [line.split(":")[0] for line in listed.split("\n")]
    assert listed.count("(active)") == 1 and len(names) > 1
    run(panel, "template", names[-1])
    assert f"{names[-1]}:" in next(line for line in run(panel, "template").split("\n") if "(active)" in line)
    run(panel, "template", "--reset")
    assert run(panel, "template") == listed
    with pytest.raises(ValueError, match="There is no template"):
        run(panel, "template", "nothing")


def test_redact_log_command(panel):
    log = panel.admin.backend.system("operation_log")
    row = {"user_id": 1, "path": "/x", "method": "POST", "ip": "::1"}
    old = [log.create({**row, **more}) for more in (
        {"input": '{"password": "abc", "name": "Ada"}'}, {"path": "/auth/two-factor/confirm", "input": '{"code": "123456"}'},
        {"input": '{"password": "abc", "na'}, {"input": '{"name": "Ada"}'},
    )]
    assert run(panel, "redact-log", "--dry-run").startswith("3 entries") and "abc" in log.get(old[0])["input"]
    assert run(panel, "redact-log") == "Masked 3 entries of the operation log."
    assert "abc" not in log.get(old[0])["input"] and "Ada" in log.get(old[0])["input"]
    assert "123456" not in log.get(old[1])["input"] and "abc" not in log.get(old[2])["input"]
    assert run(panel, "redact-log", "--dry-run").startswith("0 entries")


def test_seed_commands(panel, tmp_path):
    from super_admin.system import create_user

    system, path = panel.admin.backend.system, str(tmp_path / "seed.json")
    role = system("roles").create({"slug": "editor", "name": "Editor", "level": 5, "permissions": [system("permissions").find("slug", "dashboard")["id"]]})
    system("menu").update(system("menu").find("uri", "posts")["id"], {"roles": [role]})
    pk = create_user(panel.admin, "eve", "a long password")
    system("users").update(pk, {"roles": [role]})
    assert "2 roles" in run(panel, "export-seed", path)
    assert "users" not in json.load(open(path, encoding="utf-8"))
    assert "Keep the file private" in run(panel, "export-seed", path, "--users")
    data = json.load(open(path, encoding="utf-8"))
    assert data["users"][1]["parent"] == "admin" and "two_factor_secret" not in data["users"][1]
    count = system("menu").count()
    system("roles").update(role, {"name": "Changed", "permissions": []})
    system("menu").delete(system("menu").find("uri", "tasks")["id"])
    system("users").delete(pk)
    assert run(panel, "import-seed", path) == "Nothing was changed."
    assert "2 accounts" in run(panel, "import-seed", path, ask=lambda question: "y")
    assert system("menu").count() == count and system("menu").get(system("menu").find("uri", "posts")["id"])["roles"] == [role]
    assert system("roles").get(role)["name"] == "Editor" and len(system("roles").get(role)["permissions"]) == 1
    eve = system("users").get(system("users").find("username", "eve")["id"])
    assert eve["roles"] == [role] and eve["parent_id"] == system("users").find("username", "admin")["id"]
    assert run(panel, "menu") == "Every page is in the menu."
    del data["menu"][0]["title"]
    open(path, "w", encoding="utf-8").write(json.dumps(data))
    with pytest.raises(ValueError, match="damaged"):
        run(panel, "import-seed", path, "--force")
    assert system("menu").count() == count
    with pytest.raises(ValueError, match="wasn't written by export-seed"):
        open(path, "w").write("{}")
        run(panel, "import-seed", path, "--force")


def test_an_older_database_gets_the_new_columns():
    import sqlalchemy as sa

    from super_admin import Admin, system
    from super_admin.backends.sqlalchemy import Base, SQLAlchemyBackend

    engine = sa.create_engine("sqlite://", poolclass=sa.StaticPool)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE admin_users DROP COLUMN avatar")
        connection.exec_driver_sql("DROP TABLE admin_config")
    admin = Admin(SQLAlchemyBackend(engine), secret="a-secret-for-the-tests-only-0123456789")
    system.install(admin, password="a long password")
    assert admin.backend.system("users").find("username", "admin")["avatar"] is None
    assert Column("a").show == ()
