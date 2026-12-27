"""A tree and pages of widgets, for both the SQLAlchemy and the Django panel of the tests."""

from markupsafe import Markup

from super_admin import Invalid, Tree
from super_admin import widgets as w


def add(admin, model, **options):
    def saving(values, row):
        if values["name"] == "Fixed" and not values["lit"]:
            raise Invalid({"lit": "This one stays lit."})

    def deleting(row):
        if row["name"] == "Nailed":
            raise Invalid("This shelf is nailed.")

    admin.resource(
        model, order="position", form=["name", "parent_id", "position", "lit"], saving=saving, deleting=deleting,
        tree=Tree(max_depth=3, switch="lit", branch=lambda row: row["name"] + " <shelf>"), **options,
    )

    @admin.page("stock/report", "Report", icon="icon-list")
    def report(visit):
        return [
            f"For <{visit.user.name}> in {visit.arg('month', 'any month')}",
            w.row(w.info_box("Shelves", 7, icon="icon-list", color="danger", url=visit.url("/shelves")), w.span(8, w.box("<Box>", "Text"))),
            w.table(["Name", "On"], [["<b>", True], [Markup("<u>line</u>"), None]]) if visit.may("GET", "/shelves") else None,
        ]
