"""Django settings for ORIGIN by MOKU — CUTX Unified Monolith."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from cutx_common.logging import configure_structlog

BASE_DIR = Path(__file__).resolve().parent.parent

SERVICE_NAME = "cutx-backend"
DEBUG = os.getenv("DEBUG", "True").lower() == "true"
SECRET_KEY = os.getenv("SECRET_KEY", "cutx-dev-only-insecure-secret-key" if DEBUG else "")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY must be set when DEBUG=False")

ALLOWED_HOSTS = [
    h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,*").split(",") if h.strip()
]

_HAS_CORS = importlib.util.find_spec("corsheaders") is not None

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.staticfiles",
    *(["corsheaders"] if _HAS_CORS else []),
    "rest_framework",
    "drf_spectacular",
    "apps.identity",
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
]

if _HAS_CORS:
    CORS_ALLOW_ALL_ORIGINS = os.getenv("CORS_ALLOW_ALL_ORIGINS", "True").lower() == "true"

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

from apps.identity.jwt_tokens import get_public_key_pem

CUTX_JWT_PUBLIC_KEY = get_public_key_pem()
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
