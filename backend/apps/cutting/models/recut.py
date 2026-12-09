from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class RecutLine(TenantBranchScopedModel):
    """Per-bundle / garment-position recut shortage line (FR-20, RC-01, RC-U02)."""

    recut_request = models.ForeignKey("cutting.RecutRequest", on_delete=models.CASCADE, related_name="lines")
    original_component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", null=True, blank=True, on_delete=models.SET_NULL, related_name="recut_lines"
    )
    component_code = models.CharField(max_length=32)
    size_code = models.CharField(max_length=16)
    affected_sequence_ids = models.JSONField(default=list, blank=True)
    confirmed_shortage_qty = models.PositiveIntegerField()
    approved_qty = models.PositiveIntegerField(default=0)
    accepted_replacement_qty = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "recut_lines"
        ordering = ["created_at"]

    @property
    def remaining_qty(self) -> int:
        target = self.approved_qty or self.confirmed_shortage_qty
        return max(0, int(target) - int(self.accepted_replacement_qty))


class RecutDocket(TenantBranchScopedModel):
    """Dedicated Recut Work Instruction (RD-0001) — never inflates CutOrder.planned_qty (RC-U05, RC-U10)."""

    class Status(models.TextChoices):
        MATERIAL_PENDING = "material_pending", "Material Pending"
        PLANNED = "planned", "Planned"
        IN_PROGRESS = "in_progress", "In Progress"
        QC_PENDING = "qc_pending", "QC Pending"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    docket_no = models.CharField(max_length=64, db_index=True)
    recut_request = models.ForeignKey("cutting.RecutRequest", on_delete=models.CASCADE, related_name="dockets")
    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="recut_dockets")
    marker = models.ForeignKey("cutting.Marker", on_delete=models.PROTECT, related_name="recut_dockets")
    output_per_ply = models.PositiveIntegerField(default=1)
    planned_plies = models.PositiveIntegerField(default=1)
    planned_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    allocated_roll = models.ForeignKey(
        "cutting.FabricRoll", null=True, blank=True, on_delete=models.SET_NULL, related_name="recut_dockets"
    )
    reserved_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PLANNED)

    class Meta:
        db_table = "recut_dockets"
        unique_together = [("tenant_id", "docket_no")]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.docket_no} ({self.status})"


class ReplacementLink(TenantBranchScopedModel):
    """Traceability link between original shortage bundle/positions and new replacement barcode (RC-U07..09)."""

    recut_line = models.ForeignKey(RecutLine, on_delete=models.CASCADE, related_name="replacement_links")
    original_component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", null=True, blank=True, on_delete=models.SET_NULL, related_name="replaced_by_links"
    )
    replacement_component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", on_delete=models.PROTECT, related_name="replacement_for_links"
    )
    replaced_sequence_ids = models.JSONField(default=list, blank=True)
    accepted_qty = models.PositiveIntegerField(default=0)
    reconciled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "replacement_links"
        ordering = ["-created_at"]
