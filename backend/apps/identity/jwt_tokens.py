from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING, Any
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

if TYPE_CHECKING:
    from apps.identity.models import CoreUser

KEY_DIR = Path(
    os.getenv("JWT_KEY_DIR", str(Path(tempfile.gettempdir()) / "cutx_jwt_keys"))
)
PRIV_PATH = KEY_DIR / "private.pem"
PUB_PATH = KEY_DIR / "public.pem"
KEY_ID = "cutx-core-rs256-v1"


def get_active_key_id() -> str:
    return os.getenv("JWT_KEY_ID", KEY_ID).strip() or KEY_ID


def _derive_public_pem(priv_pem: str) -> str:
    priv_key = serialization.load_pem_private_key(priv_pem.encode("utf-8"), password=None)
    return (
        priv_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )


def ensure_keypair() -> tuple[str, str]:
    """
    Load the active RS256 keypair from `JWT_PRIVATE_KEY_PEM` or `JWT_KEY_DIR`.
    Auto-generates a dev keypair only when `DEBUG=True` or `JWT_KEY_DIR` is explicitly provided.
    """
    env_priv = os.getenv("JWT_PRIVATE_KEY_PEM", "").strip()
    if env_priv:
        priv_pem = env_priv.replace("\\n", "\n")
        env_pub = os.getenv("JWT_PUBLIC_KEY_PEM", "").strip()
        pub_pem = env_pub.replace("\\n", "\n") if env_pub else _derive_public_pem(priv_pem)
        return priv_pem, pub_pem

    key_dir_env = os.getenv("JWT_KEY_DIR", "").strip()
    is_debug = os.getenv("DEBUG", "True").strip().lower() in {"true", "1", "yes"}
    if not key_dir_env and not is_debug:
        raise RuntimeError(
            "JWT_PRIVATE_KEY_PEM or JWT_KEY_DIR must be configured when DEBUG=False."
        )

    key_dir = Path(key_dir_env) if key_dir_env else KEY_DIR
    priv_path = key_dir / "private.pem"
    pub_path = key_dir / "public.pem"
    if not priv_path.exists() or not pub_path.exists():
        key_dir.mkdir(parents=True, exist_ok=True)
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        pub_pem = _derive_public_pem(priv_pem)
        priv_path.write_text(priv_pem, encoding="utf-8")
        if os.name == "posix":
            os.chmod(priv_path, 0o600)
        pub_path.write_text(pub_pem, encoding="utf-8")
    return priv_path.read_text(encoding="utf-8"), pub_path.read_text(encoding="utf-8")


def get_public_key_pem() -> str:
    _, pub_pem = ensure_keypair()
    return pub_pem


def get_verification_keys() -> dict[str, str]:
    """Return `{kid: public_pem}` for the active signing key plus any rotated previous keys."""
    _, active_pub = ensure_keypair()
    keys: dict[str, str] = {get_active_key_id(): active_pub}
    raw_prev = os.getenv("JWT_PREVIOUS_PUBLIC_KEYS_JSON", "").strip()
    if raw_prev:
        parsed = json.loads(raw_prev)
        if not isinstance(parsed, dict):
            raise RuntimeError("JWT_PREVIOUS_PUBLIC_KEYS_JSON must be a JSON object mapping kid -> PEM.")
        for kid, pem in parsed.items():
            if kid and pem:
                keys[str(kid)] = str(pem).replace("\\n", "\n")
    return keys


def get_jwks() -> dict[str, Any]:
    """Return multi-kid JWKS JSON so CMS, EMS, and AI services can verify rotated tokens."""
    jwk_list: list[dict[str, Any]] = []
    for kid, pub_pem in get_verification_keys().items():
        pub_key = serialization.load_pem_public_key(pub_pem.encode("utf-8"))
        jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(pub_key))
        jwk_dict["kid"] = kid
        jwk_dict["use"] = "sig"
        jwk_dict["alg"] = "RS256"
        jwk_list.append(jwk_dict)
    return {"keys": jwk_list}


def mint_access_token(
    user: CoreUser,
    *,
    branch_id: str | None = None,
    department_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build and sign a short-lived RS256 JWT scoped to the user's active Branch & Department."""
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
    ttl_minutes = int(os.getenv("JWT_ACCESS_TTL_MINUTES", "15"))
    claims: dict[str, Any] = {
        "jti": str(uuid.uuid4()),
        "sub": str(user.id),
        "email": user.email,
        "token_version": int(getattr(user, "token_version", 1)),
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
        "iss": getattr(settings, "CUTX_JWT_ISSUER", "cutx-core"),
        "aud": getattr(settings, "CUTX_JWT_AUDIENCE", "cutx-services"),
        "nbf": now,
        "iat": now,
        "exp": now + timedelta(minutes=ttl_minutes),
    }

    token = jwt.encode(claims, priv_pem, algorithm="RS256", headers={"kid": get_active_key_id()})
    return token, claims
