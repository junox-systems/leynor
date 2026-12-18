# config/settings/test.py
"""
Test settings for the Django project.

These settings are used when running tests to ensure a consistent and isolated
testing environment.
"""

import os

from .base import *  # noqa: F403

# Default to ParadeDB (via testcontainers in conftest.py or TEST_DATABASE_URL).
# Set TEST_SQLITE=1 only when Docker is unavailable.
if os.environ.get("TEST_SQLITE") == "1":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

    class DisableMigrations:
        def __contains__(self, item):
            return True

        def __getitem__(self, item):
            return None

    MIGRATION_MODULES = DisableMigrations()
elif os.environ.get("TEST_DATABASE_URL"):
    DATABASES = {"default": env.db("TEST_DATABASE_URL")}  # noqa: F405

# Use a fast password hasher for tests
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

# Disable caching for tests
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.dummy.DummyCache",
    }
}

# Disable logging during tests for cleaner output
LOGGING_CONFIG = None

# Use console email backend for tests
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# Disable whitenoise during tests
WHITENOISE_AUTOREFRESH = True
WHITENOISE_USE_FINDERS = True

# Test-specific settings
SECRET_KEY = "test-secret-key-for-testing-only"
DEBUG = False

# Disable CSRF and non-essential middleware for tests
MIDDLEWARE = [
    middleware
    for middleware in MIDDLEWARE  # noqa: F405
    if middleware
    not in [
        "django.middleware.csrf.CsrfViewMiddleware",
        "corsheaders.middleware.CorsMiddleware",
    ]
]

# Use local memory storage for tests
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.InMemoryStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
    "artifacts": {
        "BACKEND": "django.core.files.storage.InMemoryStorage",
    },
}

# Run django-q2 tasks inline (synchronously) during tests
Q_CLUSTER = {**Q_CLUSTER, "sync": True}  # noqa: F405
