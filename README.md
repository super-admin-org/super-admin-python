# Super Admin for Python

An admin panel for Django, FastAPI, Flask and every other WSGI or ASGI framework: lists, forms and detail pages for your models, with its own login, users, roles, permissions, menu, operation log and change history.

It is the Python edition of [Super Admin](https://super-admin.org/). Its API may change until 1.0. It needs Python 3.10 or newer.

**[Documentation](https://super-admin.org/python/)** · [বাংলা ডকুমেন্টেশন](https://super-admin.org/bn/python/) · [User manual](https://super-admin.org/python/manual/) · [Changelog](CHANGELOG.md)

## Django

```bash
pip install "super-admin-python[django]"
```

```python
# settings.py
INSTALLED_APPS = [..., "super_admin.contrib.django"]
SUPER_ADMIN = "myproject.panel:admin"

# myproject/panel.py
from shop.models import Product
from super_admin.contrib.django import panel

admin = panel(title="My shop")
admin.resource(Product, list=["id", "name", "category_id", "price"], search=["name"], filters=["category_id"])

# myproject/urls.py
from django.urls import include, path
from myproject.panel import admin
from super_admin.contrib.django import urls

urlpatterns = [path("panel/", include(urls(admin)))]
```

```bash
python manage.py super_admin install
```

It lives beside `django.contrib.admin`: give each its own path. Its accounts are its own too, not those of `django.contrib.auth`. Forms run the model's validators (`full_clean`).

## FastAPI, Flask and others, with SQLAlchemy 2

```bash
pip install "super-admin-python[sqlalchemy]"
```

```python
# app.py
from super_admin import Admin
from super_admin.backends.sqlalchemy import SQLAlchemyBackend

admin = Admin(SQLAlchemyBackend(engine), secret=os.environ["ADMIN_SECRET"], title="My shop")
admin.resource(Product, list=["id", "name", "category_id", "price"], search=["name"], filters=["category_id"])
```

`ADMIN_SECRET` is a random text of at least 32 characters that stays the same. `engine` is a normal engine, not an async one; an async application gives the panel an engine of its own.

| Framework | Code |
|---|---|
| FastAPI, Starlette | `app.mount("/admin", admin.asgi())` |
| Flask | `app.wsgi_app = mount_wsgi(app.wsgi_app, admin, "/admin")` |
| Other WSGI: Pyramid, Bottle, Falcon | `application = mount_wsgi(application, admin, "/admin")` |
| Other ASGI: Litestar, Quart | Mount `admin.asgi()` the way the framework mounts ASGI applications |

`mount_wsgi` comes from `super_admin.adapters`.

```bash
super-admin install app:admin
```

## Install

`install` creates the panel's tables (`admin_*`), the menu and the user `admin`, and prints its password. Set `SUPER_ADMIN_PASSWORD` to choose the password. Run it again after you add a resource, to put it in the menu. The other commands are:

| Command | Does |
|---|---|
| `menu` | Adds a menu item for each page that has none |
| `create-user`, `reset-password`, `reset-two-factor` | Care for one account |
| `permissions [--resources products,orders]` | Adds permissions to list, view, create, edit and delete, such as `products.edit`, for each resource, and one for each page |
| `template [name] [--reset]` | Lists the [templates](#templates), or switches to one |
| `hierarchy`, `history` | See [User hierarchy](#user-hierarchy) and [Change history](#change-history) |
| `redact-log [--dry-run]` | Masks secrets in old entries of the operation log, such as after you add a word to `sensitive` |
| `export-seed seed.json [--users]`, `import-seed seed.json [--force]` | Copy the menu, roles and permissions to another database. See below |
| [`schedule`](#scheduling), [`make`](#generator) | See there |

`import-seed` replaces the menu. It adds the roles and permissions of the file, and updates those with the same slug. `--users` adds the accounts with the hashes of their passwords, so keep that file private. The Python and the Node edition read each other's files.

To upgrade from 0.1, run `install` again, or in Django `migrate` and `super_admin menu`.

Behind a proxy that ends HTTPS, pass `secure_cookie=True`, and let your server trust the proxy, so that the login limit sees each visitor's address.

## Options of a resource

| Option | Meaning |
|---|---|
| `slug`, `title`, `icon` | The path of its pages, its name, and its menu icon |
| `list`, `show`, `form` | The fields of each page: a name, a `Column(name, label, display)` for `list` and `show`: see [Lists](#lists), or an `Input` for `form`: see [Forms](#forms) |
| `search`, `filters`, `sort`, `per_page` | The text fields to search, the [filters](#filters-and-scopes), the first order (`"-id"` is descending), and the page size |
| `read_only`, `can_create` | Takes the forms away |
| `panels` | What stands below the detail page. See [Related rows](#related-rows) |
| `saving(values, row)`, `saved(id, values)`, `deleting(row)`, `deleted(row)` | Run in the transaction. `saving` may return other values. Each may raise `Invalid({"field": "message"})` |
| `owner`, `locked`, `history` | See [User hierarchy](#user-hierarchy) and [Change history](#change-history) |

A foreign key goes by its column, such as `category_id`; a many-to-many field by its name. `display` gets the row. Its text is escaped; return `markupsafe.Markup` for HTML.

Fields named like a secret (`password`, `token`, `api_key` and so on) are left out unless you name them.

## Lists

```python
from super_admin import Action, Column, Filter, Input, Scope


def reprice(rows, values):
    Product.objects.filter(pk__in=[row["id"] for row in rows]).update(price=values["price"])
    return f"Changed {len(rows)} products."


admin.resource(
    Product,
    list=["id", Column("name", edit=True), Column("price", edit=True, total=True), Column("flags", edit=["featured", "in_stock"])],
    filters=["price", Filter("status", look="links"), Filter("name", "compare", look="heading"), Filter("created_at", "month")],
    scopes=[Scope("Live", [("status", "=", "live")])],
    actions=[
        Action("reprice", "Change the price", reprice, kind="batch", form=[Input("price", kind="number", required=True, min=0)]),
    ],
    order="position",
    quick_create=["name", "price"],
)
```

| Option | Meaning |
|---|---|
| `Column(edit=)` | Changes the value in the list: `True`, or `text`, `textarea`, `switch`, `select`, `radio`, `checkboxes` or `order` (arrows). A list of boolean fields shows a switch for each. The input of the form checks the value, so the form must have the field, outside of `When` |
| `Column(total=, hidden=, help=)` | The sum of all rows below the list; a column that shows after it is chosen in the columns menu; a hint in the heading |
| `order` | A whole number field that keeps the order of the rows. The admin drags them. A new row goes last |
| `quick_create` | Fields of the form for new rows above the list. Every required field must be among them |
| `batch_edit` | Opens the forms of the selected rows one after another |
| `exports`, `export_limit` | CSV and Excel files of all rows, the page or the selected rows, with the list's filters. On by default, for at most 100,000 rows |
| `header`, `footer` | Functions that get the rows of the page and return what stands above and below them |
| `fix_header`, `fix_columns=(1, 1)`, `double_click`, `hotkeys` | A heading and columns that stay in view; a double click opens the row; the keys s, f, c, r and the arrows |

A change in the list runs `saving` and `saved` with the values of the whole row, and writes only what changed.

### Looks

`show` gives a column one of the ready-made looks, or several, one after another:

```python
from super_admin import Column, cells

admin.resource(Order, list=[
    Column("status", show=cells.badge({"paid": "success", "late": "danger"})),
    Column("progress", show=cells.progress(max=100)),
    Column("note", show=[cells.limit(40), cells.copy()]),
    Column("customer_id", "Customer", show=cells.modal("Customer", lambda row: customer_card(row["customer_id"]))),
])
```

| Look | Shows |
|---|---|
| `badge(colors)` | A badge, or one for each value of a list. The colors are primary, success, info, warning, danger and default |
| `progress(max=100)` | A bar |
| `copy(text)`, `qrcode()` | A button beside the value that copies it, or shows it as a QR code |
| `secret()` | Dots, until the admin clicks them. The value is in the page all the same |
| `expand(content, label)`, `modal(title, content, label)` | A button that opens what `content(row)` returns, below the value or in a dialog: a widget, a list, text or HTML |
| `link(url, new_tab=False)` | A link to what `url(row)` returns |
| `limit(characters)`, `prefix(text)`, `suffix(text)`, `date(pattern)`, `size()`, `using({value: text})` | Other text: cut off, with something before or after it, a date as `strftime` writes it, bytes as MB, or a name for each value |
| `image()`, `carousel()`, `download()` | Uploads or URLs |
| `json()`, `table()` | A JSON value |

They work with `display` and `edit`, and on the detail page. Exports have the text without the look. A look of your own is a function that gets a `cells.Shown` and changes its `text` or `html`.

### Filters and scopes

A field name is the filter that suits its type: a choice, a text to contain, or a range. `Filter(name, kind)` chooses another: `equal`, `not_equal`, `in`, `not_in`, `contains`, `starts`, `ends`, `min`, `max`, `between`, `day`, `month`, `year`, or `compare`, where the admin chooses how to compare. `look="heading"` puts it in the heading of the column and `look="links"` shows the options above the list. Give a second filter of the same field a `key`. `where` gets the value and returns conditions of its own.

A condition is `(field, operator, value)`, with `=`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not in`, `contains`, `starts` or `ends`. A `Scope` is a tab with such conditions, or with a function that returns them.

### Actions

`run(rows, values)` gets the rows and the values of the action's form, in a transaction. It returns a message or `Redirect(url)`, and raises `Invalid` to refuse, which undoes its changes. `kind` is `row` (a button in each row, and on the detail page with `detail=True`), `batch` (for the selected rows, at most 1000) or `grid` (above the list, without rows).

Permissions go by method and path below the panel's address:

| Path | Allows |
|---|---|
| `POST /products/actions/reprice` | One action |
| `PUT /products/*` | Changing rows, in the form or the list |
| `PUT /products` | Dragging rows |
| `DELETE /products` | Deleting the selected rows |
| `GET /products` | The list, and its exports |

## Related rows

```python
from super_admin import Many, One

admin.resource(Post, panels=[
    One("category_id", ["name"]),
    Many(Comment, ["author", "body"], key="post_id", sort="-id", per_page=10),
    Many("tags", ["name"]),
    lambda row: w.alert("This post is hidden.") if row["hidden"] else None,
])
```

These stand below the detail page: the row that a foreign key points at, tables of the rows that point here through `key` or of a many-to-many field, and widgets of your own. A table has its own order and pages. When the other model is a resource too, its rows link to their pages, and an `owner` limits which rows show. Otherwise, everyone who may open the page sees them.

## Trees

```python
from super_admin import Tree

admin.resource(Category, order="position", tree=Tree(max_depth=3))
```

`tree` shows the rows as a tree in place of the list, for a model whose rows stand below each other. The admin drags a row to another place, or below another row, and saves the order. Deleting a row deletes those below it too, with the `deleting` and `deleted` hooks. The options of the list don't apply. The panel's own menu page is such a tree.

| Option | Meaning |
|---|---|
| `order` of the resource | Required: the whole number field that keeps the order |
| `parent` | The field with the ID of the row above, `parent_id` by default: a nullable one, or a whole number that is 0 at the top |
| `title` | The field that names a row. Default: `title` or `name` |
| `branch(row)` | What the tree shows for a row, in place of its title |
| `max_depth` | The most levels |
| `switch` | A boolean field of the form, which gets a switch in each row |
| `form` | Shows the form for a new row beside the tree |

In the form, the parent field is a select without the row itself and those below it. Saving the order needs the permission `PUT /categories`, and a switch needs `PUT /categories/*`. Saving the order writes the changed numbers and parents without `saving` and `saved`. A tree shows at most 5000 rows.

## Pages and widgets

```python
from super_admin import widgets as w


@admin.dashboard
def dashboard(visit):
    return w.row(
        w.info_box("Orders", Order.objects.count(), icon="icon-list", url=visit.url("/orders")),
        w.span(8, w.box("News", ["Two new suppliers.", w.table(["Name", "City"], [["Ada", "Paris"]])])),
    )


@admin.page("reports/sales", "Sales", icon="icon-chart-bar")
def sales(visit):
    return Markup(render_template("sales.html", month=visit.arg("month")))
```

`admin.dashboard` replaces the dashboard, `admin.page(slug, title)` adds a page, and `admin.navbar(left=..., right=...)` puts widgets in the top bar. Their functions get a `Visit`, with `user`, `query`, `arg(name)`, `url(path)` and `may(method, path)`, and return a widget, a list, text, or HTML as `markupsafe.Markup`. Text is escaped. A page needs the permission `GET /reports/sales`; run `menu` or `install` to put it in the menu. Pages only answer to GET.

| Widget | Shows |
|---|---|
| `row(...)`, `span(width, content)`, `stack(...)` | Widgets beside each other, where a span takes 1 to 12 twelfths, or below each other |
| `box(title, content, footer)` | A card. `collapsible=True` folds it by its title |
| `info_box(title, number)` | One number, with `icon`, `color`, `url` and `link` |
| `table(headers, rows)` | A table |
| `tabs(tab(title, content), ...)`, `collapse(tab(...), ...)` | One part at a time |
| `alert(text, title)`, `callout(text, title)` | A message, with the `style` info, success, warning or danger |
| `carousel([(url, caption), ...])` | Pictures, one at a time |

Widgets work in `display`, `header`, `footer` and `branch` too.

### Form pages

```python
from super_admin import Input, Redirect, Step


@admin.form("tools/import", "Import prices", [Input("file", kind="file", accept=["csv"], required=True)], submit="Import")
def import_prices(visit, values):
    return f"Imported {read_prices(values['file'].data)} prices."


@admin.steps("signup", "New customer", [
    Step("company", "Company", [Input("name", required=True)]),
    Step("person", "Contact", [Input("email", kind="email", required=True)]),
])
def signup(visit, values):
    customer = create_customer(values["company"]["name"], values["person"]["email"])
    return Redirect(visit.url(f"/customers/{customer.id}"), "Created.")
```

The items are those of a [form](#forms), without `HasMany`. The function runs in a transaction, returns a message or a `Redirect`, and raises `Invalid({"file": "message"})` to refuse; in steps, the name is `company.name`. `fill(visit)` returns the first values, and `confirm` is a question to answer first. A form in steps has no uploads. It stores nothing until the last step: the page carries the values, encrypted, for at most a day. Opening a page needs the permission `GET /tools/import`, and sending it `POST /tools/import`.

## Forms

```python
from super_admin import Fieldset, HasMany, Input, Row, Rows, Tab, When

admin.resource(Product, form=[
    Tab(
        "Product",
        Row("name", "category_id"),
        Input("price", prepend="$", min=0),
        Input("sale_from", "On sale", end="sale_until"),
        Input("sold_as", kind="radio", options=[("item", "A parcel"), ("file", "A download")]),
        When("sold_as", "file", Input("download", kind="file", accept=["pdf", "zip"], required=True)),
    ),
    Tab("Pictures", Input("photo", kind="image"), Input("gallery", kind="images")),
    Tab("Reviews", HasMany(Review, "product_id", ["author", "stars"])),
])
```

| Part | Meaning |
|---|---|
| `Tab(label, ...)`, `Row(...)`, `Fieldset(label, ..., collapsed=False)` | Tabs, fields beside each other, and fields that fold away. They can hold each other |
| `When(name, value, ...)` | Fields for one value of another field. While hidden, they are neither checked nor saved |
| `HasMany(Model, foreign_key, [...])` | A table with the rows of another model that belong to this one, saved together with it. `name=` sets its name in `saving` |
| `Embeds(name, [...])`, `Rows(name, [...])` | The keys of a JSON object, and a JSON list of objects |
| `Divider(label)`, `Html(html)` | A line, and HTML that isn't escaped |

### Inputs

The field's type chooses the input. `kind` replaces it:

| Kinds | For |
|---|---|
| `text`, `textarea`, `password`, `email`, `url`, `ip`, `phone`, `color`, `icon`, `hidden` | Text |
| `number`, `slider`, `year` | Numbers, with `min`, `max` and `step` |
| `date`, `datetime-local`, `time`, `month` | Dates and times |
| `checkbox`, `switch` | Yes or no |
| `select`, `radio`, `timezone` | One of the `options`; `look` shows a radio as `buttons` or `cards` |
| `multiselect`, `checkboxes`, `listbox` | Several: a many-to-many field, or a JSON list with `options` |
| `tags`, `list`, `keyvalue` | A JSON list of texts, or a JSON object |
| `file`, `image` | One upload. The field holds its path |
| `files`, `images` | Several uploads, in a JSON list |
| `display` | Shows the value without an input |

More options of an `Input`: `help`, `required`, `placeholder`, `prepend`, `append`, `end` (a second field, which makes a range), and `check`, a function that gets the value and returns a message when it is wrong.

### Uploads

In Django they go to the default storage, below `upload_to`, for `FileField` and `ImageField`. Elsewhere, give the panel a storage:

```python
from super_admin import Admin, LocalStorage

admin = Admin(backend, secret=..., storage=LocalStorage("uploads"))
```

Without a public address (`MEDIA_URL`, or `LocalStorage(folder, url="https://...")`), the panel sends the files itself, to signed-in admins only. Every admin who has a file's address can open it, whatever their permissions. For S3 and the like, write a `Storage` with `save`, `read`, `delete` and `url`.

Files get random names. A picture must be a real JPEG, PNG, GIF, BMP or WebP. Types that a browser could run, such as HTML and SVG, are refused unless `accept` names them. `accept` limits the types and `max_size` the bytes of one file; `Admin(max_body=...)` limits the whole request, 20 MB by default. A replaced or removed file is deleted, and so are the files of a deleted row: see [Change history](#change-history).

### Pictures of users

With a storage, the page Users and User setting have a field for a picture, which shows in the top bar.

## Panel settings

These options of `Admin` are defaults. An admin with the permission for `/auth/panel` changes them on the page Panel settings, and those choices are kept in the table `admin_settings`. The page can also hide the manuals of single pages.

| Option | Default | Meaning |
|---|---|---|
| `title` | `Super Admin` | The panel's name |
| `two_factor` | `optional` | `off`, `optional` or `required` |
| `operation_log` | `changes` | The requests the operation log keeps: `all`, `changes` or `off` |
| `manual` | `show` | `show` or `hide` every user manual |
| `manual_language` | `english` | `english`, `bangla` or `both` |
| `manual_super_admin` | `show` | `show` or `hide` the manuals of the panel's own pages |
| `manual_project` | `hide` | `show` or `hide` the manuals of your resources and pages |
| `template` | `tailwind-light` | The look of the panel. An admin changes it on the page Templates |

## Two-factor login

Each admin turns it on under their name in the top bar: scan the QR code with an authenticator app, type a code, and save the eight recovery codes. The login then asks for a code after the password. With `two_factor="required"`, or that choice in the Panel settings, nobody can use the panel before they set it up.

Someone who lost the phone and the recovery codes needs another admin, who presses Reset two-factor in the list of users, or the command `super-admin reset-two-factor app:admin <username>`.

The secrets are encrypted with a key made from `ADMIN_SECRET`. When that changes, everyone has to log in again, and accounts with two-factor login can't confirm a code until it is reset for them. `two_factor_issuer` is the panel's name in the authenticator app, by default its title. Wrong codes and logins are counted in each process.

## User hierarchy

The users stand in a tree: each has a parent, and a new one stands below the user who creates it. What a user has flows up to those above, never down:

- **Permissions**: a parent also has the permissions of the users below. The Administrator role never flows up.
- **Rows**: a parent also reaches the rows of the users below, in a resource with an `owner`.
- **Users page**: users who aren't administrators see only themselves and the users below them.

A role has a level. Nobody changes a user above their own level or a role at or above it, and nobody gives a role or permission that they may not give. Administrators have no such limits. When a user is deleted, those below move one level up.

Administrators switch each part on or off in the Hierarchy settings above the list of users, and in the form of a single user. The options `hierarchy`, `inherit_permissions`, `inherit_rows` and `limit_users` of `Admin` are the defaults, all `True`. The command `hierarchy` shows the switches, and `--enable off` and the like change them.

### Rows with an owner

```python
admin.resource(Order, owner="admin_user_id")
```

`owner` is a whole number field with the ID of an admin. A new row belongs to the admin who creates it. The list, search, totals, exports, forms, actions and deletes then reach only the admin's own rows and those of the users below. Administrators reach every row. Put the field in the form to let admins give a row to someone they reach. In your own pages, `visit.source("orders")` gives the same rows.

`locked` is a function that gets a row and returns why nobody may change or delete it, or nothing.

## Change history

The page Change history shows the old and new values of what admins changed in the panel: rows, their files, links and rows of other tables, users, roles, permissions, the menu and the settings. Only administrators open it. They can put back one change, or everything that one request changed. When a value changed again later, the page shows it and asks first. A rollback is a change too, so it can be undone.

Passwords, tokens and other secrets are never stored, so a rollback can't put them back. A deleted user comes back with a random password. `sensitive=["iban"]` names more words that make a field secret, here and in the operation log.

Deleted uploads move to the folder `admin-trash` of the storage. When its files have a public address, they are really deleted, unless you pass a private storage as `trash`.

Not in the history: what your code changes without the panel's sources, and rows that the database deletes itself, such as with `ON DELETE CASCADE`. In an action, write through a source to keep the change: `admin.resources["products"].source.update(id, {...})`. For a model without a resource, call `admin.track(Model)` and use `admin.backend.source(Model)`.

`history=False` of a resource leaves it out, and of `Admin` switches the history off. It is kept forever, unless you run the command `history --prune 365`, which deletes what is older than that many days, with its files in the trash.

## User manual

Under each page stands a box that explains it: what the page is for, which pages to fill in first, and its steps, which a button marks on the page itself. The panel's own pages have a manual in English and Bangla. Your resources get a general one when `manual_project` is `show`; write your own for a page like this:

```python
admin.manual(
    "products",
    "The products of the shop.",
    "দোকানের পণ্য।",
    needs=[("categories", "Every product belongs to a category.", "প্রতিটি পণ্য একটি ক্যাটাগরিতে থাকে।")],
    steps=[("[data-grid-create]", "Press New to add a product.", "পণ্য যোগ করতে New চাপুন।")],
)
```

The page is its path, such as `products`. A resource also has `products/form` and `products/show`, and the first page is `dashboard`. A step's target is a CSS selector, or an empty text. `docs` links to a longer manual, and `title` names it in the Panel settings.

## Templates

An admin chooses the look of the whole panel on the page Templates: Tailwind Light or Bootstrap Classic. Add your own with `admin.template("dark-blue", "looks/dark-blue")`. Its folder has a `template.json`, and may have an `assets` folder and views with the names of the panel's own, such as `login.html`, which replace them:

```json
{
  "label": "Dark blue",
  "description": "Our colors.",
  "extends": "bootstrap-classic",
  "css": ["dark-blue.css"],
  "js": [],
  "swatches": { "sidebar": "#0b2545", "header": "#ffffff", "background": "#eef4ed", "primary": "#134074" }
}
```

Everything is optional. `css` and `js` are files of the folder `assets`, or URLs. `extends` starts from another template, which must be added first. The views use Jinja2, and may change between versions until 1.0.

## Helpers

```python
from super_admin import Helpers

helpers = Helpers(routes=lambda: app, scaffold="shop.resources", models="shop.db:Base")


@helpers.command("import-prices", "Reads the prices of the supplier")
def import_prices(run):
    run.write(f"Reading {run.args[0]}")


admin.extend(helpers)
```

Tools for developers, in the menu item Helpers. Run `menu` or `install` after you add an extension, for its menu items and permissions.

**Whoever has the permission `ext.helpers` runs any SQL and any command, and so can do everything in the panel and its database.** Give it only to developers, and think twice before you install the helpers in production.

| Page | Shows |
|---|---|
| Database terminal | The result of an SQL statement, at most 1000 rows. `databases={"archive": engine}` adds SQLAlchemy engines; those of Django are there already. What it changes isn't in the change history |
| Commands | The panel's commands, yours, and those of `manage.py` in Django. They can't ask questions |
| Routes | The routes of the application. Django needs no `routes`; elsewhere it returns your FastAPI or Flask application, or a list of `Route` |
| Scaffold | Writes resources, and new models with them. Only with `scaffold`, the package that the files go to |

`timeout` is the most seconds that a statement or a command of `manage.py` may take, 60 by default. Commands of your own run in the panel's process without a limit.

### Generator

The page Scaffold and the command `make` write the resource of a model, as a start that you change:

```bash
super-admin make app:admin shop.models:Product --package shop.resources   # manage.py super_admin make shop.Product --package shop.resources
```

`--preview` shows the code and writes nothing, and `--replace` replaces a file that exists. Load the package once, below your `Admin`:

```python
admin.load("shop.resources")
```

With `models`, the page writes new models too: the declarative base such as `shop.db:Base` with SQLAlchemy, or the label of an app with Django. Make the migration yourself. The scaffold writes code into the project, so set `scaffold` only on a developer's computer.

## Log viewer

```python
import logging

from super_admin import LogFile, LogViewer

logging.basicConfig(handlers=[LogFile("logs")], level="INFO")
admin.extend(LogViewer("logs"))
```

The page Log viewer shows the files of a folder whose names end in `.log`, or in the ending of a rotation such as `.log.1`: their entries, by level or with a text, and a summary of the errors, with their cause and how to solve them. It reads the formats of Python's `logging`, uvicorn, gunicorn, pino, winston and JSON lines. Files can be downloaded, emptied and deleted. Secrets such as `password=...` are hidden on the page, but not in a download.

`LogFile(folder, name="app", keep=14)` writes a file a day and keeps those of 14 days. `LogViewer(...).suggest(pattern, title, cause, steps, commands)` adds advice for errors of your own application.

## Scheduling

```python
from super_admin import Scheduling

scheduling = Scheduling(timezone="Asia/Dhaka")


@scheduling.task("Delete old carts", "0 3 * * *")
def delete_old_carts(run):
    run.write(f"Deleted {delete_carts()} carts.")


admin.extend(scheduling)
```

The page Scheduling lists the tasks with their next and last runs, output and errors. The tasks run in a process of their own, or in a thread of the application after `scheduling.start()`:

```bash
super-admin schedule app:admin --work   # manage.py super_admin schedule --work
```

Several processes may do this: each run is claimed in the database, so it happens once. A task doesn't start while it still runs. Runs that were due while no process worked are not made up for. When a process is killed during a run, the task starts again only after its `timeout`, an hour by default. `schedule` lists the tasks, and `schedule --run "Delete old carts"` runs one now. `allow_run=True` adds a button for that to the page.

## Config

```python
from super_admin import Config

config = Config()
admin.extend(config)

config.get("site.title", "My site")
```

The page Config has settings of your application: a name, a text and a description. `config.get(name, default)` and `config.all()` read the database each time, so a change works at once. A value whose name looks like a secret, such as `mail.password`, shows only in the form and is stored as plain text. Give the permission `ext.config` with that in mind.

## Extensions of your own

An extension is an object with a method `register(admin)`, which `admin.extend` calls. In it, use what you use elsewhere, such as `admin.resource` and `admin.page`. `admin.guard(slug, (name, slug, paths))` gives such a page a permission. The class attributes `title` and `description` show on the page Extensions, where an admin imports the menu items and permissions that are missing.

## Develop

`pytest` runs the panel through the test clients of Django, Flask and FastAPI. `SA_TEST_URL` (SQLAlchemy) and `SA_DJANGO_*` choose another database, whose tables the tests drop. The [Node.js edition](https://github.com/super-admin-org/super-admin-node) shares the page templates: use only syntax that Jinja2 and Nunjucks both understand.

MIT license. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for Font Awesome and SortableJS.
