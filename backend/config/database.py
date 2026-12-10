"""Database connection, pooling, SSL, and timeout configuration for ORIGIN CUTX."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

_INSECURE_PASSWORDS = frozenset({"", "cutx_dev_pass", "postgres", "password", "change_this"})


def _parse_int_env(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer, got {raw!r}.") from exc
    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}, got {value}.")
    return value


def _parse_database_url(url: str) -> tuple[dict[str, Any], dict[str, str]]:
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise RuntimeError(f"Unsupported DATABASE_URL scheme: {scheme!r}. Expected postgresql://.")

    db_name = unquote((parsed.path or "").lstrip("/"))
    if not db_name:
        raise RuntimeError("DATABASE_URL must specify a database name.")

    query_params = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
    cfg: dict[str, Any] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": db_name,
        "USER": unquote(parsed.username or ""),
        "PASSWORD": unquote(parsed.password or ""),
        "HOST": parsed.hostname or "localhost",
        "PORT": str(parsed.port or 5432),
    }
    return cfg, query_params


def build_database_config(*, debug: bool, base_dir: Path) -> dict[str, Any]:
    """
    Build Django's `DATABASES['default']` dictionary with production-grade
    PostgreSQL pooling, SSL/TLS, connect_timeout, and statement_timeout hardening.
    """
    allow_insecure_dev_db = os.getenv("ALLOW_INSECURE_DEV_DB", "0").lower() in {"1", "true"}
    database_url = os.getenv("DATABASE_URL", "").strip()
    db_engine = os.getenv("DB_ENGINE", "postgresql" if database_url else "sqlite3").strip().lower()

    if database_url:
        base_cfg, url_params = _parse_database_url(database_url)
    elif db_engine == "postgresql":
        url_params = {}
        base_cfg = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME", "cutx_db"),
            "USER": os.getenv("DB_USER", "cutx_app" if not debug else "cutx_usr"),
            "PASSWORD": os.getenv("DB_PASSWORD", "cutx_dev_pass" if debug else ""),
            "HOST": os.getenv("DB_HOST", "localhost"),
            "PORT": os.getenv("DB_PORT", "5432"),
        }
    elif db_engine == "sqlite3":
        if not debug and not allow_insecure_dev_db:
            raise RuntimeError(
                "SQLite (DB_ENGINE=sqlite3) is forbidden when DEBUG=False. "
                "Configure PostgreSQL via DATABASE_URL or DB_ENGINE=postgresql."
            )
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.getenv("SQLITE_PATH", str(base_dir / "db.sqlite3")),
        }
    else:
        raise RuntimeError(f"Unsupported DB_ENGINE: {db_engine!r}. Use 'postgresql' or 'sqlite3'.")

    if not debug and not allow_insecure_dev_db:
        password = str(base_cfg.get("PASSWORD") or "").strip()
        if password.lower() in _INSECURE_PASSWORDS or password.lower().startswith("change_this"):
            raise RuntimeError(
                "Refusing to start with an empty or placeholder PostgreSQL password when DEBUG=False."
            )

    conn_max_age = _parse_int_env("DB_CONN_MAX_AGE", int(os.getenv("CONN_MAX_AGE", "60")), minimum=0)
    connect_timeout = _parse_int_env("DB_CONNECT_TIMEOUT_SECONDS", 10, minimum=1)
    statement_timeout_ms = _parse_int_env("DB_STATEMENT_TIMEOUT_MS", 30000, minimum=1000)
    default_sslmode = "require" if not debug else "prefer"
    sslmode = os.getenv("DB_SSL_MODE", url_params.get("sslmode", default_sslmode)).strip()

    options: dict[str, Any] = {
        "connect_timeout": connect_timeout,
        "options": f"-c statement_timeout={statement_timeout_ms}",
    }
    if sslmode:
        options["sslmode"] = sslmode

    base_cfg.update(
        {
            "CONN_MAX_AGE": conn_max_age,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": options,
        }
    )
    return base_cfg
