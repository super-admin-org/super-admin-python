"""The request and response every framework adapter converts to and from."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
from typing import Any
from urllib.parse import parse_qs

from .files import Upload, parse_multipart

MAX_BODY = 20 * 1024 * 1024
MAX_FIELDS = 5000


class TooLarge(Exception):
    """The request body is over ``max_body`` bytes or ``MAX_FIELDS`` fields."""


def parse_pairs(text: str) -> dict[str, list[str]]:
    try:
        return parse_qs(text, keep_blank_values=True, max_num_fields=MAX_FIELDS, errors="replace")
    except ValueError as error:
        raise TooLarge from error


def plain_names(sent: dict[str, list[Any]]) -> dict[str, list[Any]]:
    """``tags[]`` is ``tags``: the brackets only tell parsers of other frameworks that it is a list."""
    result: dict[str, list[Any]] = {}
    for name, values in sent.items():
        result.setdefault(name.removesuffix("[]"), []).extend(values)
    return result


@dataclass
class Request:
    method: str
    path: str
    """The path below the panel's mount point. It starts with a slash."""
    base: str = ""
    """The URL prefix the panel is mounted at, such as ``/admin``, without a slash at the end."""
    query_string: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    """Header names are lowercase."""
    body: bytes = b""
    ip: str = ""
    secure: bool = False
    max_body: int = MAX_BODY
    parsed: tuple[dict[str, list[str]], dict[str, list[Upload]]] | None = None
    """The fields and files, when the framework has read the body already."""

    def __post_init__(self) -> None:
        self.method = self.method.upper()
        self.path = "/" + self.path.strip("/")
        self.base = self.base.rstrip("/")
        if len(self.body) > self.max_body:
            raise TooLarge
        self.query = plain_names(parse_pairs(self.query_string))
        kind = self.headers.get("content-type", "")
        self.files: dict[str, list[Upload]] = {}
        fields: dict[str, list[str]] = {}
        if self.parsed is not None:
            fields, files = self.parsed
            self.files = plain_names(files)
        elif kind.lower().startswith("application/x-www-form-urlencoded"):
            fields = parse_pairs(self.body.decode("utf-8", "replace"))
        elif kind.lower().startswith("multipart/form-data"):
            try:
                fields, self.files = parse_multipart(self.body, kind, MAX_FIELDS)
            except ValueError as error:
                raise TooLarge from error
        self.form = plain_names(fields)

    def cookie(self, name: str) -> str:
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(self.headers.get("cookie", ""))
        except CookieError:
            return ""
        return jar[name].value if name in jar else ""

    def arg(self, name: str, default: str = "") -> str:
        """The last query value with this name."""
        return self.query.get(name, [default])[-1]

    def value(self, name: str, default: str = "") -> str:
        """The last form value with this name."""
        return self.form.get(name, [default])[-1]

    def url(self, path: str = "/") -> str:
        """The URL of a page of the panel."""
        return self.base + path if path != "/" else (self.base or "/")


@dataclass
class Response:
    body: bytes = b""
    status: int = 200
    headers: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def html(cls, text: str, status: int = 200) -> Response:
        return cls(text.encode(), status, [("Content-Type", "text/html; charset=utf-8")])

    @classmethod
    def json(cls, value: dict[str, Any], status: int = 200) -> Response:
        return cls(json.dumps(value).encode(), status, [("Content-Type", "application/json")])

    @classmethod
    def redirect(cls, url: str) -> Response:
        return cls(b"", 303, [("Location", url)])


class Stop(Exception):
    """Ends the request with this page."""

    def __init__(self, status: int, title: str, text: str) -> None:
        self.status, self.title, self.text = status, title, text
        super().__init__(title)
