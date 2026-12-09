from __future__ import annotations

import uuid

from django.db import models


class BaseUUIDModel(models.Model):
    """Abstract base model using an immutable UUIDv4 primary key."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class TimeStampedModel(models.Model):
    """Abstract base model tracking UTC creation and update timestamps."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class AuditMixin(models.Model):
    """Tracks who created/updated a record and the request correlation ID."""

    created_by = models.UUIDField(null=True, blank=True, db_index=True)
    updated_by = models.UUIDField(null=True, blank=True)
    correlation_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        abstract = True


class VersionMixin(models.Model):
    """Optimistic locking counter to prevent silent concurrent overwrites (409 Conflict)."""

    version = models.PositiveIntegerField(default=1)

    class Meta:
        abstract = True


class TenantBranchScopedModel(BaseUUIDModel, TimeStampedModel, AuditMixin, VersionMixin):
    """
    Standard base model for all tenant-owned ERP records.

    RLS Policy Rule (ORIGIN ADR 0001):
      - Rows are isolated by `tenant_id` (Company) and `branch_id` (Factory/Plant).
      - Department is an RBAC permission scope, NOT a hard row filter, so bundles
        and documents can hand off cleanly across Cutting -> Embellishment -> Sewing.
    """

    tenant_id = models.UUIDField(db_index=True)
    branch_id = models.UUIDField(db_index=True)

    class Meta:
        abstract = True
