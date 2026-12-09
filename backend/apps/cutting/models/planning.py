from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models

from aegis_common.models import TenantBranchScopedModel


def available_minutes(hours: Decimal, operators: int, efficiency_pct: Decimal) -> Decimal:
    """Productive cutting minutes available on a table in one day."""
    return (
        Decimal(str(hours or 0))
        * Decimal("60")
        * Decimal(str(operators or 0))
        * Decimal(str(efficiency_pct if efficiency_pct is not None else 100))
        / Decimal("100")
    ).quantize(Decimal("0.01"))


class CuttingTable(TenantBranchScopedModel):
    """Cutting table / work centre for SAM-based daily capacity planning."""

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=50, blank=True, default="")
    table_length_m = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("18.00"))
    max_plies = models.PositiveIntegerField(default=120)
    working_hours_per_day = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("8.00"))
    ot_hours_per_day = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    operators = models.PositiveIntegerField(default=2)
    efficiency_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("85.00"))
    max_dockets = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    maintenance_blocked = models.BooleanField(default=False)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "cutting_tables"
        unique_together = [("tenant_id", "branch_id", "name")]
        ordering = ["sort_order", "name"]

    @property
    def minutes_per_day(self) -> Decimal:
        return available_minutes(self.working_hours_per_day, self.operators, self.efficiency_pct)


class PlantHoliday(TenantBranchScopedModel):
    """Non-working holiday per branch/factory."""

    date = models.DateField()
    note = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        db_table = "plant_holidays"
        unique_together = [("tenant_id", "branch_id", "date")]
        ordering = ["date"]


class TableDayOverride(TenantBranchScopedModel):
    """Per-day overtime or shift override for a branch or specific cutting table."""

    cutting_table = models.ForeignKey(
        CuttingTable, null=True, blank=True, on_delete=models.CASCADE, related_name="day_overrides"
    )
    date = models.DateField()
    is_overtime = models.BooleanField(default=False)
    working_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    ot_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    operators = models.PositiveIntegerField(null=True, blank=True)
    efficiency_pct = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    max_dockets = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        db_table = "table_day_overrides"
        ordering = ["date"]


class OrderClub(TenantBranchScopedModel):
    """Groups multiple sales orders of the same style & colour into one cutting lot."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    club_no = models.CharField(max_length=64, db_index=True)
    name = models.CharField(max_length=200, blank=True, default="")
    style_code = models.CharField(max_length=64, blank=True, default="")
    color_name = models.CharField(max_length=100, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "order_clubs"
        unique_together = [("tenant_id", "club_no")]
        ordering = ["-created_at"]


class OrderClubMember(TenantBranchScopedModel):
    club = models.ForeignKey(OrderClub, on_delete=models.CASCADE, related_name="members")
    order_book_id = models.UUIDField(db_index=True)
    sales_order_no = models.CharField(max_length=64)
    qty = models.PositiveIntegerField(default=0)
    sam = models.DecimalField(max_digits=10, decimal_places=4, default=Decimal("0.0000"))

    class Meta:
        db_table = "order_club_members"
        unique_together = [("club", "order_book_id")]
        ordering = ["sales_order_no"]


class CutOrder(TenantBranchScopedModel):
    """
    Unified Cutting Order / Cut Plan linked by UUID to `core.v_order_book_cms_v1`.
    Acts as the parent container for child `Cut` rows and versioned `LaySheet`s.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        REVIEW = "review", "In Review"
        APPROVED = "approved", "Approved"
        RELEASED = "released", "Released"
        SPREADING = "spreading", "Spreading"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    cut_order_no = models.CharField(max_length=64, db_index=True)
    order_book_id = models.UUIDField(db_index=True)
    sales_order_no = models.CharField(max_length=64, db_index=True)
    main_oc_no = models.CharField(max_length=100, blank=True, default="", db_index=True)
    style_code = models.CharField(max_length=64)
    color_name = models.CharField(max_length=100, blank=True, default="")
    fabric_code = models.CharField(max_length=64)
    item_description = models.CharField(max_length=1000, blank=True, default="")
    is_washable = models.BooleanField(default=False)

    marker = models.ForeignKey(
        "cutting.Marker", on_delete=models.SET_NULL, null=True, blank=True, related_name="cut_orders"
    )
    planned_qty = models.PositiveIntegerField()
    target_size_matrix = models.JSONField(default=dict, blank=True)
    accepted_qty_by_size = models.JSONField(default=dict, blank=True)
    overcut_tolerance_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("2.00"))
    due_date = models.DateField(null=True, blank=True)
    reconciled = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "cut_orders"
        unique_together = [("tenant_id", "cut_order_no")]
        ordering = ["-created_at"]


class Cut(TenantBranchScopedModel):
    """
    Individual cut definition inside a CutOrder (marker + ply_count + layering_type).
    Ported from Moku-RSM-backend `planning.Cut`.
    """

    class Layering(models.TextChoices):
        AUTO = "auto", "Auto"
        WITH_JOINT = "with_joint", "With Joint"
        WITHOUT_JOINT = "without_joint", "Without Joint"

    cut_order = models.ForeignKey(CutOrder, on_delete=models.CASCADE, related_name="cuts")
    cut_no = models.PositiveIntegerField(default=1)
    marker = models.ForeignKey("cutting.Marker", on_delete=models.PROTECT, related_name="cuts")
    marker_length_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))
    marker_width_mm = models.PositiveIntegerField(default=1480)
    marker_shade = models.CharField(max_length=64, blank=True, default="")
    ply_count = models.PositiveIntegerField()
    layering_type = models.CharField(max_length=20, choices=Layering.choices, default=Layering.AUTO)
    required_fabric_qty_m = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0.0000"))

    class Meta:
        db_table = "cuts"
        unique_together = [("cut_order", "cut_no")]
        ordering = ["cut_no"]

    def save(self, *args, **kwargs) -> None:
        if self.marker_id:
            # Close markers cannot have mid-ply joints (ported from Moku-RSM-backend)
            if self.marker.marker_type == self.marker.MarkerKind.CLOSE:
                self.layering_type = self.Layering.WITHOUT_JOINT
            self.marker_length_m = self.marker.effective_length_m
            self.marker_width_mm = self.marker.required_cuttable_width_mm
            buffer_pct = Decimal(str(getattr(settings, "FABRIC_BUFFER_PERCENT", "1.02")))
            self.required_fabric_qty_m = (
                Decimal(self.marker_length_m) * Decimal(self.ply_count) * buffer_pct
            ).quantize(Decimal("0.0001"))
        super().save(*args, **kwargs)


class CutDocket(TenantBranchScopedModel):
    """Scheduled cutting bar on a CuttingTable (SAM-based capacity board)."""

    class Status(models.TextChoices):
        UNPLANNED = "unplanned", "Unplanned"
        PLANNED = "planned", "Planned"
        LOCKED = "locked", "Locked"

    cutting_table = models.ForeignKey(
        CuttingTable, null=True, blank=True, on_delete=models.SET_NULL, related_name="dockets"
    )
    cut_order = models.ForeignKey(
        CutOrder, null=True, blank=True, on_delete=models.CASCADE, related_name="dockets"
    )
    club = models.ForeignKey(
        OrderClub, null=True, blank=True, on_delete=models.CASCADE, related_name="dockets"
    )
    cut = models.ForeignKey(Cut, null=True, blank=True, on_delete=models.SET_NULL, related_name="dockets")
    split_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="splits")
    docket_no = models.CharField(max_length=100, db_index=True)
    qty = models.PositiveIntegerField(default=0)
    sam = models.DecimalField(max_digits=10, decimal_places=4, default=Decimal("0.0000"))
    planned_date = models.DateField(null=True, blank=True)
    start_minute = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.UNPLANNED)

    class Meta:
        db_table = "cut_dockets"
        ordering = ["planned_date", "docket_no"]

    @property
    def total_minutes(self) -> Decimal:
        return (Decimal(self.qty) * Decimal(self.sam)).quantize(Decimal("0.01"))


class CutDocketSegment(TenantBranchScopedModel):
    """One working-day slice of a planned CutDocket bar."""

    docket = models.ForeignKey(CutDocket, on_delete=models.CASCADE, related_name="segments")
    date = models.DateField()
    qty = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    minutes = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    spread_minutes = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    inspect_minutes = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    cut_minutes = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    start_minute = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    day_sequence = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "cut_docket_segments"
        unique_together = [("docket", "date")]
        ordering = ["date", "day_sequence"]
