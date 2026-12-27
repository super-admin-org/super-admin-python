from django.db import models


class Category(models.Model):
    name = models.CharField(max_length=50, unique=True)

    class Meta:
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name


class Post(models.Model):
    title = models.CharField(max_length=100)
    slug = models.CharField(max_length=100, unique=True)
    body = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=[("draft", "Draft"), ("live", "Live")], default="draft")
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    featured = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT)
    tags = models.ManyToManyField(Tag, blank=True)

    def __str__(self):
        return self.title


class Task(models.Model):
    title = models.CharField(max_length=50)
    note = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=[("open", "Open"), ("busy", "Busy"), ("closed", "Closed")], default="open")
    points = models.IntegerField(default=0)
    hours = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    done = models.BooleanField(default=False)
    urgent = models.BooleanField(default=False)
    due = models.DateField(null=True, blank=True)
    made_at = models.DateTimeField(null=True, blank=True)
    position = models.IntegerField(default=0)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.PROTECT)
    tags = models.ManyToManyField(Tag, blank=True)


class Shelf(models.Model):
    name = models.CharField(max_length=50)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    position = models.IntegerField(default=0)
    lit = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Comment(models.Model):
    post = models.ForeignKey(Post, on_delete=models.PROTECT)
    author = models.CharField(max_length=20)
    approved = models.BooleanField(default=False)


class Event(models.Model):
    name = models.CharField(max_length=50)
    place = models.CharField(max_length=20, null=True, blank=True)
    link = models.CharField(max_length=200, null=True, blank=True)
    color = models.CharField(max_length=20, null=True, blank=True)
    seats = models.IntegerField(null=True, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    cover = models.ImageField(null=True, blank=True)
    guide = models.FileField(upload_to="manuals", null=True, blank=True)
    gallery = models.JSONField(null=True, blank=True)
    words = models.JSONField(null=True, blank=True)
    days = models.JSONField(null=True, blank=True)
    extra = models.JSONField(null=True, blank=True)
    address = models.JSONField(null=True, blank=True)
    steps = models.JSONField(null=True, blank=True)


class Note(models.Model):
    title = models.CharField(max_length=50)
    api_token = models.CharField(max_length=50, null=True, blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    made_at = models.DateTimeField(null=True, blank=True)
    extra = models.JSONField(null=True, blank=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    position = models.IntegerField(default=0)
    admin_user_id = models.IntegerField(null=True, blank=True)
