import extras
import forms
import looks
import notes
import pages
import tasks
from project.shop import models
from project.shop.models import Category, Comment, Event, Note, Post, Shelf, Tag, Task
from super_admin.contrib.django import panel

admin = panel(title="Shop")
admin.resource(Category, search=["name"])
admin.resource(
    Post,
    list=["id", "title", "status", "category_id", "tags", "featured"],
    search=["title", "body"],
    filters=["status", "category_id", "featured"],
    form=forms.post_form(Comment),
)
admin.resource(Event, form=forms.event_form(), list=["id", "name", "cover", "guide", "words", "days"])
tasks.add(admin, Task)
pages.add(admin, Shelf, slug="shelves", title="Shelves")
notes.add(admin, Note, Tag)
looks.add(admin, models)
extras.add(admin, "shop")
