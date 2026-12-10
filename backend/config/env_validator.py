"""Fail-fast startup environment validation for ORIGIN by MOKU — CUTX."""

from __future__ import annotations

import os
from urllib.parse import urlparse

_PLACEHOLDER_PATTERNS = (
    "cutx-dev-only",
    "change_this",
    "default_",
    "default-",
    "insecure",
)


def parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in {"true", "1", "yes"}:
        return True
    if val in {"false", "0", "no"}:
        return False
    raise RuntimeError(f'{name} must be a valid boolean ("true", "false", "1", "0"), got {raw!r}.')


def _validate_origin(origin: str, *, require_https: bool) -> None:
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError(f"Invalid CORS origin {origin!r}: must be a full http(s):// origin.")
    if require_https and parsed.scheme != "https":
        raise RuntimeError(
            f"Invalid CORS origin {origin!r}: HTTPS is required in production "
            "(set ALLOW_HTTP_ORIGINS=true only for internal staging)."
        )


def validate_environment(
    *,
    debug: bool,
    secret_key: str,
    allowed_hosts: list[str],
    cors_allow_all: bool,
    cors_allowed_origins: list[str],
    strict: bool | None = None,
) -> None:
    """
    Validate security-critical configuration on startup.
    Enforced automatically when `debug=False` or when `STRICT_ENV_VALIDATION=true`.
    """
    enforce = (not debug) if strict is None else strict
    if not enforce:
        return

    # 1. SECRET_KEY entropy & placeholder guard
    lowered = secret_key.lower()
    if len(secret_key) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 characters in production.")
    if any(pat in lowered for pat in _PLACEHOLDER_PATTERNS):
        raise RuntimeError("SECRET_KEY cannot use a development or placeholder value in production.")

    # 2. ALLOWED_HOSTS guard
    if not allowed_hosts or any(h == "*" for h in allowed_hosts):
        raise RuntimeError("ALLOWED_HOSTS must be explicitly configured without '*' in production.")

    # 3. CORS guard
    if cors_allow_all:
        raise RuntimeError("CORS_ALLOW_ALL_ORIGINS=True is forbidden in production.")
    allow_http = parse_bool_env("ALLOW_HTTP_ORIGINS", False)
    for origin in cors_allowed_origins:
        _validate_origin(origin, require_https=not allow_http)

    # 4. JWT signing key persistence guard (forbid ephemeral /tmp auto-generation in prod)
    has_jwt_key_dir = bool(os.getenv("JWT_KEY_DIR", "").strip())
    has_jwt_priv_pem = bool(os.getenv("JWT_PRIVATE_KEY_PEM", "").strip())
    if not has_jwt_key_dir and not has_jwt_priv_pem:
        raise RuntimeError(
            "JWT_KEY_DIR or JWT_PRIVATE_KEY_PEM must be explicitly configured in production."
        )

    # 5. Shared Redis cache required in production (forbid per-process LocMemCache)
    if not os.getenv("REDIS_URL", "").strip():
        raise RuntimeError(
            "REDIS_URL must be configured in production for shared rate-limiting cache."
        )

    # 6. Refresh token pepper entropy & domain separation
    refresh_pepper = os.getenv("REFRESH_TOKEN_PEPPER", "").strip()
    if len(refresh_pepper) < 32:
        raise RuntimeError("REFRESH_TOKEN_PEPPER must be at least 32 characters in production.")
    if any(pat in refresh_pepper.lower() for pat in _PLACEHOLDER_PATTERNS):
        raise RuntimeError("REFRESH_TOKEN_PEPPER cannot use a placeholder value in production.")
    if refresh_pepper == secret_key:
        raise RuntimeError("REFRESH_TOKEN_PEPPER must not reuse SECRET_KEY.")
