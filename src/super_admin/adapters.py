"""Serves the panel over WSGI and ASGI. Neither needs a framework."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from .http import Request, Response, TooLarge

if TYPE_CHECKING:
    from .admin import Admin

_PLAIN = [("Content-Type", "text/plain; charset=utf-8")]


def respond(admin: Admin, build: Callable[[], Request]) -> Response:
    try:
        return admin.handle(build())
    except TooLarge:
        return Response(b"The request is too large.", 413, _PLAIN)


def _status(code: int) -> str:
    try:
        return f"{code} {HTTPStatus(code).phrase}"
    except ValueError:
        return f"{code} Page Expired"


def wsgi(admin: Admin) -> Callable[..., Iterable[bytes]]:
    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        def build() -> Request:
            length = environ.get("CONTENT_LENGTH") or "0"
            size = int(length) if length.isdigit() else 0
            if size > admin.max_body:
                raise TooLarge
            headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
            headers["content-type"] = environ.get("CONTENT_TYPE", "")
            return Request(
                method=environ["REQUEST_METHOD"],
                path=environ.get("PATH_INFO", "").encode("latin-1").decode("utf-8", "replace"),
                base=environ.get("SCRIPT_NAME", ""),
                query_string=environ.get("QUERY_STRING", ""),
                headers=headers,
                body=environ["wsgi.input"].read(size) if size else b"",
                ip=environ.get("REMOTE_ADDR", ""),
                secure=environ.get("wsgi.url_scheme") == "https",
                max_body=admin.max_body,
            )

        response = respond(admin, build)
        start_response(_status(response.status), [*response.headers, ("Content-Length", str(len(response.body)))])
        return [] if environ["REQUEST_METHOD"] == "HEAD" else [response.body]

    return app


def mount_wsgi(app: Callable[..., Any], admin: Admin, prefix: str = "/admin") -> Callable[..., Any]:
    """Wraps a WSGI application: the panel answers below ``prefix``, the application everything else."""
    prefix, panel = "/" + prefix.strip("/"), wsgi(admin)

    def mounted(environ: dict[str, Any], start_response: Callable[..., Any]) -> Any:
        path = environ.get("PATH_INFO", "")
        if path != prefix and not path.startswith(prefix + "/"):
            return app(environ, start_response)
        inner = {**environ, "SCRIPT_NAME": environ.get("SCRIPT_NAME", "") + prefix, "PATH_INFO": path[len(prefix):]}
        return panel(inner, start_response)

    return mounted


def asgi(admin: Admin) -> Callable[..., Awaitable[None]]:
    async def app(scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope["type"] == "lifespan":
            while True:
                kind = (await receive())["type"].removeprefix("lifespan.")
                await send({"type": f"lifespan.{kind}.complete"})
                if kind == "shutdown":
                    return
        if scope["type"] != "http":
            raise RuntimeError("Super Admin answers HTTP requests only.")

        body, more, too_large = bytearray(), True, False
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if len(body) + len(message.get("body", b"")) > admin.max_body:
                too_large = True
            elif not too_large:
                body += message.get("body", b"")
            more = message.get("more_body", False)

        def build() -> Request:
            if too_large:
                raise TooLarge
            base, path = scope.get("root_path", "").rstrip("/"), scope["path"]
            # The path holds the mount point too, except on servers and frameworks from before ASGI 3's clarification.
            if base and (path == base or path.startswith(base + "/")):
                path = path[len(base):]
            headers: dict[str, str] = {}
            for name, value in scope["headers"]:
                key, text = name.decode("latin-1").lower(), value.decode("latin-1")
                headers[key] = f"{headers[key]}; {text}" if key == "cookie" and key in headers else text
            return Request(
                method=scope["method"],
                path=path,
                base=base,
                query_string=scope.get("query_string", b"").decode("latin-1"),
                headers=headers,
                body=bytes(body),
                ip=(scope.get("client") or ("",))[0],
                secure=scope.get("scheme") == "https",
                max_body=admin.max_body,
            )

        # ORMs block, so the panel works in a thread.
        response = await asyncio.to_thread(respond, admin, build)
        headers = [*response.headers, ("Content-Length", str(len(response.body)))]
        await send({
            "type": "http.response.start",
            "status": response.status,
            "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        })
        await send({"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else response.body})

    return app
