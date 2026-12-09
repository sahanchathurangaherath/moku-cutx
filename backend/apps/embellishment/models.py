from __future__ import annotations

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class ComponentRoute(TenantBranchScopedModel):
    """
    Approved component routing snapshot synced from Moku-ems-backend (`external_ems_dev_id`).
    Determines whether a component goes directly to Cutting Supermarket or through EMS operations (FR-14).
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        SUPERSEDED = "superseded", "Superseded"

    external_ems_dev_id = models.CharField(max_length=128, blank=True, default="", db_index=True)
    style_code = models.CharField(max_length=64, db_index=True)
    revision = models.PositiveIntegerField(default=1)
    color_name = models.CharField(max_length=100, blank=True, default="")
    component_code = models.CharField(max_length=32, db_index=True)
    is_direct_to_supermarket = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.APPROVED)

    class Meta:
        db_table = "ems_component_routes"
        unique_together = [("tenant_id", "style_code", "revision", "color_name", "component_code")]
        ordering = ["style_code", "component_code", "-revision"]

    def __str__(self) -> str:
        return f"{self.style_code}/{self.component_code} rev {self.revision}"


class ComponentRouteStep(TenantBranchScopedModel):
    """Ordered embellishment operation step (e.g., 1: Printing -> 2: Embroidery) (FR-14, BR-15)."""

    route = models.ForeignKey(ComponentRoute, on_delete=models.CASCADE, related_name="steps")
    step_order = models.PositiveIntegerField()
    operation_name = models.CharField(max_length=64, db_index=True)
    vendor_code = models.CharField(max_length=64, db_index=True)
    vendor_name = models.CharField(max_length=150, blank=True, default="")
    artwork_id = models.CharField(max_length=64, blank=True, default="")
    artwork_revision = models.CharField(max_length=32, blank=True, default="1")
    lead_time_hours = models.PositiveIntegerField(default=24)
    requires_cpi = models.BooleanField(default=True)

    class Meta:
        db_table = "ems_component_route_steps"
        unique_together = [("route", "step_order")]
        ordering = ["route", "step_order"]

    def __str__(self) -> str:
        return f"Step {self.step_order}: {self.operation_name} ({self.vendor_code})"


class EmbellishmentReadyItem(TenantBranchScopedModel):
    """Embellishment Ready Area queue holding bundles awaiting dispatch for their current operation (FR-14)."""

    class Status(models.TextChoices):
        READY = "ready", "Ready for Dispatch"
        DISPATCHED = "dispatched", "Dispatched"
        COMPLETED = "completed", "Completed"
        HOLD = "hold", "On Hold"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="ems_ready_items")
    component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", on_delete=models.CASCADE, related_name="ems_ready_items"
    )
    route = models.ForeignKey(ComponentRoute, on_delete=models.PROTECT, related_name="ready_items")
    route_step = models.ForeignKey(ComponentRouteStep, on_delete=models.PROTECT, related_name="ready_items")
    current_step_order = models.PositiveIntegerField(default=1)
    pending_qty = models.PositiveIntegerField()
    due_date = models.DateField(null=True, blank=True)
    hold_reason = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.READY)

    class Meta:
        db_table = "ems_ready_items"
        ordering = ["due_date", "created_at"]


class GatePass(TenantBranchScopedModel):
    """Multi-OC Embellishment Gate Pass for dispatching bundles to an internal/external supplier (FR-15, U08)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        DISPATCHED = "dispatched", "Dispatched"
        PARTIALLY_RETURNED = "partially_returned", "Partially Returned"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    gate_pass_no = models.CharField(max_length=64, db_index=True)
    vendor_code = models.CharField(max_length=64, db_index=True)
    vendor_name = models.CharField(max_length=150, blank=True, default="")
    operation_name = models.CharField(max_length=64, db_index=True)
    vehicle_no = models.CharField(max_length=64, blank=True, default="")
    driver_name = models.CharField(max_length=120, blank=True, default="")
    due_return_date = models.DateField(null=True, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    dispatched_by = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        db_table = "ems_gate_passes"
        unique_together = [("tenant_id", "gate_pass_no")]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.gate_pass_no} ({self.vendor_code} / {self.operation_name})"


class GatePassLine(TenantBranchScopedModel):
    """Line-level ComponentBundle + OC traceability inside a Multi-OC Gate Pass (FR-15, BR-14)."""

    gate_pass = models.ForeignKey(GatePass, on_delete=models.CASCADE, related_name="lines")
    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="ems_gate_pass_lines")
    component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", on_delete=models.PROTECT, related_name="ems_gate_pass_lines"
    )
    ready_item = models.ForeignKey(
        EmbellishmentReadyItem, null=True, blank=True, on_delete=models.SET_NULL, related_name="gate_pass_lines"
    )
    route_step = models.ForeignKey(ComponentRouteStep, on_delete=models.PROTECT, related_name="gate_pass_lines")
    dispatched_qty = models.PositiveIntegerField()
    received_qty = models.PositiveIntegerField(default=0)
    approved_final_loss_qty = models.PositiveIntegerField(default=0)
    is_rework = models.BooleanField(default=False)
    parent_cpi = models.ForeignKey(
        "embellishment.CPIInspection", null=True, blank=True, on_delete=models.SET_NULL, related_name="rework_lines"
    )

    class Meta:
        db_table = "ems_gate_pass_lines"
        ordering = ["created_at"]

    @property
    def open_qty(self) -> int:
        """BR-14: open_qty = dispatched_qty - received_qty - approved_final_loss_qty."""
        return max(0, int(self.dispatched_qty) - int(self.received_qty) - int(self.approved_final_loss_qty))


class GatePassReceipt(TenantBranchScopedModel):
    """Physical receiving transaction for partial or full returns against a Gate Pass (FR-16, U10)."""

    receipt_no = models.CharField(max_length=64, db_index=True)
    gate_pass = models.ForeignKey(GatePass, on_delete=models.CASCADE, related_name="receipts")
    received_by = models.UUIDField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "ems_gate_pass_receipts"
        unique_together = [("tenant_id", "receipt_no")]
        ordering = ["-received_at"]


class GatePassReceiptLine(TenantBranchScopedModel):
    """Per-bundle returned quantity recorded on a GatePassReceipt (FR-16, BR-14)."""

    receipt = models.ForeignKey(GatePassReceipt, on_delete=models.CASCADE, related_name="lines")
    gate_pass_line = models.ForeignKey(GatePassLine, on_delete=models.CASCADE, related_name="receipt_lines")
    returned_qty = models.PositiveIntegerField()
    accepted_for_inspection_qty = models.PositiveIntegerField()
    shortage_loss_qty = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "ems_gate_pass_receipt_lines"
        ordering = ["created_at"]


class CPIInspection(TenantBranchScopedModel):
    """
    CPI (Component Piece Inspection) after embellishment receipt (FR-17, BR-15, BR-16).
    Enforces inspected_qty == passed_qty + failed_qty + held_qty.
    """

    class Disposition(models.TextChoices):
        NEXT_OPERATION = "next_operation", "Route to Next Embellishment Operation"
        SUPERMARKET = "supermarket", "Transfer to Cutting Supermarket"
        REWORK = "rework", "Return for Rework"
        IRREPARABLE_RECUT = "irreparable_recut", "Irreparable Reject -> Recut"
        HOLD = "hold", "Quality Hold"

    receipt_line = models.ForeignKey(GatePassReceiptLine, on_delete=models.CASCADE, related_name="cpi_inspections")
    component_bundle = models.ForeignKey(
        "cutting.ComponentBundle", on_delete=models.PROTECT, related_name="cpi_inspections"
    )
    operation_name = models.CharField(max_length=64)
    artwork_revision = models.CharField(max_length=32, blank=True, default="1")
    inspected_qty = models.PositiveIntegerField()
    passed_qty = models.PositiveIntegerField(default=0)
    failed_qty = models.PositiveIntegerField(default=0)
    held_qty = models.PositiveIntegerField(default=0)
    defect_code = models.CharField(max_length=64, blank=True, default="")
    disposition = models.CharField(max_length=24, choices=Disposition.choices, default=Disposition.SUPERMARKET)
    inspector_id = models.UUIDField(null=True, blank=True)
    is_rework_reinspection = models.BooleanField(default=False)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "ems_cpi_inspections"
        ordering = ["-created_at"]
