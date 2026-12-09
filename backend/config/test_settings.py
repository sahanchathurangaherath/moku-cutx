"""Fast isolated test settings for ORIGIN by MOKU — CUTX."""

from __future__ import annotations

import os

os.environ.setdefault("DEBUG", "True")
os.environ.setdefault("SECRET_KEY", "test-only-cutx-secret-key")
os.environ.setdefault("DB_ENGINE", "sqlite3")

from config.settings import *

if os.getenv("TEST_WITH_POSTGRES", "0") != "1":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }
