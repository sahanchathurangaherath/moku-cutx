from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from aegis_common.auth.principal import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.cutting.models import (
    CostComparison,
    CutPanelQC,
    FabricRoll,
    LayQCInspection,
    RecutRequest,
    VarianceRecord,
)
from apps.cutting.services.audit_analytics import (
    compute_cut_to_bundle_audit,
    compute_fabric_reconciliation,
    detect_scrap_anomalies,
    find_recut_matching_rolls,
)


@dataclass(frozen=True)
class LocalToolSpec:
    name: str
    module_code: str
    required_permission: str


LOCAL_TOOL_CATALOG: dict[str, LocalToolSpec] = {
    "cms_get_fabric_reconciliation": LocalToolSpec(
        name="cms_get_fabric_reconciliation",
        module_code="cms",
        required_permission="cms.roll.view",
    ),
    "cms_get_cut_to_bundle_audit": LocalToolSpec(
        name="cms_get_cut_to_bundle_audit",
        module_code="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_get_scrap_anomalies": LocalToolSpec(
        name="cms_get_scrap_anomalies",
        module_code="cms",
        required_permission="cms.roll.view",
    ),
    "cms_get_recut_matching_rolls": LocalToolSpec(
        name="cms_get_recut_matching_rolls",
        module_code="cms",
        required_permission="cms.roll.view",
    ),
    "cms_get_variances": LocalToolSpec(
        name="cms_get_variances",
        module_code="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_get_cost_comparisons": LocalToolSpec(
        name="cms_get_cost_comparisons",
        module_code="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_get_rolls": LocalToolSpec(
        name="cms_get_rolls",
        module_code="cms",
        required_permission="cms.roll.view",
    ),
    "cms_get_lay_qc": LocalToolSpec(
        name="cms_get_lay_qc",
        module_code="cms",
        required_permission="cms.qc.view",
    ),
    "cms_get_panel_qc": LocalToolSpec(
        name="cms_get_panel_qc",
        module_code="cms",
        required_permission="cms.qc.view",
    ),
    "cms_get_recuts": LocalToolSpec(
        name="cms_get_recuts",
        module_code="cms",
        required_permission="cms.qc.view",
    ),
}


def call_local_tool(
    *,
    principal: AegisPrincipal,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a read-only CMS/RMS tool in-process with RBAC & tenant isolation."""
    spec = LOCAL_TOOL_CATALOG.get(tool_name)
    if spec is None:
        return {"ok": False, "degraded": True, "tool": tool_name, "error": "unknown_tool", "data": []}

    if not principal.has_module(spec.module_code) or not principal.has_perm_code(spec.required_permission):
        return {
            "ok": False,
            "degraded": False,
            "skipped_reason": "not_permitted",
            "tool": tool_name,
            "data": [],
        }

    args = arguments or {}
    tenant_filter = None if principal.is_super_admin else principal.tenant_id

    def _run() -> Any:
        if tool_name == "cms_get_fabric_reconciliation":
            return compute_fabric_reconciliation(
                cut_order_id=args.get("cut_order_id"),
                sales_order_no=args.get("sales_order_no"),
                tenant_id=tenant_filter,
            )
        if tool_name == "cms_get_cut_to_bundle_audit":
            return compute_cut_to_bundle_audit(
                cut_order_id=args.get("cut_order_id"),
                sales_order_no=args.get("sales_order_no"),
                tenant_id=tenant_filter,
            )
        if tool_name == "cms_get_scrap_anomalies":
            return detect_scrap_anomalies(
                days=int(args.get("days", 30)),
                tenant_id=tenant_filter,
            )
        if tool_name == "cms_get_recut_matching_rolls":
            recut_id = args.get("recut_request_id")
            if not recut_id:
                return {"matching_rolls": []}
            try:
                return find_recut_matching_rolls(recut_request_id=recut_id, tenant_id=tenant_filter)
            except RecutRequest.DoesNotExist:
                return {"matching_rolls": []}
        if tool_name == "cms_get_variances":
            qs = VarianceRecord.objects.all()
            if tenant_filter:
                qs = qs.filter(tenant_id=tenant_filter)
            return [
                {
                    "id": str(v.id),
                    "roll": str(v.roll_id),
                    "lay_sheet": str(v.lay_sheet_id),
                    "variance_m": str(v.variance_m),
                    "variance_percent": str(v.variance_percent),
                }
                for v in qs.order_by("-created_at")[:50]
            ]
        if tool_name == "cms_get_cost_comparisons":
            qs = CostComparison.objects.all()
            if tenant_filter:
                qs = qs.filter(tenant_id=tenant_filter)
            return [
                {
                    "id": str(c.id),
                    "cut_order": str(c.cut_order_id),
                    "saving_amount": str(c.saving_amount),
                    "saving_percent": str(c.saving_percent),
                    "currency": c.currency,
                }
                for c in qs.order_by("-created_at")[:25]
            ]
        if tool_name == "cms_get_rolls":
            qs = FabricRoll.objects.all()
            if tenant_filter:
                qs = qs.filter(tenant_id=tenant_filter)
            return [
                {
                    "id": str(r.id),
                    "roll_code": r.roll_code,
                    "fabric_code": r.fabric_code,
                    "shade_group": r.shade_group,
                    "available_length_m": str(r.available_length_m),
                    "status": r.status,
                }
                for r in qs.order_by("roll_code")[:100]
            ]
        if tool_name == "cms_get_lay_qc":
            qs = LayQCInspection.objects.all()
            if tenant_filter:
                qs = qs.filter(tenant_id=tenant_filter)
            return [
                {
                    "id": str(q.id),
                    "cut_order": str(q.cut_order_id),
                    "lay_sheet": str(q.lay_sheet_id) if q.lay_sheet_id else None,
                    "result": q.result,
                    "defect_count": q.defect_count,
                }
                for q in qs.order_by("-created_at")[:50]
            ]
        if tool_name == "cms_get_panel_qc":
            qs = CutPanelQC.objects.all()
            if tenant_filter:
                qs = qs.filter(tenant_id=tenant_filter)
            return [
                {
                    "id": str(p.id),
                    "cut_order": str(p.cut_order_id),
                    "size_code": p.size_code,
                    "defect_panels": p.defect_panels,
                    "result": p.result,
                }
                for p in qs.order_by("-created_at")[:50]
            ]
        if tool_name == "cms_get_recuts":
            qs = RecutRequest.objects.all()
            if tenant_filter:
                qs = qs.filter(tenant_id=tenant_filter)
            return [
                {
                    "id": str(r.id),
                    "cut_order": str(r.cut_order_id),
                    "size_code": r.size_code,
                    "qty_to_recut": r.qty_to_recut,
                    "status": r.status,
                }
                for r in qs.order_by("-created_at")[:50]
            ]
        return []

    try:
        if principal.tenant_id:
            with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
                data = _run()
        else:
            data = _run()
        return {"ok": True, "degraded": False, "tool": tool_name, "data": data}
    except Exception as exc:
        return {"ok": False, "degraded": True, "tool": tool_name, "error": str(exc), "data": []}
