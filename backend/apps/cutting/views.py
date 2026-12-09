from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import F, Sum
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.cutting.events import emit_cms_event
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
    ReoptimizationRun,
    RollInspection,
    RollLedger,
    RollSubstitutionLog,
    SewingIssue,
    SupermarketMovementLedger,
    SupermarketStock,
    VarianceRecord,
)
from apps.order_book.models import OrderBookEntry
from apps.cutting.rsms import generate_rsms_scenarios
from apps.cutting.serializers import (
    AtomicRollReserveSerializer,
    BarcodeReprintLogSerializer,
    BundleDispatchRequestSerializer,
    BundleMovementLedgerSerializer,
    BundleReceiptConfirmSerializer,
    ComponentBundleSerializer,
    CostComparisonRequestSerializer,
    CostComparisonSerializer,
    CutBatchComponentOutputSerializer,
    CutBatchSerializer,
    CutBundleSerializer,
    CutDocketSerializer,
    CutOrderSerializer,
    CutPanelQCSerializer,
    CutSerializer,
    CuttingTableSerializer,
    FabricPickupListSerializer,
    FabricRollSerializer,
    GarmentBundleSerializer,
    GenerateSequenceRequestSerializer,
    LayExecutionSerializer,
    LayQCInspectionSerializer,
    LaySheetSerializer,
    LaySpreadingRollUsageSerializer,
    MarkerComponentSerializer,
    MarkerPointSerializer,
    MarkerSerializer,
    MiniMarkerSerializer,
    RSMSOptimizationPolicySerializer,
    OrderBookCMSSerializer,
    ReconcileCutOrderRequestSerializer,
    RecutDocketSerializer,
    RecutRequestSerializer,
    ReplacementLinkSerializer,
    ReoptimizationRunSerializer,
    RollInspectionSerializer,
    RollLedgerSerializer,
    RollReturnRequestSerializer,
    RollScrapRequestSerializer,
    RollSubstitutionLogSerializer,
    RSMSRecommendRequestSerializer,
    SewingIssueSerializer,
    SupermarketStockSerializer,
    VarianceRecordSerializer,
)
from apps.cutting.services import matching
from apps.cutting.services.audit_analytics import (
    compute_cut_to_bundle_audit,
    compute_fabric_reconciliation,
    detect_scrap_anomalies,
    find_recut_matching_rolls,
)
from apps.cutting.services.bundle_service import (
    BundleError,
    generate_bundle_guide,
    merge_component_bundles,
    reprint_component_barcode,
    scan_component_bundle,
    split_component_bundle,
)
from apps.cutting.services.capacity_planner import auto_plan_dockets
from apps.cutting.services.costing import MixedCurrencyError, compute_cost_comparison
from apps.cutting.services.kpi_reports import (
    report_oc_cutting_tracker,
    report_plan_achievement,
    report_recut_dashboard,
    report_sewing_readiness,
    report_table_utilization,
)
from apps.cutting.services.maker_checker import MakerCheckerViolation
from apps.cutting.services.pickup_service import (
    PickupError,
    generate_pickup_list,
    issue_pickup_line_by_scan,
    substitute_pickup_roll,
)
from apps.cutting.services.recut_service import (
    RecutError,
    approve_recut_request,
    cancel_recut_request,
    complete_recut_replacement,
    create_recut_docket,
    create_structured_recut,
)
from apps.cutting.services.reconciliation import (
    ExcessReturnError,
    reconcile_cut_order,
    record_scrap,
    return_end_bit,
)
from apps.cutting.services.roll_importer import (
    build_roll_template_csv,
    commit_roll_rows,
    parse_roll_csv_bytes,
    preview_roll_rows,
)
from apps.cutting.services.sequencing_engine import (
    FabricShortage,
    generate_for_cut_order,
    release_planned_reservation,
)
from apps.cutting.services.supermarket_service import (
    SupermarketError,
    compute_supermarket_readiness,
    issue_complete_sets_to_sewing,
    receive_into_supermarket,
    return_from_sewing,
)
from apps.cutting.services.variance import (
    apply_variance,
    approve_reoptimization,
    discard_reoptimization,
    prepare_reoptimization,
)
from apps.identity.models import Company


class RLSMixin:
    """Wraps DRF ViewSet actions in PgBouncer-safe `SET LOCAL app.tenant_id`."""

    def _run_scoped(self, request: Request, fn):
        principal: AegisPrincipal = request.user
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            return fn()


class ScopedModelViewSet(RLSMixin, viewsets.ModelViewSet):
    """Base ModelViewSet ensuring every standard CRUD method runs inside `rls_scope`."""

    def get_queryset(self):
        qs = super().get_queryset()
        p = getattr(self.request, "user", None)
        if p and not getattr(p, "is_super_admin", False) and getattr(p, "tenant_id", None):
            if hasattr(qs.model, "tenant_id"):
                qs = qs.filter(tenant_id=p.tenant_id)
        return qs

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedModelViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedModelViewSet, self).retrieve(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedModelViewSet, self).create(request, *args, **kwargs))

    def update(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedModelViewSet, self).update(request, *args, **kwargs))

    def partial_update(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(
            request, lambda: super(ScopedModelViewSet, self).partial_update(request, *args, **kwargs)
        )

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedModelViewSet, self).destroy(request, *args, **kwargs))

    def perform_create(self, serializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class ScopedReadOnlyViewSet(RLSMixin, viewsets.ReadOnlyModelViewSet):
    def get_queryset(self):
        qs = super().get_queryset()
        p = getattr(self.request, "user", None)
        if p and not getattr(p, "is_super_admin", False) and getattr(p, "tenant_id", None):
            if hasattr(qs.model, "tenant_id"):
                qs = qs.filter(tenant_id=p.tenant_id)
        return qs

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedReadOnlyViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ScopedReadOnlyViewSet, self).retrieve(request, *args, **kwargs))


class CMSOrderBookViewSet(ScopedReadOnlyViewSet):
    serializer_class = OrderBookCMSSerializer
    module_code = "cms"
    required_permission = "cms.cut_order.view"
    queryset = OrderBookEntry.objects.all()


class FabricRollViewSet(ScopedModelViewSet):
    serializer_class = FabricRollSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.roll.view",
        "retrieve": "cms.roll.view",
        "create": "cms.roll.reserve",
        "update": "cms.roll.reserve",
        "partial_update": "cms.roll.reserve",
        "reserve_atomic": "cms.roll.reserve",
        "download_template": "cms.roll.view",
        "upload_preview": "cms.roll.reserve",
        "upload_commit": "cms.roll.reserve",
    }
    queryset = FabricRoll.objects.all()

    def _extract_roll_rows(self, request: Request) -> list[dict]:
        uploaded = request.FILES.get("file")
        if uploaded is not None:
            return parse_roll_csv_bytes(uploaded.read())
        rows = request.data.get("rows") if isinstance(request.data, dict) else None
        return rows if isinstance(rows, list) else []

    @action(detail=False, methods=["get"], url_path="template")
    def download_template(self, request: Request) -> HttpResponse:
        resp = HttpResponse(build_roll_template_csv(), content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="roll_inventory_template.csv"'
        return resp

    @action(detail=False, methods=["post"], url_path="upload/preview")
    def upload_preview(self, request: Request) -> Response:
        def _preview() -> Response:
            rows = self._extract_roll_rows(request)
            if not rows:
                return Response(
                    {"detail": "Provide either a CSV 'file' or JSON 'rows' list."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(preview_roll_rows(rows, tenant_id=request.user.tenant_id))

        return self._run_scoped(request, _preview)

    @action(detail=False, methods=["post"], url_path="upload/commit")
    def upload_commit(self, request: Request) -> Response:
        def _commit() -> Response:
            rows = self._extract_roll_rows(request)
            if not rows:
                return Response(
                    {"detail": "Provide either a CSV 'file' or JSON 'rows' list."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            p: AegisPrincipal = request.user
            return Response(
                commit_roll_rows(
                    rows,
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    user_id=p.user_id,
                )
            )

        return self._run_scoped(request, _commit)

    def perform_create(self, serializer: FabricRollSerializer) -> None:
        p: AegisPrincipal = self.request.user
        roll: FabricRoll = serializer.save(
            tenant_id=p.tenant_id,
            branch_id=p.active_branch_id,
            created_by=p.user_id,
        )
        RollLedger.objects.create(
            tenant_id=p.tenant_id,
            branch_id=p.active_branch_id,
            created_by=p.user_id,
            roll=roll,
            entry_type=RollLedger.EntryType.RECEIPT,
            delta_length_m=roll.available_length_m,
            balance_after_m=roll.available_length_m,
            reference_no=roll.roll_code,
            notes="Initial fabric roll receipt",
        )

    @extend_schema(request=AtomicRollReserveSerializer)
    @action(detail=False, methods=["post"], url_path="reserve-atomic")
    def reserve_atomic(self, request: Request) -> Response:
        """
        Deadlock-free atomic roll reservation & issue:
        locks requested rolls in sorted UUID order (`select_for_update().order_by("id")`),
        blocks uninspected/held rolls and negative balances with 422, appends immutable
        RollLedger ISSUE rows, and emits `cms.roll.shortage.v1` if stock drops < 50m.
        """

        def _reserve() -> Response:
            p: AegisPrincipal = request.user
            ser = AtomicRollReserveSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data

            sorted_ids = sorted(data["roll_ids"])
            rolls = list(
                FabricRoll.objects.select_for_update()
                .filter(id__in=sorted_ids, status=FabricRoll.Status.AVAILABLE, is_active=True)
                .order_by("id")
            )
            if len(rolls) != len(sorted_ids):
                return Response(
                    {"code": "ROLL_UNAVAILABLE", "detail": "One or more rolls are not available or are on QC hold."},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

            total_avail = sum((r.available_length_m for r in rolls), Decimal("0.0000"))
            remaining_to_issue: Decimal = data["length_to_issue_m"]
            if total_avail < remaining_to_issue:
                return Response(
                    {
                        "code": "INSUFFICIENT_FABRIC",
                        "detail": f"Requested {remaining_to_issue}m but only {total_avail}m available.",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

            updated_rolls: list[dict] = []
            affected_fabrics: set[str] = set()
            for r in rolls:
                if remaining_to_issue <= Decimal("0.0000"):
                    break
                take = min(r.available_length_m, remaining_to_issue)
                r.used_length_m = (r.used_length_m + take).quantize(Decimal("0.0001"))
                r.available_length_m = (r.available_length_m - take).quantize(Decimal("0.0001"))
                r.status = (
                    FabricRoll.Status.DEPLETED
                    if r.available_length_m == Decimal("0.0000")
                    else FabricRoll.Status.AVAILABLE
                )
                r.version += 1
                r.updated_by = p.user_id
                r.save(
                    update_fields=[
                        "used_length_m",
                        "available_length_m",
                        "status",
                        "version",
                        "updated_by",
                        "updated_at",
                    ]
                )

                RollLedger.objects.create(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    created_by=p.user_id,
                    roll=r,
                    entry_type=RollLedger.EntryType.ISSUE,
                    delta_length_m=(-take).quantize(Decimal("0.0001")),
                    actual_qty_m=take.quantize(Decimal("0.0001")),
                    balance_after_m=r.available_length_m,
                    reference_no=data["cut_order_no"],
                    notes=f"Atomic issue to {data['cut_order_no']}",
                )

                remaining_to_issue -= take
                affected_fabrics.add(r.fabric_code)
                updated_rolls.append(
                    {
                        "roll_id": str(r.id),
                        "roll_code": r.roll_code,
                        "issued_m": str(take.quantize(Decimal("0.01"))),
                        "remaining_m": str(r.available_length_m.quantize(Decimal("0.01"))),
                        "status": r.status,
                    }
                )

            for fab in affected_fabrics:
                agg = FabricRoll.objects.filter(
                    fabric_code=fab, status=FabricRoll.Status.AVAILABLE, is_active=True
                ).aggregate(total=Sum("available_length_m"))
                rem = agg["total"] or Decimal("0.0000")
                if rem < Decimal("50.0000"):
                    emit_cms_event(
                        event_type="cms.roll.shortage.v1",
                        tenant_id=str(p.tenant_id),
                        branch_id=p.active_branch_id,
                        correlation_id=getattr(request, "correlation_id", ""),
                        payload={
                            "fabric_code": fab,
                            "remaining_length_m": str(rem.quantize(Decimal("0.01"))),
                            "triggered_by_cut_order": data["cut_order_no"],
                        },
                    )

            return Response({"cut_order_no": data["cut_order_no"], "issued_rolls": updated_rolls})

        return self._run_scoped(request, _reserve)


class RollInspectionViewSet(ScopedModelViewSet):
    """
    Blueprint Stage 03 Roll QC Hold Gate:
    - PASSED inspection unlocks the roll to AVAILABLE and sets verified cuttable width.
    - FAILED inspection places the roll in QC_HOLD and deactivates it from sequencing/issue.
    """

    serializer_class = RollInspectionSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.roll.view",
        "retrieve": "cms.roll.view",
        "create": "cms.roll.reserve",
    }
    queryset = RollInspection.objects.select_related("roll")

    def perform_create(self, serializer: RollInspectionSerializer) -> None:
        p: AegisPrincipal = self.request.user
        insp: RollInspection = serializer.save(
            tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id
        )
        roll = FabricRoll.objects.select_for_update().get(id=insp.roll_id)
        if insp.result == RollInspection.Result.PASSED:
            cuttable = max(int(insp.actual_width_mm) - int(insp.selvedge_allowance_mm), 0)
            roll.cuttable_width_mm = cuttable
            roll.width_verified = True
            if insp.actual_length_m is not None:
                roll.real_length_m = insp.actual_length_m
                roll.recalculate_available()
            if insp.shrinkage_group_verified:
                roll.shrinkage_group = insp.shrinkage_group_verified
            roll.status = FabricRoll.Status.AVAILABLE
            roll.is_active = True
        else:
            roll.status = FabricRoll.Status.QC_HOLD
            roll.is_active = False
            roll.width_verified = False
        roll.version += 1
        roll.updated_by = p.user_id
        roll.save()


class RollLedgerViewSet(ScopedReadOnlyViewSet):
    serializer_class = RollLedgerSerializer
    module_code = "cms"
    required_permission = "cms.roll.view"
    queryset = RollLedger.objects.select_related("roll")


class RollReturnView(RLSMixin, APIView):
    """Blueprint Edge Case #15: End-bit return guarded against exceeding issued stock."""

    module_code = "cms"
    required_permission = "cms.roll.reserve"

    @extend_schema(request=RollReturnRequestSerializer)
    def post(self, request: Request) -> Response:
        def _ret() -> Response:
            p: AegisPrincipal = request.user
            ser = RollReturnRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            try:
                roll = return_end_bit(
                    roll_id=data["roll_id"],
                    return_length_m=data["return_length_m"],
                    reference_no=data["reference_no"],
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    user_id=p.user_id,
                    notes=data.get("notes", ""),
                )
            except ExcessReturnError as exc:
                return Response(
                    {"code": "EXCESS_RETURN", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(FabricRollSerializer(roll).data)

        return self._run_scoped(request, _ret)


class RollScrapView(RLSMixin, APIView):
    """Blueprint Flowchart 05 Step 8: Classified scrap/damage write-off."""

    module_code = "cms"
    required_permission = "cms.roll.reserve"

    @extend_schema(request=RollScrapRequestSerializer)
    def post(self, request: Request) -> Response:
        def _scrap() -> Response:
            p: AegisPrincipal = request.user
            ser = RollScrapRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            try:
                roll = record_scrap(
                    roll_id=data["roll_id"],
                    scrap_length_m=data["scrap_length_m"],
                    reference_no=data["reference_no"],
                    reason=data["reason"],
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    user_id=p.user_id,
                )
            except ValueError as exc:
                return Response(
                    {"code": "INVALID_SCRAP", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(FabricRollSerializer(roll).data)

        return self._run_scoped(request, _scrap)


class MarkerViewSet(ScopedModelViewSet):
    serializer_class = MarkerSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
        "approve": "cms.cut_order.approve",
        "supersede": "cms.cut_order.approve",
    }
    queryset = Marker.objects.prefetch_related("points", "ratios")

    def perform_create(self, serializer: MarkerSerializer) -> None:
        p: AegisPrincipal = self.request.user
        marker: Marker = serializer.save(
            tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id
        )
        for idx, (size_code, ratio) in enumerate((marker.size_ratios or {}).items()):
            MarkerRatio.objects.update_or_create(
                marker=marker,
                size_code=str(size_code),
                defaults={
                    "tenant_id": p.tenant_id,
                    "branch_id": p.active_branch_id,
                    "created_by": p.user_id,
                    "ratio": int(ratio),
                    "sort_order": idx,
                },
            )

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        """Advance marker through approval lifecycle (or activate directly if requested)."""

        def _approve() -> Response:
            p: AegisPrincipal = request.user
            marker: Marker = self.get_object()
            target = request.data.get("target_status", Marker.ApprovalStatus.ACTIVE)
            if marker.status == Marker.ApprovalStatus.SUPERSEDED:
                return Response(
                    {"code": "MARKER_SUPERSEDED", "detail": "Cannot approve a superseded marker."},
                    status=status.HTTP_409_CONFLICT,
                )
            if target not in {
                Marker.ApprovalStatus.CAD_VERIFIED,
                Marker.ApprovalStatus.QA_APPROVED,
                Marker.ApprovalStatus.ACTIVE,
            }:
                return Response(
                    {"code": "INVALID_TARGET_STATUS", "detail": f"Invalid target_status: {target}"},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            marker.status = target
            marker.updated_by = p.user_id
            marker.save(update_fields=["status", "updated_by", "updated_at"])
            return Response(MarkerSerializer(marker).data)

        return self._run_scoped(request, _approve)

    @action(detail=True, methods=["post"])
    def supersede(self, request: Request, pk: str | None = None) -> Response:
        """Blueprint Edge Case #18: Create a new revision while preserving prior marker on existing lays."""

        def _supersede() -> Response:
            p: AegisPrincipal = request.user
            old: Marker = self.get_object()
            new_marker = Marker.objects.create(
                tenant_id=p.tenant_id,
                branch_id=p.active_branch_id,
                created_by=p.user_id,
                marker_code=old.marker_code,
                revision=old.revision + 1,
                style_code=old.style_code,
                fabric_code=old.fabric_code,
                fabric_component=old.fabric_component,
                marker_type=old.marker_type,
                shrinkage_group=old.shrinkage_group,
                status=Marker.ApprovalStatus.ACTIVE,
                size_ratios=request.data.get("size_ratios", old.size_ratios),
                efficiency_pct=request.data.get("efficiency_pct", old.efficiency_pct),
                marker_length_m=request.data.get("marker_length_m", old.marker_length_m),
                marker_end_allowance_cm=request.data.get("marker_end_allowance_cm", old.marker_end_allowance_cm),
                marker_width_mm=request.data.get("marker_width_mm", old.marker_width_mm),
                marker_width_unit=request.data.get("marker_width_unit", old.marker_width_unit),
                selvedge_margin_mm=request.data.get("selvedge_margin_mm", old.selvedge_margin_mm),
            )
            old.status = Marker.ApprovalStatus.SUPERSEDED
            old.superseded_by = new_marker
            old.updated_by = p.user_id
            old.save(update_fields=["status", "superseded_by", "updated_by", "updated_at"])
            return Response(MarkerSerializer(new_marker).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _supersede)


class MarkerPointViewSet(ScopedModelViewSet):
    serializer_class = MarkerPointSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
    }
    queryset = MarkerPoint.objects.select_related("marker")


class MiniMarkerViewSet(ScopedModelViewSet):
    serializer_class = MiniMarkerSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
    }
    queryset = MiniMarker.objects.all()


class MarkerComponentViewSet(ScopedModelViewSet):
    serializer_class = MarkerComponentSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
        "destroy": "cms.cut_order.create",
    }
    queryset = MarkerComponent.objects.select_related("marker")


class RSMSOptimizationPolicyViewSet(ScopedModelViewSet):
    serializer_class = RSMSOptimizationPolicySerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.approve",
        "update": "cms.cut_order.approve",
        "partial_update": "cms.cut_order.approve",
        "destroy": "cms.cut_order.approve",
    }
    queryset = RSMSOptimizationPolicy.objects.all()


class CuttingTableViewSet(ScopedModelViewSet):
    serializer_class = CuttingTableSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = CuttingTable.objects.all()


class CutDocketViewSet(ScopedModelViewSet):
    serializer_class = CutDocketSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = CutDocket.objects.select_related("cutting_table", "cut_order", "club", "cut")


class RSMSRecommendView(RLSMixin, APIView):
    """Legacy RSMS scenario recommender (Decimal math, zero floats, respects QC-available rolls)."""

    module_code = "cms"
    required_permission = "cms.roll.view"

    @extend_schema(request=RSMSRecommendRequestSerializer)
    def post(self, request: Request) -> Response:
        def _recommend() -> Response:
            ser = RSMSRecommendRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            scenarios = generate_rsms_scenarios(
                fabric_code=data["fabric_code"],
                required_length_m=data["required_length_m"],
                min_width_mm=data["min_width_mm"],
                shade_group=data.get("shade_group") or None,
                shrinkage_group=data.get("shrinkage_group") or None,
                marker_length_m=data.get("marker_length_m"),
            )
            return Response(
                {
                    "fabric_code": data["fabric_code"],
                    "required_length_m": str(data["required_length_m"]),
                    "scenario_count": len(scenarios),
                    "scenarios": scenarios,
                }
            )

        return self._run_scoped(request, _recommend)


class CutViewSet(ScopedModelViewSet):
    """Individual cuts inside a CutOrder; enforces Blueprint rule that marker must be ACTIVE."""

    serializer_class = CutSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "destroy": "cms.cut_order.create",
    }
    queryset = Cut.objects.select_related("cut_order", "marker")

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        def _destroy() -> Response:
            cut: Cut = self.get_object()
            issued = LaySheet.objects.filter(
                cut=cut,
                is_active_version=True,
                status__in=[
                    LaySheet.Status.ISSUED,
                    LaySheet.Status.SPREADING,
                    LaySheet.Status.LAY_QC,
                    LaySheet.Status.CUTTING,
                    LaySheet.Status.COMPLETED,
                ],
            ).exists()
            if issued:
                return Response(
                    {"code": "ISSUED_LAY_EXISTS", "detail": "Cannot delete a cut with issued or active floor lay sheets."},
                    status=status.HTTP_409_CONFLICT,
                )
            release_planned_reservation(cut.cut_order, user_id=request.user.user_id, cut_ids=[cut.id])
            cut.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        return self._run_scoped(request, _destroy)

    def create(self, request: Request, *args, **kwargs) -> Response:
        def _create() -> Response:
            ser = self.get_serializer(data=request.data)
            ser.is_valid(raise_exception=True)
            marker: Marker = ser.validated_data["marker"]
            if marker.status != Marker.ApprovalStatus.ACTIVE:
                return Response(
                    {
                        "code": "MARKER_NOT_ACTIVE",
                        "detail": f"Marker '{marker.marker_code}' must be ACTIVE before assigning to a cut.",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            p: AegisPrincipal = request.user
            cut = ser.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)
            return Response(CutSerializer(cut).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)


class CutOrderViewSet(ScopedModelViewSet):
    serializer_class = CutOrderSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "destroy": "cms.cut_order.create",
        "approve": "cms.cut_order.approve",
        "generate_sequence": "cms.cut_order.create",
        "cost_comparison": "cms.cut_order.view",
        "reconcile": "cms.cut_order.approve",
    }
    queryset = CutOrder.objects.select_related("marker")

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        def _destroy() -> Response:
            order: CutOrder = self.get_object()
            issued = LaySheet.objects.filter(
                cut_order=order,
                is_active_version=True,
                status__in=[
                    LaySheet.Status.ISSUED,
                    LaySheet.Status.SPREADING,
                    LaySheet.Status.LAY_QC,
                    LaySheet.Status.CUTTING,
                    LaySheet.Status.COMPLETED,
                ],
            ).exists()
            if issued:
                return Response(
                    {
                        "code": "ISSUED_LAY_EXISTS",
                        "detail": "Cannot delete a cut order with issued or active floor lay sheets.",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            release_planned_reservation(order, user_id=request.user.user_id)
            order.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        return self._run_scoped(request, _destroy)

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        def _approve() -> Response:
            expected_version = request.data.get("version")
            order: CutOrder = self.get_object()
            if order.status not in (CutOrder.Status.DRAFT, CutOrder.Status.REVIEW):
                return Response(
                    {
                        "code": "INVALID_STATE_TRANSITION",
                        "detail": f"Cut order in status '{order.status}' cannot be approved.",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            if expected_version is not None and int(expected_version) != order.version:
                return Response(
                    {"code": "VERSION_CONFLICT", "detail": "Cut order was modified by another user."},
                    status=status.HTTP_409_CONFLICT,
                )
            CutOrder.objects.filter(id=order.id, version=order.version).update(
                status=CutOrder.Status.APPROVED,
                version=F("version") + 1,
                updated_by=request.user.user_id,
            )
            order.refresh_from_db()
            return Response(CutOrderSerializer(order).data)

        return self._run_scoped(request, _approve)

    @extend_schema(request=GenerateSequenceRequestSerializer)
    @action(detail=True, methods=["post"], url_path="generate-sequence")
    def generate_sequence(self, request: Request, pk: str | None = None) -> Response:
        """Run ported RMS sequencing engine and generate versioned LaySheets."""

        def _seq() -> Response:
            p: AegisPrincipal = request.user
            order: CutOrder = self.get_object()
            ser = GenerateSequenceRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            company = Company.objects.filter(id=order.tenant_id).only(
                "roll_match_priority", "allow_marker_variant_swap"
            ).first()
            priority = data.get("priority") or (company.roll_match_priority if company and company.roll_match_priority else None)
            allow_swap = (
                data["allow_swap"]
                if "allow_swap" in request.data
                else (company.allow_marker_variant_swap if company else False)
            )
            try:
                sheets = generate_for_cut_order(
                    order,
                    user_id=p.user_id,
                    priority=priority,
                    allow_swap=allow_swap,
                )
            except FabricShortage as exc:
                return Response(
                    {"code": "FABRIC_SHORTAGE", "detail": str(exc), "shortage": exc.shortage},
                    status=status.HTTP_409_CONFLICT,
                )
            except (ValueError, matching.InvalidPriority) as exc:
                return Response(
                    {"code": "SEQUENCE_VALIDATION_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(LaySheetSerializer(sheets, many=True).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _seq)

    @extend_schema(request=CostComparisonRequestSerializer)
    @action(detail=True, methods=["post"], url_path="cost-comparison")
    def cost_comparison(self, request: Request, pk: str | None = None) -> Response:
        def _cost() -> Response:
            p: AegisPrincipal = request.user
            order: CutOrder = self.get_object()
            ser = CostComparisonRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            try:
                comp = compute_cost_comparison(
                    order,
                    user_id=p.user_id,
                    cost_rate=data.get("cost_rate"),
                    priority=data.get("priority"),
                    allow_swap=data.get("allow_swap", False),
                )
            except MixedCurrencyError as exc:
                return Response(
                    {"code": "MIXED_CURRENCY", "detail": str(exc)},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(CostComparisonSerializer(comp).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _cost)

    @extend_schema(request=ReconcileCutOrderRequestSerializer)
    @action(detail=True, methods=["post"])
    def reconcile(self, request: Request, pk: str | None = None) -> Response:
        def _reconcile() -> Response:
            p: AegisPrincipal = request.user
            order: CutOrder = self.get_object()
            ser = ReconcileCutOrderRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            result = reconcile_cut_order(
                order,
                tolerance_m=data["tolerance_m"],
                close_order=data["close_order"],
                user_id=p.user_id,
                correlation_id=getattr(request, "correlation_id", ""),
            )
            return Response(result)

        return self._run_scoped(request, _reconcile)


class LaySheetViewSet(ScopedReadOnlyViewSet):
    serializer_class = LaySheetSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "issue": "cms.roll.reserve",
        "start_spreading": "cms.cut_order.create",
        "lock_rolls": "cms.roll.reserve",
        "start_cutting": "cms.cut_order.create",
        "qc_exception": "cms.cut_order.approve",
    }
    queryset = LaySheet.objects.select_related("cut_order", "cut", "cutting_table").prefetch_related("lines__roll")

    @action(detail=True, methods=["post"])
    def issue(self, request: Request, pk: str | None = None) -> Response:
        def _issue() -> Response:
            p: AegisPrincipal = request.user
            sheet: LaySheet = self.get_object()
            if sheet.status not in (LaySheet.Status.PLANNED, LaySheet.Status.APPROVED):
                return Response(
                    {"code": "INVALID_STATE_TRANSITION", "detail": f"LaySheet in status '{sheet.status}' cannot be issued."},
                    status=status.HTTP_409_CONFLICT,
                )
            sheet.status = LaySheet.Status.ISSUED
            sheet.issued_at = timezone.now()
            sheet.issued_by = p.user_id
            sheet.save(update_fields=["status", "issued_at", "issued_by", "updated_at"])
            return Response(LaySheetSerializer(sheet).data)

        return self._run_scoped(request, _issue)

    @action(detail=True, methods=["post"], url_path="start-spreading")
    def start_spreading(self, request: Request, pk: str | None = None) -> Response:
        def _spread() -> Response:
            sheet: LaySheet = self.get_object()
            if sheet.material_status == LaySheet.MaterialStatus.MATERIAL_PENDING:
                return Response(
                    {
                        "code": "MATERIAL_PENDING",
                        "detail": "Fabric pick-up list is not fully issued; lay cannot start spreading (BR-05).",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            if sheet.status != LaySheet.Status.ISSUED:
                return Response(
                    {"code": "INVALID_STATE_TRANSITION", "detail": "LaySheet must be ISSUED before spreading."},
                    status=status.HTTP_409_CONFLICT,
                )
            sheet.status = LaySheet.Status.SPREADING
            sheet.save(update_fields=["status", "updated_at"])
            sheet.cut_order.status = CutOrder.Status.SPREADING
            sheet.cut_order.save(update_fields=["status", "updated_at"])
            return Response(LaySheetSerializer(sheet).data)

        return self._run_scoped(request, _spread)

    @action(detail=True, methods=["post"], url_path="lock-rolls")
    def lock_rolls(self, request: Request, pk: str | None = None) -> Response:
        def _lock() -> Response:
            sheet: LaySheet = self.get_object()
            line_ids = request.data.get("line_ids", [])
            LaySheetRollLine.objects.filter(lay_sheet=sheet, id__in=line_ids).update(locked=True)
            sheet.refresh_from_db()
            return Response(LaySheetSerializer(sheet).data)

        return self._run_scoped(request, _lock)

    @action(detail=True, methods=["post"], url_path="start-cutting")
    def start_cutting(self, request: Request, pk: str | None = None) -> Response:
        """Blueprint Hard Gate: No cutting without verified material and Lay QC clearance."""

        def _cut() -> Response:
            sheet: LaySheet = self.get_object()
            if sheet.material_status == LaySheet.MaterialStatus.MATERIAL_PENDING:
                return Response(
                    {
                        "code": "MATERIAL_PENDING",
                        "detail": "Fabric pick-up list is not fully issued; lay cannot start cutting (BR-05).",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            if not sheet.lay_qc_cleared:
                return Response(
                    {
                        "code": "LAY_QC_REQUIRED",
                        "detail": "LaySheet cannot start cutting without PASSED Lay QC clearance.",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            sheet.status = LaySheet.Status.CUTTING
            sheet.save(update_fields=["status", "updated_at"])
            return Response(LaySheetSerializer(sheet).data)

        return self._run_scoped(request, _cut)

    @action(detail=True, methods=["post"], url_path="qc-exception")
    def qc_exception(self, request: Request, pk: str | None = None) -> Response:
        def _exc() -> Response:
            p: AegisPrincipal = request.user
            sheet: LaySheet = self.get_object()
            reason = str(request.data.get("reason") or "").strip()
            if not reason:
                return Response(
                    {"code": "REASON_REQUIRED", "detail": "An exception reason is required."},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            sheet.lay_qc_cleared = True
            sheet.qc_exception_by = p.user_id
            sheet.qc_exception_reason = reason
            sheet.save(update_fields=["lay_qc_cleared", "qc_exception_by", "qc_exception_reason", "updated_at"])
            return Response(LaySheetSerializer(sheet).data)

        return self._run_scoped(request, _exc)


class CostComparisonViewSet(ScopedReadOnlyViewSet):
    serializer_class = CostComparisonSerializer
    module_code = "cms"
    required_permission = "cms.cut_order.view"
    queryset = CostComparison.objects.select_related("cut_order")


class FabricPickupListViewSet(ScopedReadOnlyViewSet):
    serializer_class = FabricPickupListSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.roll.view",
        "retrieve": "cms.roll.view",
        "generate": "cms.roll.reserve",
        "issue_scan": "cms.roll.reserve",
        "substitute_roll": "cms.roll.reserve",
    }
    queryset = FabricPickupList.objects.select_related("cut_order", "lay_sheet").prefetch_related("lines__roll")

    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request: Request) -> Response:
        def _gen() -> Response:
            sheet = LaySheet.objects.get(id=request.data["lay_sheet"], tenant_id=request.user.tenant_id)
            try:
                pickup = generate_pickup_list(
                    sheet,
                    destination_table=str(request.data.get("destination_table") or ""),
                    required_time=request.data.get("required_time"),
                    user_id=request.user.user_id,
                )
            except PickupError as exc:
                return Response(
                    {"code": "PICKUP_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(FabricPickupListSerializer(pickup).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _gen)

    @action(detail=True, methods=["post"], url_path="issue-scan")
    def issue_scan(self, request: Request, pk: str | None = None) -> Response:
        def _scan() -> Response:
            pickup: FabricPickupList = self.get_object()
            try:
                issue_pickup_line_by_scan(
                    pickup,
                    roll_barcode=str(request.data.get("roll_barcode") or ""),
                    actual_issued_m=request.data.get("actual_issued_m"),
                    issue_method=str(request.data.get("issue_method") or FabricPickupLine.IssueMethod.WHOLE_ROLL),
                    receiver_id=request.data.get("received_by"),
                    user_id=request.user.user_id,
                )
            except PickupError as exc:
                return Response(
                    {"code": "PICKUP_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            pickup.refresh_from_db()
            return Response(FabricPickupListSerializer(pickup).data)

        return self._run_scoped(request, _scan)

    @action(detail=True, methods=["post"], url_path="substitute-roll")
    def substitute_roll(self, request: Request, pk: str | None = None) -> Response:
        def _sub() -> Response:
            pickup: FabricPickupList = self.get_object()
            line = pickup.lines.get(id=request.data["pickup_line"])
            try:
                log = substitute_pickup_roll(
                    line,
                    new_roll_id=request.data["new_roll"],
                    reason=str(request.data.get("reason") or ""),
                    approved_by=request.user.user_id,
                    user_id=request.user.user_id,
                )
            except PickupError as exc:
                return Response(
                    {"code": "SUBSTITUTION_REJECTED", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(RollSubstitutionLogSerializer(log).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _sub)


class LayQCInspectionViewSet(ScopedModelViewSet):
    serializer_class = LayQCInspectionSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.qc.view",
        "retrieve": "cms.qc.view",
        "create": "cms.cut_order.create",
    }
    queryset = LayQCInspection.objects.select_related("cut_order", "lay_sheet", "roll")

    def perform_create(self, serializer: LayQCInspectionSerializer) -> None:
        p: AegisPrincipal = self.request.user
        qc: LayQCInspection = serializer.save(
            tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id
        )
        if qc.lay_sheet_id:
            sheet = qc.lay_sheet
            if qc.result == LayQCInspection.Result.PASSED:
                sheet.lay_qc_cleared = True
                sheet.status = LaySheet.Status.LAY_QC
            else:
                sheet.lay_qc_cleared = False
                sheet.status = LaySheet.Status.HOLD
            sheet.save(update_fields=["lay_qc_cleared", "status", "updated_at"])

        if qc.result == LayQCInspection.Result.FAILED:
            emit_cms_event(
                event_type="cms.lay_qc.failed.v1",
                tenant_id=str(p.tenant_id),
                branch_id=p.active_branch_id,
                correlation_id=getattr(self.request, "correlation_id", ""),
                payload={
                    "lay_qc_id": str(qc.id),
                    "lay_sheet_id": str(qc.lay_sheet_id) if qc.lay_sheet_id else None,
                    "cut_order_no": qc.cut_order.cut_order_no,
                    "sales_order_no": qc.cut_order.sales_order_no,
                    "roll_code": qc.roll.roll_code,
                    "defect_count": qc.defect_count,
                    "notes": qc.notes,
                },
            )


class LayExecutionViewSet(ScopedModelViewSet):
    serializer_class = LayExecutionSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
    }
    queryset = LayExecution.objects.select_related("lay_sheet")

    def create(self, request: Request, *args, **kwargs) -> Response:
        def _create() -> Response:
            sheet_id = request.data.get("lay_sheet")
            if sheet_id and LayExecution.objects.filter(lay_sheet_id=sheet_id).exists():
                return Response(
                    {"code": "ALREADY_CAPTURED", "detail": "Execution already captured for this lay sheet."},
                    status=status.HTTP_409_CONFLICT,
                )
            ser = self.get_serializer(data=request.data)
            ser.is_valid(raise_exception=True)
            p: AegisPrincipal = request.user
            execution: LayExecution = ser.save(
                tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id
            )
            apply_variance(execution, user_id=p.user_id)
            return Response(LayExecutionSerializer(execution).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)


class VarianceRecordViewSet(ScopedReadOnlyViewSet):
    serializer_class = VarianceRecordSerializer
    module_code = "cms"
    required_permission = "cms.cut_order.view"
    queryset = VarianceRecord.objects.select_related("roll", "lay_sheet")


class LaySpreadingRollUsageViewSet(ScopedModelViewSet):
    serializer_class = LaySpreadingRollUsageSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
    }
    queryset = LaySpreadingRollUsage.objects.select_related("lay_execution", "roll")


class CutBatchComponentOutputViewSet(ScopedModelViewSet):
    serializer_class = CutBatchComponentOutputSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = CutBatchComponentOutput.objects.select_related("cut_batch")


class ReoptimizationViewSet(ScopedReadOnlyViewSet):
    serializer_class = ReoptimizationRunSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "preview": "cms.cut_order.create",
        "run": "cms.cut_order.create",
        "approve": "cms.cut_order.approve",
        "discard": "cms.cut_order.approve",
    }
    queryset = ReoptimizationRun.objects.select_related("cut_order")

    @action(detail=False, methods=["post"])
    def preview(self, request: Request) -> Response:
        def _preview() -> Response:
            order = CutOrder.objects.get(id=request.data["cut_order"])
            return Response(prepare_reoptimization(order, user_id=request.user.user_id, persist=False))

        return self._run_scoped(request, _preview)

    @action(detail=False, methods=["post"])
    def run(self, request: Request) -> Response:
        def _run() -> Response:
            p: AegisPrincipal = request.user
            order = CutOrder.objects.get(id=request.data["cut_order"])
            if ReoptimizationRun.objects.filter(cut_order=order, status=ReoptimizationRun.Status.DRAFT).exists():
                return Response(
                    {"code": "DRAFT_EXISTS", "detail": "A draft re-optimization already exists for this cut order."},
                    status=status.HTTP_409_CONFLICT,
                )
            try:
                run = prepare_reoptimization(order, user_id=p.user_id, persist=True)
            except FabricShortage as exc:
                return Response(
                    {"code": "FABRIC_SHORTAGE", "detail": str(exc), "shortage": exc.shortage},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(ReoptimizationRunSerializer(run).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _run)

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        def _approve() -> Response:
            run: ReoptimizationRun = self.get_object()
            if run.status != ReoptimizationRun.Status.DRAFT:
                return Response({"detail": "Run is not pending approval."}, status=status.HTTP_409_CONFLICT)
            approved = approve_reoptimization(run, user_id=request.user.user_id)
            return Response(ReoptimizationRunSerializer(approved).data)

        return self._run_scoped(request, _approve)

    @action(detail=True, methods=["post"])
    def discard(self, request: Request, pk: str | None = None) -> Response:
        def _discard() -> Response:
            run: ReoptimizationRun = self.get_object()
            if run.status != ReoptimizationRun.Status.DRAFT:
                return Response({"detail": "Run is not pending."}, status=status.HTTP_409_CONFLICT)
            discard_reoptimization(run, user_id=request.user.user_id)
            return Response(ReoptimizationRunSerializer(run).data)

        return self._run_scoped(request, _discard)


class CutBatchViewSet(ScopedModelViewSet):
    """
    Blueprint Stage 12 & Edge Case #19:
    - Enforces Lay QC clearance before a CutBatch can be created.
    - Auto-recalculates expected_qty_by_size from marker ratios × actual_plies (or planned_plies).
    """

    serializer_class = CutBatchSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = CutBatch.objects.select_related("cut_order", "lay_sheet", "lay_sheet__cut__marker")

    @staticmethod
    def _compute_size_output(sheet: LaySheet, plies: int) -> dict[str, int]:
        ratios = sheet.cut.marker.size_ratios or {}
        return {str(size): int(ratio) * int(plies) for size, ratio in ratios.items()}

    def create(self, request: Request, *args, **kwargs) -> Response:
        def _create() -> Response:
            ser = self.get_serializer(data=request.data)
            ser.is_valid(raise_exception=True)
            sheet: LaySheet = ser.validated_data["lay_sheet"]
            if not sheet.lay_qc_cleared:
                return Response(
                    {
                        "code": "LAY_QC_REQUIRED",
                        "detail": "Cannot create CutBatch: LaySheet has not passed Lay QC.",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            p: AegisPrincipal = request.user
            planned = ser.validated_data.get("planned_plies") or sheet.cut.ply_count
            actual = ser.validated_data.get("actual_plies") or planned
            expected = self._compute_size_output(sheet, actual)
            batch = ser.save(
                tenant_id=p.tenant_id,
                branch_id=p.active_branch_id,
                created_by=p.user_id,
                planned_plies=planned,
                actual_plies=actual,
                expected_qty_by_size=expected,
                accepted_qty_by_size=expected,
            )
            return Response(CutBatchSerializer(batch).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)

    def perform_update(self, serializer: CutBatchSerializer) -> None:
        batch: CutBatch = serializer.save(updated_by=self.request.user.user_id)
        if batch.actual_plies > 0:
            expected = self._compute_size_output(batch.lay_sheet, batch.actual_plies)
            batch.expected_qty_by_size = expected
            batch.accepted_qty_by_size = expected
            batch.save(update_fields=["expected_qty_by_size", "accepted_qty_by_size", "updated_at"])


class CutPanelQCViewSet(ScopedModelViewSet):
    serializer_class = CutPanelQCSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.qc.view",
        "retrieve": "cms.qc.view",
        "create": "cms.cut_order.create",
    }
    queryset = CutPanelQC.objects.select_related("cut_order", "cut_batch", "bundle")

    def perform_create(self, serializer: CutPanelQCSerializer) -> None:
        p: AegisPrincipal = self.request.user
        qc: CutPanelQC = serializer.save(
            tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id
        )
        if qc.result == CutPanelQC.Result.FAILED and qc.defect_panels > 0:
            shade = qc.bundle.shade_group if qc.bundle_id else ""
            lay_sheet = qc.cut_batch.lay_sheet if qc.cut_batch_id else (qc.bundle.lay_sheet if qc.bundle_id else None)
            shrinkage = lay_sheet.shrinkage_group if lay_sheet else ""

            # Reduce accepted output on the CutBatch until replacement recut passes QC
            if qc.cut_batch_id:
                batch = qc.cut_batch
                acc = dict(batch.accepted_qty_by_size or {})
                current = int(acc.get(qc.size_code, 0))
                acc[qc.size_code] = max(current - int(qc.defect_panels), 0)
                batch.accepted_qty_by_size = acc
                batch.save(update_fields=["accepted_qty_by_size", "updated_at"])

            RecutRequest.objects.create(
                tenant_id=p.tenant_id,
                branch_id=p.active_branch_id,
                created_by=p.user_id,
                cut_order=qc.cut_order,
                lay_sheet=lay_sheet,
                cut_batch=qc.cut_batch,
                panel_qc=qc,
                bundle=qc.bundle,
                shade_group=shade,
                shrinkage_group=shrinkage,
                size_code=qc.size_code,
                qty_to_recut=qc.defect_panels,
                reason=qc.defect_reason or "Panel QC failure",
            )


class RecutRequestViewSet(ScopedModelViewSet):
    serializer_class = RecutRequestSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.qc.view",
        "retrieve": "cms.qc.view",
        "create": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
        "create_structured": "cms.cut_order.create",
        "approve": "cms.cut_order.approve",
        "create_docket": "cms.cut_order.create",
        "complete_replacement": "cms.cut_order.create",
        "cancel_recut": "cms.cut_order.approve",
        "complete": "cms.cut_order.create",
    }
    queryset = RecutRequest.objects.select_related(
        "cut_order", "lay_sheet", "cut_batch", "panel_qc", "bundle"
    ).prefetch_related("lines__replacement_links__replacement_component_bundle", "dockets__allocated_roll")

    @action(detail=False, methods=["post"], url_path="create-structured")
    def create_structured(self, request: Request) -> Response:
        def _create() -> Response:
            p: AegisPrincipal = request.user
            co = CutOrder.objects.get(id=request.data["cut_order"], tenant_id=p.tenant_id)
            try:
                recut = create_structured_recut(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    cut_order=co,
                    source_type=str(request.data.get("source_type") or RecutRequest.SourceType.CUTTING_BUNDLING),
                    reason=str(request.data.get("reason") or ""),
                    lines=request.data.get("lines") or [],
                    source_doc_id=str(request.data.get("source_doc_id") or ""),
                    gate_pass_line_id=request.data.get("gate_pass_line_id"),
                    requested_by=p.user_id,
                )
            except RecutError as exc:
                return Response({"code": "RECUT_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(RecutRequestSerializer(recut).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        def _approve() -> Response:
            recut: RecutRequest = self.get_object()
            try:
                recut = approve_recut_request(
                    recut,
                    approver_id=request.user.user_id,
                    is_super_admin=request.user.is_super_admin,
                )
            except MakerCheckerViolation as exc:
                return Response(
                    {"code": "MAKER_CHECKER_VIOLATION", "detail": str(exc)},
                    status=status.HTTP_403_FORBIDDEN,
                )
            return Response(RecutRequestSerializer(recut).data)

        return self._run_scoped(request, _approve)

    @action(detail=True, methods=["post"], url_path="create-docket")
    def create_docket(self, request: Request, pk: str | None = None) -> Response:
        def _docket() -> Response:
            from datetime import date as _date

            recut: RecutRequest = self.get_object()
            marker = Marker.objects.get(id=request.data["marker"], tenant_id=request.user.tenant_id)
            due_raw = request.data.get("due_date")
            try:
                docket = create_recut_docket(
                    recut,
                    marker=marker,
                    output_per_ply=request.data.get("output_per_ply"),
                    due_date=_date.fromisoformat(due_raw) if due_raw else None,
                    user_id=request.user.user_id,
                )
            except RecutError as exc:
                return Response({"code": "RECUT_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(RecutDocketSerializer(docket).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _docket)

    @action(detail=True, methods=["post"], url_path="complete-replacement")
    def complete_replacement(self, request: Request, pk: str | None = None) -> Response:
        def _rep() -> Response:
            from apps.embellishment.models import ComponentRoute

            recut: RecutRequest = self.get_object()
            docket = RecutDocket.objects.get(id=request.data["recut_docket"], recut_request=recut)
            line = RecutLine.objects.get(id=request.data["recut_line"], recut_request=recut)
            route = None
            if request.data.get("route"):
                route = ComponentRoute.objects.get(id=request.data["route"], tenant_id=request.user.tenant_id)
            try:
                link = complete_recut_replacement(
                    docket,
                    recut_line=line,
                    accepted_qty=int(request.data["accepted_qty"]),
                    accepted_sequence_ids=request.data.get("accepted_sequence_ids"),
                    route=route,
                    user_id=request.user.user_id,
                )
            except (RecutError, KeyError, ValueError) as exc:
                return Response({"code": "RECUT_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(ReplacementLinkSerializer(link).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _rep)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel_recut(self, request: Request, pk: str | None = None) -> Response:
        def _cancel() -> Response:
            recut: RecutRequest = self.get_object()
            try:
                recut = cancel_recut_request(recut, user_id=request.user.user_id)
            except RecutError as exc:
                return Response({"code": "RECUT_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(RecutRequestSerializer(recut).data)

        return self._run_scoped(request, _cancel)

    @action(detail=True, methods=["post"])
    def complete(self, request: Request, pk: str | None = None) -> Response:
        """Blueprint Edge Case #17: Completing a recut restores rejected output without inflating totals."""

        def _complete() -> Response:
            recut: RecutRequest = self.get_object()
            qty_done = int(request.data.get("qty_completed", recut.qty_to_recut))
            if qty_done > recut.qty_to_recut:
                return Response(
                    {
                        "code": "RECUT_INFLATION_BLOCKED",
                        "detail": f"Completed recut qty ({qty_done}) cannot exceed qty_to_recut ({recut.qty_to_recut}).",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            recut.qty_completed = qty_done
            recut.status = RecutRequest.Status.CLOSED
            recut.save(update_fields=["qty_completed", "status", "updated_at"])

            if recut.cut_batch_id:
                batch = recut.cut_batch
                acc = dict(batch.accepted_qty_by_size or {})
                expected_cap = int((batch.expected_qty_by_size or {}).get(recut.size_code, acc.get(recut.size_code, 0) + qty_done))
                acc[recut.size_code] = min(int(acc.get(recut.size_code, 0)) + qty_done, expected_cap)
                batch.accepted_qty_by_size = acc
                batch.save(update_fields=["accepted_qty_by_size", "updated_at"])

            return Response(RecutRequestSerializer(recut).data)

        return self._run_scoped(request, _complete)


class RecutDocketViewSet(ScopedReadOnlyViewSet):
    serializer_class = RecutDocketSerializer
    module_code = "cms"
    required_permission = "cms.cut_order.view"
    queryset = RecutDocket.objects.select_related("recut_request", "cut_order", "marker", "allocated_roll")


class CutBundleViewSet(ScopedModelViewSet):
    serializer_class = CutBundleSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.bundle.create",
        "partial_update": "cms.bundle.create",
        "dispatch_bundle": "cms.bundle.create",
        "dispatch_ems": "cms.bundle.create",
        "confirm_receipt": "cms.bundle.create",
    }
    queryset = CutBundle.objects.select_related("cut_order", "lay_sheet", "cut_batch")

    def _do_dispatch(self, request: Request, force_ems: bool = False) -> Response:
        p: AegisPrincipal = request.user
        bundle: CutBundle = self.get_object()
        if not bundle.is_complete:
            missing = sorted(set(bundle.required_components) - set(bundle.verified_components or []))
            return Response(
                {
                    "code": "INCOMPLETE_BUNDLE",
                    "detail": f"Bundle is missing required components: {', '.join(missing)}",
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        ser = BundleDispatchRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        route = CutBundle.RouteDestination.EMS if force_ems else ser.validated_data.get(
            "route_destination", bundle.route_destination
        )
        bundle.route_destination = route
        bundle.dispatched_at = timezone.now()
        bundle.status = (
            CutBundle.Status.READY_FOR_EMS
            if route == CutBundle.RouteDestination.EMS
            else CutBundle.Status.ISSUED
        )
        bundle.save(update_fields=["route_destination", "dispatched_at", "status", "updated_at"])

        event_type = (
            "cms.bundle.ready_for_ems.v1"
            if route == CutBundle.RouteDestination.EMS
            else "cms.bundle.dispatched.v1"
        )
        emit_cms_event(
            event_type=event_type,
            tenant_id=str(p.tenant_id),
            branch_id=p.active_branch_id,
            correlation_id=getattr(request, "correlation_id", ""),
            payload={
                "bundle_id": str(bundle.id),
                "bundle_code": bundle.bundle_code,
                "cut_order_no": bundle.cut_order.cut_order_no,
                "sales_order_no": bundle.cut_order.sales_order_no,
                "style_code": bundle.cut_order.style_code,
                "size_code": bundle.size_code,
                "shade_group": bundle.shade_group,
                "quantity": bundle.quantity,
                "route_destination": route,
            },
        )
        return Response(CutBundleSerializer(bundle).data)

    @extend_schema(request=BundleDispatchRequestSerializer)
    @action(detail=True, methods=["post"], url_path="dispatch")
    def dispatch_bundle(self, request: Request, pk: str | None = None) -> Response:
        return self._run_scoped(request, lambda: self._do_dispatch(request, force_ems=False))

    @action(detail=True, methods=["post"], url_path="dispatch-ems")
    def dispatch_ems(self, request: Request, pk: str | None = None) -> Response:
        return self._run_scoped(request, lambda: self._do_dispatch(request, force_ems=True))

    @extend_schema(request=BundleReceiptConfirmSerializer)
    @action(detail=True, methods=["post"], url_path="confirm-receipt")
    def confirm_receipt(self, request: Request, pk: str | None = None) -> Response:
        """Blueprint Edge Case #20: Two-sided receipt acknowledgement with discrepancy hold."""

        def _confirm() -> Response:
            bundle: CutBundle = self.get_object()
            ser = BundleReceiptConfirmSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            bundle.received_at = timezone.now()
            bundle.received_qty = data["received_qty"]
            missing = data.get("missing_components") or []
            if data["received_qty"] < bundle.quantity or missing:
                bundle.status = CutBundle.Status.HOLD
                note = data.get("notes") or ""
                if missing:
                    note = f"Missing components: {', '.join(missing)}. {note}".strip()
                bundle.discrepancy_notes = note or f"Short received: {data['received_qty']} of {bundle.quantity}"
            else:
                bundle.status = CutBundle.Status.RECEIVED
                bundle.discrepancy_notes = ""
            bundle.save(update_fields=["received_at", "received_qty", "status", "discrepancy_notes", "updated_at"])
            return Response(CutBundleSerializer(bundle).data)

        return self._run_scoped(request, _confirm)


class FabricReconciliationAnalyticsView(RLSMixin, APIView):
    """Read-only deterministic fabric reconciliation (Issued vs Expected vs Returns vs Scrap)."""

    module_code = "cms"
    required_permission = "cms.roll.view"

    def get(self, request: Request) -> Response:
        def _calc() -> Response:
            p: AegisPrincipal = request.user
            cut_order_id = request.query_params.get("cut_order_id") or None
            sales_order_no = request.query_params.get("sales_order_no") or None
            threshold_raw = request.query_params.get("threshold_pct")
            kwargs: dict[str, Any] = {
                "cut_order_id": cut_order_id,
                "sales_order_no": sales_order_no,
                "tenant_id": None if p.is_super_admin else p.tenant_id,
            }
            if threshold_raw:
                kwargs["threshold_pct"] = Decimal(threshold_raw)
            return Response(compute_fabric_reconciliation(**kwargs))

        return self._run_scoped(request, _calc)


class CutToBundleAuditView(RLSMixin, APIView):
    """Read-only deterministic CutBatch accepted pieces vs CutBundle pieces audit."""

    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        def _calc() -> Response:
            p: AegisPrincipal = request.user
            cut_order_id = request.query_params.get("cut_order_id") or None
            sales_order_no = request.query_params.get("sales_order_no") or None
            return Response(
                compute_cut_to_bundle_audit(
                    cut_order_id=cut_order_id,
                    sales_order_no=sales_order_no,
                    tenant_id=None if p.is_super_admin else p.tenant_id,
                )
            )

        return self._run_scoped(request, _calc)


class RecutMatchingRollsView(RLSMixin, APIView):
    """Read-only lookup of AVAILABLE rolls matching a RecutRequest's shade & shrinkage group."""

    module_code = "cms"
    required_permission = "cms.roll.view"

    def get(self, request: Request) -> Response:
        def _calc() -> Response:
            p: AegisPrincipal = request.user
            recut_id = request.query_params.get("recut_request_id")
            if not recut_id:
                return Response(
                    {"detail": "recut_request_id query parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                return Response(
                    find_recut_matching_rolls(
                        recut_request_id=recut_id,
                        tenant_id=None if p.is_super_admin else p.tenant_id,
                    )
                )
            except RecutRequest.DoesNotExist:
                return Response({"detail": "RecutRequest not found."}, status=status.HTTP_404_NOT_FOUND)

        return self._run_scoped(request, _calc)


class ScrapAnomaliesAnalyticsView(RLSMixin, APIView):
    """Read-only detection of suspicious scrap write-offs (above average or without QC failure)."""

    module_code = "cms"
    required_permission = "cms.roll.view"

    def get(self, request: Request) -> Response:
        def _calc() -> Response:
            p: AegisPrincipal = request.user
            days = int(request.query_params.get("days", "30"))
            return Response(
                detect_scrap_anomalies(
                    days=days,
                    tenant_id=None if p.is_super_admin else p.tenant_id,
                )
            )

        return self._run_scoped(request, _calc)


class GarmentBundleViewSet(ScopedReadOnlyViewSet):
    serializer_class = GarmentBundleSerializer
    module_code = "cms"
    required_permission = "cms.cut_order.view"
    queryset = GarmentBundle.objects.select_related("cut_order", "lay_sheet", "cut_batch").prefetch_related(
        "component_bundles"
    )


class ComponentBundleViewSet(ScopedReadOnlyViewSet):
    serializer_class = ComponentBundleSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "generate_guide": "cms.bundle.create",
        "scan": "cms.bundle.create",
        "split": "cms.bundle.create",
        "merge": "cms.bundle.create",
        "reprint": "cms.bundle.create",
    }
    queryset = ComponentBundle.objects.select_related("garment_bundle")

    @action(detail=False, methods=["post"], url_path="generate-guide")
    def generate_guide(self, request: Request) -> Response:
        def _gen() -> Response:
            batch = CutBatch.objects.select_related("cut_order", "lay_sheet__cut__marker").get(
                id=request.data["cut_batch"], tenant_id=request.user.tenant_id
            )
            try:
                res = generate_bundle_guide(
                    batch,
                    bundle_size=int(request.data.get("bundle_size", 20)),
                    shade_group=str(request.data.get("shade_group") or ""),
                    user_id=request.user.user_id,
                )
            except BundleError as exc:
                return Response(
                    {"code": "BUNDLE_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(
                {
                    "cut_batch_id": res["cut_batch_id"],
                    "garment_bundles_count": res["garment_bundles_count"],
                    "component_bundles_count": res["component_bundles_count"],
                    "total_component_pieces": res["total_component_pieces"],
                },
                status=status.HTTP_201_CREATED,
            )

        return self._run_scoped(request, _gen)

    @action(detail=False, methods=["post"], url_path="scan")
    def scan(self, request: Request) -> Response:
        def _scan() -> Response:
            try:
                res = scan_component_bundle(
                    tenant_id=request.user.tenant_id,
                    component_bundle_code=str(request.data.get("component_bundle_code") or ""),
                    transaction_id=str(request.data.get("transaction_id") or ""),
                    to_location=str(request.data.get("to_location") or ""),
                    source_doc_type=str(request.data.get("source_doc_type") or ""),
                    source_doc_id=str(request.data.get("source_doc_id") or ""),
                    actor_id=request.user.user_id,
                )
            except BundleError as exc:
                return Response(
                    {"code": "BUNDLE_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(
                {
                    "duplicate": res["duplicate"],
                    "movement_id": res["movement_id"],
                    "bundle": ComponentBundleSerializer(res["component_bundle"]).data,
                }
            )

        return self._run_scoped(request, _scan)

    @action(detail=True, methods=["post"], url_path="split")
    def split(self, request: Request, pk: str | None = None) -> Response:
        def _split() -> Response:
            bundle: ComponentBundle = self.get_object()
            try:
                c1, c2 = split_component_bundle(
                    bundle,
                    split_qty=int(request.data["split_qty"]),
                    user_id=request.user.user_id,
                )
            except (BundleError, KeyError, ValueError) as exc:
                return Response(
                    {"code": "BUNDLE_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(ComponentBundleSerializer([c1, c2], many=True).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _split)

    @action(detail=False, methods=["post"], url_path="merge")
    def merge(self, request: Request) -> Response:
        def _merge() -> Response:
            try:
                merged = merge_component_bundles(
                    request.data.get("bundle_ids") or [],
                    tenant_id=request.user.tenant_id,
                    user_id=request.user.user_id,
                )
            except BundleError as exc:
                return Response(
                    {"code": "BUNDLE_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(ComponentBundleSerializer(merged).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _merge)

    @action(detail=True, methods=["post"], url_path="reprint")
    def reprint(self, request: Request, pk: str | None = None) -> Response:
        def _reprint() -> Response:
            bundle: ComponentBundle = self.get_object()
            try:
                log = reprint_component_barcode(
                    bundle,
                    reason=str(request.data.get("reason") or ""),
                    user_id=request.user.user_id,
                )
            except BundleError as exc:
                return Response(
                    {"code": "BUNDLE_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(BarcodeReprintLogSerializer(log).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _reprint)


class SupermarketViewSet(ScopedReadOnlyViewSet):
    serializer_class = SupermarketStockSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "receive": "cms.bundle.create",
        "readiness": "cms.cut_order.view",
        "issue_sewing": "cms.bundle.create",
        "return_sewing": "cms.bundle.create",
    }
    queryset = SupermarketStock.objects.select_related("cut_order", "component_bundle")

    @action(detail=False, methods=["post"], url_path="receive")
    def receive(self, request: Request) -> Response:
        def _recv() -> Response:
            cb = ComponentBundle.objects.get(id=request.data["component_bundle"], tenant_id=request.user.tenant_id)
            try:
                stock = receive_into_supermarket(
                    cb,
                    bin_location=str(request.data.get("bin_location") or "SM-A1"),
                    movement_type=str(
                        request.data.get("movement_type") or SupermarketMovementLedger.MovementType.RECEIPT_DIRECT
                    ),
                    sequence_ids=request.data.get("sequence_ids"),
                    reference_no=str(request.data.get("reference_no") or ""),
                    user_id=request.user.user_id,
                )
            except SupermarketError as exc:
                return Response(
                    {"code": "SUPERMARKET_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(SupermarketStockSerializer(stock).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _recv)

    @action(detail=False, methods=["get"], url_path="readiness")
    def readiness(self, request: Request) -> Response:
        def _ready() -> Response:
            co = CutOrder.objects.get(id=request.query_params["cut_order"], tenant_id=request.user.tenant_id)
            return Response(compute_supermarket_readiness(co))

        return self._run_scoped(request, _ready)

    @action(detail=False, methods=["post"], url_path="issue-sewing")
    def issue_sewing(self, request: Request) -> Response:
        def _issue() -> Response:
            from datetime import date as _date

            co = CutOrder.objects.get(id=request.data["cut_order"], tenant_id=request.user.tenant_id)
            plan_dt = request.data.get("sewing_plan_date")
            try:
                issue = issue_complete_sets_to_sewing(
                    co,
                    sewing_line_code=str(request.data.get("sewing_line_code") or ""),
                    size_code=str(request.data.get("size_code") or ""),
                    shade_group=str(request.data.get("shade_group") or "A"),
                    sets_qty=request.data.get("sets_qty"),
                    sequence_ids=request.data.get("sequence_ids"),
                    sewing_plan_date=_date.fromisoformat(plan_dt) if plan_dt else None,
                    user_id=request.user.user_id,
                )
            except SupermarketError as exc:
                return Response(
                    {"code": "INSUFFICIENT_COMPLETE_SETS", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(SewingIssueSerializer(issue).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _issue)

    @action(detail=False, methods=["post"], url_path="return-sewing")
    def return_sewing(self, request: Request) -> Response:
        def _ret() -> Response:
            issue = SewingIssue.objects.get(id=request.data["sewing_issue"], tenant_id=request.user.tenant_id)
            try:
                updated = return_from_sewing(
                    issue,
                    sequence_ids=request.data.get("sequence_ids") or [],
                    condition_ok=bool(request.data.get("condition_ok", True)),
                    user_id=request.user.user_id,
                )
            except SupermarketError as exc:
                return Response(
                    {"code": "SUPERMARKET_ERROR", "detail": str(exc)},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            return Response(SewingIssueSerializer(updated).data)

        return self._run_scoped(request, _ret)


class CapacityAutoPlanView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.create"

    def post(self, request: Request) -> Response:
        def _run() -> Response:
            from datetime import date as _date

            p: AegisPrincipal = request.user
            start_raw = request.data.get("start_from")
            return Response(
                auto_plan_dockets(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    default_ems_lead_days=int(request.data.get("default_ems_lead_days", 2)),
                    start_from=_date.fromisoformat(start_raw) if start_raw else None,
                    user_id=p.user_id,
                )
            )

        return self._run_scoped(request, _run)


class OCCuttingTrackerReportView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        return self._run_scoped(
            request, lambda: Response(report_oc_cutting_tracker(tenant_id=request.user.tenant_id))
        )


class PlanAchievementReportView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        return self._run_scoped(
            request, lambda: Response(report_plan_achievement(tenant_id=request.user.tenant_id))
        )


class TableUtilizationReportView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        from datetime import date as _date

        dt_raw = request.query_params.get("date")
        dt = _date.fromisoformat(dt_raw) if dt_raw else None
        return self._run_scoped(
            request, lambda: Response(report_table_utilization(tenant_id=request.user.tenant_id, target_date=dt))
        )


class SewingReadinessReportView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        return self._run_scoped(
            request, lambda: Response(report_sewing_readiness(tenant_id=request.user.tenant_id))
        )


class RecutDashboardReportView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        return self._run_scoped(
            request, lambda: Response(report_recut_dashboard(tenant_id=request.user.tenant_id))
        )
