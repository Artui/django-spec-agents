from __future__ import annotations

import os

SECRET_KEY = "test"
USE_TZ = True
INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django_spec_agents.contrib.store",
    "django_spec_agents",
    "tests.widgets.record.testapp",
]
_CONNECTION = {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": os.environ["STORE_UPGRADE_DATABASE"],
    "HOST": os.environ.get("STORE_UPGRADE_HOST", ""),
    "USER": os.environ.get("STORE_UPGRADE_USER", ""),
}
DATABASES = {
    "default": _CONNECTION,
    # A second connection to the same database, for a test that routes a write to another alias.
    "routed": {**_CONNECTION, "TEST": {"MIRROR": "default"}},
}
STORAGES = {"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}}
