import time

import pytest

from super_admin.permissions import Permission
from super_admin.security import Session, Signer, hash_password, verify_password

# The same cases as in the Go edition: what the PHP edition's Permission::shouldPassThrough returns.
CASES = [
    ("", "*", "DELETE", "/auth/users/3", True),
    ("", "*", "GET", "/", True),
    ("GET", "/", "GET", "/", True),
    ("GET", "/", "GET", "/posts", False),
    ("GET", "/", "POST", "/", False),
    ("GET,PUT", "/auth/setting", "PUT", "/auth/setting", True),
    ("GET,PUT", "/auth/setting", "DELETE", "/auth/setting", False),
    ("", "/posts", "GET", "/posts/3/edit", False),
    ("", "/posts*", "GET", "/posts", True),
    ("", "/posts*", "PUT", "/posts/3", True),
    ("", "/posts/*", "GET", "/posts", False),
    ("", "/posts/*/edit", "GET", "/posts/3/edit", True),
    ("", "/auth/roles\r\n/auth/menu", "GET", "/auth/menu", True),
    ("", "/auth/roles\n/auth/menu", "GET", "/auth/menu", True),
    ("", "GET:/posts*", "GET", "/posts", True),
    ("", "GET:/posts*", "POST", "/posts", False),
    ("DELETE", "GET,POST:/posts*", "DELETE", "/posts/3", False),
    ("get", "/posts*", "GET", "/posts", True),
    ("", "/a.b", "GET", "/axb", False),
    ("", "posts", "GET", "/posts", False),
    ("", "/posts/", "GET", "/posts", True),
    ("", "", "DELETE", "/posts/3", True),
    ("GET", "", "GET", "/posts", False),
    ("GET", "", "GET", "/", True),
]


@pytest.mark.parametrize("methods, paths, method, path, allowed", CASES)
def test_permissions_match_like_the_php_edition(methods, paths, method, path, allowed):
    assert Permission("x", methods, paths).allows(method, path) is allowed


def test_passwords():
    stored = hash_password("পাসওয়ার্ড")
    assert verify_password("পাসওয়ার্ড", stored) and not verify_password("other", stored)
    for broken in ("", "plain", "scrypt$1$2$3$4", "md5$1$1$1$a$b", "scrypt$x$8$5$a$b"):
        assert not verify_password("other", broken)
    # Written by the Node edition.
    assert verify_password("shared", "scrypt$16384$8$5$AAECAwQFBgcICQoLDA0ODw$" + SHARED)


SHARED = "UYJ3VQrGDLLugDY6jN4yBqhTYhyZwcHguyiGyuwqLI8"


def test_a_session_cookie_cant_be_changed(monkeypatch):
    signer = Signer("x" * 32)
    cookie = signer.dump(Session(user="1", mark="m"))
    assert signer.load(cookie).user == "1"
    assert signer.load("a" + cookie) is None and signer.load(cookie[:-2]) is None and signer.load("") is None
    assert Signer("y" * 32).load(cookie) is None
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 7201)
    assert signer.load(cookie) is None
    with pytest.raises(ValueError):
        Signer("short")
