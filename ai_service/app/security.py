from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException, status
import jwt
from jwt import PyJWKClient
import structlog

from app.config import Settings, get_settings

logger = structlog.get_logger("ai-security")


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    is_super_admin: bool
    tenant_id: str | None
    active_branch_id: str | None
    active_department_id: str | None
    active_department_code: str | None
    entitled_modules: frozenset[str]
    roles: frozenset[str]
    permissions: frozenset[str]
    raw_token: str

    def has_module(self, module_code: str) -> bool:
        return self.is_super_admin or module_code in self.entitled_modules

    def has_permission(self, permission: str) -> bool:
        return self.is_super_admin or permission in self.permissions


_jwks_clients: dict[str, PyJWKClient] = {}


def _get_jwks_client(url: str) -> PyJWKClient:
    client = _jwks_clients.get(url)
    if client is None:
        client = PyJWKClient(url, cache_keys=True, lifespan=300)
        _jwks_clients[url] = client
    return client


def decode_bearer_token(token: str, settings: Settings) -> dict[str, Any]:
    if settings.jwt_public_key_pem.strip():
        key: Any = settings.jwt_public_key_pem.strip()
    else:
        signing_key = _get_jwks_client(settings.jwks_url).get_signing_key_from_jwt(token)
        key = signing_key.key

    return jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
    )


def get_principal(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer Authorization header.",
        )
    token = authorization.split(" ", 1)[1].strip()
    try:
        claims = decode_bearer_token(token, settings)
    except Exception as exc:
        logger.warning("jwt_verification_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired JWT.",
        ) from exc

    dept = claims.get("active_department")
    if isinstance(dept, dict):
        active_department_id = dept.get("id")
        active_department_code = dept.get("code")
    else:
        active_department_id = claims.get("active_department_id")
        active_department_code = claims.get("active_department_code")

    return Principal(
        user_id=str(claims.get("sub") or ""),
        email=str(claims.get("email") or ""),
        is_super_admin=bool(claims.get("is_super_admin", False)),
        tenant_id=claims.get("tenant_id"),
        active_branch_id=claims.get("active_branch_id"),
        active_department_id=active_department_id,
        active_department_code=active_department_code,
        entitled_modules=frozenset(claims.get("entitled_modules") or ()),
        roles=frozenset(claims.get("roles") or ()),
        permissions=frozenset(claims.get("permissions") or ()),
        raw_token=token,
    )


def require_ai_ask_permission(principal: Principal = Depends(get_principal)) -> Principal:
    if not principal.has_module("ai"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant is not entitled to module 'ai'.",
        )
    if not principal.has_permission("ai.assistant.ask"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing permission 'ai.assistant.ask'.",
        )
    return principal
