"""The extensions of the test panels."""

import sys
import tempfile
from pathlib import Path

from super_admin import Config, Helpers, LogViewer, Scheduling

CONFIG = Config()
LOGS = Path(tempfile.mkdtemp())
CODE = Path(tempfile.mkdtemp())
sys.path.insert(0, str(CODE))


def greet(run):
    run.write(f"Hello {' '.join(run.args)}")
    return "Bye"


def break_down(run):
    run.write("Before")
    raise RuntimeError("It broke")


def add(admin, models, routes=None):
    helpers = Helpers(routes=routes, scaffold="written", models=models, timeout=20)
    helpers.command("greet", "says hello", greet)
    helpers.command("break", "always fails", break_down)
    logs = LogViewer(LOGS).suggest("the kettle is dry", "Dry kettle", "Nobody filled the kettle.", ["Fill it."], ["fill --kettle"])
    scheduling = Scheduling(timezone="Asia/Dhaka", allow_run=True)

    @scheduling.task("Count the posts", "0 3 * * *")
    def count(run):
        run.write("Counting <b>posts</b>")
        return 3

    @scheduling.task("Fail at noon", "0 12 * * 1-5")
    def fail(run):
        raise RuntimeError("No noon today")

    admin.extend(helpers, logs, scheduling, CONFIG)
