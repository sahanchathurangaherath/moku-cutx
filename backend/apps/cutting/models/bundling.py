from __future__ import annotations

import json

from django.db import models

from aegis_common.events import OutboxEventBase
from aegis_common.models import TenantBranchScopedModel


class CutBundle(TenantBranchScopedModel):
    """
    Global Bundle ID minted by CMS with auto-generated QR & barcode payloads,
    component completeness tracking, multi-route dispatch, and receipt confirmation.
    """

    class Status(models.TextChoices):
        CUT = "cut", "Cut"
        CREATED = "created", "Created"
        QC_VERIFIED = "qc_verified", "QC Verified"
        READY = "ready", "Ready"
        READY_FOR_EMS = "ready_for_ems", "Ready for EMS"
        ISSUED = "issued", "Issued / Dispatched"
        SENT_TO_EMS = "sent_to_ems", "Sent to EMS"
        RECEIVED = "received", "Received at Destination"
        RETURNED = "returned", "Returned from EMS"
        HOLD = "hold", "Discrepancy Hold"

    class RouteDestination(models.TextChoices):
        EMS = "ems", "Embellishment (EMS)"
        FUSING = "fusing", "Fusing"
        SEWING = "sewing", "Sewing Line"

    bundle_code = models.CharField(max_length=64, db_index=True)
    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="bundles")
    lay_sheet = models.ForeignKey(
        "cutting.LaySheet", on_delete=models.SET_NULL, null=True, blank=True, related_name="bundles"
    )
    cut_batch = models.ForeignKey(
        "cutting.CutBatch", on_delete=models.SET_NULL, null=True, blank=True, related_name="bundles"
    )
    size_code = models.CharField(max_length=16)
    shade_group = models.CharField(max_length=64, blank=True, default="")
    quantity = models.PositiveIntegerField()

    required_components = models.JSONField(default=list, blank=True)
    verified_components = models.JSONField(default=list, blank=True)
    route_destination = models.CharField(
        max_length=16, choices=RouteDestination.choices, default=RouteDestination.SEWING
    )

    barcode_value = models.CharField(max_length=96, blank=True, default="")
    qr_payload = models.TextField(blank=True, default="")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CUT)

    dispatched_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    received_qty = models.PositiveIntegerField(null=True, blank=True)
    discrepancy_notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "cut_bundles"
        unique_together = [("tenant_id", "bundle_code")]
        ordering = ["bundle_code"]

    @property
    def is_complete(self) -> bool:
        if not self.required_components:
            return True
        return set(self.required_components).issubset(set(self.verified_components or []))

    def save(self, *args, **kwargs) -> None:
        if not self.barcode_value:
            self.barcode_value = f"AEGIS-{self.bundle_code}"
        if not self.qr_payload:
            self.qr_payload = json.dumps(
                {
                    "bundle_code": self.bundle_code,
                    "cut_order_no": self.cut_order.cut_order_no,
                    "sales_order_no": self.cut_order.sales_order_no,
                    "size_code": self.size_code,
                    "shade_group": self.shade_group,
                    "quantity": self.quantity,
                },
                sort_keys=True,
            )
        super().save(*args, **kwargs)


class CMSOutboxEvent(OutboxEventBase):
    class Meta:
        db_table = "outbox_events"
        ordering = ["created_at"]


class GarmentBundle(TenantBranchScopedModel):
    """Parent garment bundle grouping a contiguous garment sequence range (FR-12)."""

    garment_bundle_code = models.CharField(max_length=80, db_index=True)
    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="garment_bundles")
    lay_sheet = models.ForeignKey("cutting.LaySheet", on_delete=models.CASCADE, related_name="garment_bundles")
    cut_batch = models.ForeignKey("cutting.CutBatch", on_delete=models.CASCADE, related_name="garment_bundles")
    color_name = models.CharField(max_length=100, blank=True, default="")
    size_code = models.CharField(max_length=16, db_index=True)
    shade_group = models.CharField(max_length=64, blank=True, default="")
    sequence_start = models.PositiveIntegerField()
    sequence_end = models.PositiveIntegerField()
    garment_qty = models.PositiveIntegerField()

    class Meta:
        db_table = "garment_bundles"
        unique_together = [("tenant_id", "garment_bundle_code")]
        ordering = ["cut_order", "size_code", "sequence_start"]

    def __str__(self) -> str:
        return f"{self.garment_bundle_code} ({self.size_code}: {self.sequence_start}-{self.sequence_end})"


class ComponentBundle(TenantBranchScopedModel):
    """Immutable component-level barcode linked to a parent GarmentBundle (FR-12, FR-13, BR-11..13)."""

    class Location(models.TextChoices):
        CUTTING = "cutting", "Cutting Floor"
        EMB_READY = "emb_ready", "Embellishment Ready Area"
        IN_TRANSIT = "in_transit", "In Transit"
        SUPPLIER_WIP = "supplier_wip", "Supplier WIP"
        CPI_PENDING = "cpi_pending", "CPI Inspection Pending"
        SUPERMARKET = "supermarket", "Cutting Supermarket"
        SEWING_ISSUED = "sewing_issued", "Issued to Sewing"
        HOLD = "hold", "Quality / Discrepancy Hold"
        RETIRED = "retired", "Retired (Split / Merged / Replaced)"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        IN_TRANSIT = "in_transit", "In Transit"
        HOLD = "hold", "On Hold"
        COMPLETED = "completed", "Completed"
        RETIRED = "retired", "Retired"

    class LabelStatus(models.TextChoices):
        ACTIVE = "active", "Active"
        RETIRED = "retired", "Retired"

    component_bundle_code = models.CharField(max_length=96, db_index=True)
    garment_bundle = models.ForeignKey(GarmentBundle, on_delete=models.CASCADE, related_name="component_bundles")
    component_code = models.CharField(max_length=32, db_index=True)
    component_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField()
    sequence_start = models.PositiveIntegerField()
    sequence_end = models.PositiveIntegerField()
    route_revision = models.PositiveIntegerField(default=1)
    requires_embellishment = models.BooleanField(default=False)

    current_location = models.CharField(max_length=24, choices=Location.choices, default=Location.CUTTING)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    label_status = models.CharField(max_length=16, choices=LabelStatus.choices, default=LabelStatus.ACTIVE)

    split_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="split_children"
    )
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="merged_sources"
    )

    class Meta:
        db_table = "component_bundles"
        unique_together = [("tenant_id", "component_bundle_code")]
        ordering = ["component_bundle_code"]

    def __str__(self) -> str:
        return f"{self.component_bundle_code} ({self.quantity} pcs @ {self.current_location})"


class BundleMovementLedger(TenantBranchScopedModel):
    """Append-only immutable scan movement ledger with idempotent transaction_id (BR-11)."""

    transaction_id = models.CharField(max_length=128, unique=True, db_index=True)
    component_bundle = models.ForeignKey(ComponentBundle, on_delete=models.PROTECT, related_name="movements")
    from_location = models.CharField(max_length=24)
    to_location = models.CharField(max_length=24)
    qty = models.PositiveIntegerField()
    source_doc_type = models.CharField(max_length=64, blank=True, default="")
    source_doc_id = models.CharField(max_length=128, blank=True, default="")
    actor_id = models.UUIDField(null=True, blank=True)
    scanned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "bundle_movement_ledger"
        ordering = ["scanned_at"]

    def delete(self, *args, **kwargs):
        raise ValueError("BundleMovementLedger is append-only and cannot be deleted (BR-11).")


class BarcodeReprintLog(TenantBranchScopedModel):
    """Audit log for barcode label reprints — reuses existing ID without adding stock (BR-13)."""

    component_bundle = models.ForeignKey(ComponentBundle, on_delete=models.CASCADE, related_name="reprint_logs")
    reprinted_by = models.UUIDField(null=True, blank=True)
    reason = models.CharField(max_length=255)
    reprinted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "barcode_reprint_logs"
        ordering = ["-reprinted_at"]
