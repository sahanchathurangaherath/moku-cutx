"""Opaque rotating refresh token lifecycle with HMAC-SHA256 peppering and reuse detection."""

from __future__ import annotations

from datetime import timedelta
import hashlib
import hmac
import os
import secrets
from typing import Any
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
import structlog

from apps.identity.models import CoreUser, RefreshToken

logger = structlog.get_logger("cutx.auth.refresh")

_DEV_DEFAULT_PEPPER = "cutx-dev-only-refresh-token-pepper-32bytes!"
REFRESH_COOKIE_PATH = "/api/v1/core/auth/"


def get_refresh_cookie_name() -> str:
    default_name = "cutx_refresh_token" if settings.DEBUG else "__Host-cutx_refresh_token"
    return os.getenv("REFRESH_COOKIE_NAME", default_name).strip() or default_name


def get_refresh_ttl_days() -> int:
    return max(1, int(os.getenv("REFRESH_TOKEN_TTL_DAYS", "30")))


def _get_pepper() -> bytes:
    raw = os.getenv("REFRESH_TOKEN_PEPPER", "").strip()
    if not raw:
        if not settings.DEBUG:
            raise RuntimeError("REFRESH_TOKEN_PEPPER must be configured when DEBUG=False.")
        raw = _DEV_DEFAULT_PEPPER
    return raw.encode("utf-8")


def hash_refresh_token(raw_token: str) -> str:
    return hmac.new(_get_pepper(), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def extract_client_meta(request: Any) -> tuple[str | None, str]:
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR")
    user_agent = str(request.META.get("HTTP_USER_AGENT", "") or "")[:255]
    return (ip or None), user_agent


def issue_refresh_token(
    user: CoreUser,
    *,
    branch_id: str | None = None,
    department_id: str | None = None,
    family_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[str, RefreshToken]:
    raw_token = secrets.token_urlsafe(48)
    now = timezone.now()
    record = RefreshToken.objects.create(
        user=user,
        family_id=family_id or uuid.uuid4(),
        token_hash=hash_refresh_token(raw_token),
        branch_id=branch_id or None,
        department_id=department_id or None,
        token_version=int(getattr(user, "token_version", 1)),
        expires_at=now + timedelta(days=get_refresh_ttl_days()),
        ip_address=ip_address,
        user_agent=user_agent[:255],
    )
    return raw_token, record


def rotate_refresh_token(
    raw_token: str,
    *,
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[CoreUser, str, RefreshToken]:
    """
    Validate and atomically rotate a refresh token.
    Replaying an already-rotated or revoked token commits revocation of the entire `family_id`
    before raising AuthenticationFailed.
    """
    if not raw_token or len(raw_token) < 16:
        raise AuthenticationFailed("Invalid refresh token.")

    token_hash = hash_refresh_token(raw_token)
    error_msg: str | None = None

    with transaction.atomic():
        existing = (
            RefreshToken.objects.select_for_update()
            .select_related("user")
            .filter(token_hash=token_hash)
            .first()
        )
        if existing is None:
            error_msg = "Invalid refresh token."
        else:
            now = timezone.now()
            if existing.is_revoked or existing.replaced_by_id is not None:
                # Reuse detected: revoke every active token in this family immediately
                RefreshToken.objects.filter(
                    family_id=existing.family_id,
                    revoked_at__isnull=True,
                ).update(revoked_at=now)
                logger.warning(
                    "refresh_token_reuse_detected",
                    user_id=str(existing.user_id),
                    family_id=str(existing.family_id),
                )
                error_msg = "Refresh token reuse detected. Session family revoked."
            elif existing.expires_at <= now:
                existing.revoked_at = now
                existing.save(update_fields=["revoked_at", "updated_at"])
                error_msg = "Refresh token has expired."
            elif not existing.user.is_active:
                existing.revoked_at = now
                existing.save(update_fields=["revoked_at", "updated_at"])
                error_msg = "User account is inactive."
            elif int(existing.token_version) != int(getattr(existing.user, "token_version", 1)):
                RefreshToken.objects.filter(
                    family_id=existing.family_id,
                    revoked_at__isnull=True,
                ).update(revoked_at=now)
                error_msg = "Session has been invalidated."
            else:
                user = existing.user
                new_raw, new_record = issue_refresh_token(
                    user,
                    branch_id=str(existing.branch_id) if existing.branch_id else None,
                    department_id=str(existing.department_id) if existing.department_id else None,
                    family_id=existing.family_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
                existing.revoked_at = now
                existing.replaced_by = new_record
                existing.save(update_fields=["revoked_at", "replaced_by", "updated_at"])
                return user, new_raw, new_record

    raise AuthenticationFailed(error_msg or "Invalid refresh token.")


@transaction.atomic
def revoke_refresh_token(raw_token: str, *, revoke_family: bool = False) -> bool:
    if not raw_token:
        return False
    token_hash = hash_refresh_token(raw_token)
    existing = RefreshToken.objects.select_for_update().filter(token_hash=token_hash).first()
    if existing is None:
        return False
    now = timezone.now()
    if revoke_family:
        RefreshToken.objects.filter(
            family_id=existing.family_id,
            revoked_at__isnull=True,
        ).update(revoked_at=now)
    elif existing.revoked_at is None:
        existing.revoked_at = now
        existing.save(update_fields=["revoked_at", "updated_at"])
    return True


def set_refresh_cookie(response: Any, raw_token: str) -> None:
    response.set_cookie(
        key=get_refresh_cookie_name(),
        value=raw_token,
        max_age=get_refresh_ttl_days() * 24 * 60 * 60,
        httponly=True,
        secure=not settings.DEBUG,
        samesite="Strict",
        path=REFRESH_COOKIE_PATH,
    )


def clear_refresh_cookie(response: Any) -> None:
    response.delete_cookie(
        key=get_refresh_cookie_name(),
        path=REFRESH_COOKIE_PATH,
        samesite="Strict",
    )
