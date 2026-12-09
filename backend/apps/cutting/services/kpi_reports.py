from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db.models import Sum

from apps.cutting.models import (
    ComponentBundle,
    CutBatch,
    CutDocketSegment,
    CutOrder,
    CuttingTable,
    RecutDocket,
    RecutRequest,
    SewingIssue,
)
from apps.cutting.services.supermarket_service import compute_supermarket_readiness


def report_oc_cutting_tracker(*, tenant_id: UUID | str | None = None) -> list[dict[str, Any]]:
    """Section 13: OC-wise cutting tracker from planned -> cut -> emb -> CPI -> complete sets -> sewing issued."""
    qs = CutOrder.objects.all()
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)

    rows: list[dict[str, Any]] = []
    for co in qs.order_by("-created_at")[:50]:
        cut_accepted = 0
        for b in CutBatch.objects.filter(cut_order=co):
            cut_accepted += sum(int(v or 0) for v in (b.accepted_qty_by_size or {}).values())

        emb_pending = (
            ComponentBundle.objects.filter(
                garment_bundle__cut_order=co,
                current_location__in=[
                    ComponentBundle.Location.EMB_READY,
                    ComponentBundle.Location.IN_TRANSIT,
                    ComponentBundle.Location.SUPPLIER_WIP,
                ],
            ).aggregate(t=Sum("quantity"))["t"]
            or 0
        )
        cpi_pending = (
            ComponentBundle.objects.filter(
                garment_bundle__cut_order=co,
                current_location=ComponentBundle.Location.CPI_PENDING,
            ).aggregate(t=Sum("quantity"))["t"]
            or 0
        )
        readiness = compute_supermarket_readiness(co)
        sewing_issued = (
            SewingIssue.objects.filter(cut_order=co).aggregate(t=Sum("complete_sets_qty"))["t"] or 0
        )

        rows.append(
            {
                "cut_order_id": str(co.id),
                "cut_order_no": co.cut_order_no,
                "sales_order_no": co.sales_order_no,
                "planned_qty": co.planned_qty,
                "cut_accepted_qty": cut_accepted,
                "embellishment_pending_pcs": emb_pending,
                "cpi_pending_pcs": cpi_pending,
                "complete_sets_ready": readiness["total_complete_sets_ready"],
                "sewing_issued_sets": sewing_issued,
            }
        )
    return rows


def report_plan_achievement(*, tenant_id: UUID | str | None = None) -> dict[str, Any]:
    """Section 13: Cutting plan achievement = accepted cut / planned cut * 100."""
    co_qs = CutOrder.objects.all()
    batch_qs = CutBatch.objects.all()
    if tenant_id:
        co_qs = co_qs.filter(tenant_id=tenant_id)
        batch_qs = batch_qs.filter(tenant_id=tenant_id)

    planned_total = co_qs.aggregate(t=Sum("planned_qty"))["t"] or 0
    accepted_total = sum(
        sum(int(v or 0) for v in (b.accepted_qty_by_size or {}).values()) for b in batch_qs
    )
    pct = round((accepted_total / planned_total) * 100, 2) if planned_total > 0 else 0.0
    return {
        "planned_cut_qty": planned_total,
        "accepted_cut_qty": accepted_total,
        "achievement_pct": pct,
    }


def report_table_utilization(
    *, tenant_id: UUID | str | None = None, target_date: date | None = None
) -> list[dict[str, Any]]:
    """Section 13: Table utilization = occupied scheduled minutes / net available minutes * 100."""
    dt = target_date or date.today()
    tbl_qs = CuttingTable.objects.filter(is_active=True)
    if tenant_id:
        tbl_qs = tbl_qs.filter(tenant_id=tenant_id)

    rows: list[dict[str, Any]] = []
    for tbl in tbl_qs.order_by("sort_order", "name"):
        occupied = (
            CutDocketSegment.objects.filter(docket__cutting_table=tbl, date=dt).aggregate(t=Sum("minutes"))["t"]
            or Decimal("0.00")
        )
        net_cap = Decimal("0.00") if tbl.maintenance_blocked else tbl.minutes_per_day
        util_pct = round(float(occupied / net_cap * Decimal("100")), 2) if net_cap > Decimal("0") else 0.0
        rows.append(
            {
                "table_id": str(tbl.id),
                "table_name": tbl.name,
                "date": dt.isoformat(),
                "maintenance_blocked": tbl.maintenance_blocked,
                "occupied_minutes": str(occupied),
                "net_available_minutes": str(net_cap),
                "utilization_pct": util_pct,
            }
        )
    return rows


def report_sewing_readiness(*, tenant_id: UUID | str | None = None) -> list[dict[str, Any]]:
    """Section 13: Sewing readiness = available matched complete sets / outstanding sewing requirement * 100."""
    qs = CutOrder.objects.all()
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)

    rows: list[dict[str, Any]] = []
    for co in qs.order_by("-created_at")[:50]:
        readiness = compute_supermarket_readiness(co)
        issued = SewingIssue.objects.filter(cut_order=co).aggregate(t=Sum("complete_sets_qty"))["t"] or 0
        outstanding = max(0, co.planned_qty - issued)
        ready = readiness["total_complete_sets_ready"]
        pct = round((ready / outstanding) * 100, 2) if outstanding > 0 else 100.0
        rows.append(
            {
                "cut_order_id": str(co.id),
                "cut_order_no": co.cut_order_no,
                "sales_order_no": co.sales_order_no,
                "outstanding_sewing_req": outstanding,
                "complete_sets_ready": ready,
                "sewing_readiness_pct": pct,
            }
        )
    return rows


def report_recut_dashboard(*, tenant_id: UUID | str | None = None) -> dict[str, Any]:
    """Section 14A: Recut dashboard (requests by source/status, recut rate %, fabric reserved)."""
    req_qs = RecutRequest.objects.all()
    dock_qs = RecutDocket.objects.all()
    batch_qs = CutBatch.objects.all()
    if tenant_id:
        req_qs = req_qs.filter(tenant_id=tenant_id)
        dock_qs = dock_qs.filter(tenant_id=tenant_id)
        batch_qs = batch_qs.filter(tenant_id=tenant_id)

    by_status: dict[str, int] = {}
    by_source: dict[str, int] = {}
    total_recut_qty = 0
    total_completed_qty = 0
    for r in req_qs:
        by_status[r.status] = by_status.get(r.status, 0) + 1
        by_source[r.source_type] = by_source.get(r.source_type, 0) + 1
        total_recut_qty += int(r.qty_to_recut)
        total_completed_qty += int(r.qty_completed)

    original_cut_total = sum(
        sum(int(v or 0) for v in (b.accepted_qty_by_size or {}).values()) for b in batch_qs
    )
    recut_rate_pct = round((total_recut_qty / original_cut_total) * 100, 2) if original_cut_total > 0 else 0.0
    fabric_reserved_m = dock_qs.aggregate(t=Sum("reserved_length_m"))["t"] or Decimal("0.0000")

    return {
        "total_requests": req_qs.count(),
        "by_status": by_status,
        "by_source": by_source,
        "total_recut_qty": total_recut_qty,
        "total_completed_qty": total_completed_qty,
        "recut_rate_pct": recut_rate_pct,
        "fabric_reserved_m": str(fabric_reserved_m),
    }
