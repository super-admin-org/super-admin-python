# Changelog

## 0.2.0 (2026-12-29)

The features of the PHP edition that were still missing.

- Ready-made looks for columns, with `Column("status", show=cells.badge(...))`: badges, progress bars, links, a copy button, hidden secrets, QR codes, pictures, downloads, carousels, JSON, small tables, and content that opens below the value or in a dialog. A column can have several, and exports keep the plain text.
- Related rows on the detail page: `panels=[One("category_id"), Many(Comment, key="post_id"), Many("tags")]`, with sorting and pages, or a widget of your own.
- `admin.form(...)` adds a page with a form that isn't a resource's, and `admin.steps(...)` one in steps. Nothing is stored until the last step is right.
- Pictures of users, in the top bar, on the page Users and in User setting, when the panel has a `storage`.
- The page Extensions shows what `admin.extend` added, and imports menu items and permissions that are missing.
- `Config()`, an extension with a page for settings of the application, which the code reads with `config.get("site.title")`.
- Commands `permissions`, `template`, `redact-log`, `export-seed` and `import-seed`.

To upgrade, run `super-admin install app:admin` again, or in Django `manage.py migrate` and `manage.py super_admin menu`. This adds the column `avatar` to `admin_users`, the table `admin_config`, and the menu items.

## 0.1.0 (2026-12-27)

First release.

- Lists with search, filters, sorting and pages; forms; detail pages; a dashboard.
- Lists with values that change in place, totals, chosen columns, filters of many kinds, tabs, rows to drag into order, quick create, actions with forms, and CSV and Excel files.
- Trees of rows that the admin drags, for models whose rows stand below each other, and for the menu.
- A dashboard, pages and a top bar of your own, from widgets.
- Form inputs for text, numbers, dates, choices, tags, lists, colors, icons and more; tabs, rows, fieldsets, conditional fields and ranges.
- Uploads of files and pictures, to Django's storage, a local folder or a storage of your own.
- Rows of another model, JSON objects and JSON lists inside a form.
- Login, users, roles, permissions by URL, menu and operation log, with the same rules as the PHP edition.
- Two-factor login with an authenticator app and recovery codes: off, optional or required.
- A tree of users, where permissions and rows flow up, role levels, and resources whose rows have an owner.
- A change history with the old and new values of every change, and rollback of one change or a whole request, deleted files included.
- Panel settings, which an admin changes in the panel, and a user manual under each page, in English and Bangla.
- Helpers for developers: a database terminal, the commands, the routes, and a scaffold that writes models and resources.
- A log viewer that sums up the errors and suggests how to solve them, and scheduled tasks with their runs.
- Templates for the whole panel: Tailwind Light, Bootstrap Classic, or your own.
- Django models, with migrations and a management command, and SQLAlchemy 2 models.
- WSGI and ASGI applications, for FastAPI, Flask and other frameworks.
- Tested on SQLite, PostgreSQL and MySQL.
- Commands `install`, `menu`, `create-user`, `reset-password`, `reset-two-factor`, `hierarchy`, `history`, `schedule` and `make`.
