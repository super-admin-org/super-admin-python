"""Runs functions on a schedule, and lists them with their last and next runs."""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import Context as Variables
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Any

from .cron import Cron
from .http import Response
from .source import Invalid, Row, Source, recording
from .tools import Tool, missing, tail, took

if TYPE_CHECKING:
    from .admin import Admin, Context

KEPT = 4000
"""The characters of an output or error that are kept."""
_log = logging.getLogger("super_admin.scheduling")
_UTC = dt.timezone.utc


class ScheduledRun:
    """What the function of a task gets."""

    def __init__(self, title: str, by: str | None, echo: Callable[[str], None] | None) -> None:
        self.title = title
        self.by = by
        """Who started it, or None for the schedule."""
        self._text, self._echo = "", echo

    def write(self, text: str) -> None:
        """Keeps a line for the page, which shows the last 4000 characters."""
        self._text = tail(f"{self._text}{text}\n", 2 * KEPT)
        if self._echo:
            self._echo(text)

    @property
    def output(self) -> str:
        return tail(self._text.strip(), KEPT)


Work = Callable[[ScheduledRun], Any]


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    cron: Cron
    work: Work
    timeout: float


class Scheduling:
    """``scheduling = Scheduling()``, then ``@scheduling.task("Delete old carts", "0 3 * * *")`` above a function that gets a
    ``ScheduledRun``, and ``admin.extend(scheduling)``.

    The tasks run in a process of their own, ``super-admin schedule app:admin --work``, or in a thread of the application after
    ``scheduling.start()``. Each run is claimed in the database first, so several processes and servers don't run it twice.
    A run that was due while nothing ran is not made up for."""

    title = "Scheduling"
    description = "Scheduled tasks with their last and next runs."

    def __init__(self, *, timezone: str = "UTC", allow_run: bool = False) -> None:
        """``timezone`` is that of the schedules and the page. ``allow_run`` adds a button that runs a task now: anyone with the
        permission ``ext.scheduling`` can then run the tasks."""
        if timezone.upper() == "UTC":
            self.zone: dt.tzinfo = _UTC
        else:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            try:
                self.zone = ZoneInfo(timezone)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError(f"Super Admin: there is no time zone {timezone!r}. On Windows, install the package tzdata.") from error
        self.timezone, self.allow_run = timezone, allow_run
        self.tasks: dict[str, Task] = {}
        self._admin: Admin | None = None
        self._stop, self._loop = threading.Event(), None
        self._running: list[threading.Thread] = []

    def task(self, title: str, schedule: str, work: Work | None = None, *, timeout: float = 3600) -> Any:
        """Adds a task. Without ``work``, it decorates the function. Its last run is kept under the title. A task doesn't start
        while it still runs; after ``timeout`` seconds a run counts as lost, and the next one may start."""
        def add(work: Work) -> Work:
            key = sha256(title.lower().encode()).hexdigest()[:32]
            if not title.strip() or key in self.tasks:
                raise ValueError(f"Super Admin: each scheduled task needs a title of its own, not {title!r}.")
            if timeout <= 0:
                raise ValueError(f"Super Admin: the timeout of {title!r} must be more than 0 seconds.")
            self.tasks[key] = Task(key, title, Cron(schedule), work, timeout)
            return work

        return add if work is None else add(work)

    def register(self, admin: Admin) -> None:
        permission = ("Scheduling", "ext.scheduling", "/scheduling\r\n/scheduling/*")
        admin.tool(Tool("scheduling", "Scheduling", "icon-clock", self._open, permission))
        self._admin, admin.scheduling = admin, self

    # Runs

    @property
    def _source(self) -> Source:
        if self._admin is None:
            raise ValueError("Super Admin: call admin.extend(scheduling) first.")
        return self._admin.backend.system("settings")

    def _claim(self, task: Task, by: str | None, due: str = "") -> str | None:
        """Notes that a run starts, and returns the note. None when it runs already, or another process has this one."""
        source, key = self._source, f"scheduling.{task.key}"
        with _unrecorded():
            row = source.find("key", key)
            if row is None:
                try:
                    source.create({"key": key, "value": "{}"})
                except Invalid:
                    pass  # Another process was faster.
                row = source.find("key", key)
                assert row is not None
            last = _read(row["value"])
            if (last.get("running") and not _lost(last, task)) or (due and str(last.get("due") or "") >= due):
                return None
            note = json.dumps({"due": due or last.get("due") or "", "started": _iso(_now()), "by": by, "running": True})
            return note if source.swap(row["id"], "value", row["value"], note) else None

    def _work(self, task: Task, by: str | None, note: str, echo: Callable[[str], None] | None = None) -> Row:
        run, error, begun = ScheduledRun(task.title, by, echo), "", time.monotonic()
        try:
            if (result := task.work(run)) is not None:
                run.write(str(result))
        except (Exception, SystemExit):
            error = tail(traceback.format_exc().strip(), KEPT)
            _log.exception("The scheduled task %s failed.", task.title)
        done = {
            **_read(note), "running": False, "failed": bool(error), "ms": round((time.monotonic() - begun) * 1000), "error": error,
            "output": run.output,
        }
        try:
            row = self._source.find("key", f"scheduling.{task.key}")
            if not row or not self._source.swap(row["id"], "value", note, json.dumps(done, ensure_ascii=False)):
                _log.warning("The scheduled task %s took longer than its timeout, so its result isn't kept.", task.title)
        except Exception:
            _log.exception("The result of the scheduled task %s can't be kept.", task.title)
        return done

    def run(self, title: str, *, by: str | None = "a command", echo: Callable[[str], None] | None = None) -> Row:
        """Runs a task now and waits for it. The result has ``failed``, ``error``, ``output`` and ``ms``."""
        task = next((one for one in self.tasks.values() if one.title.lower() == title.lower()), None)
        if task is None:
            raise ValueError(f"There is no scheduled task {title!r}.")
        note = self._claim(task, by)
        if note is None:
            raise ValueError(f"{task.title} is running already.")
        return self._work(task, by, note, echo)

    def _spawn(self, task: Task, by: str | None, note: str) -> None:
        def work() -> None:
            try:
                self._work(task, by, note)
            finally:
                self._source_released()

        # Without the variables of the request, whose transaction and history the task has nothing to do with.
        thread = threading.Thread(target=Variables().run, args=(work,), name=f"super-admin {task.title}", daemon=True)
        self._running = [one for one in self._running if one.is_alive()] + [thread]
        thread.start()

    def _source_released(self) -> None:
        assert self._admin is not None
        self._admin.backend.release()

    def tick(self, minute: dt.datetime) -> None:
        """Starts the tasks that are due in this minute, each in a thread."""
        for task in self.tasks.values():
            try:
                if task.cron.matches(minute, self.zone) and (note := self._claim(task, None, _iso(minute))):
                    self._spawn(task, None, note)
            except Exception:
                _log.exception("The scheduled task %s couldn't start.", task.title)

    def work(self) -> None:
        """Starts the tasks when they are due, until ``stop()``."""
        minute = _now().replace(second=0, microsecond=0)
        while not self._stop.is_set():
            minute += dt.timedelta(minutes=1)
            while (wait := (minute - _now()).total_seconds()) > 0:
                if self._stop.wait(min(wait, 1)):  # Windows notices Ctrl+C only between the waits.
                    return
            # After a sleep of the computer the missed minutes are left out.
            minute = max(minute, _now().replace(second=0, microsecond=0))
            self.tick(minute)
            self._source_released()

    def start(self) -> None:
        """Runs the tasks in a thread of this process. Call it when the application starts, once ``admin.extend`` has run."""
        _ = self._source
        if self._loop is None or not self._loop.is_alive():
            self._stop.clear()
            self._loop = threading.Thread(target=Variables().run, args=(self.work,), name="super-admin scheduling", daemon=True)
            self._loop.start()

    def stop(self) -> None:
        """Starts no more tasks."""
        self._stop.set()

    def wait(self, timeout: float | None = None) -> None:
        """Waits for the tasks that run in threads of this process."""
        for thread in [*self._running]:
            thread.join(timeout)

    # The page

    def lines(self) -> list[str]:
        """For the command ``schedule``."""
        now = _now()
        return [f"{one.cron.expression:<16} {self._next(one, now)[0] or 'never':<17} {one.title}" for one in self.tasks.values()]

    def _next(self, task: Task, now: dt.datetime) -> tuple[str, str]:
        run = task.cron.next(now, self.zone)
        return (run.astimezone(self.zone).strftime("%Y-%m-%d %H:%M"), _until(run - now)) if run else ("", "")

    def _open(self, admin: Admin, ctx: Context, rest: list[str]) -> Response:
        method = ctx.request.method
        if rest == ["run"] and method == "POST" and self.allow_run:
            task = self.tasks.get(ctx.request.value("task"))
            if task is None:
                raise missing()
            assert ctx.user is not None
            if note := self._claim(task, ctx.user.username):
                self._spawn(task, ctx.user.username, note)
                ctx.session.notice = f"Started {task.title}. Reload the page for its result."
            else:
                ctx.session.problem = f"{task.title} is running already."
            ctx.dirty = True
            return Response.redirect(ctx.request.url("/scheduling"))
        if rest or method != "GET":
            raise missing()
        now = _now()
        rows = []
        for task in self.tasks.values():
            following, until = self._next(task, now)
            row = self._source.find("key", f"scheduling.{task.key}")
            rows.append({
                "key": task.key, "title": task.title, "expression": task.cron.expression, "words": task.cron.words(), "next": following,
                "until": until, "last": self._last(task, _read(row["value"]) if row else {}),
            })
        run = ctx.link("POST", "/scheduling/run") if self.allow_run else ""
        page = {"title": "Scheduling", "tasks": rows, "zone": self.timezone, "run": run}
        return admin.render(ctx, "scheduling.html", page, manual="scheduling")

    def _last(self, task: Task, last: Row) -> Row | None:
        started = _time(last.get("started"))
        if started is None:
            return None
        running, failed = bool(last.get("running")), bool(last.get("failed"))
        state = ("lost" if _lost(last, task) else "running") if running else "failed" if failed else "ok"
        return {
            "state": state, "started": started.astimezone(self.zone).strftime("%Y-%m-%d %H:%M:%S"), "by": last.get("by") or "the schedule",
            "took": "" if running else took(float(last.get("ms") or 0)), "error": last.get("error") or "",
            "output": last.get("output") or "",
        }


def _now() -> dt.datetime:
    return dt.datetime.now(_UTC)


def _iso(when: dt.datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(text: Any) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_UTC)
    except ValueError:
        return None


def _read(text: str | None) -> Row:
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _lost(last: Row, task: Task) -> bool:
    """Whether the run should have ended: its process was stopped."""
    started = _time(last.get("started"))
    return started is None or (_now() - started).total_seconds() > task.timeout


@contextmanager
def _unrecorded() -> Iterator[None]:
    token = recording.set(None)
    try:
        yield
    finally:
        recording.reset(token)


def _until(wait: dt.timedelta) -> str:
    minutes = int(wait.total_seconds() / 60 + 0.5)
    if minutes < 1:
        return "in less than a minute"
    number, unit = minutes, "minute"
    if minutes >= 60:
        number, unit = (int(minutes / 60 + 0.5), "hour") if minutes < 48 * 60 else (int(minutes / 1440 + 0.5), "day")
    return f"in {number} {unit}{'' if number == 1 else 's'}"
