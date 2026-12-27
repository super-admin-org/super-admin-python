from django.apps import AppConfig


class SuperAdminConfig(AppConfig):
    name = "super_admin.contrib.django"
    label = "super_admin"
    verbose_name = "Super Admin"
    default_auto_field = "django.db.models.AutoField"
