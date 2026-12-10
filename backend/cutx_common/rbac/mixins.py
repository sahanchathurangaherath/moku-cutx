from __future__ import annotations

from typing import Any

from rest_framework.exceptions import PermissionDenied

from cutx_common.auth.principal import CutxPrincipal


class TenantScopedQuerysetMixin:
    """
    Fail-closed tenant queryset filter for DRF ViewSets.

    - Unauthenticated / non-CutxPrincipal callers receive an empty queryset.
    - Super admins receive the unfiltered queryset.
    - Non-super-admin callers with `tenant_id=None` receive an empty queryset (fail closed).
    - Otherwise filters by `{tenant_field: user.tenant_id}`.
    """

    tenant_field: str = "tenant_id"

    def get_queryset(self) -> Any:
        qs = super().get_queryset()  # type: ignore[misc]
        p = getattr(self.request, "user", None)  # type: ignore[attr-defined]
        if not isinstance(p, CutxPrincipal) or not p.is_authenticated:
            return qs.none()
        if p.is_super_admin:
            return qs
        if not p.tenant_id:
            return qs.none()
        return qs.filter(**{self.tenant_field: p.tenant_id})


def require_tenant_id(principal: CutxPrincipal) -> str | None:
    """
    Validate that a non-super-admin principal carries a `tenant_id`.
    Raises 403 `TENANT_CONTEXT_REQUIRED` if missing.
    """
    if principal.is_super_admin:
        return str(principal.tenant_id) if principal.tenant_id else None
    if not principal.tenant_id:
        raise PermissionDenied(detail={"code": "TENANT_CONTEXT_REQUIRED"})
    return str(principal.tenant_id)
