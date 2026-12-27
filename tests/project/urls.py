from django.urls import include, path

from project.panel import admin
from super_admin.contrib.django import urls

urlpatterns = [path("admin/", include(urls(admin)))]
