from __future__ import annotations

from django.db import models


class Times(models.Model):
    created_at = models.DateTimeField(null=True, auto_now_add=True)
    updated_at = models.DateTimeField(null=True, auto_now=True)

    class Meta:
        abstract = True


class Permission(Times):
    name = models.CharField(max_length=50, unique=True)
    slug = models.CharField(max_length=50, unique=True)
    http_method = models.CharField(max_length=255, null=True, blank=True)
    http_path = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "admin_permissions"

    def __str__(self) -> str:
        return self.name


class Role(Times):
    name = models.CharField(max_length=50, unique=True)
    slug = models.CharField(max_length=50, unique=True)
    level = models.IntegerField(default=0)
    permissions = models.ManyToManyField(Permission, blank=True, db_table="admin_role_permissions", related_name="+")

    class Meta:
        db_table = "admin_roles"

    def __str__(self) -> str:
        return self.name


class User(Times):
    """An account of the panel. It has nothing to do with ``django.contrib.auth``."""

    username = models.CharField(max_length=190, unique=True)
    password = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    avatar = models.CharField(max_length=255, null=True, blank=True)
    two_factor_secret = models.TextField(null=True, blank=True)
    two_factor_recovery_codes = models.TextField(null=True, blank=True)
    two_factor_confirmed_at = models.DateTimeField(null=True, blank=True)
    two_factor_step = models.IntegerField(null=True, blank=True)
    parent_id = models.IntegerField(null=True, blank=True, db_index=True)
    inherit_permissions = models.BooleanField(null=True, blank=True)
    inherit_rows = models.BooleanField(null=True, blank=True)
    limit_users = models.BooleanField(null=True, blank=True)
    roles = models.ManyToManyField(Role, blank=True, db_table="admin_role_users", related_name="+")
    permissions = models.ManyToManyField(Permission, blank=True, db_table="admin_user_permissions", related_name="+")

    class Meta:
        db_table = "admin_users"

    def __str__(self) -> str:
        return self.name


class Menu(Times):
    parent_id = models.IntegerField(default=0)
    order = models.IntegerField(default=0)
    title = models.CharField(max_length=50)
    icon = models.CharField(max_length=50)
    uri = models.CharField(max_length=255, null=True, blank=True)
    permission = models.CharField(max_length=255, null=True, blank=True)
    is_visible = models.BooleanField(default=True)
    roles = models.ManyToManyField(Role, blank=True, db_table="admin_role_menu", related_name="+")

    class Meta:
        db_table = "admin_menu"

    def __str__(self) -> str:
        return self.title


class OperationLog(Times):
    user_id = models.IntegerField(db_index=True)
    path = models.CharField(max_length=255)
    method = models.CharField(max_length=10)
    ip = models.CharField(max_length=255)
    input = models.TextField()

    class Meta:
        db_table = "admin_operation_log"


class Setting(Times):
    key = models.CharField(max_length=190, unique=True)
    value = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "admin_settings"


class Config(Times):
    """A setting of the application, which admins change on the page Config."""

    name = models.CharField(max_length=190, unique=True)
    value = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "admin_config"


class Change(models.Model):
    """A row that an admin created, changed or deleted, or an upload that was deleted."""

    id = models.BigAutoField(primary_key=True)
    batch = models.CharField(max_length=36, db_index=True)
    user_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    user_name = models.CharField(max_length=255, null=True, blank=True)
    ip = models.CharField(max_length=45, null=True, blank=True)
    path = models.CharField(max_length=255, null=True, blank=True)
    action = models.CharField(max_length=20)
    subject_type = models.CharField(max_length=190)
    subject_id = models.CharField(max_length=190, null=True, blank=True)
    relation = models.CharField(max_length=100, null=True, blank=True)
    old_values = models.TextField(null=True, blank=True)
    new_values = models.TextField(null=True, blank=True)
    rollback_of = models.BigIntegerField(null=True, blank=True)
    rolled_back_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(null=True, blank=True, auto_now_add=True, db_index=True)

    class Meta:
        db_table = "admin_change_history"
        indexes = [models.Index(fields=["subject_type", "subject_id"], name="admin_change_subject_index")]
