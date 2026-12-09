from __future__ import annotations

from rest_framework import serializers

from apps.embellishment.models import (
    ComponentRoute,
    ComponentRouteStep,
    CPIInspection,
    EmbellishmentReadyItem,
    GatePass,
    GatePassLine,
    GatePassReceipt,
    GatePassReceiptLine,
)


class ComponentRouteStepSerializer(serializers.ModelSerializer):
    class Meta:
        model = ComponentRouteStep
        fields = [
            "id",
            "route",
            "step_order",
            "operation_name",
            "vendor_code",
            "vendor_name",
            "artwork_id",
            "artwork_revision",
            "lead_time_hours",
            "requires_cpi",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class ComponentRouteSerializer(serializers.ModelSerializer):
    steps = ComponentRouteStepSerializer(many=True, read_only=True)

    class Meta:
        model = ComponentRoute
        fields = [
            "id",
            "external_ems_dev_id",
            "style_code",
            "revision",
            "color_name",
            "component_code",
            "is_direct_to_supermarket",
            "status",
            "steps",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class EmbellishmentReadyItemSerializer(serializers.ModelSerializer):
    cut_order_no = serializers.CharField(source="cut_order.cut_order_no", read_only=True)
    sales_order_no = serializers.CharField(source="cut_order.sales_order_no", read_only=True)
    component_bundle_code = serializers.CharField(source="component_bundle.component_bundle_code", read_only=True)
    operation_name = serializers.CharField(source="route_step.operation_name", read_only=True)
    vendor_code = serializers.CharField(source="route_step.vendor_code", read_only=True)

    class Meta:
        model = EmbellishmentReadyItem
        fields = [
            "id",
            "cut_order",
            "cut_order_no",
            "sales_order_no",
            "component_bundle",
            "component_bundle_code",
            "route",
            "route_step",
            "operation_name",
            "vendor_code",
            "current_step_order",
            "pending_qty",
            "due_date",
            "hold_reason",
            "status",
            "created_at",
        ]
        read_only_fields = fields


class GatePassLineSerializer(serializers.ModelSerializer):
    cut_order_no = serializers.CharField(source="cut_order.cut_order_no", read_only=True)
    sales_order_no = serializers.CharField(source="cut_order.sales_order_no", read_only=True)
    component_bundle_code = serializers.CharField(source="component_bundle.component_bundle_code", read_only=True)
    open_qty = serializers.IntegerField(read_only=True)

    class Meta:
        model = GatePassLine
        fields = [
            "id",
            "cut_order",
            "cut_order_no",
            "sales_order_no",
            "component_bundle",
            "component_bundle_code",
            "ready_item",
            "route_step",
            "dispatched_qty",
            "received_qty",
            "approved_final_loss_qty",
            "open_qty",
            "is_rework",
            "parent_cpi",
        ]
        read_only_fields = fields


class GatePassSerializer(serializers.ModelSerializer):
    lines = GatePassLineSerializer(many=True, read_only=True)

    class Meta:
        model = GatePass
        fields = [
            "id",
            "gate_pass_no",
            "vendor_code",
            "vendor_name",
            "operation_name",
            "vehicle_no",
            "driver_name",
            "due_return_date",
            "dispatched_at",
            "dispatched_by",
            "status",
            "lines",
            "created_at",
        ]
        read_only_fields = fields


class GatePassReceiptLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = GatePassReceiptLine
        fields = ["id", "gate_pass_line", "returned_qty", "accepted_for_inspection_qty", "shortage_loss_qty"]
        read_only_fields = fields


class GatePassReceiptSerializer(serializers.ModelSerializer):
    lines = GatePassReceiptLineSerializer(many=True, read_only=True)

    class Meta:
        model = GatePassReceipt
        fields = ["id", "receipt_no", "gate_pass", "received_by", "received_at", "notes", "lines"]
        read_only_fields = fields


class CPIInspectionSerializer(serializers.ModelSerializer):
    component_bundle_code = serializers.CharField(source="component_bundle.component_bundle_code", read_only=True)

    class Meta:
        model = CPIInspection
        fields = [
            "id",
            "receipt_line",
            "component_bundle",
            "component_bundle_code",
            "operation_name",
            "artwork_revision",
            "inspected_qty",
            "passed_qty",
            "failed_qty",
            "held_qty",
            "defect_code",
            "disposition",
            "inspector_id",
            "is_rework_reinspection",
            "notes",
            "created_at",
        ]
        read_only_fields = fields
