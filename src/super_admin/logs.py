"""Shows log files, sums up their errors, and suggests how to solve them. ``LogFile`` writes such files."""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urlencode

from .http import Response
from .sensitive import Mask, hidden_in
from .tools import Tool, missing

if TYPE_CHECKING:
    from .admin import Admin, Context

PAGE = 50
"""The entries of a page."""
CHUNK = 512 << 10
SCAN = 8 << 20
"""How much of a file one request reads, so that a search in a large file ends."""
ANALYZED = 2 << 20
"""How much of the end of a file the summary covers."""
SHOWN = 20_000
"""The characters of an entry that the page shows."""
ISSUES, ACTIVITY = 8, 6
LEVELS = ("error", "warning", "info", "debug")
BADGES = {"error": "bg-danger", "warning": "bg-warning", "info": "bg-info"}

_NAMES = {
    "critical": "error", "fatal": "error", "alert": "error", "emergency": "error", "panic": "error", "err": "error", "error": "error",
    "warn": "warning", "warning": "warning", "notice": "info", "information": "info", "info": "info", "log": "info", "http": "info",
    "debug": "debug", "trace": "debug", "verbose": "debug", "silly": "debug",
}
_WORDS = "|".join(sorted(_NAMES, key=len, reverse=True))
_TIME = r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:[.,]\d+)?)?(?: ?(?:Z|[+-]\d\d:?\d\d))?"
_TIMED = re.compile(rf"\[?({_TIME})\]?(?=\W|$)[ \t|:-]*(.*)", re.DOTALL)
_LEVEL = re.compile(rf"(?:^|[ \t|(\[])(?:({_WORDS.upper()})(?=[ \t\]|):]|$)|(?<=\[)({_WORDS})(?=\])|(?:^|(?<=[ \t]))({_WORDS})(?=:))")
_LEVEL_FIRST = re.compile(rf"\[?({_WORDS.upper()})\]?(?::|[ \t])[ \t|-]*(?:\[?({_TIME})\]?[ \t|:-]*)?(.*)", re.DOTALL)
_CRASH = re.compile(r"Traceback \(most recent call last\):|(?:Uncaught )?[\w$.]*(?:Error|Exception)\b[^\n]*:")
_PYTHON = "Traceback (most recent call last):"
_CHAINED = re.compile("During handling of the above exception|The above exception was the direct cause")
_NODE_ERROR = re.compile(
    r"^(?:Uncaught )?([\w$.]*(?:Error|Exception)[\w$]*)(?: \[\w+\])?(?:: ([^\n]*))?(?:\n(?!\s+at )[^\n]*)*\n\s+at ", re.MULTILINE
)
_PYTHON_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+)', re.MULTILINE)
_NODE_FRAME = re.compile(r"^\s+at (?:[^\n]*?\()?(?:file:///?)?([^()\s][^()\n]*?):(\d+):\d+\)?$", re.MULTILINE)
_PACKAGES = re.compile(r"site-packages|dist-packages|node_modules|^node:|^<|[\\/]lib[\\/]python\d", re.IGNORECASE)

_VARYING = (
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE), "<id>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.IGNORECASE), "<hex>"),
    (re.compile(r"\d+"), "#"),
)


@dataclass
class Entry:
    time: str = ""
    level: str = ""
    message: str = ""
    attrs: list[tuple[str, str]] = field(default_factory=list)
    more: str = ""
    """The lines below the first, such as a stack trace."""
    at: int = 0
    """Where it starts in the text."""
    crash: bool = False
    """Whether no logger wrote it: the error went to the file as the interpreter printed it."""

    def view(self) -> dict[str, Any]:
        return {
            "time": self.time, "level": self.level, "badge": BADGES.get(self.level, "bg-secondary"), "message": _short(self.message),
            "attrs": [{"key": key, "value": _short(value)} for key, value in self.attrs], "more": _short(self.more.rstrip()),
        }

    @property
    def is_issue(self) -> bool:
        return self.level in ("error", "warning")


@dataclass(frozen=True)
class Fix:
    """Explains an error and how to solve it."""

    title: str
    cause: str
    steps: Sequence[str] = ()
    commands: Sequence[str] = ()
    """The page shows them, and never runs them."""


def _short(text: str) -> str:
    text = text.encode("utf-8", "surrogatepass").decode("utf-8", "replace")  # Bytes that aren't UTF-8 can't be sent.
    return text if len(text) <= SHOWN else text[:SHOWN] + "… (download the file for the rest)"


# Reading

def head(line: str, mask: Mask) -> Entry | None:
    """The entry that starts with this line, or None when the line belongs to the entry above it."""
    if line.startswith("{"):
        return _json(line, mask)
    if timed := _TIMED.match(line):
        time, rest = timed[1], timed[2]
        found = _LEVEL.search(rest[:120])
        if not found:
            return Entry(time, "", hidden_in(rest))
        word = next(filter(None, found.groups()))
        before, after = rest[:found.start()].strip(" \t[]()|:-"), rest[found.end():].lstrip(" \t[]()|:-")
        return Entry(time, _NAMES[word.lower()], hidden_in(after), [("source", before)] if before else [])
    if first := _LEVEL_FIRST.match(line):
        return Entry(first[2] or "", _NAMES[first[1].lower()], hidden_in(first[3]))
    return None


def _json(line: str, mask: Mask) -> Entry | None:
    try:
        fields = json.loads(line)
    except ValueError:
        return None
    if not isinstance(fields, dict):
        return None

    def take(*names: str) -> Any:
        return next((fields.pop(name) for name in names if fields.get(name) is not None), None)

    level, message = take("level", "levelname", "severity"), take("message", "msg", "event")
    if level is None or message is None:
        return None
    if isinstance(level, (int, float)):  # As pino writes it.
        level = "error" if level >= 50 else "warning" if level >= 40 else "info" if level >= 30 else "debug"
    time = _when(take("time", "timestamp", "asctime", "ts", "@timestamp"))
    entry = Entry(time, _NAMES.get(str(level).lower(), ""), hidden_in(str(message)))
    trace = take("stack", "exc_info", "exception", "stack_trace")
    error = fields.get("err") or fields.get("error")
    if trace is None and isinstance(error, dict):
        trace = error.pop("stack", None)
    if isinstance(trace, str):
        entry.more = hidden_in(trace)
    elif trace:
        fields["exception"] = trace
    for key, value in sorted(fields.items()):
        value = mask.clean(key, value)
        entry.attrs.append((key, hidden_in(value) if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)))
    return entry


def _when(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            seconds = value / 1000 if value > 1e11 else value
            return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        except (ValueError, OverflowError, OSError):
            return str(value)
    return str(value or "")


def entries(text: str, mask: Mask) -> Iterator[Entry]:
    """The entries of a text that starts with one."""
    entry: Entry | None = None
    more: list[str] = []
    at = 0
    for line in text.split("\n"):
        start, at, line = at, at + len(line) + 1, line.rstrip("\r")
        new = head(line, mask)
        if new is None and _CRASH.match(line) and (entry is None or not entry.is_issue or _next_crash(entry, line, more)):
            new = Entry("", "error", hidden_in(line), crash=True)
        if new is None and entry is None:
            new = Entry(message=hidden_in(line)) if line.strip() else None
        if new is None:
            if entry is not None and (line or more):
                more.append(line)
            continue
        if entry is not None:
            yield _whole(entry, more)
        entry, more = new, []
        entry.at = start
    if entry is not None:
        yield _whole(entry, more)


def _next_crash(entry: Entry, line: str, more: list[str]) -> bool:
    """Whether another traceback starts, and not the cause of the one above."""
    return entry.crash and line.startswith(_PYTHON) and not any(_CHAINED.match(one) for one in more[-3:])


def _whole(entry: Entry, more: list[str]) -> Entry:
    entry.more = "\n".join(filter(None, (entry.more, hidden_in("\n".join(more)).rstrip("\n\t "))))
    if entry.message == _PYTHON:
        name, text = error_of(entry)
        if name:
            entry.more, entry.message = f"{_PYTHON}\n{entry.more}", f"{name}: {text}" if text else name
    return entry


def _first_head(text: str, mask: Mask) -> int:
    """Where the first entry surely starts in a part of a file, or -1. Its first line lacks its start."""
    at = text.find("\n") + 1
    while 0 < at < len(text):
        end = text.find("\n", at)
        if head(text[at:end if end >= 0 else len(text)], mask):
            return at
        at = end + 1
    return -1


@dataclass
class Found:
    entries: list[Entry]
    next: int = 0
    """The offset at which the entries before these end, or 0 at the start of the file."""
    partly: bool = False
    """Whether SCAN ended the page before it was full."""


def read_back(path: Path, before: int, mask: Mask, level: str = "", search: str = "", page: int = PAGE) -> Found:
    """The entries that end before an offset, the latest first. New entries go to the end of the file, so an offset stays right."""
    found, search = Found([]), search.lower()
    with path.open("rb") as file:
        size = os.fstat(file.fileno()).st_size
        end = position = size if before < 0 else min(before, size)
        rest = b""  # What was read, but whose start wasn't yet.
        while position > 0:
            step = min(CHUNK, position)
            position -= step
            file.seek(position)
            block = file.read(step) + rest
            text, start = block.decode("utf-8", "surrogateescape"), 0
            if position:
                start = _first_head(text, mask)
                if start < 0 and len(block) >= SCAN // 2:
                    start = 0  # One endless entry.
            if start >= 0:
                for entry in reversed([*entries(text[start:], mask)]):
                    if (level and entry.level != level) or (search and search not in _text(entry).lower()):
                        continue
                    found.entries.append(entry)
                    if len(found.entries) == page:
                        found.next = position + _bytes(text[:start + entry.at])
                        return found
                block = block[:_bytes(text[:start])]
            rest = block
            if end - position >= SCAN and position:
                found.next, found.partly = position + len(rest), True
                return found
    return found


def _bytes(text: str) -> int:
    return len(text.encode("utf-8", "surrogateescape"))


def _text(entry: Entry) -> str:
    return "\n".join([entry.message, entry.more, *(f"{key} {value}" for key, value in entry.attrs)])


# The summary

def error_of(entry: Entry) -> tuple[str, str]:
    """The type and the text of the error in a stack trace."""
    text = f"{entry.message}\n{entry.more}"
    if _PYTHON in text:
        lines = text[text.rindex(_PYTHON):].split("\n")[1:]
        last = next((line for line in lines if line and not line[0].isspace()), "")
        found = re.fullmatch(r"([A-Za-z_][\w.]*)(?:: (.*))?", last)
        return (found[1], found[2] or "") if found else ("", last)
    node = _NODE_ERROR.search(text)
    return (node[1], node[2] or "") if node else ("", "")


def place_of(text: str, base: str) -> str:
    """The file and line of an error: the innermost of the application, before those of packages."""
    frames = [(found[1], found[2]) for found in _PYTHON_FRAME.finditer(text)][::-1]  # Python's innermost is the last.
    frames = frames or [(found[1], found[2]) for found in _NODE_FRAME.finditer(text)]
    if not frames:
        return ""
    file, line = next((one for one in frames if not _PACKAGES.search(one[0])), frames[0])
    file, base = file.replace("\\", "/"), base.replace("\\", "/").rstrip("/") + "/"
    if file.lower().startswith(base.lower()):
        file = file[len(base):]
    elif found := re.search(r"(?:site-packages|dist-packages|node_modules)/(.+)", file):
        file = found[1]
    return f"{file}:{line}"


@cache
def _solutions() -> list[tuple[re.Pattern[str], Fix]]:
    """The advice, which both editions share."""
    rules = json.loads((Path(__file__).parent / "solutions.json").read_text("utf-8"))
    return [
        (_rule(one["match"]), Fix(one["title"], one["cause"], one["steps"], one.get("commands", {}).get("python", []))) for one in rules
    ]


def _rule(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


_UNKNOWN = {
    "warning": Fix("Unknown warning", "The work went on, but something wasn't as expected. No rule knows this message.", (
        "Read the full entry. It may say what the application was doing.",
        "If the warning is expected, log it at the info level, so that it doesn't hide real problems.",
    )),
    "error": Fix("Unknown error", "No rule knows this message. It probably comes from the application's own code.", (
        "Open the file and line shown with the issue. That code raised or reported the error.",
        "Look at the entries just before it, to see what the application was doing.",
        "Repeat the request on your own computer, where a debugger can stop at the line.",
    )),
}


class LogViewer:
    """``admin.extend(LogViewer("logs"))`` shows the files of a folder whose names end in ``.log``, also with an ending of a rotation
    such as ``app.log.1``. It reads the formats of Python's logging, uvicorn, gunicorn, pino, winston and JSON lines."""

    def __init__(self, folder: str | Path = "logs", *, summary: bool = True) -> None:
        self.folder, self.summary = Path(folder), summary
        self.rules: list[tuple[re.Pattern[str], Fix]] = []

    def suggest(self, pattern: str, title: str, cause: str, steps: Sequence[str] = (), commands: Sequence[str] = ()) -> LogViewer:
        """Adds advice of your own. ``pattern`` is a regular expression for the message, the type and the text of an error, without
        regard to case. These rules count before the built-in ones."""
        self.rules.append((_rule(pattern), Fix(title, cause, steps, commands)))
        return self

    title = "Log viewer"
    description = "Shows log files, sums up their errors and suggests how to solve them."

    def register(self, admin: Admin) -> None:
        permission = ("Log viewer", "ext.log-viewer", "/logs\r\n/logs/*")
        admin.tool(Tool("logs", "Log viewer", "icon-exclamation-triangle", self._open, permission))

    def files(self) -> list[Path]:
        """The log files, the latest first."""
        found = []
        try:
            for one in os.scandir(self.folder):
                fits = re.search(r"\.log(\.[\w-]+)?$", one.name) and not one.name.endswith((".gz", ".zip"))
                if fits and one.is_file(follow_symlinks=False):
                    # Windows lists an old size and time for a file that is being written.
                    found.append((os.stat(one.path).st_mtime, one.name))
        except FileNotFoundError:
            pass
        return [self.folder / name for _, name in sorted(found, reverse=True)]

    def _open(self, admin: Admin, ctx: Context, rest: list[str]) -> Response:
        method, files = ctx.request.method, self.files()
        if not rest and method == "GET":
            return self._page(admin, ctx, files, files[0] if files else None)
        # The name is compared with the folder's list, so it can't lead out of the folder.
        path = next((one for one in files if rest and one.name == unquote(rest[0])), None)
        if path is None:
            raise missing()
        if len(rest) == 1 and method == "GET":
            return self._page(admin, ctx, files, path)
        if rest[1:] == ["download"] and method == "GET":
            return Response(path.read_bytes(), 200, [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name, safe='')}"),
            ])
        if len(rest) == 1 and method == "DELETE":
            try:
                if is_current(path.name):
                    os.truncate(path, 0)
                    ctx.session.notice = f"Emptied {path.name}."
                else:
                    path.unlink(missing_ok=True)
                    ctx.session.notice = f"Deleted {path.name}."
            except OSError as error:
                ctx.session.problem = f"{path.name} can't be changed: {error.strerror}."
            ctx.dirty = True
            return Response.redirect(ctx.request.url("/logs"))
        raise missing()

    def _page(self, admin: Admin, ctx: Context, files: list[Path], path: Path | None) -> Response:
        request = ctx.request

        def address(file: Path) -> str:
            return request.url("/logs/" + quote(file.name, safe=""))

        shown = []
        for file in files:
            try:
                about = file.stat()
            except FileNotFoundError:
                continue  # A rotation has just deleted it.
            shown.append({
                "name": file.name, "size": _size(about.st_size), "url": address(file), "active": file == path,
                "changed": dt.datetime.fromtimestamp(about.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
        page: dict[str, Any] = {
            "title": "Log viewer", "files": shown, "folder": str(self.folder), "file": path.name if path else "", "summary": None,
        }
        if path is None:
            return admin.render(ctx, "log-viewer.html", page, manual="logs")

        level, search, before = request.arg("level"), request.arg("q").strip(), request.arg("before")
        level = level if level in LEVELS else ""
        if before and not re.fullmatch(r"[0-9]{1,15}", before):
            raise missing()
        try:
            found = read_back(path, int(before) if before else -1, admin.mask_secrets, level, search)
            summary = self._summary(path, admin.mask_secrets) if self.summary and not before else None
        except FileNotFoundError:
            raise missing() from None

        def link(**query: str) -> str:
            kept = {name: value for name, value in query.items() if value}
            return address(path) + ("?" + urlencode(kept) if kept else "")

        if summary:
            summary["levels"] = [
                {
                    "name": one or "all", "badge": BADGES.get(one, "bg-secondary"), "count": count, "url": link(level=one) + "#entries",
                    "active": one == level,
                }
                for one, count in summary["counts"].items()
            ]
        page.update({
            "url": address(path), "entries": [entry.view() for entry in found.entries], "partly": found.partly, "summary": summary,
            "level": level, "levels": LEVELS, "q": search, "latest": link(level=level, q=search), "current": is_current(path.name),
            "older": link(level=level, q=search, before=str(found.next)) if found.next else "",
            "download": ctx.link("GET", request_path(path) + "/download"), "destroy": ctx.link("DELETE", request_path(path)),
        })
        return admin.render(ctx, "log-viewer.html", page, manual="logs")

    def _summary(self, path: Path, mask: Mask) -> dict[str, Any] | None:
        with path.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            file.seek(max(0, size - ANALYZED))
            text = file.read(ANALYZED).decode("utf-8", "replace")
        if size > ANALYZED:
            start = _first_head(text, mask)
            text = text[start:] if start >= 0 else ""
        groups: dict[Any, dict[str, Any]] = {}
        counts, times, base = dict.fromkeys(("", *LEVELS), 0), [], os.getcwd()
        for number, entry in enumerate(entries(text, mask)):
            if not entry.level:
                continue
            counts[""] += 1
            counts[entry.level] += 1
            if entry.time:
                times.append(entry.time)
            name, error = error_of(entry) if entry.is_issue and entry.more else ("", "")
            place = place_of(entry.more, base) if entry.is_issue and entry.more else ""
            key = (entry.level, _alike(entry.message), name, _alike(error), place)
            group = groups.setdefault(key, {"count": 0, "first": entry.time, "type": name, "error": error, "place": place})
            group.update(count=group["count"] + 1, last=number, entry=entry)
        if not counts[""]:
            return None
        issues = [one for one in groups.values() if one["entry"].is_issue]
        activity = [one for one in groups.values() if not one["entry"].is_issue]
        issues.sort(key=lambda one: (one["entry"].level, -one["count"], -one["last"]))
        activity.sort(key=lambda one: (-one["count"], -one["last"]))
        return {
            "total": counts[""], "alerts": counts["error"] + counts["warning"],
            "counts": {name: count for name, count in counts.items() if count},
            "issues": [self._issue(one) for one in issues[:ISSUES]], "issue_count": len(issues),
            "activity": [{**one["entry"].view(), "count": one["count"]} for one in activity[:ACTIVITY]], "activity_count": len(activity),
            "partly": size > ANALYZED, "scanned": _size(min(size, ANALYZED)), "size": _size(size),
            "first": times[0] if times else "", "last": times[-1] if times else "",
        }

    def _issue(self, group: dict[str, Any]) -> dict[str, Any]:
        entry: Entry = group["entry"]
        text = f"{entry.message}\n{group['type']}: {group['error']}"
        fix = next((fix for pattern, fix in (*self.rules, *_solutions()) if pattern.search(text)), None)
        error = f"{group['type']}: {group['error']}".strip(": ")
        chosen = fix or _UNKNOWN[entry.level]
        return {
            **entry.view(), "count": group["count"], "first": group["first"], "place": group["place"], "known": fix is not None,
            "error": "" if error == entry.message else _short(error),
            "fix": {"title": chosen.title, "cause": chosen.cause, "steps": [*chosen.steps], "commands": [*chosen.commands]},
        }


def _alike(text: str) -> str:
    """What texts about the same thing have in common."""
    text = text[:400]
    for pattern, name in _VARYING:
        text = pattern.sub(name, text)
    return text


def request_path(path: Path) -> str:
    return "/logs/" + quote(path.name, safe="")


def is_current(name: str) -> bool:
    """Whether the application may still write to the file: one without a rotation's ending or the date of another day."""
    day = re.search(r"\d{4}-\d\d-\d\d", name)
    return name.endswith(".log") and (day is None or day[0] == dt.date.today().isoformat())


def _size(count: float) -> str:
    for unit in ("B", "KB", "MB"):
        if count < 1024:
            return f"{count:.0f} B" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} GB"


class LogFile(logging.Handler):
    """Writes a file a day, such as ``logs/app-2026-12-27.log``: ``logging.basicConfig(handlers=[LogFile("logs")], level="INFO")``.
    It opens the file for each entry, so several processes can write to it, and the log viewer can empty or delete it."""

    def __init__(self, folder: str | Path = "logs", name: str = "app", *, keep: int = 14, level: int | str = logging.NOTSET) -> None:
        """``keep`` is the number of days kept; 0 keeps all."""
        super().__init__(level)
        self.folder, self.file_name, self.keep, self._day = Path(folder), name, keep, ""
        self.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            day = dt.date.today().isoformat()
            line = (self.format(record) + "\n").encode("utf-8", "replace")
            if day != self._day:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._day = day
                self._clean()
            with (self.folder / f"{self.file_name}-{day}.log").open("ab", buffering=0) as file:
                file.write(line)
        except Exception:
            self.handleError(record)

    def _clean(self) -> None:
        kept = re.compile(re.escape(self.file_name) + r"-\d{4}-\d\d-\d\d\.log")
        old = sorted((one for one in self.folder.iterdir() if kept.fullmatch(one.name)), reverse=True)[self.keep - 1:] if self.keep else []
        for path in old:
            if self._day not in path.name:
                path.unlink(missing_ok=True)
