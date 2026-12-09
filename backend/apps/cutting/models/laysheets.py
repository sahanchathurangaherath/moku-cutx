from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class LaySheet(TenantBranchScopedModel):
    """
    Versioned lay plan and roll sequence sheet.
    Supersedes rather than overwrites (`version_no`, `is_active_version`, `superseded_by`).
    Enforces Blueprint Lay QC clearance gate before cutting can start.
    """

    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        APPROVED = "approved", "Approved"
        ISSUED = "issued", "Issued"
        SPREADING = "spreading", "Spreading"
        LAY_QC = "lay_qc", "Lay QC"
        CUTTING = "cutting", "Cutting"
        COMPLETED = "completed", "Completed"
        HOLD = "hold", "On Hold"
        VOID = "void", "Void"
        OUT_OF_DATE = "out_of_date", "Out of Date"

    class MaterialStatus(models.TextChoices):
        VERIFIED = "verified", "Verified"
        MATERIAL_PENDING = "material_pending", "Material Pending"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="lay_sheets")
    cut = models.ForeignKey("cutting.Cut", on_delete=models.CASCADE, related_name="lay_sheets")
    cutting_table = models.ForeignKey(
        "cutting.CuttingTable", null=True, blank=True, on_delete=models.SET_NULL, related_name="lay_sheets"
    )
    cut_no = models.PositiveIntegerField(default=1)
    version_no = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    layering_type = models.CharField(max_length=20, default="without_joint")

    issued_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.UUIDField(null=True, blank=True)
    superseded_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL)
    is_active_version = models.BooleanField(default=True)

    match_priority = models.JSONField(default=list, blank=True)
    shrinkage_group = models.CharField(max_length=100, blank=True, default="")
    lay_qc_cleared = models.BooleanField(default=False)
    qc_exception_by = models.UUIDField(null=True, blank=True)
    qc_exception_reason = models.TextField(blank=True, default="")
    material_status = models.CharField(
        max_length=24, choices=MaterialStatus.choices, default=MaterialStatus.VERIFIED
    )
    manual_override_reason = models.TextField(blank=True, default="")

    reoptimization_run = models.ForeignKey(
        "cutting.ReoptimizationRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="lay_sheets"
    )

    class Meta:
        db_table = "lay_sheets"
        unique_together = [("cut", "version_no")]
        ordering = ["cut_no", "version_no"]


class LaySheetRollLine(TenantBranchScopedModel):
    """One fabric roll's exact allocation inside a LaySheet."""

    lay_sheet = models.ForeignKey(LaySheet, on_delete=models.CASCADE, related_name="lines")
    roll = models.ForeignKey("cutting.FabricRoll", on_delete=models.PROTECT, related_name="lay_sheet_lines")
    sequence_no = models.PositiveIntegerField()
    ply_count = models.PositiveIntegerField(default=0)
    cumulative_ply = models.PositiveIntegerField(default=0)
    qty_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    unusable_qty_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    balance_after_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    shade_group = models.CharField(max_length=64, blank=True, default="")
    cuttable_width_mm = models.PositiveIntegerField(default=1500)
    shrinkage_group = models.CharField(max_length=100, blank=True, default="")
    marker_point = models.ForeignKey(
        "cutting.MarkerPoint", null=True, blank=True, on_delete=models.SET_NULL
    )
    locked = models.BooleanField(default=False)

    class Meta:
        db_table = "lay_sheet_roll_lines"
        ordering = ["sequence_no"]


class CostComparison(TenantBranchScopedModel):
    """Worst-case (max waste) vs. optimized (min waste) fabric saving record."""

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="cost_comparisons")
    worst_used_qty_m = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    worst_unusable_qty_m = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    worst_cost = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    optimized_used_qty_m = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    optimized_unusable_qty_m = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    optimized_cost = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    saving_amount = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    saving_percent = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField(max_length=8, default="USD")
    rate_source = models.CharField(max_length=20, default="none")
    detail = models.JSONField(default=dict, blank=True)
    optimized_sheet_ids = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "cost_comparisons"
        ordering = ["-created_at"]
