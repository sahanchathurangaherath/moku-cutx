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
