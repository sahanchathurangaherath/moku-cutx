from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status, viewsets
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from apps.identity.jwt_tokens import get_jwks, mint_access_token
from apps.identity.models import Branch, CoreUser, Department, UserBranchDepartmentRole
from apps.identity.serializers import (
    BranchSerializer,
    DepartmentSerializer,
    LoginRequestSerializer,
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

    @extend_schema(request=LoginRequestSerializer)
    def post(self, request: Request) -> Response:
        ser = LoginRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        user = CoreUser.objects.filter(email=data["email"].lower(), is_active=True).first()
        if not user or not user.check_password(data["password"]):
            return Response({"detail": "Invalid email or password."}, status=status.HTTP_401_UNAUTHORIZED)

        token, claims = mint_access_token(
            user,
            branch_id=str(data["branch_id"]) if data.get("branch_id") else None,
            department_id=str(data["department_id"]) if data.get("department_id") else None,
        )
        return Response({"access_token": token, "token_type": "Bearer", "context": claims})


class SwitchContextView(APIView):
    @extend_schema(request=SwitchContextSerializer)
    def post(self, request: Request) -> Response:
        principal: AegisPrincipal = request.user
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

    def get(self, request: Request) -> Response:
        principal: AegisPrincipal = request.user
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


class BranchViewSet(viewsets.ModelViewSet):
    serializer_class = BranchSerializer
    module_code = "core"
    required_permission = "core.org.manage"

    def get_queryset(self):
        principal: AegisPrincipal = self.request.user
        if principal.is_super_admin:
            return Branch.objects.all()
        return Branch.objects.filter(company_id=principal.tenant_id)

    def perform_create(self, serializer: BranchSerializer) -> None:
        principal: AegisPrincipal = self.request.user
        serializer.save(company_id=principal.tenant_id)


class DepartmentViewSet(viewsets.ModelViewSet):
    serializer_class = DepartmentSerializer
    module_code = "core"
    required_permission = "core.org.manage"

    def get_queryset(self):
        principal: AegisPrincipal = self.request.user
        if principal.is_super_admin:
            return Department.objects.select_related("branch")
        return Department.objects.select_related("branch").filter(branch__company_id=principal.tenant_id)
