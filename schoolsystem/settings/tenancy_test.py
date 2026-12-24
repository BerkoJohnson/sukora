"""Test settings with multi-tenancy enabled (PostgreSQL required).

``schoolsystem.settings.test`` forces ``TENANCY_ENABLED=false``, which makes the
platform/tenancy suites error with "Set TENANCY_ENABLED=true before creating a
school tenant." Use this module to exercise them:

    python manage.py test tenancy --settings=schoolsystem.settings.tenancy_test

The module name deliberately does NOT start with ``test`` so Django's test
discovery (which scans for ``test*.py``) never imports it as a test module. The
``TEST`` mapping is updated in place rather than replaced so that an accidental
re-import cannot discard Django's ``MIRROR``/``MIGRATE`` defaults.
"""
import os

os.environ["TENANCY_ENABLED"] = "true"

from .development import *  # noqa: F401,F403

DATABASES["default"].setdefault("TEST", {})["NAME"] = "test_schoolsystem_tenancy"

# Use a fast hasher in automated tests only; production/dev keep Django defaults.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Keep automated tests isolated from local dev Redis and cross-process sessions.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "sukora-tenancy-test-cache",
        "KEY_FUNCTION": "schoolsystem.cache.make_tenant_cache_key",
    }
}
SESSION_ENGINE = "django.contrib.sessions.backends.db"

# Never hand tasks queued by tests to a local development worker.
CELERY_TASK_DEFAULT_QUEUE = "sukora-tests"
