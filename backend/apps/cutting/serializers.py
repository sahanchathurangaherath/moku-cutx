from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from apps.cutting.models import (
    BarcodeReprintLog,
    BundleMovementLedger,
    ComponentBundle,
    CostComparison,
    Cut,
    CutBatch,
    CutBatchComponentOutput,
    CutBundle,
    CutDocket,
    CutOrder,
    CutPanelQC,
    CuttingTable,
    FabricPickupLine,
    FabricPickupList,
    FabricRoll,
    GarmentBundle,
    LayExecution,
    LayQCInspection,
    LaySheet,
    LaySheetRollLine,
    LaySpreadingRollUsage,
    Marker,
    MarkerComponent,
    MarkerPoint,
    MarkerRatio,
    MiniMarker,
    RSMSOptimizationPolicy,
    RecutDocket,
    RecutLine,
    RecutRequest,
    ReplacementLink,
    ReoptimizationRun,
    RollInspection,
    RollLedger,
    RollSubstitutionLog,
    SewingIssue,
    SewingIssueLine,
    SupermarketStock,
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


class RollSubstitutionLogSerializer(serializers.ModelSerializer):
    old_roll_code = serializers.CharField(source="old_roll.roll_code", read_only=True)
    new_roll_code = serializers.CharField(source="new_roll.roll_code", read_only=True)

    class Meta:
        model = RollSubstitutionLog
        fields = [
            "id",
            "pickup_line",
            "old_roll",
            "old_roll_code",
            "new_roll",
            "new_roll_code",
            "reason",
            "approved_by",
            "created_at",
        ]
        read_only_fields = fields


class FabricPickupLineSerializer(serializers.ModelSerializer):
    roll_code = serializers.CharField(source="roll.roll_code", read_only=True)
    barcode = serializers.CharField(source="roll.barcode", read_only=True)

    class Meta:
        model = FabricPickupLine
        fields = [
            "id",
            "roll",
            "roll_code",
            "barcode",
            "planned_length_m",
            "actual_issued_m",
            "issue_method",
            "scanned_barcode",
            "received_by",
            "issued_at",
            "status",
        ]
        read_only_fields = fields


class FabricPickupListSerializer(serializers.ModelSerializer):
    lines = FabricPickupLineSerializer(many=True, read_only=True)

    class Meta:
        model = FabricPickupList
        fields = [
            "id",
            "pickup_no",
            "cut_order",
            "lay_sheet",
            "destination_table",
            "required_time",
            "status",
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


class LaySpreadingRollUsageSerializer(serializers.ModelSerializer):
    roll_code = serializers.CharField(source="roll.roll_code", read_only=True)

    class Meta:
        model = LaySpreadingRollUsage
        fields = [
            "id",
            "lay_execution",
            "roll",
            "roll_code",
            "from_ply",
            "to_ply",
            "actual_length_m",
            "splices_count",
            "defect_loss_m",
            "remnant_length_m",
            "operator_id",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def validate(self, attrs):
        if attrs["to_ply"] < attrs["from_ply"]:
            raise serializers.ValidationError({"to_ply": "to_ply must be greater than or equal to from_ply."})
        roll = attrs["roll"]
        max_len = roll.real_length_m if roll.real_length_m is not None else roll.tag_length_m
        if max_len > Decimal("0") and attrs["actual_length_m"] > max_len:
            raise serializers.ValidationError(
                {
                    "actual_length_m": (
                        f"Actual roll consumption ({attrs['actual_length_m']}m) cannot exceed "
                        f"roll issued/tag balance ({max_len}m) (BR-07)."
                    )
                }
            )
        return attrs


class CutBatchComponentOutputSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutBatchComponentOutput
        fields = [
            "id",
            "cut_batch",
            "component_code",
            "size_code",
            "expected_qty",
            "accepted_qty",
            "rejected_qty",
            "missing_qty",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def validate(self, attrs):
        cut_batch = attrs["cut_batch"]
        comp_code = attrs["component_code"]
        size_code = attrs["size_code"]

        marker = cut_batch.lay_sheet.cut.marker
        ratio_val = int((marker.size_ratios or {}).get(size_code, 0))
        if ratio_val > 0 and cut_batch.actual_plies > 0:
            comp = marker.components.filter(component_code=comp_code).first()
            per_garment = comp.pieces_per_garment if comp else 1
            derived_expected = cut_batch.actual_plies * ratio_val * per_garment
            if not attrs.get("expected_qty"):
                attrs["expected_qty"] = derived_expected
            elif attrs["expected_qty"] != derived_expected:
                raise serializers.ValidationError(
                    {
                        "expected_qty": (
                            f"Expected qty ({attrs['expected_qty']}) does not match "
                            f"actual_plies x ratio x pieces_per_garment ({derived_expected}) (BR-09)."
                        )
                    }
                )
        return attrs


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


class ReplacementLinkSerializer(serializers.ModelSerializer):
    replacement_barcode = serializers.CharField(
        source="replacement_component_bundle.component_bundle_code", read_only=True
    )
    replacement_location = serializers.CharField(
        source="replacement_component_bundle.current_location", read_only=True
    )

    class Meta:
        model = ReplacementLink
        fields = [
            "id",
            "recut_line",
            "original_component_bundle",
            "replacement_component_bundle",
            "replacement_barcode",
            "replacement_location",
            "replaced_sequence_ids",
            "accepted_qty",
            "reconciled_at",
            "created_at",
        ]
        read_only_fields = fields


class RecutLineSerializer(serializers.ModelSerializer):
    remaining_qty = serializers.IntegerField(read_only=True)
    replacement_links = ReplacementLinkSerializer(many=True, read_only=True)

    class Meta:
        model = RecutLine
        fields = [
            "id",
            "original_component_bundle",
            "component_code",
            "size_code",
            "affected_sequence_ids",
            "confirmed_shortage_qty",
            "approved_qty",
            "accepted_replacement_qty",
            "remaining_qty",
            "replacement_links",
        ]
        read_only_fields = fields


class RecutDocketSerializer(serializers.ModelSerializer):
    allocated_roll_code = serializers.CharField(source="allocated_roll.roll_code", read_only=True)

    class Meta:
        model = RecutDocket
        fields = [
            "id",
            "docket_no",
            "recut_request",
            "cut_order",
            "marker",
            "output_per_ply",
            "planned_plies",
            "planned_length_m",
            "allocated_roll",
            "allocated_roll_code",
            "reserved_length_m",
            "due_date",
            "status",
            "created_at",
        ]
        read_only_fields = fields


class RecutRequestSerializer(serializers.ModelSerializer):
    lines = RecutLineSerializer(many=True, read_only=True)
    dockets = RecutDocketSerializer(many=True, read_only=True)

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
            "source_type",
            "source_doc_id",
            "gate_pass_line_id",
            "requested_by",
            "qc_confirmed_by",
            "approved_by",
            "status",
            "lines",
            "dockets",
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


class ComponentBundleSerializer(serializers.ModelSerializer):
    garment_bundle_code = serializers.CharField(source="garment_bundle.garment_bundle_code", read_only=True)
    size_code = serializers.CharField(source="garment_bundle.size_code", read_only=True)
    shade_group = serializers.CharField(source="garment_bundle.shade_group", read_only=True)

    class Meta:
        model = ComponentBundle
        fields = [
            "id",
            "component_bundle_code",
            "garment_bundle",
            "garment_bundle_code",
            "size_code",
            "shade_group",
            "component_code",
            "component_name",
            "quantity",
            "sequence_start",
            "sequence_end",
            "route_revision",
            "requires_embellishment",
            "current_location",
            "status",
            "label_status",
            "split_from",
            "merged_into",
            "created_at",
        ]
        read_only_fields = fields


class GarmentBundleSerializer(serializers.ModelSerializer):
    component_bundles = ComponentBundleSerializer(many=True, read_only=True)

    class Meta:
        model = GarmentBundle
        fields = [
            "id",
            "garment_bundle_code",
            "cut_order",
            "lay_sheet",
            "cut_batch",
            "color_name",
            "size_code",
            "shade_group",
            "sequence_start",
            "sequence_end",
            "garment_qty",
            "component_bundles",
            "created_at",
        ]
        read_only_fields = fields


class BundleMovementLedgerSerializer(serializers.ModelSerializer):
    class Meta:
        model = BundleMovementLedger
        fields = [
            "id",
            "transaction_id",
            "component_bundle",
            "from_location",
            "to_location",
            "qty",
            "source_doc_type",
            "source_doc_id",
            "actor_id",
            "scanned_at",
        ]
        read_only_fields = fields


class BarcodeReprintLogSerializer(serializers.ModelSerializer):
    component_bundle_code = serializers.CharField(source="component_bundle.component_bundle_code", read_only=True)

    class Meta:
        model = BarcodeReprintLog
        fields = ["id", "component_bundle", "component_bundle_code", "reprinted_by", "reason", "reprinted_at"]
        read_only_fields = fields


class SupermarketStockSerializer(serializers.ModelSerializer):
    component_bundle_code = serializers.CharField(source="component_bundle.component_bundle_code", read_only=True)
    available_count = serializers.SerializerMethodField()

    class Meta:
        model = SupermarketStock
        fields = [
            "id",
            "cut_order",
            "component_bundle",
            "component_bundle_code",
            "component_code",
            "size_code",
            "shade_group",
            "bin_location",
            "available_count",
            "available_sequence_ids",
            "reserved_sequence_ids",
            "issued_sequence_ids",
            "held_sequence_ids",
            "status",
            "created_at",
        ]
        read_only_fields = fields

    def get_available_count(self, obj: SupermarketStock) -> int:
        return len(obj.available_sequence_ids or [])


class SewingIssueLineSerializer(serializers.ModelSerializer):
    component_bundle_code = serializers.CharField(source="component_bundle.component_bundle_code", read_only=True)

    class Meta:
        model = SewingIssueLine
        fields = ["id", "supermarket_stock", "component_bundle", "component_bundle_code", "component_code", "issued_qty", "sequence_ids"]
        read_only_fields = fields


class SewingIssueSerializer(serializers.ModelSerializer):
    lines = SewingIssueLineSerializer(many=True, read_only=True)

    class Meta:
        model = SewingIssue
        fields = [
            "id",
            "issue_no",
            "cut_order",
            "sewing_line_code",
            "sewing_plan_date",
            "size_code",
            "shade_group",
            "complete_sets_qty",
            "issued_sequence_ids",
            "status",
            "lines",
            "created_at",
        ]
        read_only_fields = fields
