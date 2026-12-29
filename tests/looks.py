"""Ready-made looks, related rows and form pages, for both the SQLAlchemy and the Django panel of the tests."""

from super_admin import Column, Embeds, Input, Invalid, Many, One, Redirect, Step, When, cells
from super_admin import widgets as w


def add(admin, models):
    admin.resource(
        models.Task, slug="looks", title="Looks",
        list=[
            "id", Column("title", show=[cells.limit(10), cells.copy()]),
            Column("status", show=cells.badge({"open": "success", "busy": "warning"})),
            Column("points", show=cells.progress(max=50)), Column("hours", show=[cells.prefix("~"), cells.suffix(" h")]),
            Column("note", show=cells.secret()), Column("due", show=cells.date("%d/%m/%Y")), Column("tags", show=cells.badge()),
            Column("done", show=cells.using({True: "Finished", False: "To do"})),
            Column("more", display=lambda row: "", show=cells.expand(lambda row: f"More <of> {row['title']}", "Open")),
            Column("card", display=lambda row: row["title"], show=cells.modal("The card", lambda row: w.box("Box", row["title"]))),
            Column("code", display=lambda row: f"task-{row['id']}", show=cells.qrcode()),
            Column("site", display=lambda row: "Site", show=cells.link(lambda row: row["note"])),
        ],
        exports=True,
    )
    admin.resource(
        models.Event, slug="gallery", title="Gallery", read_only=True,
        list=[
            "id", Column("cover", show=cells.image()), Column("guide", show=cells.download()), Column("gallery", show=cells.carousel()),
            Column("words", show=cells.table()), Column("extra", show=cells.table()), Column("address", show=cells.json()),
            Column("seats", show=cells.size()),
        ],
    )
    admin.resource(
        models.Post, slug="stories", title="Stories",
        panels=[
            One("category_id", ["name"], title="Its category"), Many(models.Comment, ["author", "approved"], key="post_id", per_page=2),
            Many("tags", ["name"], sort="name"), lambda row: w.alert(f"About <{row['title']}>") if row["featured"] else None,
        ],
    )
    admin.sent = []

    def import_(visit, values):
        if values["url"].endswith("/bad"):
            raise Invalid({"url": "Nothing is there."})
        if values["url"].endswith("/worse"):
            raise Invalid("The import failed.")
        admin.sent.append(values)
        return f"Imported {values['url']}."

    admin.form(
        "tools/import", "Import",
        [
            Input("url", kind="url", required=True), Input("mode", kind="radio", options=[("all", "All"), ("new", "New")]),
            When("mode", "new", Input("since", kind="date", end="until")), Embeds("extra", [Input("key")]), Input("pin", kind="password"),
        ],
        import_, fill=lambda visit: {"mode": "all", "extra": {"key": visit.user.username}}, confirm="Start the import?",
    )

    @admin.steps("signup", "Sign up", [
        Step("company", "Company", [Input("name", required=True), Input("tags", kind="tags")], description="Who are you?"),
        Step("person", "Person", [Input("email", kind="email", required=True), Input("pin", kind="password")]),
        Step("plan", "Plan", [Input("size", kind="select", options=[(1, "Small"), (2, "Large")], required=True)]),
    ])
    def signup(visit, values):
        if values["company"]["name"] == "Taken":
            raise Invalid({"company.name": "This name is taken."})
        admin.sent.append(values)
        return Redirect(visit.url("/looks"), "Welcome.")
