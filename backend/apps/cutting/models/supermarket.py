from __future__ import annotations

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class SupermarketStock(TenantBranchScopedModel):
    """
    Accepted component stock in the Cutting Supermarket tracked by exact garment sequence IDs
    (FR-18, BR-17, BR-18, U12).
    """

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        RESERVED = "reserved", "Reserved for Sewing"
        ISSUED = "issued", "Issued to Sewing"
        HELD = "held", "On Hold"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="supermarket_stocks")
    component_bundle = models.OneToOneField(
        "cutting.ComponentBundle", on_delete=models.PROTECT, related_name="supermarket_stock"
    )
    component_code = models.CharField(max_length=32, db_index=True)
    size_code = models.CharField(max_length=16, db_index=True)
    shade_group = models.CharField(max_length=64, blank=True, default="", db_index=True)
    bin_location = models.CharField(max_length=64, blank=True, default="SM-A1")

    available_sequence_ids = models.JSONField(default=list, blank=True)
    reserved_sequence_ids = models.JSONField(default=list, blank=True)
    issued_sequence_ids = models.JSONField(default=list, blank=True)
    held_sequence_ids = models.JSONField(default=list, blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE)

    class Meta:
        db_table = "supermarket_stocks"
        ordering = ["cut_order", "size_code", "component_code"]

    def __str__(self) -> str:
        return f"{self.cut_order.cut_order_no}/{self.component_code}/{self.size_code} ({len(self.available_sequence_ids)} avail)"


class SewingIssue(TenantBranchScopedModel):
    """Atomic release of matched complete garment sets from Cutting Supermarket to a Sewing Line (FR-19, U13)."""

    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserved"
        ISSUED = "issued", "Issued"
        PARTIALLY_RETURNED = "partially_returned", "Partially Returned"

    issue_no = models.CharField(max_length=64, db_index=True)
    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="sewing_issues")
    sewing_line_code = models.CharField(max_length=64, db_index=True)
    sewing_plan_date = models.DateField(null=True, blank=True)
    size_code = models.CharField(max_length=16)
    shade_group = models.CharField(max_length=64, blank=True, default="")
    complete_sets_qty = models.PositiveIntegerField()
    issued_sequence_ids = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.ISSUED)

    class Meta:
        db_table = "sewing_issues"
        unique_together = [("tenant_id", "issue_no")]
        ordering = ["-created_at"]


class SewingIssueLine(TenantBranchScopedModel):
    """Component-level deduction line belonging to a SewingIssue (BR-19)."""

    sewing_issue = models.ForeignKey(SewingIssue, on_delete=models.CASCADE, related_name="lines")
    supermarket_stock = models.ForeignKey(SupermarketStock, on_delete=models.PROTECT, related_name="sewing_issue_lines")
    component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", on_delete=models.PROTECT, related_name="sewing_issue_lines"
    )
    component_code = models.CharField(max_length=32)
    issued_qty = models.PositiveIntegerField()
    sequence_ids = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "sewing_issue_lines"
        ordering = ["component_code"]


class SupermarketMovementLedger(TenantBranchScopedModel):
    """Append-only immutable Cutting Supermarket movement ledger (BR-19, BR-20)."""

    class MovementType(models.TextChoices):
        RECEIPT_DIRECT = "RECEIPT_DIRECT", "Direct Receipt from Cutting"
        RECEIPT_CPI = "RECEIPT_CPI", "Receipt after Final CPI Pass"
        RECEIPT_RECUT = "RECEIPT_RECUT", "Receipt from Recut Replacement"
        RESERVE_SEWING = "RESERVE_SEWING", "Reserved for Sewing Line"
        ISSUE_SEWING = "ISSUE_SEWING", "Issued to Sewing Line"
        RETURN_FROM_SEWING = "RETURN_FROM_SEWING", "Returned from Sewing Line"

    supermarket_stock = models.ForeignKey(SupermarketStock, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=24, choices=MovementType.choices)
    qty = models.IntegerField()
    sequence_ids = models.JSONField(default=list, blank=True)
    reference_no = models.CharField(max_length=100, blank=True, default="")
    actor_id = models.UUIDField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "supermarket_movement_ledger"
        ordering = ["created_at"]

    def delete(self, *args, **kwargs):
        raise ValueError("SupermarketMovementLedger is append-only and cannot be deleted.")
