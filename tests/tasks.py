"""A resource with everything a list can do, for both the SQLAlchemy and the Django panel of the tests."""

from markupsafe import Markup

from super_admin import Action, Column, Filter, Input, Invalid, Redirect, Scope

seen = []
"""What the hooks were called with."""


def add(admin, model, **options):
    def source():
        return admin.resources["tasks"].source

    def finish(rows, values):
        for row in rows:
            source().update(row["id"], {"done": True})
        return f"Finished {len(rows)}."

    def rename(rows, values):
        if values["title"] == "taken":
            raise Invalid({"title": "This title is taken."})
        source().update(rows[0]["id"], {"title": values["title"]})

    def half(rows, values):
        source().update(rows[0]["id"], {"title": "half done"})
        raise Invalid("The robot is out of order.")

    def saving(values, row):
        seen.append(("saving", dict(values), row and row["id"]))
        if values["points"] == 13:
            raise Invalid({"points": "Unlucky."})
        return {**values, "note": "By the hook"} if values["title"] == "auto" else values

    return admin.resource(
        model,
        list=[
            "id",
            Column("title", edit=True, help="What to do"),
            Column("status", edit=True),
            Column("points", edit=True, total=True),
            Column("hours", total=True),
            Column("flags", label="Flags", edit=["done", "urgent"]),
            Column("position", edit="order"),
            Column("category_id", edit="radio"),
            Column("tags", edit=True),
            Column("due", edit=True, hidden=True),
            Column("note", edit=True, hidden=True),
            Column("size", display=lambda row: Markup("<i>{}</i><br>big").format(row["title"]) if row["points"] > 50 else None),
        ],
        form=["title", "note", "status", "points", "hours", "done", "urgent", "due", "made_at", "position", "category_id", "tags"],
        search=["title", "note"],
        filters=[
            Filter("title", look="heading"), Filter("title", "compare", key="name", label="Name"), "points",
            Filter("points", "compare", key="score"), Filter("hours", "min", help="At least"), Filter("hours", "max", key="most"),
            Filter("status", "in"), Filter("status", look="links", key="state"), Filter("status", "not_in", key="not"),
            Filter("category_id", "not_equal"), "made_at", Filter("made_at", "month", key="month"), Filter("due", "year"),
            Filter("due", "day", key="day"), "done",
            Filter("sort", label="At least", where=lambda text: [("points", ">=", int(text))]),
        ],
        scopes=[Scope("Open ones", [("done", False)]), Scope("Big!", lambda: [("points", ">", 50)])],
        actions=[
            Action("finish", "Finish", finish, kind="batch", confirm="Really?"),
            Action("rename", "Rename", rename, form=[Input("title", required=True), Input("password", kind="password")], detail=True),
            Action("half", "Half", half, danger=True),
            Action("away", "Go away", lambda rows, values: Redirect("/elsewhere", "Bye."), kind="grid"),
        ],
        order="position",
        quick_create=["title", "points"],
        batch_edit=True,
        header=lambda rows: f"<{len(rows)}> here",
        footer=lambda rows: Markup("<b>Foot</b>"),
        fix_header=True,
        fix_columns=(1, 1),
        double_click=True,
        hotkeys=True,
        saving=saving,
        saved=lambda pk, values: seen.append(("saved", dict(values), pk)),
        **options,
    )
