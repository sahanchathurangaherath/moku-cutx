from __future__ import annotations

from typing import Any

from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied

from cutx_common.auth.principal import CutxPrincipal


class ModuleNotEntitled(PermissionDenied):
    default_code = "MODULE_NOT_ENTITLED"
    default_detail = "Your organization is not entitled to access this module."


class HasModuleEntitlement(permissions.BasePermission):
    """
    Enforces Tenant-level Module Entitlement (e.g. `module_code = "cms"` on the ViewSet).
    Returns HTTP 403 with code `MODULE_NOT_ENTITLED` when the tenant lacks the module.
    """

    def has_permission(self, request: Any, view: Any) -> bool:
        module_code = getattr(view, "module_code", None)
        if not module_code:
            return True

        user = request.user
        if not isinstance(user, CutxPrincipal) or not user.is_authenticated:
            return False

        if not user.has_module(module_code):
            raise ModuleNotEntitled(
                detail={"code": "MODULE_NOT_ENTITLED", "module": module_code}
            )
        return True


class HasBranchDeptPermission(permissions.BasePermission):
    """
    Enforces User-level RBAC permission inside an entitled module (default-deny).
    Views must declare one of:
      - `required_permission = "cms.cut_order.view"` (single permission), OR
      - `action_permissions = {"list": "cms.cut_order.view", "approve": "cms.cut_order.approve"}`, OR
      - `allow_any_authenticated = True` (explicit opt-in for self-service endpoints).
    """

    def has_permission(self, request: Any, view: Any) -> bool:
        user = request.user
        if not isinstance(user, CutxPrincipal) or not user.is_authenticated:
            return False

        action = getattr(view, "action", None)
        action_map = getattr(view, "action_permissions", {}) or {}
        required = action_map.get(action) or getattr(view, "required_permission", None)

        if not required:
            if getattr(view, "allow_any_authenticated", False) or user.is_super_admin:
                return True
            raise PermissionDenied(
                detail={"code": "PERMISSION_NOT_CONFIGURED"}
            )

        if not user.has_perm_code(required):
            raise PermissionDenied(
                detail={"code": "PERMISSION_DENIED", "required_permission": required}
            )
        return True
