"""Two resources whose rows have an owner, for both the SQLAlchemy and the Django panel of the tests."""

from super_admin import Action, Input, Invalid, Tree


def add(admin, model, silent):
    def rename(rows, values):
        for row in rows:
            admin.resources["notes"].source.update(row["id"], {"title": values["title"]})
            admin.backend.source(silent).create({"name": "By the action"})

    def saved(pk, values):
        if values.get("title") == "fails late":
            raise Invalid("Too late.")

    admin.resource(
        model, slug="notes", title="Notes", owner="admin_user_id", list=["id", "title", "price", "admin_user_id"],
        form=["title", Input("api_token", kind="password", required=False), "price", "made_at", Input("extra", kind="keyvalue"), "admin_user_id"],
        filters=["admin_user_id"], search=["title"], saved=saved,
        actions=[Action("rename", "Rename", rename, kind="batch", form=[Input("title", required=True)])],
        locked=lambda row: "This one is finished." if row["title"] == "finished" else None,
    )
    admin.resource(
        model, slug="outline", title="Outline", owner="admin_user_id", order="position", tree=Tree(title="title"),
        form=["title", "parent_id", "position"],
    )
