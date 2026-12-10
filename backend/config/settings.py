"""Django settings for ORIGIN by MOKU — CUTX Unified Monolith."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from config.env_validator import parse_bool_env, validate_environment
from cutx_common.logging import configure_structlog

BASE_DIR = Path(__file__).resolve().parent.parent

# Load local backend/.env if present (without overriding existing OS environment variables)
_dotenv_path = BASE_DIR / ".env"
if _dotenv_path.is_file():
    for _raw_line in _dotenv_path.read_text(encoding="utf-8").splitlines():
        _line = _raw_line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _key, _val = _line.split("=", 1)
        os.environ.setdefault(_key.strip(), _val.strip().strip('"').strip("'"))

SERVICE_NAME = "cutx-backend"
DEBUG = parse_bool_env("DEBUG", True)
SECRET_KEY = os.getenv("SECRET_KEY", "cutx-dev-only-insecure-secret-key" if DEBUG else "")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY must be set when DEBUG=False")

ALLOWED_HOSTS = [
    h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()
]
API_DOCS_ENABLED = parse_bool_env("API_DOCS_ENABLED", DEBUG)

_HAS_CORS = importlib.util.find_spec("corsheaders") is not None

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.staticfiles",
    *(["corsheaders"] if _HAS_CORS else []),
    "rest_framework",
    "drf_spectacular",
    "apps.identity",
    "apps.files",
    "apps.order_book",
    "apps.cutting",
    "apps.embellishment",
    "apps.ai_assistant",
]

AUTH_USER_MODEL = "identity.CoreUser"

MIDDLEWARE = [
    "cutx_common.logging.CorrelationIDMiddleware",
    *(["corsheaders.middleware.CorsMiddleware"] if _HAS_CORS else []),
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

CORS_ALLOW_ALL_ORIGINS = parse_bool_env("CORS_ALLOW_ALL_ORIGINS", False)
CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",")
    if o.strip()
]
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "origin",
    "user-agent",
    "x-correlation-id",
    "x-csrf-token",
    "x-requested-with",
]
CORS_EXPOSE_HEADERS = ["X-Correlation-ID"]

# HTTP, Proxy & Cookie Security Hardening
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

TRUST_PROXY = parse_bool_env("TRUST_PROXY", not DEBUG)
if TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

SECURE_REDIRECT_EXEMPT = [r"^health/"]
SECURE_SSL_REDIRECT = parse_bool_env("SECURE_SSL_REDIRECT", not DEBUG)
if not DEBUG:
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True

# Request & Upload Size Caps
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("DATA_UPLOAD_MAX_MEMORY_SIZE", str(20 * 1024 * 1024)))
FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("FILE_UPLOAD_MAX_MEMORY_SIZE", str(25 * 1024 * 1024)))
CSV_UPLOAD_MAX_BYTES = int(os.getenv("CSV_UPLOAD_MAX_BYTES", str(10 * 1024 * 1024)))

validate_environment(
    debug=DEBUG,
    secret_key=SECRET_KEY,
    allowed_hosts=ALLOWED_HOSTS,
    cors_allow_all=CORS_ALLOW_ALL_ORIGINS,
    cors_allowed_origins=CORS_ALLOWED_ORIGINS,
    strict=True if parse_bool_env("STRICT_ENV_VALIDATION", False) else None,
)

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
            ],
        },
    },
]

from config.database import build_database_config

DATABASES = {
    "default": build_database_config(debug=DEBUG, base_dir=BASE_DIR),
}

# Shared Cache (Redis in production for cross-worker throttling & lockout; LocMemCache in local dev)
REDIS_URL = os.getenv("REDIS_URL", "").strip()
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "cutx",
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "cutx-local-dev-cache",
        }
    }

# Password Hashing (Argon2 primary, PBKDF2 transparent fallback for legacy dev accounts)
_HAS_ARGON2 = importlib.util.find_spec("argon2") is not None
PASSWORD_HASHERS = [
    *(["django.contrib.auth.hashers.Argon2PasswordHasher"] if _HAS_ARGON2 else []),
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

from apps.identity.jwt_tokens import get_public_key_pem, get_verification_keys

CUTX_JWT_PUBLIC_KEY = get_public_key_pem()
CUTX_JWT_PUBLIC_KEYS_BY_KID = get_verification_keys()
CUTX_JWT_JWKS_URL = None
CUTX_JWT_ISSUER = os.getenv("JWT_ISSUER", "cutx-core")
CUTX_JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "cutx-services")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "cutx_common.auth.RS256JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "cutx_common.rbac.HasModuleEntitlement",
        "cutx_common.rbac.HasBranchDeptPermission",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.getenv("THROTTLE_RATE_ANON", "60/min"),
        "user": os.getenv("THROTTLE_RATE_USER", "120/min"),
        "auth_login": os.getenv("THROTTLE_RATE_AUTH_LOGIN", "10/min"),
        "auth_refresh": os.getenv("THROTTLE_RATE_AUTH_REFRESH", "30/min"),
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "ORIGIN by MOKU — CUTX Unified API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SERVE_AUTHENTICATION": [],
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            }
        }
    },
    "SECURITY": [{"BearerAuth": []}],
}

STATIC_URL = "/static/"
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

configure_structlog(SERVICE_NAME)
