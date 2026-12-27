"""Two-factor login, Panel settings, the user manual and templates."""

import hashlib
import json
import re
from types import SimpleNamespace

import pytest

from conftest import PASSWORD, Browser, django_send, fastapi_send, flask_send
from super_admin import Admin, qrcode, system, twofactor
from super_admin.security import Signer

CHALLENGE, OWN, PANEL = "/auth/two-factor/challenge", "/auth/two-factor", "/auth/panel"


def account(b, username="admin"):
    return b.admin.backend.system("users").find("username", username)


def secret_of(b, username="admin"):
    return b.admin.signer.decrypt(account(b, username)["two_factor_secret"])


def code(b, ahead=0, username="admin"):
    """A code that works now. Each works once, so ask for the next ones with ``ahead`` or forget the last one."""
    return twofactor.code_at(secret_of(b, username), twofactor.current_step() + ahead)


def forget_step(b):
    b.admin.backend.system("users").update(account(b)["id"], {"two_factor_step": None})


def turn_on(b):
    """Turns two-factor login on and returns the recovery codes."""
    b.get(OWN)
    assert b.post(OWN).status == 303
    page = b.get(OWN)
    assert "<svg" in page.text and "Setup not finished" in page.text
    page = b.post(OWN, _method="PUT", code=code(b))
    assert page.status == 200 and "Two-factor login is on." in page.text, page.words
    forget_step(b)
    return re.findall(r">([a-z2-7]{5}-[a-z2-7]{5})</code>", page.text)


def another(b):
    """Another browser on the same panel."""
    if b.shop == "django":
        return Browser(django_send(), b.admin, b.shop)
    return Browser((fastapi_send if type(b.send).__module__ else flask_send)(b.admin), b.admin, b.shop)


def choose(b, **values):
    b.get(PANEL)
    page = b.post(PANEL, _method="PUT", **values)
    assert page.status == 303, page.words


def signed_out(b):
    b.get("/")
    b.post("/auth/logout")


# The parts


def test_codes_are_those_of_rfc_6238():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    for seconds, expected in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
        assert twofactor.code_at(secret, seconds // 30) == expected


def test_a_code_is_accepted_one_step_around_now():
    secret, now = twofactor.new_secret(), twofactor.current_step()
    for ahead in (-1, 0, 1):
        assert twofactor.match(secret, twofactor.code_at(secret, now + ahead)) in (now + ahead, now + ahead + 1)
    for wrong in (twofactor.code_at(secret, now + 9), "", "12345", "ab٣"):
        assert twofactor.match(secret, wrong) is None
    spaced = twofactor.code_at(secret, now)
    assert twofactor.match(secret, f" {spaced[:3]} {spaced[3:]} ") is not None


def test_qr_codes_are_those_of_the_other_editions():
    link = twofactor.setup_link("Super Admin", "admin", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
    assert link == (
        "otpauth://totp/Super%20Admin:admin?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Super%20Admin&algorithm=SHA1&digits=6&period=30"
    )
    for text, size, digest in (
        ("A", 21, "2092585037e9da5651bc5530c31a5a1faebf5717f680e96bd47ad1394a60eeed"),
        (link, 49, "6362ce2f9ca158b1f7df89292371c3df4aec2efcd28b87184a97a55c778c6a95"),
        ("long text 0123456789 " * 40, 109, "2d72519d8ad8d2c66fb3c06c1b31ffddbe9d7720c8baabd9c64e99d4c0a9508e"),
    ):
        rows = qrcode.matrix(text)
        assert len(rows) == size
        assert hashlib.sha256("".join("1" if dark else "0" for row in rows for dark in row).encode()).hexdigest() == digest
    with pytest.raises(ValueError):
        qrcode.matrix("x" * 3000)


def test_encrypted_texts_can_only_be_read_with_the_secret():
    signer = Signer("a-secret-for-the-tests-only-0123456789")
    sealed = signer.encrypt("JBSWY3DP" * 9)
    assert signer.decrypt(sealed) == "JBSWY3DP" * 9 and "JBSW" not in sealed and sealed != signer.encrypt("JBSWY3DP" * 9)
    # Made by the Node edition: both can share one database.
    assert signer.decrypt(
        "v1.10ZR45AU203b2BPX65d1lBQP_CC4bWawy_IjGsr4Z9wGHlU5EOjRAbs4PuMYcCN3tI9a1i8aFW5Q03NiDQo4mlI"
        "EYPg8ZTCryz6ZjaBDO3-VI0t3UO8CVA.SSq_R9Oi4HbCn2_e_0Apx2ZZHZ45eAUGGIDSAS4vrbc"
    ) == "JBSWY3DP" * 9
    assert signer.digest("k7q2x-m4dzp") == "2d0c1cd492db63db89dd7302e086d812e46cb54f4ec367c2ea873226aecc11f6"
    assert (signer.mark("hash"), signer.mark("hash", "sealed")) == ("9p-uaOLM_OudLXNWvopIbb", "5sHtpb_JXMHqqwNh_8cknL")
    version, body, tag = sealed.split(".")
    changed_body, changed_tag = (("B" if part[0] == "A" else "A") + part[1:] for part in (body, tag))
    for wrong in ("", "v1", "v1.x.y", f"v2.{body}.{tag}", f"v1.{changed_body}.{tag}", f"v1.{body}.{changed_tag}"):
        assert signer.decrypt(wrong) == ""
    assert Signer("another-secret-for-the-tests-0123456789").decrypt(sealed) == ""


# Two-factor login


def test_a_login_asks_for_the_code(browser):
    browser.login()
    codes = turn_on(browser)
    assert len(set(codes)) == 8
    row = account(browser)
    assert secret_of(browser) not in json.dumps(row, default=str) and codes[0] not in row["two_factor_recovery_codes"]
    assert browser.get("/").status == 200  # This session stays.
    assert codes[0] not in browser.get(OWN).text  # They are shown once.

    signed_out(browser)
    page = browser.login()
    assert page.status == 303 and page.headers["location"] == "/admin" + CHALLENGE
    assert browser.get("/").headers["location"] == "/admin/auth/login"  # Not signed in yet.
    assert browser.get(OWN).headers["location"] == "/admin/auth/login"
    assert "code for admin" in browser.get(CHALLENGE).words
    page = browser.post(CHALLENGE, code="000000")
    assert page.status == 422 and "The code is not valid." in page.text
    assert browser.post(CHALLENGE, code=code(browser)).headers["location"].rstrip("/") == "/admin"
    assert browser.get("/").status == 200
    assert browser.get(CHALLENGE).status == 303


def test_each_code_works_once(browser):
    browser.login()
    turn_on(browser)
    signed_out(browser)
    used = code(browser)
    browser.login()
    browser.get(CHALLENGE)
    assert browser.post(CHALLENGE, code=used).status == 303
    signed_out(browser)
    browser.login()
    browser.get(CHALLENGE)
    assert browser.post(CHALLENGE, code=used).status == 422
    assert browser.post(CHALLENGE, code=code(browser, ahead=1)).status == 303


def test_a_recovery_code_works_once(browser):
    browser.login()
    codes = turn_on(browser)
    signed_out(browser)
    for expected in (303, 422):
        browser.login()
        browser.get(CHALLENGE)
        page = browser.post(CHALLENGE, recovery_code=f" {codes[3].upper()} ")
        assert page.status == expected
        if expected == 303:
            assert "You signed in with a recovery code. 7 left" in browser.get("/").text
            signed_out(browser)
    assert "The recovery code is not valid." in page.text and " open>" in page.text


def test_wrong_codes_end_the_login(browser):
    browser.login()
    turn_on(browser)
    signed_out(browser)
    browser.login()
    browser.get(CHALLENGE)
    for _ in range(5):
        assert browser.post(CHALLENGE, code="000000").status == 422
    assert browser.post(CHALLENGE, code=code(browser)).headers["location"] == "/admin/auth/login"
    assert "Too many wrong codes. Try again in 15 minutes." in browser.get("/auth/login").text
    assert browser.get(CHALLENGE).headers["location"] == "/admin/auth/login"


def test_a_waiting_login_ends(browser, monkeypatch):
    browser.login()
    turn_on(browser)
    signed_out(browser)
    browser.login()
    browser.get(CHALLENGE)
    monkeypatch.setattr("super_admin.account.time", SimpleNamespace(time=lambda: 9e9))
    assert browser.post(CHALLENGE, code="123456").status == 303
    monkeypatch.undo()
    assert "Your login expired. Sign in again." in browser.get("/auth/login").text
    browser.login()
    browser.get(CHALLENGE)
    system.reset_password(browser.admin, "admin", "another one")
    assert browser.post(CHALLENGE, code=code(browser)).headers["location"] == "/admin/auth/login"


def test_turning_it_off_and_new_codes_need_the_password(browser):
    browser.login()
    old = turn_on(browser)
    browser.get(OWN)
    page = browser.post(OWN + "/recovery-codes", password="wrong")
    assert page.status == 422 and "The password is incorrect." in page.text
    page = browser.post(OWN + "/recovery-codes", password=PASSWORD)
    new = re.findall(r">([a-z2-7]{5}-[a-z2-7]{5})</code>", page.text)
    assert len(new) == 8 and not set(new) & set(old) and "The old ones no longer work." in page.text
    assert browser.post(OWN, _method="DELETE", password="wrong").status == 422
    assert account(browser)["two_factor_secret"]
    assert browser.post(OWN).status == 303  # Starting again would drop the secret without a password.
    assert account(browser)["two_factor_confirmed_at"]
    assert browser.post(OWN, _method="DELETE", password=PASSWORD).status == 303
    assert "Two-factor login is off." in browser.get(OWN).text and account(browser)["two_factor_secret"] is None
    signed_out(browser)
    assert browser.login().headers["location"].rstrip("/") == "/admin"


def test_the_password_can_be_tried_five_times(browser):
    browser.login()
    turn_on(browser)
    browser.get(OWN)
    for _ in range(5):
        browser.post(OWN, _method="DELETE", password="wrong")
    page = browser.post(OWN, _method="DELETE", password=PASSWORD)
    assert page.status == 422 and "Too many attempts." in page.text


def test_a_setup_can_be_canceled(browser):
    browser.login()
    browser.get(OWN)
    browser.post(OWN)
    browser.get(OWN)
    assert browser.post(OWN, _method="PUT", code="000000").status == 422
    signed_out(browser)
    assert browser.login().headers["location"].rstrip("/") == "/admin"  # Not confirmed, so not asked for.
    browser.get(OWN)
    browser.post(OWN, _method="DELETE")
    assert "Setup canceled." in browser.get(OWN).text and account(browser)["two_factor_secret"] is None


def test_the_panel_can_require_it(browser):
    browser.login()
    choose(browser, two_factor="required")
    for path in ("/", "/posts", PANEL):
        assert browser.get(path).headers["location"] == "/admin" + OWN
    refused = browser.fetch("/posts/1", _inline="title", title="x")
    assert refused.status == 403 and refused.data["message"] == "Set up two-factor login first."
    assert "This panel requires two-factor login." in browser.get(OWN).text
    turn_on(browser)
    assert browser.get("/posts").status == 200
    page = browser.get(OWN)
    assert "icon-power-off" not in page.text
    page = browser.post(OWN, _method="DELETE", password=PASSWORD)
    assert page.status == 422 and "be turned off" in page.text
    assert "1 of 1 admins use two-factor login." in browser.get(PANEL).text


def test_the_panel_can_turn_it_off_for_everyone(browser):
    browser.login()
    turn_on(browser)
    choose(browser, two_factor="off")
    signed_out(browser)
    assert browser.login().headers["location"].rstrip("/") == "/admin"
    assert "Two-factor login is off for this panel" in browser.get(OWN).text


def test_other_sessions_end_when_it_goes_on(browser):
    browser.login()
    other = another(browser)
    other.login()
    assert other.get("/").status == 200
    turn_on(browser)
    assert other.get("/").status == 303 and browser.get("/").status == 200


def test_an_admin_can_reset_it_for_someone(browser):
    system.create_user(browser.admin, "sam", PASSWORD)
    other = another(browser)
    other.get("/auth/login")
    other.post("/auth/login", username="sam", password=PASSWORD)
    other.get(OWN)  # Without any permission.
    other.post(OWN)
    other.get(OWN)
    assert other.post(OWN, _method="PUT", code=code(browser, username="sam")).status == 200
    browser.login()
    sam = account(browser, "sam")["id"]
    page = browser.get("/auth/users")
    assert page.text.count('badge bg-success">On<') == 1 and account(browser, "sam")["two_factor_secret"] not in page.text
    assert account(browser, "sam")["two_factor_secret"] not in browser.get(f"/auth/users/{sam}").text
    assert browser.post("/auth/users/actions/reset-two-factor", ids=str(sam)).status == 303
    assert account(browser, "sam")["two_factor_secret"] is None
    browser.post("/auth/users/actions/reset-two-factor", ids=str(sam))
    assert "use two-factor login." in browser.get("/auth/users").text


def test_the_command_resets_it(browser):
    browser.login()
    turn_on(browser)
    system.reset_two_factor(browser.admin, "admin")
    assert browser.login().headers["location"].rstrip("/") == "/admin"
    with pytest.raises(ValueError):
        system.reset_two_factor(browser.admin, "nobody")


def test_codes_and_passwords_are_not_logged(browser):
    browser.login()
    turn_on(browser)
    browser.get(OWN)
    browser.post(OWN + "/recovery-codes", password=PASSWORD)
    rows, _ = browser.admin.backend.system("operation_log").list(system.Query(per_page=100))
    kept = [json.loads(row["input"]) for row in rows if row["path"].startswith(OWN)]
    assert len(kept) == 3 and any("code" in one for one in kept) and any("password" in one for one in kept)
    assert all("filtered" in value for one in kept for value in one.values())


# Panel settings


def test_the_settings_replace_the_options(browser):
    browser.login()
    page = browser.get(PANEL)
    assert "Default (optional)" in page.text and "0 of 1 admins use two-factor login." in page.text
    choose(browser, title=" Shop <one> ", operation_log="off", manual_hidden=["dashboard", "auth/logs"])
    page = browser.get("/")
    assert "Panel settings saved." in page.text and "Shop &lt;one&gt;</span>" in page.text
    stored = {row["key"]: row["value"] for row in browser.admin.backend.system("settings").list(system.Query())[0]}
    assert stored == {"title": "Shop <one>", "operation_log": "off", "manual_hidden": "dashboard,auth/logs"}
    choose(browser)
    assert browser.admin.backend.system("settings").count() == 0


def test_wrong_settings_are_refused(browser):
    browser.login()
    browser.get(PANEL)
    page = browser.post(PANEL, _method="PUT", title="x" * 61, two_factor="maybe", manual_hidden="nowhere")
    assert page.status == 422 and "Use at most 60 characters." in page.text and page.text.count('role="alert"') == 3
    assert browser.admin.backend.system("settings").count() == 0


def test_only_admins_with_the_permission_open_the_settings(browser):
    system.create_user(browser.admin, "sam", PASSWORD)
    browser.login("sam")
    for path in (PANEL, "/auth/templates"):
        assert browser.get(path).status == 403


def test_the_operation_log_can_keep_every_page_or_nothing(browser):
    log = browser.admin.backend.system("operation_log")
    browser.login()
    before = log.count()
    browser.get("/posts?q=a")
    assert log.count() == before
    choose(browser, operation_log="all")
    before = log.count()
    browser.get("/posts?q=a")
    assert log.count() == before + 1
    row = log.list(system.Query(sort="id", descending=True))[0][0]
    assert (row["method"], row["path"], json.loads(row["input"])) == ("GET", "/posts", {"q": "a"})
    choose(browser, operation_log="off")
    before = log.count()
    browser.get("/posts")
    choose(browser)
    assert log.count() == before


@pytest.mark.parametrize("wrong", [{"two_factor": "maybe"}, {"operation_log": ""}, {"manual_language": "french"}, {"manual_project": True}])
def test_wrong_options_raise(wrong):
    with pytest.raises(ValueError, match=next(iter(wrong))):
        Admin(None, secret="s" * 32, **wrong)


# The user manual


def test_the_panels_own_pages_have_a_manual(browser):
    page = browser.get("/auth/login")
    assert 'data-manual-page="auth/login"' in page.text and "auth/panel" not in page.text
    browser.login()
    for path in ("/", "/auth/users", "/auth/users/create", "/auth/users/1", "/auth/roles/1/edit", "/auth/menu", "/auth/logs", "/auth/setting", OWN, PANEL, "/auth/templates"):
        page = browser.get(path)
        assert page.status == 200 and page.text.count("data-manual-box") == 1, path
    page = browser.get("/auth/users")
    assert 'data-manual-page="auth/users"' in page.text and 'href="/admin/auth/roles">Roles</a>' in page.text
    assert "https://super-admin.org/python/manual/users" in page.text and "Manual settings" in page.text
    assert "data-manual-box" not in browser.get("/posts").text and "data-manual-box" not in browser.get("/nowhere").text


def test_steps_point_at_parts_of_the_page(browser):
    """Those of pages where everything shows."""
    browser.login()
    for path in ("/auth/users/create", "/auth/roles/create", "/auth/permissions/create", "/auth/menu/1/edit", "/auth/setting", PANEL, "/", "/auth/menu", "/auth/permissions"):
        text = browser.get(path).text
        for target in re.findall(r'data-manual-step="([^"]+)"', text):
            target = target.replace("&#34;", '"')
            attribute = f'id="{target[1:]}"' if target[0] == "#" else target.strip("[]") if target[0] == "[" else target[1:]
            assert attribute in text or f'id="{target[1:]}-label"' in text or target == "[data-grid-drag]" or path == "/auth/permissions", (path, target)


def test_the_language_and_the_pages_can_be_chosen(browser):
    browser.login()
    choose(browser, manual_project="show", manual_language="bangla")
    text = browser.get("/posts").text
    assert 'lang="bn"' in text and "Posts-এর সারিগুলো" in text and "/bn/python/manual/lists" in text and "This list shows" not in text
    choose(browser, manual_project="show", manual_language="both", manual_hidden="posts/form")
    text = browser.get("/posts").text
    assert "Posts-এর সারিগুলো" in text and "This list shows the rows of Posts." in text
    assert "data-manual-box" not in browser.get("/posts/create").text and "data-manual-box" in browser.get("/events/create").text
    choose(browser, manual="hide")
    assert "data-manual-box" not in browser.get("/auth/users").text
    choose(browser, manual_super_admin="hide")
    assert "data-manual-box" not in browser.get("/auth/users").text


def test_an_application_writes_its_own_manual(browser):
    admin = browser.admin
    browser.login()
    choose(browser, manual_project="show")
    try:
        admin.manual(
            "posts", "Write <posts>.", "পোস্ট লিখুন।", steps=[("[data-grid-create]", "Press New."), ("", "Wait.", "অপেক্ষা করুন।")],
            needs=[("categories", "A post has one."), ("nowhere", "No page.")], docs="https://example.com/posts",
        )
        text = browser.get("/posts").text
        assert "Write &lt;posts&gt;." in text and "Press New." in text and ">Wait.</span>" in text and "https://example.com/posts" in text
        assert 'href="/admin/categories">Categories</a>' in text and "<strong>nowhere</strong>" in text
        assert "Posts: list" in browser.get(PANEL).text
    finally:
        admin.manuals.clear()
    for page, steps in (("/posts", []), ("", []), ("posts", ["Press New."]), ("posts", [("a",)])):
        with pytest.raises(ValueError):
            admin.manual(page, "Text", steps=steps)


# Templates


def test_an_admin_switches_the_template(browser):
    browser.login()
    page = browser.get("/auth/templates")
    assert "Tailwind Light" in page.text and "Bootstrap Classic" in page.text and "bootstrap-classic.css" not in page.text
    assert browser.post("/auth/templates", _method="PUT", template="bootstrap-classic").status == 303
    page = browser.get("/auth/templates")
    assert "Template switched to Bootstrap Classic." in page.text
    link = re.search(r'href="/admin(/_assets/bootstrap-classic/bootstrap-classic\.css\?v=\w+)"', page.text)
    css = browser.get(link[1])
    assert css.status == 200 and css.headers["content-type"].startswith("text/css") and ".bc-auth" in css.text
    signed_out(browser)
    assert 'class="bc-auth"' in browser.get("/auth/login").text and 'class="bc-auth"' not in another_look(browser)
    browser.login()
    browser.get("/")
    page = browser.post("/auth/templates", _method="PUT", template="nothing")
    assert page.status == 422 and "installed." in page.text
    browser.get("/auth/templates")
    browser.post("/auth/templates", _method="DELETE")
    assert "Template reset to Tailwind Light." in browser.get("/").text


def another_look(b):
    """The login page of the panel's own template."""
    return b.admin.looks["tailwind-light"].views.get_template("login.html").render(panel={}, page={})


def write_look(folder, about, **files):
    (folder / "assets" / "css").mkdir(parents=True)
    (folder / "template.json").write_text(json.dumps(about), "utf-8")
    for name, text in files.items():
        (folder / name.replace("__", "/").replace("_dot_", ".")).write_text(text, "utf-8")
    return folder


def test_an_application_adds_a_template(browser, tmp_path):
    admin = browser.admin
    first = write_look(tmp_path / "a", {"css": ["css/a.css"], "js": ["https://example.com/a.js"]}, assets__css__a_dot_css="a {}", message_dot_html="Mine: {{ page.title }}")
    try:
        admin.template("dark-blue", first)
        admin.template("darker", write_look(tmp_path / "b", {"extends": "dark-blue", "css": ["b.css"]}, assets__b_dot_css="b {}", assets__secret="no"))
        assert admin.looks["dark-blue"].label == "Dark blue"
        browser.login()
        browser.get("/auth/templates")
        browser.post("/auth/templates", _method="PUT", template="darker")
        text = browser.get("/").text
        assert text.index("super-admin.css") < text.index("/_assets/dark-blue/css/a.css?v=") < text.index("/_assets/darker/b.css?v=")
        assert '<script src="https://example.com/a.js" defer>' in text
        assert browser.get("/nowhere").text == "Mine: Page not found"
        for path in ("darker/../template.json", "darker/%2e%2e/template.json", "darker/css", "darker/", "darker/none.css", "none/b.css", "darker//b.css"):
            assert browser.get("/_assets/" + path).status == 404, path
    finally:
        for name in ("dark-blue", "darker"):
            admin.looks.pop(name, None)
    assert browser.get("/").status == 200  # The chosen one is gone, so the default shows.


@pytest.mark.parametrize(("name", "about", "words"), [
    ("Dark", {}, "lowercase"),
    ("tailwind-light", {}, "already"),
    ("dark", {"css": ["none.css"]}, "none.css"),
    ("dark", {"css": ["../template.json"]}, "template.json"),
    ("dark", {"swatches": {"primary": "red"}}, "a color"),
    ("dark", {"extends": "nothing"}, "extends"),
])
def test_wrong_templates_raise(tmp_path, name, about, words):
    admin = Admin(None, secret="s" * 32)
    with pytest.raises(ValueError, match=words):
        admin.template(name, write_look(tmp_path / "x", about))
    with pytest.raises(ValueError, match="can't be read"):
        admin.template("empty", tmp_path)
