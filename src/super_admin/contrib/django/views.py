from __future__ import annotations

from typing import Any

from django.core.exceptions import RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent
from django.http import HttpRequest, HttpResponse
from django.urls import re_path
from django.views.decorators.csrf import csrf_exempt

from ...adapters import respond
from ...admin import Admin
from ...files import Upload
from ...http import Request, TooLarge


def _parsed(request: HttpRequest) -> tuple[dict[str, list[str]], dict[str, list[Upload]]]:
    try:
        fields = {name: [str(one) for one in values] for name, values in request.POST.lists()}
        files = {name: [Upload(one.name or "", one.read()) for one in sent] for name, sent in request.FILES.lists()}
    except (RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent) as error:
        raise TooLarge from error
    return fields, files


def urlpatterns(admin: Admin) -> list[Any]:
    # The panel checks its own token on every request that changes something.
    @csrf_exempt
    def view(request: HttpRequest, path: str) -> HttpResponse:
        def build() -> Request:
            body, parsed = b"", None
            if hasattr(request, "_body"):
                body = request.body
            elif getattr(request, "_read_started", False):  # A middleware has read the form already.
                parsed = _parsed(request)
            else:
                # Not request.body: DATA_UPLOAD_MAX_MEMORY_SIZE, 2.5 MB, would refuse most uploads.
                body = request.read(admin.max_body + 1)
            whole = request.path
            return Request(
                method=request.method or "GET",
                path=path,
                base=whole[: len(whole) - len(path)] if path else whole,
                query_string=request.META.get("QUERY_STRING", ""),
                headers={name.lower(): value for name, value in request.headers.items()},
                body=body,
                parsed=parsed,
                max_body=admin.max_body,
                ip=request.META.get("REMOTE_ADDR", ""),
                secure=request.is_secure(),
            )

        answer = respond(admin, build)
        response = HttpResponse(answer.body, status=answer.status)
        for name, value in answer.headers:
            if name == "Set-Cookie":
                response.cookies.load(value)
            else:
                response[name] = value
        return response

    return [re_path(r"^(?P<path>.*)$", view, name="super-admin")]
