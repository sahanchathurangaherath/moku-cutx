from __future__ import annotations

from typing import Any

import jwt
import structlog
from django.conf import settings
from jwt import PyJWKClient
from rest_framework import authentication, exceptions

from cutx_common.auth.principal import CutxPrincipal

logger = structlog.get_logger("cutx.auth")


def decode_cutx_jwt(
    token: str,
    *,
    public_key: str | None = None,
    public_keys_by_kid: dict[str, str] | None = None,
    jwks_url: str | None = None,
    issuer: str | None = None,
    audience: str | None = None,
) -> CutxPrincipal:
    """Verify an RS256 JWT (via kid-indexed PEM map, static PEM key, or JWKS URL) and return a CutxPrincipal."""
    if not public_key and not public_keys_by_kid and not jwks_url:
        raise exceptions.AuthenticationFailed("JWT verification key or JWKS URL is not configured.")

    try:
        key: Any = None
        if public_keys_by_kid:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if kid and kid in public_keys_by_kid:
                key = public_keys_by_kid[kid]
        if not key:
            key = public_key
        if not key and jwks_url:
            jwk_client = PyJWKClient(jwks_url, cache_keys=True, lifespan=300)
            key = jwk_client.get_signing_key_from_jwt(token).key
        if not key:
            raise jwt.InvalidKeyError("No matching signing key found for token kid.")

        decode_kwargs: dict[str, Any] = {
            "algorithms": ["RS256"],
            "options": {"require": ["sub", "exp"]},
        }
        if issuer:
            decode_kwargs["issuer"] = issuer
        if audience:
            decode_kwargs["audience"] = audience
        else:
            decode_kwargs["options"]["verify_aud"] = False

        payload = jwt.decode(token, key, **decode_kwargs)
    except jwt.ExpiredSignatureError as exc:
        raise exceptions.AuthenticationFailed("Token has expired.") from exc
    except jwt.PyJWTError as exc:
        logger.warning("jwt_verification_failed", error=str(exc))
        raise exceptions.AuthenticationFailed("Invalid authentication token.") from exc

    dept = payload.get("active_department") or {}
    return CutxPrincipal(
        user_id=str(payload["sub"]),
        email=str(payload.get("email", "")),
        tenant_id=payload.get("tenant_id"),
        active_branch_id=payload.get("active_branch_id"),
        active_department_id=dept.get("id") if isinstance(dept, dict) else None,
        active_department_code=dept.get("code") if isinstance(dept, dict) else None,
        entitled_modules=frozenset(payload.get("entitled_modules", [])),
        roles=frozenset(payload.get("roles", [])),
        permissions=frozenset(payload.get("permissions", [])),
        is_super_admin=bool(payload.get("is_super_admin", False)),
    )


class RS256JWTAuthentication(authentication.BaseAuthentication):
    """DRF Authentication backend verifying Bearer RS256 JWTs issued by platform-core-service."""

    keyword = "Bearer"

    def authenticate(self, request: Any) -> tuple[CutxPrincipal, str] | None:
        auth_header = authentication.get_authorization_header(request).decode("utf-8")
        if not auth_header:
            return None

        parts = auth_header.split()
        if len(parts) != 2 or parts[0] != self.keyword:
            return None

        token = parts[1]
        principal = decode_cutx_jwt(
            token,
            public_key=getattr(settings, "CUTX_JWT_PUBLIC_KEY", None),
            public_keys_by_kid=getattr(settings, "CUTX_JWT_PUBLIC_KEYS_BY_KID", None),
            jwks_url=getattr(settings, "CUTX_JWT_JWKS_URL", None),
            issuer=getattr(settings, "CUTX_JWT_ISSUER", None),
            audience=getattr(settings, "CUTX_JWT_AUDIENCE", None),
        )
        return principal, token

    def authenticate_header(self, request: Any) -> str:
        return self.keyword
