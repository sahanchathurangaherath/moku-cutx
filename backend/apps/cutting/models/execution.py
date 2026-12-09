from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class LayQCInspection(TenantBranchScopedModel):
    """First-lay QC gate — FAILED holds the LaySheet and emits `cms.lay_qc.failed.v1`."""

    class Result(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="lay_qc_logs")
    lay_sheet = models.ForeignKey(
        "cutting.LaySheet", null=True, blank=True, on_delete=models.CASCADE, related_name="lay_qc_logs"
    )
    roll = models.ForeignKey("cutting.FabricRoll", on_delete=models.PROTECT, related_name="lay_qc_logs")
    width_ok = models.BooleanField(default=True)
    shade_ok = models.BooleanField(default=True)
    tension_ok = models.BooleanField(default=True)
    ply_count_checked = models.PositiveIntegerField(default=0)
    result = models.CharField(max_length=16, choices=Result.choices)
    defect_count = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "lay_qc_inspections"
        ordering = ["-created_at"]


class LayExecution(TenantBranchScopedModel):
    """Actual spreading capture (actual plies + leftover balance) for variance analysis."""

    lay_sheet = models.OneToOneField("cutting.LaySheet", on_delete=models.CASCADE, related_name="execution")
    actual_ply_count = models.PositiveIntegerField()
    leftover_balance_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    remarks = models.TextField(blank=True, default="")

    class Meta:
        db_table = "lay_executions"
        ordering = ["-created_at"]


class VarianceRecord(TenantBranchScopedModel):
    """Roll-level variance derived from actual lay execution vs tag length."""

    roll = models.ForeignKey("cutting.FabricRoll", on_delete=models.CASCADE, related_name="variances")
    lay_sheet = models.ForeignKey("cutting.LaySheet", on_delete=models.CASCADE, related_name="variances")
    tag_length_m = models.DecimalField(max_digits=12, decimal_places=4)
    derived_actual_length_m = models.DecimalField(max_digits=12, decimal_places=4)
    variance_m = models.DecimalField(max_digits=12, decimal_places=4)
    variance_percent = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        db_table = "variance_records"
        ordering = ["-created_at"]


class ReoptimizationRun(TenantBranchScopedModel):
    """Draft/approve/discard re-optimization of remaining unissued lays after variance."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        DISCARDED = "discarded", "Discarded"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="reopt_runs")
    approved_by = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    rolls_locked = models.JSONField(default=list, blank=True)
    rolls_moved = models.JSONField(default=list, blank=True)
    before_snapshot = models.JSONField(default=dict, blank=True)
    after_snapshot = models.JSONField(default=dict, blank=True)
    projected_unusable_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "reoptimization_runs"
        ordering = ["-created_at"]


class CutBatch(TenantBranchScopedModel):
    """Physical cutting execution batch linked to an approved, Lay-QC-cleared LaySheet."""

    class Status(models.TextChoices):
        NEW = "new", "New"
        CUTTING = "cutting", "Cutting"
        PANEL_QC = "panel_qc", "Panel QC"
        ACCEPTED = "accepted", "Accepted"
        REWORK = "rework", "Rework"
        REJECT = "reject", "Reject"

    batch_code = models.CharField(max_length=64, db_index=True)
    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="cut_batches")
    lay_sheet = models.ForeignKey("cutting.LaySheet", on_delete=models.PROTECT, related_name="cut_batches")
    machine_code = models.CharField(max_length=64, blank=True, default="")
    operator_id = models.UUIDField(null=True, blank=True)
    planned_plies = models.PositiveIntegerField(default=0)
    actual_plies = models.PositiveIntegerField(default=0)
    expected_qty_by_size = models.JSONField(default=dict, blank=True)
    accepted_qty_by_size = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)

    class Meta:
        db_table = "cut_batches"
        unique_together = [("tenant_id", "batch_code")]
        ordering = ["-created_at"]


class CutPanelQC(TenantBranchScopedModel):
    """Post-cutting panel QC inspection; failed panels auto-spawn RecutRequest."""

    class Result(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="panel_qc_logs")
    cut_batch = models.ForeignKey(
        CutBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="panel_qc_logs"
    )
    bundle = models.ForeignKey(
        "cutting.CutBundle", on_delete=models.SET_NULL, null=True, blank=True, related_name="panel_qc_logs"
    )
    size_code = models.CharField(max_length=16, default="M")
    panels_inspected = models.PositiveIntegerField(default=0)
    defect_panels = models.PositiveIntegerField(default=0)
    defect_reason = models.CharField(max_length=120, blank=True, default="")
    result = models.CharField(max_length=16, choices=Result.choices, default=Result.PASSED)

    class Meta:
        db_table = "cut_panel_qc"
        ordering = ["-created_at"]


class RecutRequest(TenantBranchScopedModel):
    """Defect-linked recut tracker preserving original lay, roll, shade & shrinkage (FR-20)."""

    class SourceType(models.TextChoices):
        CUTTING_BUNDLING = "cutting_bundling", "Cutting / Bundling"
        EMBELLISHMENT_CPI = "embellishment_cpi", "Embellishment / CPI"
        SUPERMARKET_SEWING = "supermarket_sewing", "Cutting Supermarket / Sewing"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        OPEN = "open", "Open"
        RAISED = "raised", "Raised"
        APPROVED = "approved", "Approved"
        MATERIAL_PENDING = "material_pending", "Material Pending"
        PLANNED = "planned", "Planned"
        MATERIAL_ASSIGNED = "material_assigned", "Material Assigned"
        IN_PROGRESS = "in_progress", "In Progress"
        CUT = "cut", "Cut"
        QC_PENDING = "qc_pending", "QC Pending"
        ROUTING_PENDING = "routing_pending", "Routing Pending"
        INSPECTED = "inspected", "Inspected"
        COMPLETED = "completed", "Completed"
        CLOSED = "closed", "Closed"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    cut_order = models.ForeignKey("cutting.CutOrder", on_delete=models.CASCADE, related_name="recut_requests")
    lay_sheet = models.ForeignKey(
        "cutting.LaySheet", on_delete=models.SET_NULL, null=True, blank=True, related_name="recut_requests"
    )
    cut_batch = models.ForeignKey(
        CutBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="recut_requests"
    )
    panel_qc = models.ForeignKey(
        CutPanelQC, on_delete=models.SET_NULL, null=True, blank=True, related_name="recut_requests"
    )
    bundle = models.ForeignKey(
        "cutting.CutBundle", on_delete=models.SET_NULL, null=True, blank=True, related_name="recut_requests"
    )
    original_roll = models.ForeignKey(
        "cutting.FabricRoll", on_delete=models.SET_NULL, null=True, blank=True, related_name="recut_requests"
    )
    shade_group = models.CharField(max_length=64, blank=True, default="")
    shrinkage_group = models.CharField(max_length=100, blank=True, default="")
    size_code = models.CharField(max_length=16)
    qty_to_recut = models.PositiveIntegerField()
    qty_completed = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=255, blank=True, default="")
    approved_by = models.UUIDField(null=True, blank=True)
    source_type = models.CharField(
        max_length=24, choices=SourceType.choices, default=SourceType.CUTTING_BUNDLING
    )
    source_doc_id = models.CharField(max_length=128, blank=True, default="")
    gate_pass_line_id = models.UUIDField(null=True, blank=True)
    requested_by = models.UUIDField(null=True, blank=True)
    qc_confirmed_by = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.OPEN)

    class Meta:
        db_table = "recut_requests"
        ordering = ["-created_at"]


class LaySpreadingRollUsage(TenantBranchScopedModel):
    """Per-roll ply range & actual fabric usage captured during spreading (FR-09, BR-07)."""

    lay_execution = models.ForeignKey(LayExecution, on_delete=models.CASCADE, related_name="roll_usages")
    roll = models.ForeignKey("cutting.FabricRoll", on_delete=models.PROTECT, related_name="spreading_usages")
    from_ply = models.PositiveIntegerField()
    to_ply = models.PositiveIntegerField()
    actual_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    splices_count = models.PositiveIntegerField(default=0)
    defect_loss_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    remnant_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    operator_id = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "lay_spreading_roll_usages"
        ordering = ["from_ply", "created_at"]


class CutBatchComponentOutput(TenantBranchScopedModel):
    """Component-level cut output by size for a CutBatch (FR-11, BR-09)."""

    cut_batch = models.ForeignKey(CutBatch, on_delete=models.CASCADE, related_name="component_outputs")
    component_code = models.CharField(max_length=32)
    size_code = models.CharField(max_length=16)
    expected_qty = models.PositiveIntegerField(default=0)
    accepted_qty = models.PositiveIntegerField(default=0)
    rejected_qty = models.PositiveIntegerField(default=0)
    missing_qty = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "cut_batch_component_outputs"
        unique_together = [("cut_batch", "component_code", "size_code")]
        ordering = ["component_code", "size_code"]
