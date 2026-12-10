from __future__ import annotations

from datetime import timedelta
import os
from typing import Any

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status, viewsets
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from cutx_common.auth import CutxPrincipal
from cutx_common.rbac import TenantScopedQuerysetMixin, require_tenant_id
from apps.identity.jwt_tokens import get_jwks, mint_access_token
from apps.identity.models import Branch, CoreUser, Department, UserBranchDepartmentRole
from apps.identity.refresh_service import (
    clear_refresh_cookie,
    extract_client_meta,
    get_refresh_cookie_name,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
    set_refresh_cookie,
)
from apps.identity.serializers import (
    BranchSerializer,
    DepartmentSerializer,
    LoginRequestSerializer,
    LogoutRequestSerializer,
    RefreshTokenRequestSerializer,
    SwitchContextSerializer,
)


class JWKSView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: list[Any] = []

    def get(self, _request: Request) -> Response:
        return Response(get_jwks())


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: list[Any] = []
    throttle_scope = "auth_login"

    @extend_schema(request=LoginRequestSerializer)
    def post(self, request: Request) -> Response:
        ser = LoginRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        max_attempts = max(1, int(os.getenv("AUTH_MAX_FAILED_ATTEMPTS", "5")))
        lockout_minutes = max(1, int(os.getenv("AUTH_LOCKOUT_MINUTES", "15")))
        now = timezone.now()

        user = CoreUser.objects.filter(email=data["email"].lower(), is_active=True).first()
        if user and user.locked_until and user.locked_until > now:
            return Response(
                {
                    "code": "ACCOUNT_LOCKED",
                    "detail": "Account temporarily locked due to repeated failed login attempts.",
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        if not user or not user.check_password(data["password"]):
            if user is not None:
                user.failed_login_attempts += 1
                user.last_failed_login_at = now
                if user.failed_login_attempts >= max_attempts:
                    user.locked_until = now + timedelta(minutes=lockout_minutes)
                user.save(
                    update_fields=[
                        "failed_login_attempts",
                        "last_failed_login_at",
                        "locked_until",
                        "updated_at",
                    ]
                )
            return Response({"detail": "Invalid email or password."}, status=status.HTTP_401_UNAUTHORIZED)

        if user.failed_login_attempts > 0 or user.locked_until is not None:
            user.failed_login_attempts = 0
            user.locked_until = None
            user.save(update_fields=["failed_login_attempts", "locked_until", "updated_at"])

        branch_id = str(data["branch_id"]) if data.get("branch_id") else None
        department_id = str(data["department_id"]) if data.get("department_id") else None
        token, claims = mint_access_token(
            user,
            branch_id=branch_id,
            department_id=department_id,
        )
        ip_address, user_agent = extract_client_meta(request)
        raw_refresh, _ = issue_refresh_token(
            user,
            branch_id=claims.get("active_branch_id"),
            department_id=(claims.get("active_department") or {}).get("id"),
            ip_address=ip_address,
            user_agent=user_agent,
        )
        resp = Response(
            {
                "access_token": token,
                "refresh_token": raw_refresh,
                "token_type": "Bearer",
                "context": claims,
            }
        )
        set_refresh_cookie(resp, raw_refresh)
        return resp


class RefreshTokenView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: list[Any] = []
    throttle_scope = "auth_refresh"

    @extend_schema(request=RefreshTokenRequestSerializer)
    def post(self, request: Request) -> Response:
        ser = RefreshTokenRequestSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        raw_token = (
            request.COOKIES.get(get_refresh_cookie_name())
            or ser.validated_data.get("refresh_token")
            or ""
        ).strip()

        ip_address, user_agent = extract_client_meta(request)
        try:
            user, new_raw_refresh, new_record = rotate_refresh_token(
                raw_token,
                ip_address=ip_address,
                user_agent=user_agent,
            )
        except AuthenticationFailed as exc:
            resp = Response({"detail": str(exc.detail)}, status=status.HTTP_401_UNAUTHORIZED)
            clear_refresh_cookie(resp)
            return resp
        access_token, claims = mint_access_token(
            user,
            branch_id=str(new_record.branch_id) if new_record.branch_id else None,
            department_id=str(new_record.department_id) if new_record.department_id else None,
        )
        resp = Response(
            {
                "access_token": access_token,
                "refresh_token": new_raw_refresh,
                "token_type": "Bearer",
                "context": claims,
            }
        )
        set_refresh_cookie(resp, new_raw_refresh)
        return resp


class LogoutView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: list[Any] = []
    throttle_scope = "auth_refresh"

    @extend_schema(request=LogoutRequestSerializer)
    def post(self, request: Request) -> Response:
        ser = LogoutRequestSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        raw_token = (
            request.COOKIES.get(get_refresh_cookie_name())
            or ser.validated_data.get("refresh_token")
            or ""
        ).strip()
        if raw_token:
            revoke_refresh_token(raw_token, revoke_family=bool(ser.validated_data.get("all_sessions")))
        resp = Response(status=status.HTTP_204_NO_CONTENT)
        clear_refresh_cookie(resp)
        return resp


class SwitchContextView(APIView):
    allow_any_authenticated = True

    @extend_schema(request=SwitchContextSerializer)
    def post(self, request: Request) -> Response:
        principal: CutxPrincipal = request.user
        ser = SwitchContextSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        user = CoreUser.objects.get(id=principal.user_id)
        has_assignment = UserBranchDepartmentRole.objects.filter(
            user=user, branch_id=data["branch_id"], department_id=data["department_id"]
        ).exists()
        if not has_assignment and not user.is_super_admin:
            return Response(
                {"detail": "You do not have a role in that branch/department."},
                status=status.HTTP_403_FORBIDDEN,
            )

        token, claims = mint_access_token(
            user,
            branch_id=str(data["branch_id"]),
            department_id=str(data["department_id"]),
        )
        return Response({"access_token": token, "token_type": "Bearer", "context": claims})


class MeContextView(APIView):
    """Returns the caller's active JWT context + all available (Branch, Department, Role) assignments."""

    allow_any_authenticated = True

    def get(self, request: Request) -> Response:
        principal: CutxPrincipal = request.user
        assignments = [
            {
                "branch_id": str(a.branch_id),
                "branch_code": a.branch.code,
                "branch_name": a.branch.name,
                "department_id": str(a.department_id),
                "department_code": a.department.code,
                "department_name": a.department.name,
                "role_code": a.role.code,
            }
            for a in UserBranchDepartmentRole.objects.filter(user_id=principal.user_id).select_related(
                "branch", "department", "role"
            )
        ]
        return Response(
            {
                "user_id": principal.user_id,
                "email": principal.email,
                "is_super_admin": principal.is_super_admin,
                "tenant_id": principal.tenant_id,
                "active_branch_id": principal.active_branch_id,
                "active_department": {
                    "id": principal.active_department_id,
                    "code": principal.active_department_code,
                },
                "entitled_modules": sorted(principal.entitled_modules),
                "roles": sorted(principal.roles),
                "permissions": sorted(principal.permissions),
                "assignments": assignments,
            }
        )


class BranchViewSet(TenantScopedQuerysetMixin, viewsets.ModelViewSet):
    queryset = Branch.objects.all()
    serializer_class = BranchSerializer
    module_code = "core"
    required_permission = "core.org.manage"
    tenant_field = "company_id"

    def perform_create(self, serializer: BranchSerializer) -> None:
        principal: CutxPrincipal = self.request.user
        tenant_id = require_tenant_id(principal)
        serializer.save(company_id=tenant_id)


class DepartmentViewSet(TenantScopedQuerysetMixin, viewsets.ModelViewSet):
    queryset = Department.objects.select_related("branch")
    serializer_class = DepartmentSerializer
    module_code = "core"
    required_permission = "core.org.manage"
    tenant_field = "branch__company_id"
