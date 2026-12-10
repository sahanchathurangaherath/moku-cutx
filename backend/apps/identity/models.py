from __future__ import annotations

from decimal import Decimal
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager
from django.db import models

from cutx_common.models import BaseUUIDModel, TimeStampedModel


class Company(BaseUUIDModel, TimeStampedModel):
    """Top-level Tenant (Buyer Company), e.g. Acme Apparel Ltd."""

    code = models.CharField(max_length=32, unique=True, db_index=True)
    name = models.CharField(max_length=150)
    is_active = models.BooleanField(default=True)

    # RMS / Cutting defaults (ported from Moku-RSM-backend tenants.Company)
    roll_width_unit = models.CharField(max_length=16, default="Mm")
    length_unit = models.CharField(max_length=16, default="Mtrs")
    roll_match_priority = models.JSONField(default=list, blank=True)
    allow_marker_variant_swap = models.BooleanField(default=False)
    pool_rolls_across_orders = models.BooleanField(default=False)
    default_cost_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    currency = models.CharField(max_length=8, default="USD")

    class Meta:
        db_table = "companies"
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} — {self.name}"


class Branch(BaseUUIDModel, TimeStampedModel):
    """Factory / Plant operating under a Company, e.g. Katunayake Plant."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="branches")
    code = models.CharField(max_length=32, db_index=True)
    name = models.CharField(max_length=150)
    timezone = models.CharField(max_length=64, default="Asia/Colombo")
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "branches"
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.company.code}/{self.code} — {self.name}"


class Department(BaseUUIDModel, TimeStampedModel):
    """
    Factory Department under a Branch (e.g. CUTTING, EMBELLISHMENT, SEWING, FINISHING).
    Used as an RBAC permission scope — NOT a hard DB row filter — so bundles can hand off
    cleanly across Cutting -> Embellishment -> Sewing -> Finishing within the same Branch.
    """

    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="departments")
    code = models.CharField(max_length=32, db_index=True)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "departments"
        unique_together = [("branch", "code")]
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.branch.code}/{self.code}"


class TenantEntitlement(BaseUUIDModel, TimeStampedModel):
    """Tenant-level subscription entitlement deciding which ERP/AI modules a Company owns."""

    class Status(models.TextChoices):
        TRIAL = "trial", "Trial"
        ACTIVE = "active", "Active"
        GRACE = "grace", "Grace"
        READ_ONLY = "read_only", "Read Only"
        LOCKED = "locked", "Locked"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="entitlements")
    module_code = models.CharField(max_length=32, db_index=True)  # core, cms, ems, inventory, ai
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "tenant_entitlements"
        unique_together = [("company", "module_code")]
        ordering = ["company", "module_code"]

    @property
    def is_usable(self) -> bool:
        return self.status in {self.Status.TRIAL, self.Status.ACTIVE, self.Status.GRACE}

    def __str__(self) -> str:
        return f"{self.company.code}:{self.module_code} ({self.status})"


class CoreUserManager(BaseUserManager["CoreUser"]):
    def create_user(self, email: str, password: str | None = None, **extra_fields: object) -> CoreUser:
        if not email:
            raise ValueError("Email address is required.")
        normalized = self.normalize_email(email).lower()
        user = self.model(email=normalized, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str, **extra_fields: object) -> CoreUser:
        extra_fields.setdefault("is_super_admin", True)
        extra_fields.setdefault("is_active", True)
        return self.create_user(email=email, password=password, **extra_fields)


class CoreUser(AbstractBaseUser, BaseUUIDModel, TimeStampedModel):
    """Central user table (`core.users`) shared across all ORIGIN CUTX microservices."""

    email = models.EmailField(unique=True, db_index=True)
    full_name = models.CharField(max_length=150, blank=True, default="")
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="users",
        null=True,
        blank=True,
        help_text="Null only for platform Super Admins.",
    )
    is_super_admin = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    # Brute-force login lockout & session revocation counter
    failed_login_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    last_failed_login_at = models.DateTimeField(null=True, blank=True)
    token_version = models.PositiveIntegerField(default=1)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    objects = CoreUserManager()

    class Meta:
        db_table = "users"
        ordering = ["email"]

    def __str__(self) -> str:
        return self.email


class Permission(BaseUUIDModel, TimeStampedModel):
    """Fine-grained permission code: `<module>.<resource>.<action>`."""

    code = models.CharField(max_length=100, unique=True, db_index=True)
    module_code = models.CharField(max_length=32, db_index=True)
    description = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "permissions"
        ordering = ["code"]

    def __str__(self) -> str:
        return self.code


class Role(BaseUUIDModel, TimeStampedModel):
    """Named role bundling a set of permission codes (global template or company-custom)."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="roles",
        null=True,
        blank=True,
        help_text="Null means a platform-wide role template.",
    )
    code = models.CharField(max_length=64, db_index=True)
    name = models.CharField(max_length=120)
    permissions = models.ManyToManyField(Permission, related_name="roles", blank=True)

    class Meta:
        db_table = "roles"
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self) -> str:
        scope = self.company.code if self.company else "GLOBAL"
        return f"{scope}:{self.code}"


class UserBranchDepartmentRole(BaseUUIDModel, TimeStampedModel):
    """Binds a User to a specific (Company, Branch, Department, Role) context."""

    user = models.ForeignKey(CoreUser, on_delete=models.CASCADE, related_name="role_assignments")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="role_assignments")
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="role_assignments")
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name="role_assignments")
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="user_assignments")

    class Meta:
        db_table = "user_branch_dept_roles"
        unique_together = [("user", "branch", "department", "role")]
        indexes = [
            models.Index(fields=["user", "company", "branch"]),
        ]

    def __str__(self) -> str:
        return f"{self.user.email} @ {self.branch.code}/{self.department.code} ({self.role.code})"


class RefreshToken(BaseUUIDModel, TimeStampedModel):
    """
    Opaque rotating refresh token record (`auth_refresh_tokens`).
    Stores only the peppered HMAC-SHA256 hash — raw token is never persisted.
    Tokens in the same login chain share `family_id` so replay of an already-rotated
    token revokes the entire session family.
    """

    user = models.ForeignKey(CoreUser, on_delete=models.CASCADE, related_name="refresh_tokens")
    family_id = models.UUIDField(default=uuid.uuid4, db_index=True)
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    branch_id = models.UUIDField(null=True, blank=True)
    department_id = models.UUIDField(null=True, blank=True)
    token_version = models.PositiveIntegerField(default=1)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    replaced_by = models.OneToOneField(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="replaces",
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "auth_refresh_tokens"
        indexes = [
            models.Index(fields=["user", "revoked_at"]),
            models.Index(fields=["family_id", "revoked_at"]),
        ]
        ordering = ["-created_at"]

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    def __str__(self) -> str:
        return f"RefreshToken({self.user.email}, family={self.family_id})"
