import os
import tempfile

SECRET_KEY = "a-secret-for-the-tests-only-0123456789"
DEBUG = False
ALLOWED_HOSTS = ["*"]
USE_TZ = True
TIME_ZONE = "Asia/Dhaka"
ROOT_URLCONF = "project.urls"
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
INSTALLED_APPS = ["super_admin.contrib.django", "project.shop"]
MIDDLEWARE = ["django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware"]
MEDIA_ROOT = tempfile.mkdtemp()
SUPER_ADMIN = "project.panel:admin"
DATABASES = {
    "default": {
        "ENGINE": os.environ.get("SA_DJANGO_ENGINE", "django.db.backends.sqlite3"),
        "NAME": os.environ.get("SA_DJANGO_NAME", ":memory:"),
        "USER": os.environ.get("SA_DJANGO_USER", ""),
        "PASSWORD": os.environ.get("SA_DJANGO_PASSWORD", ""),
        "HOST": "127.0.0.1",
    }
}
