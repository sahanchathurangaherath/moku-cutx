from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel
from apps.cutting.services import units


class FabricPool(TenantBranchScopedModel):
    """
    Shared fabric pool for a Main OC (`main_oc_no`).
    Ported from Moku-RSM-backend `MainOrder`: multiple sales orders can draw
    fabric from the same main OC pool.
    """

    main_oc_no = models.CharField(max_length=100, db_index=True)
    fabric_code = models.CharField(max_length=64, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "fabric_pools"
        unique_together = [("tenant_id", "main_oc_no")]
        ordering = ["main_oc_no"]

    def __str__(self) -> str:
        return self.main_oc_no


class FabricAllocation(TenantBranchScopedModel):
    """
    Fabric budget ceiling one sales order is allowed to draw from its FabricPool.
    Ported from Moku-RSM-backend `FabricAllocation`.
    """

    fabric_pool = models.ForeignKey(
        FabricPool, on_delete=models.CASCADE, related_name="allocations", null=True, blank=True
    )
    order_book_id = models.UUIDField(db_index=True)
    sales_order_no = models.CharField(max_length=64, db_index=True)
    allowance_percent = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("2.00"))
    approved_extra_qty_m = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"))
    revised_qty_m = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)

    class Meta:
        db_table = "fabric_allocations"
        unique_together = [("tenant_id", "order_book_id")]
        ordering = ["sales_order_no"]


class FabricRoll(TenantBranchScopedModel):
    """
    Unified Fabric Roll master in schema `cms`.
    New rolls default to `qc_hold` until a PASSED RollInspection clears them.
    """

    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        QC_HOLD = "qc_hold", "QC Hold"
        AVAILABLE = "available", "Available"
        RESERVED = "reserved", "Reserved"
        ISSUED = "issued", "Issued"
        DEPLETED = "depleted", "Depleted"
        RETURNED = "returned", "Returned"
        REJECTED = "rejected", "Rejected"

    roll_code = models.CharField(max_length=64, db_index=True)
    fabric_code = models.CharField(max_length=64, db_index=True)
    fabric_pool = models.ForeignKey(
        FabricPool, on_delete=models.SET_NULL, null=True, blank=True, related_name="rolls"
    )
    main_oc_no = models.CharField(max_length=100, blank=True, default="", db_index=True)
    style_code = models.CharField(max_length=64, blank=True, default="")
    color_name = models.CharField(max_length=100, blank=True, default="")
    item_description = models.CharField(max_length=1000, blank=True, default="")
    batch_no = models.CharField(max_length=100, blank=True, default="")
    barcode = models.CharField(max_length=100, blank=True, default="")

    shade_group = models.CharField(max_length=64, default="A", db_index=True)
    shrinkage_group = models.CharField(max_length=100, blank=True, default="", db_index=True)
    marker_type = models.CharField(max_length=64, blank=True, default="normal_marker")

    # Width in millimetres (canonical) + flag indicating whether measured during QC
    nominal_width_mm = models.PositiveIntegerField(default=1500)
    cuttable_width_mm = models.PositiveIntegerField(default=1500)
    width_verified = models.BooleanField(default=False)

    # Canonical lengths in metres (Decimal-only)
    unit = models.CharField(max_length=20, choices=units.UNIT_CHOICES, default=units.METRE)
    tag_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    real_length_m = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    used_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    unusable_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    available_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))

    # Optional weight-to-length conversion (FR-02)
    weight_kg = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    gsm = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    approved_m_per_kg_factor = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)

    cost_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    cost_currency = models.CharField(max_length=8, default="USD")
    location = models.CharField(max_length=100, blank=True, default="")
    is_active = models.BooleanField(default=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QC_HOLD)
    remarks = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "fabric_rolls"
        unique_together = [("tenant_id", "roll_code")]
        ordering = ["roll_code"]

    def recalculate_available(self) -> Decimal:
        """Compute available length from tag/real length minus used & unusable."""
        base = self.real_length_m if self.real_length_m is not None else self.tag_length_m
        if base > Decimal("0"):
            avail = base - (self.used_length_m or Decimal("0")) - (self.unusable_length_m or Decimal("0"))
            self.available_length_m = max(avail, Decimal("0.0000")).quantize(Decimal("0.0001"))
        return self.available_length_m

    def derive_length_from_weight(self) -> Decimal | None:
        """Convert weight-only rolls to canonical metres using an approved m/kg factor (FR-02)."""
        if self.weight_kg and self.approved_m_per_kg_factor:
            if self.weight_kg > Decimal("0") and self.approved_m_per_kg_factor > Decimal("0"):
                return (Decimal(self.weight_kg) * Decimal(self.approved_m_per_kg_factor)).quantize(
                    Decimal("0.0001")
                )
        return None

    def save(self, *args, **kwargs) -> None:
        if self.tag_length_m == Decimal("0"):
            if self.available_length_m > Decimal("0"):
                self.tag_length_m = self.available_length_m
            else:
                derived = self.derive_length_from_weight()
                if derived is not None:
                    self.tag_length_m = derived
                    self.available_length_m = derived
        super().save(*args, **kwargs)


class RollInspection(TenantBranchScopedModel):
    """4-point fabric roll inspection gate prior to spreading/sequencing."""

    class Result(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"

    roll = models.ForeignKey(FabricRoll, on_delete=models.CASCADE, related_name="inspections")
    actual_width_mm = models.PositiveIntegerField(default=1500)
    selvedge_allowance_mm = models.PositiveIntegerField(default=0)
    actual_length_m = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    defect_points = models.PositiveIntegerField(default=0)
    defect_map = models.JSONField(default=list, blank=True)
    shade_verified = models.BooleanField(default=True)
    shrinkage_group_verified = models.CharField(max_length=100, blank=True, default="")
    result = models.CharField(max_length=16, choices=Result.choices, default=Result.PASSED)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "roll_inspections"
        ordering = ["-created_at"]


class RollLedger(TenantBranchScopedModel):
    """Append-only immutable fabric roll ledger (Decimal math, zero in-place deletes)."""

    class EntryType(models.TextChoices):
        RECEIPT = "RECEIPT", "Initial Roll Receipt"
        RESERVE = "RESERVE", "Planned Lay Reservation"
        SEQUENCE = "SEQUENCE", "Sequence Allocation"
        ISSUE = "ISSUE", "Atomic Issue to Cut Order / Lay"
        ACTUAL = "ACTUAL", "Actual Floor Capture"
        RETURN_END_BIT = "RETURN_END_BIT", "End-Bit / Remnant Return"
        SCRAP = "SCRAP", "Scrap / Damage Write-Off"
        VARIANCE = "VARIANCE", "Variance Correction"
        RESET = "RESET", "Reservation Reset"
        REPLAN = "REPLAN", "Re-optimization Adjustment"
        ADJUSTMENT = "ADJUSTMENT", "Authorized Inventory Adjustment"

    roll = models.ForeignKey(FabricRoll, on_delete=models.PROTECT, related_name="ledger_entries")
    entry_type = models.CharField(max_length=20, choices=EntryType.choices)
    delta_length_m = models.DecimalField(max_digits=12, decimal_places=4)
    planned_qty_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    actual_qty_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    variance_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    balance_after_m = models.DecimalField(max_digits=12, decimal_places=4)
    reference_no = models.CharField(max_length=64, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "roll_ledger"
        ordering = ["-created_at"]

    def delete(self, *args, **kwargs):  # type: ignore[override]
        raise ValueError("RollLedger entries are immutable and cannot be deleted.")
