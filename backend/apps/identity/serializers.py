from __future__ import annotations

from rest_framework import serializers

from apps.identity.models import Branch, Company, Department, TenantEntitlement


class LoginRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    branch_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)


class RefreshTokenRequestSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(required=False, allow_blank=True, write_only=True)


class LogoutRequestSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(required=False, allow_blank=True, write_only=True)
    all_sessions = serializers.BooleanField(required=False, default=False)


class SwitchContextSerializer(serializers.Serializer):
    branch_id = serializers.UUIDField()
    department_id = serializers.UUIDField()


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "code", "name", "timezone", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class DepartmentSerializer(serializers.ModelSerializer):
    branch_id = serializers.UUIDField(source="branch.id", read_only=True)

    class Meta:
        model = Department
        fields = ["id", "branch", "branch_id", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "branch_id", "created_at"]


class CompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = ["id", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class TenantEntitlementSerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantEntitlement
        fields = ["id", "company", "module_code", "status", "starts_on", "ends_on", "created_at"]
        read_only_fields = ["id", "created_at"]


class CreateTenantUserSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(min_length=8, write_only=True)
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    branch_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    role_code = serializers.CharField(max_length=64)
