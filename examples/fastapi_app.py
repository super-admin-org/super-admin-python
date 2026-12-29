"""python examples/fastapi_app.py, then http://127.0.0.1:8000/admin (admin / admin)"""

import datetime as dt
import logging
import os

import sqlalchemy as sa
import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from super_admin import (
    Action,
    Admin,
    Column,
    Config,
    Fieldset,
    Filter,
    HasMany,
    Helpers,
    Input,
    LocalStorage,
    LogFile,
    LogViewer,
    Many,
    One,
    Redirect,
    Row,
    Rows,
    Scheduling,
    Scope,
    Step,
    Tab,
    Tree,
    When,
    cells,
)
from super_admin import widgets as w
from super_admin.backends.sqlalchemy import SQLAlchemyBackend
from super_admin.source import Query
from super_admin.system import install

engine = sa.create_engine(os.environ.get("DEMO_DB", "sqlite:///demo.sqlite3"))


class Base(DeclarativeBase):
    pass


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50), unique=True)
    parent_id: Mapped[int | None] = mapped_column(sa.ForeignKey("categories.id"))
    position: Mapped[int] = mapped_column(default=0)
    shown: Mapped[bool] = mapped_column(default=True)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(100))
    category_id: Mapped[int] = mapped_column(sa.ForeignKey("categories.id"))
    price: Mapped[float] = mapped_column(sa.Numeric(8, 2))
    status: Mapped[str] = mapped_column(sa.Enum("draft", "live", name="product_status"), default="draft")
    in_stock: Mapped[bool] = mapped_column(default=True)
    description: Mapped[str | None] = mapped_column(sa.Text)
    photo: Mapped[str | None] = mapped_column(sa.String(200))
    gallery: Mapped[list | None] = mapped_column(sa.JSON)
    color: Mapped[str | None] = mapped_column(sa.String(20))
    labels: Mapped[list | None] = mapped_column(sa.JSON)
    sold_as: Mapped[str] = mapped_column(sa.String(10), default="item")
    download: Mapped[str | None] = mapped_column(sa.String(200))
    weight: Mapped[int | None]
    sale_from: Mapped[dt.date | None]
    sale_until: Mapped[dt.date | None]
    details: Mapped[dict | None] = mapped_column(sa.JSON)
    sizes: Mapped[list | None] = mapped_column(sa.JSON)
    position: Mapped[int] = mapped_column(default=0)
    category: Mapped[Category] = relationship()


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(sa.ForeignKey("products.id"))
    author: Mapped[str] = mapped_column(sa.String(50))
    stars: Mapped[int] = mapped_column(default=5)
    shown: Mapped[bool] = mapped_column(default=True)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(100))
    due_on: Mapped[dt.date | None]
    done: Mapped[bool] = mapped_column(default=False)
    admin_user_id: Mapped[int | None]
    """The admin it belongs to. The admins above that one see it too."""


secret = os.environ.get("ADMIN_SECRET", "only-for-this-example-change-it-in-yours")
admin = Admin(
    SQLAlchemyBackend(engine), secret=secret, title="Demo shop", storage=LocalStorage("demo_uploads"), manual_project="show",
)
admin.resource(Category, title="Categories", icon="icon-list", order="position", tree=Tree(max_depth=3, switch="shown"))


def update(rows: list[dict], values: dict) -> str:
    for row in rows:
        admin.resources["products"].source.update(row["id"], values)
    return f"Changed {len(rows)} products."


def size_table(sizes: list[dict] | None) -> object:
    return w.table(["Size", "Stock"], [[one["size"], one["stock"]] for one in sizes or []])


admin.resource(
    Product, title="Products", search=["name", "description"],
    list=[
        "id", Column("photo", hidden=True), Column("name", edit=True), Column("category_id", edit=True),
        Column("price", edit=True, total=True), Column("status", edit="radio"), Column("in_stock", edit=True),
        Column("labels", show=cells.badge({"new": "info", "sale": "danger"})), Column("sale_from", edit=True, hidden=True),
        Column("weight", show=cells.progress(max=5000), hidden=True),
    ],
    show=[
        "id", Column("photo", show=cells.image()), Column("name", show=cells.copy()), "category_id", "price",
        Column("status", show=cells.badge({"live": "success"})), "in_stock", Column("weight", show=cells.progress(max=5000)),
        Column("labels", show=cells.badge({"new": "info", "sale": "danger"})), "description",
        Column("sizes", show=cells.modal("Sizes", lambda row: size_table(row["sizes"]), "Show the sizes")),
    ],
    panels=[One("category_id", ["name", "shown"]), Many(Review, ["author", "stars", "shown"], key="product_id", sort="-id")],
    filters=[Filter("name", look="heading"), Filter("category_id", look="links"), Filter("price"), "status", "sale_from"],
    scopes=[Scope("Live", [("status", "=", "live")]), Scope("Sold out", [("in_stock", False)])],
    actions=[
        Action("publish", "Publish", lambda rows, _: update(rows, {"status": "live"}), kind="batch", confirm="Publish these products?"),
        Action(
            "reprice", "Change the price", update, icon="icon-calculator", detail=True,
            form=[Input("price", kind="number", required=True, min=0)],
        ),
    ],
    order="position", quick_create=["name", "category_id", "price"], batch_edit=True, hotkeys=True,
    form=[
        Tab(
            "Product",
            Row("name", "category_id"),
            Row(Input("price", prepend="$", min=0), Input("status", kind="radio", look="buttons"), Input("in_stock", kind="switch")),
            Input("sale_from", "On sale", end="sale_until"),
            Input("sold_as", kind="radio", look="cards", options=[("item", "A parcel"), ("file", "A download")]),
            When("sold_as", "item", Input("weight", kind="slider", min=0, max=5000, step=50, help="In grams")),
            When("sold_as", "file", Input("download", kind="file", accept=["pdf", "zip"], required=True)),
            "description",
        ),
        Tab("Pictures", Input("photo", kind="image"), Input("gallery", kind="images"), Input("color", kind="color")),
        Tab(
            "More",
            Input("labels", kind="tags", options=[("new", "New"), ("sale", "Sale")]),
            Fieldset("Details", Input("details", kind="keyvalue"), collapsed=True),
            Rows("sizes", [Input("size", required=True), Input("stock", kind="number"), Input("active", kind="checkbox")]),
        ),
        Tab("Reviews", HasMany(Review, "product_id", ["author", Input("stars", min=1, max=5), "shown"])),
    ],
)

admin.resource(
    Task, title="Tasks", icon="icon-check", owner="admin_user_id", list=["id", "title", "due_on", "done", "admin_user_id"],
    form=["title", "due_on", "done", Input("admin_user_id", "For")], filters=["admin_user_id"],
)


@admin.dashboard
def dashboard(visit):
    products = admin.resources["products"].source
    live, _ = products.list(Query(filters=(("status", "live"),), sort="price", descending=True, per_page=5))
    return [
        w.row(
            w.info_box("Products", products.count(), icon="icon-table", url=visit.url("/products")),
            w.info_box("Sold out", products.list(Query(filters=(("in_stock", False),)))[1], icon="icon-ban", color="danger"),
            w.info_box("Categories", admin.resources["categories"].source.count(), icon="icon-list", color="success"),
        ),
        w.row(
            w.span(8, w.box("Dearest products", w.table(["Name", "Price"], [[one["name"], one["price"]] for one in live]))),
            w.span(4, w.callout("Drag the categories to put them in order.", "Tip")),
        ),
    ]


@admin.page("stock", "Stock", icon="icon-chart-bar")
def stock(visit):
    products = admin.resources["products"].source

    def names(in_stock):
        rows, _ = products.list(Query(filters=(("in_stock", in_stock),), sort="name", per_page=10))
        return w.table(["Name", "Status"], [[row["name"], row["status"]] for row in rows])

    return w.tabs(w.tab("In stock", names(True)), w.tab("Sold out", names(False)), w.tab("All products", url=visit.url("/products")))


@admin.form(
    "prices", "Change all prices", [Input("percent", kind="number", required=True, min=-90, max=100, append="%")],
    icon="icon-calculator", description="Raises or lowers the price of every product.", submit="Change",
    confirm="Change the price of every product?",
)
def change_prices(visit, values):
    products = admin.resources["products"].source
    rows, _ = products.list(Query(per_page=1000))
    for row in rows:
        products.update(row["id"], {"price": round(float(row["price"]) * (100 + float(values["percent"])) / 100, 2)})
    return f"Changed {len(rows)} prices."


@admin.steps("arrivals", "New arrival", [
    Step("product", "Product", [Input("name", required=True), Input("price", kind="number", required=True, min=0, prepend="$")]),
    Step("stock", "Stock", [Input("in_stock", "In stock", kind="switch")], description="Can it be sold now?"),
], icon="icon-plus")
def add_arrival(visit, values):
    products = admin.resources["products"].source
    key = products.create({**values["product"], **values["stock"], "category_id": 1, "status": "draft", "sold_as": "item", "position": 0})
    return Redirect(visit.url(f"/products/{key}"), "Added.")


admin.manual(
    "stock", "Shows which products can be sold now.", "এখন কোন পণ্য বিক্রি করা যাবে তা দেখায়।",
    needs=[("products", "Only products that are there show here.", "শুধু যোগ করা পণ্য এখানে দেখা যায়।")],
    steps=[(
        ".glass-tab", "Choose a tab to see the products in stock or sold out.", "স্টকে থাকা বা শেষ হওয়া পণ্য দেখতে একটি ট্যাব বাছুন।",
    )],
)

app = FastAPI()

# Tools for developers. DEMO_SCAFFOLD is a package for the code that the scaffold writes.
helpers = Helpers(routes=lambda: app, scaffold=os.environ.get("DEMO_SCAFFOLD", ""), models="__main__:Base")
scheduling = Scheduling(allow_run=True)


@helpers.command("discount", "Shows the prices with a discount of so many percent")
def discount(run):
    percent = float(run.args[0]) if run.args else 10
    rows, _ = admin.resources["products"].source.list(Query(sort="id", per_page=5))
    for row in rows:
        run.write(f"{row['name']}: {float(row['price']) * (1 - percent / 100):.2f}")


@scheduling.task("Count what is sold out", "*/5 * * * *")
def count_sold_out(run):
    _, count = admin.resources["products"].source.list(Query(filters=(("in_stock", False),), per_page=1))
    run.write(f"{count} products are sold out.")


config = Config()  # config.get("site.title") reads a setting of the page Config.
admin.extend(helpers, LogViewer("demo_logs"), scheduling, config)
app.mount("/admin", admin.asgi())


@app.get("/")
def home() -> RedirectResponse:
    return RedirectResponse("/admin/")


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        if not session.scalar(sa.select(sa.func.count(Category.id))):
            shelves = [Category(name="Books", position=1), Category(name="Games", position=2)]
            session.add_all(shelves)
            session.flush()
            session.add(Category(name="Novels", position=3, parent_id=shelves[0].id))
            session.add_all(
                Product(
                    name=f"Product {n}", category=shelves[n % 2], price=n * 1.5, status="live" if n % 3 else "draft", position=n,
                    weight=n * 100, labels=["new"] if n % 5 == 0 else None, sizes=[{"size": "S", "stock": n}, {"size": "L", "stock": 2}],
                )
                for n in range(1, 46)
            )
            session.flush()
            session.add_all(
                Review(product_id=45, author=author, stars=stars) for author, stars in [("Lena", 5), ("Tom", 4), ("Mina", 5)]
            )
    install(admin, password="admin")  # In production, run `super-admin install app:admin` instead.
    logging.basicConfig(handlers=[LogFile("demo_logs")], level="INFO")
    scheduling.start()
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), log_config=None)
