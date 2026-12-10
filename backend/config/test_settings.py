"""PostgreSQL test settings for ORIGIN by MOKU — CUTX."""

from __future__ import annotations

import os

os.environ.setdefault("DEBUG", "True")
os.environ.setdefault("SECRET_KEY", "test-only-cutx-secret-key")
os.environ.setdefault("REFRESH_TOKEN_PEPPER", "test-only-refresh-token-pepper-32bytes-min!")
os.environ.setdefault("DB_ENGINE", "postgresql")
os.environ.setdefault("STORAGE_DRIVER", "memory")
os.environ.setdefault("ALLOW_MEMORY_STORAGE_IN_TESTS", "1")

if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

from config.settings import *

# Safe test database guard (matches EMS assert-safe-test-database.ts)
_test_host = str(DATABASES["default"].get("HOST", "localhost")).strip().lower()
_allow_remote = os.getenv("ALLOW_REMOTE_TEST_DB", "0").lower() in {"1", "true"}
if _test_host not in {"localhost", "127.0.0.1", "postgres", "::1"} and not _allow_remote:
    raise RuntimeError(
        f"Refusing to run pytest against non-local PostgreSQL host {_test_host!r}. "
        "Set ALLOW_REMOTE_TEST_DB=1 only if targeting a dedicated remote test database."
    )

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "cutx-pytest-cache",
    }
}

REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_THROTTLE_RATES": {
        "anon": "10000/min",
        "user": "10000/min",
        "auth_login": "10000/min",
        "auth_refresh": "10000/min",
    },
}
