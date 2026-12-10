from __future__ import annotations

from django.db import models

from cutx_common.models import TenantBranchScopedModel


class StoredFile(TenantBranchScopedModel):
    """
    Metadata record for a private object stored in Cloudflare R2 (`stored_files`).
    Protected by PostgreSQL Row-Level Security (`tenant_id`).
    """

    class Category(models.TextChoices):
        TECH_PACK = "tech_pack", "Tech Pack"
        MARKER_FILE = "marker_file", "Marker File"
        QC_PHOTO = "qc_photo", "QC Photo"
        ORDER_BOOK_IMPORT = "order_book_import", "Order Book Import"
        GATE_PASS = "gate_pass", "Gate Pass"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending Upload"
        UPLOADED = "uploaded", "Uploaded"
        DELETED = "deleted", "Deleted"

    entity_type = models.CharField(max_length=64, db_index=True)
    entity_id = models.UUIDField(null=True, blank=True, db_index=True)
    category = models.CharField(max_length=32, choices=Category.choices, default=Category.OTHER)
    original_filename = models.CharField(max_length=255)
    sanitized_filename = models.CharField(max_length=160)
    storage_key = models.CharField(max_length=512, unique=True)
    content_type = models.CharField(max_length=128)
    declared_size_bytes = models.PositiveBigIntegerField()
    confirmed_size_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    etag = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "stored_files"
        indexes = [
            models.Index(fields=["tenant_id", "entity_type", "entity_id"]),
            models.Index(fields=["tenant_id", "status"]),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.sanitized_filename} ({self.status})"
