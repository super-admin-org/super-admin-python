"""The user manual under a page: what the page is for, what to fill in before it, and its steps, in English and Bangla."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .admin import Admin, Context

SITE = "https://super-admin.org/"
EDITION = "python"

Manual = dict[str, Any]


@cache
def _texts() -> dict[str, dict[str, Manual]]:
    """The manuals of the panel's own pages, and those of the list, tree, form and detail page of any resource."""
    return json.loads((Path(__file__).parent / "manuals.json").read_text("utf-8"))


def build(
    page: str, english: str, bangla: str, title: str, steps: Iterable[Sequence[str]], needs: Iterable[Sequence[str]], docs: str
) -> Manual:
    if not page or page != page.strip("/"):
        raise ValueError(f"Super Admin: the page of a manual is a path such as posts or posts/form, not {page!r}.")
    made: Manual = {"title": title, "english": english, "bangla": bangla, "docs": docs}
    for name, first, items in (("steps", "target", steps), ("needs", "page", needs)):
        made[name] = []
        for item in items:
            if isinstance(item, str) or len(item) not in (2, 3):
                raise ValueError(f"Super Admin: each of the {name} of {page!r} is a {first} and an English text, and maybe a Bangla text.")
            made[name].append({first: item[0], "english": item[1], "bangla": item[2] if len(item) == 3 else ""})
    return made


def panels_own(admin: Admin, page: str) -> bool:
    return page == "dashboard" or page.startswith("auth/") or _of_extension(admin, page)


def _of_extension(admin: Admin, page: str) -> bool:
    return page in admin.tools or any(page == slug or page.startswith(slug + "/") for slug in admin.guards)


def _generic(admin: Admin) -> dict[str, Manual]:
    found = {}
    for resource in (*admin.system().values(), *admin.resources.values()):
        kinds = [("", "tree" if resource.tree else "list"), ("/show", "show")]
        if not resource.read_only:
            kinds.insert(1, ("/form", "form"))
        for end, kind in kinds:
            text = _texts()["generic"][kind]
            found[resource.slug + end] = {
                **text, **{name: text[name].replace("{title}", resource.title) for name in ("title", "english", "bangla")}
            }
    return found


def collect(admin: Admin) -> dict[str, Manual]:
    """The manual of every page: the application's own, else the panel's, else the generic one. The panel's pages come first."""
    generic, tools = _generic(admin), _texts()["tools"]
    built_in = {**_texts()["pages"], **{page: one for page, one in tools.items() if _of_extension(admin, page)}}
    manuals = {**built_in, **{page: one for page, one in generic.items() if page not in built_in}}
    for page, own in admin.manuals.items():
        names = manuals.get(page, {}).get("title", "") or (admin.pages[page].title if page in admin.pages else page)
        manuals[page] = {**own, "title": own["title"] or names}
    return dict(sorted(manuals.items(), key=lambda pair: not panels_own(admin, pair[0])))


def _in(language: str, english: str, bangla: str) -> list[dict[str, str]]:
    bangla = bangla or english
    texts = [("en", english)] if language == "english" or bangla == english else [("bn", bangla)]
    if language == "both" and bangla != english:
        texts.insert(0, ("en", english))
    return [{"lang": lang, "text": text} for lang, text in texts if text]


def shown(admin: Admin, ctx: Context, page: str) -> Manual | None:
    """The manual for the template, or None when the page has none or the settings hide it."""
    settings = ctx.settings
    group = "manual_super_admin" if panels_own(admin, page) else "manual_project"
    if not page or "hide" in (settings["manual"], settings[group]) or page in settings.hidden:
        return None
    manuals, language = collect(admin), settings["manual_language"]
    if page not in manuals:
        return None
    manual, bangla = manuals[page], language == "bangla"

    def need(one: Manual) -> Manual:
        first = one["page"]
        known = admin.resources.get(first) or admin.pages.get(first)
        return {
            "title": known.title if known else manuals[first]["title"] if first in manuals else first,
            "url": ctx.link("GET", "/" + first) if known or first in manuals else "",
            "texts": _in(language, one["english"], one["bangla"]),
        }

    return {
        "page": page,
        "heading": _in(language, "How to use this page", "এই পেজটি কীভাবে ব্যবহার করবেন"),
        "intro": _in(language, manual["english"], manual["bangla"]),
        "needs_heading": _in(language, "Before you start", "শুরু করার আগে"),
        "needs": [need(one) for one in manual.get("needs", [])],
        "steps": [{"target": one["target"], "texts": _in(language, one["english"], one["bangla"])} for one in manual.get("steps", [])],
        "docs": _docs(language, manual.get("docs", "")),
        "show": "পেজে ধাপগুলো দেখান" if bangla else "Show the steps on the page",
        "settings": ctx.link("GET", "/auth/panel"),
        "settings_label": "ম্যানুয়াল সেটিংস" if bangla else "Manual settings",
    }


def _docs(language: str, docs: str) -> list[dict[str, str]]:
    """The links to the full manual."""
    if not docs or docs.startswith(("http://", "https://")):
        return [{"lang": "en", "label": "Full manual", "url": docs}] if docs else []
    links = [
        ("english", "en", "Full manual with pictures", f"{SITE}{EDITION}/manual/{docs}"),
        ("bangla", "bn", "ছবিসহ পূর্ণ ম্যানুয়াল", f"{SITE}bn/{EDITION}/manual/{docs}"),
    ]
    return [{"lang": lang, "label": label, "url": url} for name, lang, label, url in links if language in (name, "both")]
