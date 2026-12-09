from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

if TYPE_CHECKING:
    from apps.identity.models import CoreUser

KEY_DIR = Path(
    os.getenv("JWT_KEY_DIR", str(Path(tempfile.gettempdir()) / "aegis_jwt_keys"))
)
PRIV_PATH = KEY_DIR / "private.pem"
PUB_PATH = KEY_DIR / "public.pem"
KEY_ID = "aegis-core-rs256-v1"


def ensure_keypair() -> tuple[str, str]:
    """Load or generate a dev RS256 keypair (import-safe before Django app registry loads)."""
    if not PRIV_PATH.exists() or not PUB_PATH.exists():
        KEY_DIR.mkdir(parents=True, exist_ok=True)
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        pub_pem = (
            private_key.public_key()
            .public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("utf-8")
        )
        PRIV_PATH.write_text(priv_pem, encoding="utf-8")
        PUB_PATH.write_text(pub_pem, encoding="utf-8")
    return PRIV_PATH.read_text(encoding="utf-8"), PUB_PATH.read_text(encoding="utf-8")


def get_public_key_pem() -> str:
    _, pub_pem = ensure_keypair()
    return pub_pem


def get_jwks() -> dict[str, Any]:
    """Return JWKS JSON so CMS, EMS, and AI services can verify tokens locally."""
    _, pub_pem = ensure_keypair()
    pub_key = serialization.load_pem_public_key(pub_pem.encode("utf-8"))
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(pub_key))
    jwk_dict["kid"] = KEY_ID
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"
    return {"keys": [jwk_dict]}


def mint_access_token(
    user: CoreUser,
    *,
    branch_id: str | None = None,
    department_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build and sign a 15-minute RS256 JWT scoped to the user's active Branch & Department."""
    from django.conf import settings

    from apps.identity.models import TenantEntitlement, UserBranchDepartmentRole

    priv_pem, _ = ensure_keypair()

    assignments_qs = (
        UserBranchDepartmentRole.objects.filter(user=user)
        .select_related("company", "branch", "department", "role")
        .prefetch_related("role__permissions")
    )

    if branch_id:
        assignments_qs = assignments_qs.filter(branch_id=branch_id)
    if department_id:
        assignments_qs = assignments_qs.filter(department_id=department_id)

    assignments = list(assignments_qs)
    active = assignments[0] if assignments else None

    entitled_modules: list[str] = ["core"]
    if user.company_id:
        entitled_modules = sorted(
            {
                "core",
                *[
                    e.module_code
                    for e in TenantEntitlement.objects.filter(
                        company_id=user.company_id
                    )
                    if e.is_usable
                ],
            }
        )

    roles: set[str] = set()
    perms: set[str] = set()
    if active:
        for a in assignments:
            if (
                a.branch_id == active.branch_id
                and a.department_id == active.department_id
            ):
                roles.add(a.role.code)
                for p in a.role.permissions.all():
                    if p.module_code in entitled_modules or user.is_super_admin:
                        perms.add(p.code)

    now = datetime.now(tz=UTC)
    claims: dict[str, Any] = {
        "sub": str(user.id),
        "email": user.email,
        "is_super_admin": user.is_super_admin,
        "tenant_id": str(user.company_id) if user.company_id else None,
        "active_branch_id": str(active.branch_id) if active else None,
        "active_department": (
            {"id": str(active.department_id), "code": active.department.code}
            if active
            else None
        ),
        "entitled_modules": entitled_modules,
        "roles": sorted(roles),
        "permissions": sorted(perms),
        "iss": getattr(settings, "AEGIS_JWT_ISSUER", "aegischain-core"),
        "aud": getattr(settings, "AEGIS_JWT_AUDIENCE", "aegischain-services"),
        "iat": now,
        "exp": now + timedelta(minutes=15),
    }

    token = jwt.encode(claims, priv_pem, algorithm="RS256", headers={"kid": KEY_ID})
    return token, claims
