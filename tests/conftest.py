"""Every panel test runs through each framework's own test client."""

import html
import json
import os
import re
import tempfile

import pytest

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")

import django

from super_admin import security

django.setup()

# The real cost would make the tests minutes slower.
security.COST["n"] = 16
security.DUMMY_HASH = security.hash_password("nobody")

PASSWORD = "correct horse"
MULTIPART = "multipart/form-data; boundary=sep"


class Page:
    def __init__(self, status, text, headers):
        self.status, self.text, self.headers = status, text, headers

    @property
    def token(self):
        return re.search(r'name="_token" value="([^"]+)"', self.text)[1]

    @property
    def words(self):
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", self.text)))


class Browser:
    """Keeps cookies in the client, and sends the token of the last page."""

    def __init__(self, send, admin, shop):
        self.send, self.admin, self.shop, self.token = send, admin, shop, ""
        self.referer = ""

    def get(self, path, follow=False):
        page = Page(*self.send("GET", "/admin" + path, None))
        if follow and page.status == 303:
            return self.get(page.headers["location"].removeprefix("/admin"))
        if 'name="_token"' in page.text:
            self.token = page.token
        return page

    def post(self, path, _method="", **data):
        data = {"_token": self.token, **({"_method": _method} if _method else {}), **data}
        return Page(*self.send("POST", "/admin" + path, data, {"Referer": self.referer} if self.referer else {}))

    def fetch(self, path, method="PUT", token=None, **data):
        """What the script of the list sends."""
        headers = {"X-CSRF-TOKEN": self.token if token is None else token, "Accept": "application/json"}
        page = Page(*self.send(method, "/admin" + path, data, headers))
        assert page.headers["content-type"] == "application/json", page.text
        page.data = json.loads(page.text)
        return page

    def upload(self, path, files, _method="", **data):
        """``files`` are triples of field, file name and content."""
        fields = {"_token": self.token, **({"_method": _method} if _method else {}), **data}
        pairs = [(name, one) for name, value in fields.items() for one in (value if isinstance(value, list) else [value])]
        body = b""
        for name, value in pairs:
            body += f'--sep\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, filename, content in files:
            head = f'--sep\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: a/b\r\n\r\n'
            body += head.encode() + content + b"\r\n"
        return Page(*self.send("POST", "/admin" + path, body + b"--sep--\r\n"))

    def login(self, username="admin", password=PASSWORD):
        self.get("/auth/login")
        page = self.post("/auth/login", username=username, password=password)
        if page.status == 303:
            self.get("/")
        return page


def sqlalchemy_admin():
    import sqlalchemy as sa

    import extras
    import forms
    import looks
    import notes
    import pages
    import shop
    import tasks
    from super_admin import Admin, LocalStorage
    from super_admin.backends.sqlalchemy import Base, SQLAlchemyBackend

    url = os.environ.get("SA_TEST_URL")
    engine = sa.create_engine(url) if url else sa.create_engine(
        "sqlite://", poolclass=sa.StaticPool, connect_args={"check_same_thread": False}
    )
    if engine.dialect.name == "sqlite":
        sa.event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys = ON"))
    for base in (shop.Base, Base):
        base.metadata.drop_all(engine)
    shop.Base.metadata.create_all(engine)
    admin = Admin(SQLAlchemyBackend(engine), secret="a-secret-for-the-tests-only-0123456789", title="Shop", storage=LocalStorage(tempfile.mkdtemp()))
    admin.resource(shop.Category, slug="categories", title="Categories", search=["name"])
    admin.resource(
        shop.Post, slug="posts", title="Posts", list=["id", "title", "status", "category_id", "tags", "featured"],
        search=["title", "body"], filters=["status", "category_id", "featured"], form=forms.post_form(shop.Comment),
    )
    admin.resource(shop.Event, slug="events", title="Events", form=forms.event_form(), list=["id", "name", "cover", "guide", "words", "days"])
    tasks.add(admin, shop.Task, slug="tasks", title="Tasks")
    pages.add(admin, shop.Shelf, slug="shelves", title="Shelves")
    notes.add(admin, shop.Note, shop.Tag)
    looks.add(admin, shop)
    extras.add(admin, "shop:Base", lambda: admin.app)
    return admin, engine


def flask_send(admin):
    from flask import Flask

    from super_admin.adapters import mount_wsgi

    app = admin.app = Flask(__name__)
    app.get("/")(lambda: "the application")
    app.wsgi_app = mount_wsgi(app.wsgi_app, admin, "/admin")
    client = app.test_client()

    def send(method, path, data, headers=None):
        r = client.open(path, method=method, data=data, content_type=MULTIPART if isinstance(data, bytes) else None, headers=headers)
        return r.status_code, r.get_data().decode("utf-8", "replace"), {k.lower(): v for k, v in r.headers.items()}

    return send


def fastapi_send(admin):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = admin.app = FastAPI()
    app.get("/")(lambda: "the application")
    app.mount("/admin", admin.asgi())
    client = TestClient(app, follow_redirects=False)

    def send(method, path, data, headers=None):
        if isinstance(data, bytes):
            r = client.request(method, path, content=data, headers={"content-type": MULTIPART})
        else:
            r = client.request(method, path, data=data, headers=headers)
        return r.status_code, r.text, r.headers

    return send


def django_send():
    from django.test import Client

    client = Client(enforce_csrf_checks=True)

    def send(method, path, data, headers=None):
        from urllib.parse import urlencode

        body = data if isinstance(data, bytes) else urlencode(data or {}, doseq=True)
        kind = MULTIPART if isinstance(data, bytes) else "application/x-www-form-urlencoded"
        r = client.generic(method, path, body, content_type=kind, headers=headers)
        headers = {k.lower(): v for k, v in r.headers.items()}
        if r.cookies:
            headers["set-cookie"] = r.cookies.output(header="")
        return r.status_code, r.content.decode("utf-8", "replace"), headers

    return send


@pytest.fixture(params=["django", "flask", "fastapi"])
def browser(request):
    from super_admin import system

    if request.param == "django":
        from django.core.management import call_command

        from project.panel import admin

        request.getfixturevalue("django_database")
        call_command("flush", verbosity=0, interactive=False)
        system.install(admin, password=PASSWORD)
        for throttle in (admin.throttle, admin.code_throttle, admin.confirm_throttle):
            throttle._fails.clear()
        yield Browser(django_send(), admin, "django")
        return
    admin, engine = sqlalchemy_admin()
    system.install(admin, password=PASSWORD)
    yield Browser(flask_send(admin) if request.param == "flask" else fastapi_send(admin), admin, "sqlalchemy")
    engine.dispose()


@pytest.fixture(scope="session")
def django_database():
    from django.test.utils import setup_databases, setup_test_environment, teardown_databases

    setup_test_environment()
    config = setup_databases(verbosity=0, interactive=False)
    yield config
    teardown_databases(config, verbosity=0)
