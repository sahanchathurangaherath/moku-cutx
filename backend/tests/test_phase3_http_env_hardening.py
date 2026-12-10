"""Phase 3 Startup Environment Validation, HTTP/CORS Hardening & Upload Guard Tests."""

from __future__ import annotations

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
import pytest
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from config.env_validator import parse_bool_env, validate_environment
from cutx_common.uploads import validate_and_read_csv_upload


def test_env_validator_blocks_insecure_production_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_KEY_DIR", "/run/jwt")
    monkeypatch.setenv("REDIS_URL", "redis://redis.internal:6379/0")
    monkeypatch.setenv("REFRESH_TOKEN_PEPPER", "B" * 48)
    valid_secret = "A" * 48

    # Short SECRET_KEY
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        validate_environment(
            debug=False,
            secret_key="short",
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    # Placeholder SECRET_KEY
    with pytest.raises(RuntimeError, match="development or placeholder"):
        validate_environment(
            debug=False,
            secret_key="change_this_very_long_placeholder_secret_key_value",
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    # Wildcard ALLOWED_HOSTS
    with pytest.raises(RuntimeError, match="ALLOWED_HOSTS"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com", "*"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    # CORS_ALLOW_ALL_ORIGINS=True
    with pytest.raises(RuntimeError, match="CORS_ALLOW_ALL_ORIGINS"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=True,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    # HTTP origin in prod
    with pytest.raises(RuntimeError, match="HTTPS is required"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["http://app.cutx.example.com"],
        )

    # Missing JWT key persistence in prod
    monkeypatch.delenv("JWT_KEY_DIR", raising=False)
    monkeypatch.delenv("JWT_PRIVATE_KEY_PEM", raising=False)
    with pytest.raises(RuntimeError, match="JWT_KEY_DIR or JWT_PRIVATE_KEY_PEM"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    # Valid production config passes cleanly
    monkeypatch.setenv("JWT_KEY_DIR", "/run/jwt")
    validate_environment(
        debug=False,
        secret_key=valid_secret,
        allowed_hosts=["api.cutx.example.com"],
        cors_allow_all=False,
        cors_allowed_origins=["https://app.cutx.example.com"],
    )


def test_parse_bool_env_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_DOCS_ENABLED", "maybe")
    with pytest.raises(RuntimeError, match="valid boolean"):
        parse_bool_env("API_DOCS_ENABLED", False)


def test_security_headers_and_correlation_id_sanitization() -> None:
    client = APIClient()
    long_dirty_id = "corr-" + ("x" * 200) + "\r\nX-Injected: bad"
    resp = client.get("/health/live/", HTTP_X_CORRELATION_ID=long_dirty_id)
    assert resp.status_code == 200
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert resp["X-Frame-Options"] == "DENY"
    assert len(resp["X-Correlation-ID"]) == 128
    assert "\r" not in resp["X-Correlation-ID"]
    assert "\n" not in resp["X-Correlation-ID"]


def test_health_probes_exempt_from_ssl_redirect() -> None:
    assert r"^health/" in settings.SECURE_REDIRECT_EXEMPT


def test_csv_upload_validator_blocks_oversized_and_disallowed_types() -> None:
    # Disallowed extension
    bad_ext = SimpleUploadedFile("payload.html", b"<script>alert(1)</script>", content_type="text/html")
    with pytest.raises(ValidationError) as exc_info:
        validate_and_read_csv_upload(bad_ext, max_bytes=1024)
    assert exc_info.value.detail["code"] == "INVALID_UPLOAD_TYPE"

    # Disallowed MIME type even with .csv extension
    bad_mime = SimpleUploadedFile("orders.csv", b"a,b\n1,2\n", content_type="application/javascript")
    with pytest.raises(ValidationError) as exc_info:
        validate_and_read_csv_upload(bad_mime, max_bytes=1024)
    assert exc_info.value.detail["code"] == "INVALID_UPLOAD_TYPE"

    # Oversized file
    big_csv = SimpleUploadedFile("big.csv", b"a" * 2048, content_type="text/csv")
    with pytest.raises(ValidationError) as exc_info:
        validate_and_read_csv_upload(big_csv, max_bytes=1024)
    assert exc_info.value.detail["code"] == "UPLOAD_TOO_LARGE"

    # Valid CSV passes
    good_csv = SimpleUploadedFile("orders.csv", b"sales_order_no,qty\nSO-1,100\n", content_type="text/csv")
    assert validate_and_read_csv_upload(good_csv, max_bytes=1024) == b"sales_order_no,qty\nSO-1,100\n"
