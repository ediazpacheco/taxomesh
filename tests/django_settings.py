"""Minimal Django settings for the taxomesh test suite.

The suite runs on SQLite in memory. With ``TAXOMESH_TEST_DATABASE=postgresql``, it runs on the
PostgreSQL server that libpq's own variables name: ``PGHOST``, ``PGUSER``, ``PGPASSWORD`` and the rest.
"""

import os

DATABASES = {
    "sqlite": {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    "postgresql": {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "taxomesh"}},
}[os.environ.get("TAXOMESH_TEST_DATABASE", "sqlite")]
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "taxomesh.contrib.django",
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
ROOT_URLCONF = "tests.django_urls"
SECRET_KEY = "taxomesh-test-secret-key-not-for-production"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
SESSION_ENGINE = "django.contrib.sessions.backends.db"
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
