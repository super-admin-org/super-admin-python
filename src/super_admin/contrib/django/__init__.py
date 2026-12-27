"""The Django app. Add ``super_admin.contrib.django`` to INSTALLED_APPS."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ...admin import Admin


def panel(**options: Any) -> Admin:
    """An Admin for Django models. Its sessions are signed with SECRET_KEY unless you pass ``secret``,
    and uploads go to Django's default storage unless you pass ``storage``."""
    from django.conf import settings

    from ...admin import Admin
    from ...backends.django import DjangoBackend, DjangoStorage

    return Admin(DjangoBackend(), **{"secret": settings.SECRET_KEY, "storage": DjangoStorage(), **options})


def urls(admin: Admin) -> list[Any]:
    """For ``path("admin/", include(urls(admin)))``."""
    from .views import urlpatterns

    return urlpatterns(admin)
