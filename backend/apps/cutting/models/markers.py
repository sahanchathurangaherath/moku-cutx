from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.models import TenantBranchScopedModel
from apps.cutting.services import units


class Marker(TenantBranchScopedModel):
    """
    CAD marker library with approval lifecycle, shrinkage group, end allowance,
    and joint points for the RSMS sequencing engine.
    """

    class MarkerKind(models.TextChoices):
        NORMAL = "normal_marker", "Normal Marker"
        CLOSE = "close_marker", "Close Marker"

    class ApprovalStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        CAD_VERIFIED = "cad_verified", "CAD Verified"
        QA_APPROVED = "qa_approved", "QA Approved"
        ACTIVE = "active", "Active"
        SUPERSEDED = "superseded", "Superseded"

    class FabricDirection(models.TextChoices):
        NONE = "none", "No Direction"
        ONE_WAY = "one_way", "One Way"
        TWO_WAY = "two_way", "Two Way"

    marker_code = models.CharField(max_length=64, db_index=True)
    revision = models.PositiveIntegerField(default=1)
    style_code = models.CharField(max_length=64, db_index=True)
    fabric_code = models.CharField(max_length=64, db_index=True)
    fabric_component = models.CharField(max_length=64, default="body")

    marker_type = models.CharField(max_length=32, choices=MarkerKind.choices, default=MarkerKind.NORMAL)
    fabric_direction = models.CharField(
        max_length=16, choices=FabricDirection.choices, default=FabricDirection.NONE
    )
    is_recut_marker = models.BooleanField(default=False)
    shrinkage_group = models.CharField(max_length=100, blank=True, default="", db_index=True)
    status = models.CharField(max_length=20, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    superseded_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="supersedes"
    )

    # Kept for backward compatibility; synced with MarkerRatio rows
    size_ratios = models.JSONField(default=dict)
    efficiency_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("85.00"))
    marker_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("6.5000"))
    # Default 2.54 cm (1 inch) end loss per ply — ported from Moku-RSM-backend
    marker_end_allowance_cm = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("2.54"))
    marker_width_mm = models.PositiveIntegerField(default=1480)
    marker_width_unit = models.CharField(max_length=20, choices=units.UNIT_CHOICES, default=units.MILLIMETRE)
    selvedge_margin_mm = models.PositiveIntegerField(default=0)
    source_file = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "markers"
        unique_together = [("tenant_id", "marker_code", "revision", "shrinkage_group")]
        ordering = ["marker_code", "-revision"]

    @property
    def effective_length_m(self) -> Decimal:
        """Metres consumed per ply including end allowance."""
        return (
            Decimal(self.marker_length_m)
            + Decimal(self.marker_end_allowance_cm or Decimal("0")) / Decimal("100")
        ).quantize(Decimal("0.0001"))

    @property
    def required_cuttable_width_mm(self) -> int:
        return int(self.marker_width_mm) + int(self.selvedge_margin_mm)

    @property
    def units_per_ply(self) -> int:
        if self.size_ratios:
            return sum(int(v) for v in self.size_ratios.values())
        return sum(r.ratio for r in self.ratios.all())

    def width_in(self, target_unit: str) -> Decimal:
        """Restate marker width in `target_unit`."""
        return units.convert_qty(self.marker_width_mm, units.MILLIMETRE, target_unit).quantize(Decimal("0.01"))

    def get_max_cut_position(self, initial_balance_m: Decimal) -> MarkerPoint | None:
        """
        Return the furthest permitted splice cut_position that fits within `initial_balance_m`.
        Ported from Moku-RSM-backend: cut_position is stored in hundredths (cm).
        """
        chosen: MarkerPoint | None = None
        limit = Decimal(initial_balance_m) * Decimal("100")
        for point in self.points.all().order_by("cut_position"):
            if point.cut_position <= limit:
                chosen = point
        return chosen


class MarkerPoint(TenantBranchScopedModel):
    """Permitted splice cut position along a marker for joint layering (stored in hundredths)."""

    marker = models.ForeignKey(Marker, on_delete=models.CASCADE, related_name="points")
    cut_position = models.DecimalField(max_digits=12, decimal_places=4)
    back_point = models.DecimalField(max_digits=12, decimal_places=4)

    class Meta:
        db_table = "marker_points"
        ordering = ["cut_position"]


class MarkerRatio(TenantBranchScopedModel):
    """Normalized size ratio per marker (pieces per ply)."""

    marker = models.ForeignKey(Marker, on_delete=models.CASCADE, related_name="ratios")
    size_code = models.CharField(max_length=32)
    ratio = models.PositiveIntegerField(default=0)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "marker_ratios"
        unique_together = [("marker", "size_code")]
        ordering = ["sort_order", "size_code"]


class MiniMarker(TenantBranchScopedModel):
    """
    Small marker threshold used by the sequencing engine to determine whether a
    roll remnant is reusable or must be written off as unusable_length_m.
    """

    name = models.CharField(max_length=100)
    fabric_code = models.CharField(max_length=64, blank=True, default="", db_index=True)
    min_width_mm = models.PositiveIntegerField()
    min_length_m = models.DecimalField(max_digits=10, decimal_places=4)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "mini_markers"
        ordering = ["min_width_mm", "min_length_m"]


class MarkerComponent(TenantBranchScopedModel):
    """Component BOM per Marker (FR-03), e.g., FR (Front Panel), BK, LS, RS, CL."""

    marker = models.ForeignKey(Marker, on_delete=models.CASCADE, related_name="components")
    component_code = models.CharField(max_length=32)
    component_name = models.CharField(max_length=120)
    pieces_per_garment = models.PositiveIntegerField(default=1)
    requires_embellishment = models.BooleanField(default=False)

    class Meta:
        db_table = "marker_components"
        unique_together = [("marker", "component_code")]
        ordering = ["component_code"]

    def __str__(self) -> str:
        return f"{self.marker.marker_code}:{self.component_code} ({self.pieces_per_garment}/garment)"


class RSMSOptimizationPolicy(TenantBranchScopedModel):
    """Tenant/buyer-configurable ranking weights for dynamic RSMS roll optimization (FR-04)."""

    name = models.CharField(max_length=100, default="Default Policy")
    buyer_name = models.CharField(max_length=150, blank=True, default="", db_index=True)
    shortage_weight = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("100.00"))
    waste_weight = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("10.00"))
    reusable_remnant_min_m = models.DecimalField(max_digits=10, decimal_places=4, default=Decimal("1.5000"))
    roll_change_penalty = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("1.00"))
    allow_splice = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = "rsms_optimization_policies"
        ordering = ["-is_default", "name"]
