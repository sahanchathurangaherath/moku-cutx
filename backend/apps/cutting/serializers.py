from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from apps.cutting.models import (
    CostComparison,
    Cut,
    CutBatch,
    CutBundle,
    CutDocket,
    CutOrder,
    CutPanelQC,
    CuttingTable,
    FabricRoll,
    LayExecution,
    LayQCInspection,
    LaySheet,
    LaySheetRollLine,
    Marker,
    MarkerComponent,
    MarkerPoint,
    MarkerRatio,
    MiniMarker,
    RSMSOptimizationPolicy,
    RecutRequest,
    ReoptimizationRun,
    RollInspection,
    RollLedger,
    VarianceRecord,
)
from apps.order_book.models import OrderBookEntry


class OrderBookCMSSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderBookEntry
        fields = [
            "id",
            "sales_order_no",
            "po_number",
            "buyer_name",
            "style_code",
            "color_name",
            "fabric_code",
            "size_matrix",
            "total_qty",
            "ex_factory_date",
            "sewing_input_date",
            "revision_no",
            "approval_status",
            "requires_replan_approval",
        ]


class FabricRollSerializer(serializers.ModelSerializer):
    class Meta:
        model = FabricRoll
        fields = [
            "id",
            "roll_code",
            "fabric_code",
            "main_oc_no",
            "style_code",
            "color_name",
            "item_description",
            "batch_no",
            "barcode",
            "shade_group",
            "shrinkage_group",
            "marker_type",
            "nominal_width_mm",
            "cuttable_width_mm",
            "width_verified",
            "unit",
            "tag_length_m",
            "real_length_m",
            "used_length_m",
            "unusable_length_m",
            "available_length_m",
            "weight_kg",
            "gsm",
            "approved_m_per_kg_factor",
            "cost_rate",
            "cost_currency",
            "location",
            "is_active",
            "status",
            "remarks",
            "version",
            "created_at",
        ]
        read_only_fields = ["id", "version", "created_at"]


class RollInspectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RollInspection
        fields = [
            "id",
            "roll",
            "actual_width_mm",
            "selvedge_allowance_mm",
            "actual_length_m",
            "defect_points",
            "defect_map",
            "shade_verified",
            "shrinkage_group_verified",
            "result",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class RollLedgerSerializer(serializers.ModelSerializer):
    class Meta:
        model = RollLedger
        fields = [
            "id",
            "roll",
            "entry_type",
            "delta_length_m",
            "planned_qty_m",
            "actual_qty_m",
            "variance_m",
            "balance_after_m",
            "reference_no",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class MarkerPointSerializer(serializers.ModelSerializer):
    class Meta:
        model = MarkerPoint
        fields = ["id", "marker", "cut_position", "back_point", "created_at"]
        read_only_fields = ["id", "created_at"]


class MarkerRatioSerializer(serializers.ModelSerializer):
    class Meta:
        model = MarkerRatio
        fields = ["id", "marker", "size_code", "ratio", "sort_order"]
        read_only_fields = ["id"]


class MiniMarkerSerializer(serializers.ModelSerializer):
    class Meta:
        model = MiniMarker
        fields = ["id", "name", "fabric_code", "min_width_mm", "min_length_m", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class MarkerComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = MarkerComponent
        fields = [
            "id",
            "marker",
            "component_code",
            "component_name",
            "pieces_per_garment",
            "requires_embellishment",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class RSMSOptimizationPolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = RSMSOptimizationPolicy
        fields = [
            "id",
            "name",
            "buyer_name",
            "shortage_weight",
            "waste_weight",
            "reusable_remnant_min_m",
            "roll_change_penalty",
            "allow_splice",
            "is_default",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class MarkerSerializer(serializers.ModelSerializer):
    effective_length_m = serializers.DecimalField(max_digits=12, decimal_places=4, read_only=True)
    units_per_ply = serializers.IntegerField(read_only=True)
    points = MarkerPointSerializer(many=True, read_only=True)
    ratios = MarkerRatioSerializer(many=True, read_only=True)
    components = MarkerComponentSerializer(many=True, read_only=True)

    class Meta:
        model = Marker
        fields = [
            "id",
            "marker_code",
            "revision",
            "style_code",
            "fabric_code",
            "fabric_component",
            "marker_type",
            "fabric_direction",
            "is_recut_marker",
            "shrinkage_group",
            "status",
            "superseded_by",
            "size_ratios",
            "efficiency_pct",
            "marker_length_m",
            "marker_end_allowance_cm",
            "effective_length_m",
            "units_per_ply",
            "marker_width_mm",
            "marker_width_unit",
            "selvedge_margin_mm",
            "source_file",
            "points",
            "ratios",
            "components",
            "created_at",
        ]
        read_only_fields = ["id", "status", "superseded_by", "effective_length_m", "units_per_ply", "created_at"]


class CuttingTableSerializer(serializers.ModelSerializer):
    minutes_per_day = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = CuttingTable
        fields = [
            "id",
            "name",
            "code",
            "table_length_m",
            "max_plies",
            "working_hours_per_day",
            "ot_hours_per_day",
            "operators",
            "efficiency_pct",
            "max_dockets",
            "minutes_per_day",
            "is_active",
            "sort_order",
            "created_at",
        ]
        read_only_fields = ["id", "minutes_per_day", "created_at"]


class CutDocketSerializer(serializers.ModelSerializer):
    total_minutes = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = CutDocket
        fields = [
            "id",
            "docket_no",
            "cutting_table",
            "cut_order",
            "club",
            "cut",
            "split_from",
            "qty",
            "sam",
            "total_minutes",
            "planned_date",
            "start_minute",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "total_minutes", "created_at"]


class CutOrderSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutOrder
        fields = [
            "id",
            "cut_order_no",
            "order_book_id",
            "sales_order_no",
            "main_oc_no",
            "style_code",
            "color_name",
            "fabric_code",
            "item_description",
            "is_washable",
            "marker",
            "planned_qty",
            "target_size_matrix",
            "accepted_qty_by_size",
            "overcut_tolerance_pct",
            "due_date",
            "reconciled",
            "status",
            "notes",
            "version",
            "created_at",
        ]
        read_only_fields = ["id", "reconciled", "status", "version", "created_at"]


class CutSerializer(serializers.ModelSerializer):
    class Meta:
        model = Cut
        fields = [
            "id",
            "cut_order",
            "cut_no",
            "marker",
            "marker_length_m",
            "marker_width_mm",
            "marker_shade",
            "ply_count",
            "layering_type",
            "required_fabric_qty_m",
            "created_at",
        ]
        read_only_fields = ["id", "marker_length_m", "marker_width_mm", "required_fabric_qty_m", "created_at"]


class LaySheetRollLineSerializer(serializers.ModelSerializer):
    roll_code = serializers.CharField(source="roll.roll_code", read_only=True)

    class Meta:
        model = LaySheetRollLine
        fields = [
            "id",
            "roll",
            "roll_code",
            "sequence_no",
            "ply_count",
            "cumulative_ply",
            "qty_m",
            "unusable_qty_m",
            "balance_after_m",
            "shade_group",
            "cuttable_width_mm",
            "shrinkage_group",
            "marker_point",
            "locked",
        ]
        read_only_fields = fields


class LaySheetSerializer(serializers.ModelSerializer):
    lines = LaySheetRollLineSerializer(many=True, read_only=True)

    class Meta:
        model = LaySheet
        fields = [
            "id",
            "cut_order",
            "cut",
            "cutting_table",
            "cut_no",
            "version_no",
            "status",
            "layering_type",
            "issued_at",
            "issued_by",
            "superseded_by",
            "is_active_version",
            "match_priority",
            "shrinkage_group",
            "lay_qc_cleared",
            "qc_exception_by",
            "qc_exception_reason",
            "material_status",
            "manual_override_reason",
            "lines",
            "created_at",
        ]
        read_only_fields = fields


class CostComparisonSerializer(serializers.ModelSerializer):
    class Meta:
        model = CostComparison
        fields = [
            "id",
            "cut_order",
            "worst_used_qty_m",
            "worst_unusable_qty_m",
            "worst_cost",
            "optimized_used_qty_m",
            "optimized_unusable_qty_m",
            "optimized_cost",
            "saving_amount",
            "saving_percent",
            "currency",
            "rate_source",
            "detail",
            "optimized_sheet_ids",
            "created_at",
        ]
        read_only_fields = fields


class LayQCInspectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LayQCInspection
        fields = [
            "id",
            "cut_order",
            "lay_sheet",
            "roll",
            "width_ok",
            "shade_ok",
            "tension_ok",
            "ply_count_checked",
            "result",
            "defect_count",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class LayExecutionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LayExecution
        fields = ["id", "lay_sheet", "actual_ply_count", "leftover_balance_length_m", "remarks", "created_at"]
        read_only_fields = ["id", "created_at"]


class VarianceRecordSerializer(serializers.ModelSerializer):
    roll_code = serializers.CharField(source="roll.roll_code", read_only=True)

    class Meta:
        model = VarianceRecord
        fields = [
            "id",
            "roll",
            "roll_code",
            "lay_sheet",
            "tag_length_m",
            "derived_actual_length_m",
            "variance_m",
            "variance_percent",
            "created_at",
        ]
        read_only_fields = fields


class ReoptimizationRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReoptimizationRun
        fields = [
            "id",
            "cut_order",
            "approved_by",
            "status",
            "rolls_locked",
            "rolls_moved",
            "before_snapshot",
            "after_snapshot",
            "projected_unusable_m",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class CutBatchSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutBatch
        fields = [
            "id",
            "batch_code",
            "cut_order",
            "lay_sheet",
            "machine_code",
            "operator_id",
            "planned_plies",
            "actual_plies",
            "expected_qty_by_size",
            "accepted_qty_by_size",
            "started_at",
            "completed_at",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "expected_qty_by_size", "created_at"]


class CutPanelQCSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutPanelQC
        fields = [
            "id",
            "cut_order",
            "cut_batch",
            "bundle",
            "size_code",
            "panels_inspected",
            "defect_panels",
            "defect_reason",
            "result",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class RecutRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecutRequest
        fields = [
            "id",
            "cut_order",
            "lay_sheet",
            "cut_batch",
            "panel_qc",
            "bundle",
            "original_roll",
            "shade_group",
            "shrinkage_group",
            "size_code",
            "qty_to_recut",
            "qty_completed",
            "reason",
            "approved_by",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "approved_by", "created_at"]


class CutBundleSerializer(serializers.ModelSerializer):
    is_complete = serializers.BooleanField(read_only=True)

    class Meta:
        model = CutBundle
        fields = [
            "id",
            "bundle_code",
            "cut_order",
            "lay_sheet",
            "cut_batch",
            "size_code",
            "shade_group",
            "quantity",
            "required_components",
            "verified_components",
            "is_complete",
            "route_destination",
            "barcode_value",
            "qr_payload",
            "status",
            "dispatched_at",
            "received_at",
            "received_qty",
            "discrepancy_notes",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "is_complete",
            "barcode_value",
            "qr_payload",
            "status",
            "dispatched_at",
            "received_at",
            "received_qty",
            "created_at",
        ]


# --- Action Request Serializers ---

class RSMSRecommendRequestSerializer(serializers.Serializer):
    fabric_code = serializers.CharField(max_length=64)
    required_length_m = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.10"))
    min_width_mm = serializers.IntegerField(default=1450, min_value=500)
    shade_group = serializers.CharField(max_length=64, required=False, allow_blank=True)
    shrinkage_group = serializers.CharField(max_length=100, required=False, allow_blank=True)
    marker_length_m = serializers.DecimalField(max_digits=10, decimal_places=4, required=False, allow_null=True)


class AtomicRollReserveSerializer(serializers.Serializer):
    roll_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1)
    length_to_issue_m = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.10"))
    cut_order_no = serializers.CharField(max_length=64)


class GenerateSequenceRequestSerializer(serializers.Serializer):
    priority = serializers.ListField(child=serializers.CharField(), required=False)
    allow_swap = serializers.BooleanField(default=False)


class CostComparisonRequestSerializer(serializers.Serializer):
    cost_rate = serializers.DecimalField(max_digits=12, decimal_places=4, required=False, allow_null=True)
    priority = serializers.ListField(child=serializers.CharField(), required=False)
    allow_swap = serializers.BooleanField(default=False)


class RollReturnRequestSerializer(serializers.Serializer):
    roll_id = serializers.UUIDField()
    return_length_m = serializers.DecimalField(max_digits=12, decimal_places=4, min_value=Decimal("0.01"))
    reference_no = serializers.CharField(max_length=64)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class RollScrapRequestSerializer(serializers.Serializer):
    roll_id = serializers.UUIDField()
    scrap_length_m = serializers.DecimalField(max_digits=12, decimal_places=4, min_value=Decimal("0.01"))
    reference_no = serializers.CharField(max_length=64)
    reason = serializers.CharField(max_length=255)


class ReconcileCutOrderRequestSerializer(serializers.Serializer):
    tolerance_m = serializers.DecimalField(max_digits=8, decimal_places=4, default=Decimal("1.0000"))
    close_order = serializers.BooleanField(default=False)


class BundleDispatchRequestSerializer(serializers.Serializer):
    route_destination = serializers.ChoiceField(
        choices=CutBundle.RouteDestination.choices, required=False
    )


class BundleReceiptConfirmSerializer(serializers.Serializer):
    received_qty = serializers.IntegerField(min_value=0)
    missing_components = serializers.ListField(child=serializers.CharField(), required=False, default=list)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
