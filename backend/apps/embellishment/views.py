from __future__ import annotations

from datetime import date

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from apps.cutting.models import ComponentBundle
from apps.cutting.views import RLSMixin, ScopedModelViewSet, ScopedReadOnlyViewSet
from apps.embellishment.models import (
    ComponentRoute,
    ComponentRouteStep,
    CPIInspection,
    EmbellishmentReadyItem,
    GatePass,
    GatePassLine,
    GatePassReceiptLine,
)
from apps.embellishment.serializers import (
    ComponentRouteSerializer,
    ComponentRouteStepSerializer,
    CPIInspectionSerializer,
    EmbellishmentReadyItemSerializer,
    GatePassReceiptSerializer,
    GatePassSerializer,
)
from apps.embellishment.services.cpi_service import (
    approve_final_loss,
    compute_cpi_summary,
    compute_supplier_aging,
    create_rework_gate_pass,
    receive_gate_pass_lines,
    record_cpi_inspection,
)
from apps.embellishment.services.gate_pass_service import (
    EMSError,
    create_multi_oc_gate_pass,
    dispatch_gate_pass,
    queue_bundle_for_embellishment,
)


class ComponentRouteViewSet(ScopedModelViewSet):
    serializer_class = ComponentRouteSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = ComponentRoute.objects.prefetch_related("steps")


class ComponentRouteStepViewSet(ScopedModelViewSet):
    serializer_class = ComponentRouteStepSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "update": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = ComponentRouteStep.objects.select_related("route")


class EmbellishmentReadyAreaViewSet(ScopedReadOnlyViewSet):
    serializer_class = EmbellishmentReadyItemSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "queue": "cms.bundle.create",
    }
    queryset = EmbellishmentReadyItem.objects.select_related(
        "cut_order", "component_bundle", "route", "route_step"
    )

    def get_queryset(self):
        qs = super().get_queryset()
        vendor = self.request.query_params.get("vendor_code")
        operation = self.request.query_params.get("operation_name")
        status_f = self.request.query_params.get("status")
        if vendor:
            qs = qs.filter(route_step__vendor_code=vendor)
        if operation:
            qs = qs.filter(route_step__operation_name=operation)
        if status_f:
            qs = qs.filter(status=status_f)
        return qs

    @action(detail=False, methods=["post"], url_path="queue")
    def queue(self, request: Request) -> Response:
        def _q() -> Response:
            p: AegisPrincipal = request.user
            cb = ComponentBundle.objects.select_related("garment_bundle__cut_order").get(
                id=request.data["component_bundle"], tenant_id=p.tenant_id
            )
            route = ComponentRoute.objects.prefetch_related("steps").get(
                id=request.data["route"], tenant_id=p.tenant_id
            )
            due_raw = request.data.get("due_date")
            try:
                item = queue_bundle_for_embellishment(
                    cb,
                    route=route,
                    step_order=int(request.data.get("step_order", 1)),
                    pending_qty=request.data.get("pending_qty"),
                    due_date=date.fromisoformat(due_raw) if due_raw else None,
                    user_id=p.user_id,
                )
            except EMSError as exc:
                return Response({"code": "EMS_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(EmbellishmentReadyItemSerializer(item).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _q)


class GatePassViewSet(ScopedReadOnlyViewSet):
    serializer_class = GatePassSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.bundle.create",
        "dispatch_gp": "cms.bundle.create",
        "receive": "cms.bundle.create",
        "rework": "cms.bundle.create",
        "approve_loss": "cms.cut_order.approve",
    }
    queryset = GatePass.objects.prefetch_related("lines__cut_order", "lines__component_bundle", "lines__route_step")

    def create(self, request: Request) -> Response:
        def _create() -> Response:
            p: AegisPrincipal = request.user
            due_raw = request.data.get("due_return_date")
            try:
                gp = create_multi_oc_gate_pass(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    vendor_code=str(request.data.get("vendor_code") or ""),
                    vendor_name=str(request.data.get("vendor_name") or ""),
                    operation_name=str(request.data.get("operation_name") or ""),
                    ready_item_ids=request.data.get("ready_item_ids") or [],
                    due_return_date=date.fromisoformat(due_raw) if due_raw else None,
                    vehicle_no=str(request.data.get("vehicle_no") or ""),
                    driver_name=str(request.data.get("driver_name") or ""),
                    user_id=p.user_id,
                )
            except EMSError as exc:
                return Response({"code": "EMS_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(GatePassSerializer(gp).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)

    @action(detail=True, methods=["post"], url_path="dispatch")
    def dispatch_gp(self, request: Request, pk: str | None = None) -> Response:
        def _disp() -> Response:
            gp: GatePass = self.get_object()
            try:
                gp = dispatch_gate_pass(gp, user_id=request.user.user_id)
            except EMSError as exc:
                return Response({"code": "ALREADY_DISPATCHED", "detail": str(exc)}, status=status.HTTP_409_CONFLICT)
            return Response(GatePassSerializer(gp).data)

        return self._run_scoped(request, _disp)

    @action(detail=True, methods=["post"], url_path="receive")
    def receive(self, request: Request, pk: str | None = None) -> Response:
        def _recv() -> Response:
            gp: GatePass = self.get_object()
            try:
                receipt = receive_gate_pass_lines(
                    gp,
                    line_returns=request.data.get("lines") or [],
                    notes=str(request.data.get("notes") or ""),
                    user_id=request.user.user_id,
                )
            except EMSError as exc:
                return Response({"code": "RECEIPT_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(GatePassReceiptSerializer(receipt).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _recv)

    @action(detail=True, methods=["post"], url_path="rework")
    def rework(self, request: Request, pk: str | None = None) -> Response:
        def _rw() -> Response:
            cpi = CPIInspection.objects.get(id=request.data["cpi_inspection"], tenant_id=request.user.tenant_id)
            due_raw = request.data.get("due_return_date")
            try:
                rw_gp = create_rework_gate_pass(
                    cpi,
                    rework_qty=request.data.get("rework_qty"),
                    due_return_date=date.fromisoformat(due_raw) if due_raw else None,
                    user_id=request.user.user_id,
                )
            except EMSError as exc:
                return Response({"code": "REWORK_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(GatePassSerializer(rw_gp).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _rw)

    @action(detail=True, methods=["post"], url_path="approve-final-loss")
    def approve_loss(self, request: Request, pk: str | None = None) -> Response:
        def _loss() -> Response:
            gp: GatePass = self.get_object()
            line = GatePassLine.objects.get(id=request.data["gate_pass_line"], gate_pass=gp)
            try:
                res = approve_final_loss(
                    line,
                    loss_qty=int(request.data["loss_qty"]),
                    reason=str(request.data.get("reason") or ""),
                    approved_by=request.user.user_id,
                )
            except (EMSError, KeyError, ValueError) as exc:
                return Response({"code": "FINAL_LOSS_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(res)

        return self._run_scoped(request, _loss)


class CPIInspectionViewSet(ScopedReadOnlyViewSet):
    serializer_class = CPIInspectionSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.qc.view",
        "retrieve": "cms.qc.view",
        "create": "cms.qc.view",
    }
    queryset = CPIInspection.objects.select_related("component_bundle", "receipt_line")

    def create(self, request: Request) -> Response:
        def _create() -> Response:
            rl = GatePassReceiptLine.objects.get(id=request.data["receipt_line"], tenant_id=request.user.tenant_id)
            try:
                cpi = record_cpi_inspection(
                    rl,
                    inspected_qty=int(request.data["inspected_qty"]),
                    passed_qty=int(request.data.get("passed_qty", 0)),
                    failed_qty=int(request.data.get("failed_qty", 0)),
                    held_qty=int(request.data.get("held_qty", 0)),
                    defect_code=str(request.data.get("defect_code") or ""),
                    notes=str(request.data.get("notes") or ""),
                    inspector_id=request.user.user_id,
                )
            except (EMSError, KeyError, ValueError) as exc:
                return Response({"code": "CPI_ERROR", "detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            return Response(CPIInspectionSerializer(cpi).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)


class EMSSupplierAgingAnalyticsView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.cut_order.view"

    def get(self, request: Request) -> Response:
        def _calc() -> Response:
            p: AegisPrincipal = request.user
            return Response(compute_supplier_aging(tenant_id=None if p.is_super_admin else p.tenant_id))

        return self._run_scoped(request, _calc)


class EMSCPISummaryAnalyticsView(RLSMixin, APIView):
    module_code = "cms"
    required_permission = "cms.qc.view"

    def get(self, request: Request) -> Response:
        def _calc() -> Response:
            p: AegisPrincipal = request.user
            return Response(compute_cpi_summary(tenant_id=None if p.is_super_admin else p.tenant_id))

        return self._run_scoped(request, _calc)
