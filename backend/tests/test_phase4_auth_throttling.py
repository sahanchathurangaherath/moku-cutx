"""Phase 4 Auth Hardening, Lockout, Rotating Refresh Tokens, Multi-KID JWT & Throttling Tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.cache import cache
from django.test import override_settings
import jwt
import pytest
from rest_framework.test import APIClient

from apps.identity.jwt_tokens import get_jwks, get_verification_keys
from apps.identity.models import CoreUser, RefreshToken
from apps.identity.refresh_service import get_refresh_cookie_name
from config.env_validator import validate_environment
from cutx_common.auth.jwt_auth import decode_cutx_jwt


@pytest.mark.django_db
def test_login_brute_force_lockout_and_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_MAX_FAILED_ATTEMPTS", "3")
    monkeypatch.setenv("AUTH_LOCKOUT_MINUTES", "15")

    user = CoreUser.objects.create_user(email="lockout@acme.local", password="StrongPassword!123")
    client = APIClient()

    for _ in range(3):
        resp = client.post(
            "/api/v1/core/auth/login/",
            {"email": "lockout@acme.local", "password": "wrong-password"},
            format="json",
        )
        assert resp.status_code == 401

    user.refresh_from_db()
    assert user.failed_login_attempts == 3
    assert user.locked_until is not None

    # Even with correct password, locked account returns 429 ACCOUNT_LOCKED
    locked_resp = client.post(
        "/api/v1/core/auth/login/",
        {"email": "lockout@acme.local", "password": "StrongPassword!123"},
        format="json",
    )
    assert locked_resp.status_code == 429
    assert locked_resp.json()["code"] == "ACCOUNT_LOCKED"

    # Once lockout window expires, valid login succeeds and resets counters
    user.locked_until = datetime.now(tz=UTC) - timedelta(minutes=1)
    user.save(update_fields=["locked_until"])

    ok_resp = client.post(
        "/api/v1/core/auth/login/",
        {"email": "lockout@acme.local", "password": "StrongPassword!123"},
        format="json",
    )
    assert ok_resp.status_code == 200
    assert "access_token" in ok_resp.json()
    assert "refresh_token" in ok_resp.json()
    assert get_refresh_cookie_name() in ok_resp.cookies

    user.refresh_from_db()
    assert user.failed_login_attempts == 0
    assert user.locked_until is None


@pytest.mark.django_db
def test_refresh_token_rotation_reuse_detection_and_logout() -> None:
    user = CoreUser.objects.create_user(email="rotator@acme.local", password="StrongPassword!123")
    client = APIClient()

    login_resp = client.post(
        "/api/v1/core/auth/login/",
        {"email": "rotator@acme.local", "password": "StrongPassword!123"},
        format="json",
    )
    assert login_resp.status_code == 200
    token_1 = login_resp.json()["refresh_token"]

    # 1. Rotate token_1 -> token_2
    r1 = client.post("/api/v1/core/auth/refresh/", {"refresh_token": token_1}, format="json")
    assert r1.status_code == 200
    token_2 = r1.json()["refresh_token"]
    assert token_2 != token_1

    # 2. Replay already-rotated token_1 from a separate client -> reuse detected, revokes entire family (including token_2!)
    attacker = APIClient()
    replay = attacker.post("/api/v1/core/auth/refresh/", {"refresh_token": token_1}, format="json")
    assert replay.status_code == 401
    assert "reuse" in replay.json()["detail"].lower()

    # token_2 (sent via HttpOnly cookie on original client) is now also revoked
    after_replay = client.post("/api/v1/core/auth/refresh/", {}, format="json")
    assert after_replay.status_code == 401

    # 3. Fresh login + token_version bump invalidates refresh
    client.cookies.clear()
    login_2 = client.post(
        "/api/v1/core/auth/login/",
        {"email": "rotator@acme.local", "password": "StrongPassword!123"},
        format="json",
    )
    token_3 = login_2.json()["refresh_token"]
    user.token_version += 1
    user.save(update_fields=["token_version"])

    version_mismatch = client.post("/api/v1/core/auth/refresh/", {"refresh_token": token_3}, format="json")
    assert version_mismatch.status_code == 401

    # 4. Fresh login + logout revokes token and clears cookie
    client.cookies.clear()
    login_3 = client.post(
        "/api/v1/core/auth/login/",
        {"email": "rotator@acme.local", "password": "StrongPassword!123"},
        format="json",
    )
    token_4 = login_3.json()["refresh_token"]
    logout_resp = client.post("/api/v1/core/auth/logout/", {"refresh_token": token_4}, format="json")
    assert logout_resp.status_code == 204
    assert RefreshToken.objects.filter(user=user, revoked_at__isnull=True).count() == 0


def test_multi_kid_jwt_key_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    old_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    old_priv_pem = old_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    old_pub_pem = (
        old_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )

    monkeypatch.setenv("JWT_PREVIOUS_PUBLIC_KEYS_JSON", json.dumps({"cutx-core-rs256-v0": old_pub_pem}))

    keys = get_verification_keys()
    assert "cutx-core-rs256-v0" in keys
    jwks_kids = {k["kid"] for k in get_jwks()["keys"]}
    assert "cutx-core-rs256-v0" in jwks_kids

    now = datetime.now(tz=UTC)
    old_token = jwt.encode(
        {
            "sub": "user-rotated-1",
            "email": "rotated@acme.local",
            "iss": "cutx-core",
            "aud": "cutx-services",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        old_priv_pem,
        algorithm="RS256",
        headers={"kid": "cutx-core-rs256-v0"},
    )

    principal = decode_cutx_jwt(
        old_token,
        public_keys_by_kid=keys,
        issuer="cutx-core",
        audience="cutx-services",
    )
    assert principal.user_id == "user-rotated-1"


@pytest.mark.django_db
def test_login_throttle_returns_429_when_limit_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    from rest_framework.throttling import ScopedRateThrottle

    cache.clear()
    monkeypatch.setitem(ScopedRateThrottle.THROTTLE_RATES, "auth_login", "2/min")
    client = APIClient()
    for _ in range(2):
        r = client.post(
            "/api/v1/core/auth/login/",
            {"email": "nobody@acme.local", "password": "wrong"},
            format="json",
        )
        assert r.status_code == 401
    throttled = client.post(
        "/api/v1/core/auth/login/",
        {"email": "nobody@acme.local", "password": "wrong"},
        format="json",
    )
    assert throttled.status_code == 429
    cache.clear()


def test_env_validator_requires_redis_and_refresh_pepper_in_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_KEY_DIR", "/run/jwt")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("REFRESH_TOKEN_PEPPER", "B" * 48)
    valid_secret = "A" * 48

    with pytest.raises(RuntimeError, match="REDIS_URL"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    monkeypatch.setenv("REDIS_URL", "redis://redis.internal:6379/0")
    monkeypatch.setenv("REFRESH_TOKEN_PEPPER", "short")
    with pytest.raises(RuntimeError, match="REFRESH_TOKEN_PEPPER"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )

    monkeypatch.setenv("REFRESH_TOKEN_PEPPER", valid_secret)
    with pytest.raises(RuntimeError, match="must not reuse SECRET_KEY"):
        validate_environment(
            debug=False,
            secret_key=valid_secret,
            allowed_hosts=["api.cutx.example.com"],
            cors_allow_all=False,
            cors_allowed_origins=["https://app.cutx.example.com"],
        )
