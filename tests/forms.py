"""The forms that both the SQLAlchemy and the Django panel of the tests have."""

from super_admin import Divider, Embeds, Fieldset, HasMany, Html, Input, Row, Rows, Tab, When


def post_form(comment):
    return [
        "title", "slug", "body", "status", "price", "featured", "published_at", "category_id", "tags",
        HasMany(comment, "post_id", ["author", "approved"], name="comments"),
    ]


def event_form():
    return [
        Tab(
            "Main",
            Row("name", Input("place", kind="radio", options=[("online", "Online"), ("hall", "In a hall")], look="cards")),
            When("place", "online", Input("link", kind="url", required=True)),
            When("place", "hall", Input("seats", kind="slider", min=10, max=500, step=10)),
            Input("starts_on", end="ends_on", min="2026-01-01"),
        ),
        Tab(
            "Files", Input("cover", kind="image"), Input("guide", kind="file", accept=["pdf", "txt"], max_size=1000),
            Input("gallery", kind="images"),
        ),
        Tab(
            "More", Html("<b>Bold help</b>"), Divider("Lists"),
            Input("color", kind="color", check=lambda value: "Not black." if value == "#000000" else None),
            Input("words", kind="tags"), Input("days", kind="checkboxes", options=[(1, "Monday"), (2, "Tuesday")]),
            Fieldset(
                "Details", Input("extra", kind="keyvalue"),
                Embeds("address", ["city", Input("zip", required=True)]),
                Rows("steps", [Input("title", required=True), Input("minutes", kind="number"), Input("done", kind="checkbox")]),
                collapsed=True,
            ),
        ),
    ]
