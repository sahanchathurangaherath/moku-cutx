from __future__ import annotations

from typing import Any

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from apps.identity.models import (
    Branch,
    Company,
    CoreUser,
    Department,
    Role,
    TenantEntitlement,
    UserBranchDepartmentRole,
)
from apps.identity.serializers import (
    CompanySerializer,
    CreateTenantUserSerializer,
    TenantEntitlementSerializer,
)


class IsSuperAdmin(permissions.BasePermission):
    def has_permission(self, request: Request, _view: Any) -> bool:
        user = request.user
        if isinstance(user, AegisPrincipal) and user.is_super_admin:
            return True
        raise PermissionDenied(detail={"code": "SUPER_ADMIN_REQUIRED"})


class CompanyConsoleViewSet(viewsets.ModelViewSet):
    """Super Admin API to onboard and manage buyer Companies (Tenants)."""

    serializer_class = CompanySerializer
    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]
    queryset = Company.objects.all()


class EntitlementConsoleViewSet(viewsets.ModelViewSet):
    """Super Admin API to activate, suspend, or lock modules (`cms`, `ems`, `ai`) per Company."""

    serializer_class = TenantEntitlementSerializer
    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]
    queryset = TenantEntitlement.objects.select_related("company")


class TenantUserCreateView(APIView):
    """Tenant Admin (or Super Admin) API to create a factory user + assign (Branch, Dept, Role)."""

    module_code = "core"
    required_permission = "core.org.manage"

    @extend_schema(request=CreateTenantUserSerializer)
    @transaction.atomic
    def post(self, request: Request) -> Response:
        principal: AegisPrincipal = request.user
        ser = CreateTenantUserSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        branch = Branch.objects.select_related("company").filter(id=data["branch_id"]).first()
        dept = Department.objects.filter(id=data["department_id"], branch=branch).first() if branch else None
        if not branch or not dept:
            return Response({"detail": "Invalid branch_id or department_id."}, status=status.HTTP_400_BAD_REQUEST)

        if not principal.is_super_admin and str(branch.company_id) != str(principal.tenant_id):
            return Response({"detail": "Cannot create users in another company."}, status=status.HTTP_403_FORBIDDEN)

        role = Role.objects.filter(code=data["role_code"]).first()
        if not role:
            return Response({"detail": f"Unknown role_code '{data['role_code']}'."}, status=status.HTTP_400_BAD_REQUEST)

        if CoreUser.objects.filter(email=data["email"].lower()).exists():
            return Response({"detail": "A user with this email already exists."}, status=status.HTTP_409_CONFLICT)

        user = CoreUser.objects.create_user(
            email=data["email"],
            password=data["password"],
            full_name=data.get("full_name", ""),
            company=branch.company,
            is_active=True,
        )
        UserBranchDepartmentRole.objects.create(
            user=user,
            company=branch.company,
            branch=branch,
            department=dept,
            role=role,
        )
        return Response(
            {
                "id": str(user.id),
                "email": user.email,
                "company_code": branch.company.code,
                "branch_code": branch.code,
                "department_code": dept.code,
                "role_code": role.code,
            },
            status=status.HTTP_201_CREATED,
        )
