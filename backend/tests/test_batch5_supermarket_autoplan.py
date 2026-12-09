from __future__ import annotations

from datetime import date
from decimal import Decimal
import uuid

import pytest

from apps.cutting.models import (
    ComponentBundle,
    Cut,
    CutBatch,
    CutDocket,
    CutDocketSegment,
    CutOrder,
    CuttingTable,
    GarmentBundle,
    LaySheet,
    Marker,
    MarkerComponent,
    SupermarketMovementLedger,
)

pytestmark = pytest.mark.django_db


def _setup_supermarket_order(tid: uuid.UUID, bid: uuid.UUID):
    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-SM-01",
        style_code="ST-SM",
        fabric_code="FAB-SM",
        marker_length_m=Decimal("5.0000"),
        status=Marker.ApprovalStatus.ACTIVE,
    )
    for code, name, req_emb in [
        ("FR", "Front Panel", True),
        ("LS", "Left Sleeve", True),
        ("BK", "Back Panel", False),
        ("RS", "Right Sleeve", False),
        ("CL", "Collar", False),
    ]:
        MarkerComponent.objects.create(
            tenant_id=tid,
            branch_id=bid,
            marker=marker,
            component_code=code,
            component_name=name,
            pieces_per_garment=1,
            requires_embellishment=req_emb,
        )

    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-SM-001",
        order_book_id=uuid.uuid4(),
        sales_order_no="OC-001",
        style_code="ST-SM",
        color_name="Navy",
        fabric_code="FAB-SM",
        marker=marker,
        planned_qty=1000,
    )
    cut = Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=100)
    sheet = LaySheet.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut=cut, cut_no=1, version_no=1)
    batch = CutBatch.objects.create(
        tenant_id=tid,
        branch_id=bid,
        batch_code="CBAT-SM-01",
        cut_order=co,
        lay_sheet=sheet,
        accepted_qty_by_size={"M": 1000},
    )
    gb = GarmentBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        garment_bundle_code="GB-SM-001",
        cut_order=co,
        lay_sheet=sheet,
        cut_batch=batch,
        color_name="Navy",
        size_code="M",
        shade_group="A",
        sequence_start=1,
        sequence_end=1000,
        garment_qty=1000,
    )
    return co, gb


def test_u12_u13_sequence_intersection_readiness_and_atomic_sewing_issue(auth_client, cutting_principal) -> None:
    """U12 + U13: Exact sequence intersection (800 matched), issue 600 sets -> 200 remain, duplicate/over-issue blocked."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    co, gb = _setup_supermarket_order(tid, bid)

    # Receive: FR (1..800), LS (1..900), BK/RS/CL (1..1000) -> exact intersection = 800 complete sets
    component_ranges = {
        "FR": (1, 800),
        "LS": (1, 900),
        "BK": (1, 1000),
        "RS": (1, 1000),
        "CL": (1, 1000),
    }
    for comp_code, (s_start, s_end) in component_ranges.items():
        cb = ComponentBundle.objects.create(
            tenant_id=tid,
            branch_id=bid,
            component_bundle_code=f"CB-SM-{comp_code}",
            garment_bundle=gb,
            component_code=comp_code,
            component_name=comp_code,
            quantity=s_end - s_start + 1,
            sequence_start=s_start,
            sequence_end=s_end,
            current_location=ComponentBundle.Location.SUPERMARKET,
        )
        r = auth_client.post(
            "/api/v1/cms/supermarket/receive/",
            {"component_bundle": str(cb.id), "bin_location": "SM-A1"},
            format="json",
        )
        assert r.status_code == 201

    # U12: Readiness is exactly 800 matched sets
    ready_resp = auth_client.get(f"/api/v1/cms/supermarket/readiness/?cut_order={co.id}")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["total_complete_sets_ready"] == 800

    # U13: Issue 600 complete sets to Line 01 -> 200 remain
    issue_resp = auth_client.post(
        "/api/v1/cms/supermarket/issue-sewing/",
        {
            "cut_order": str(co.id),
            "sewing_line_code": "LINE-01",
            "size_code": "M",
            "shade_group": "A",
            "sets_qty": 600,
        },
        format="json",
    )
    assert issue_resp.status_code == 201
    issue_data = issue_resp.json()
    assert issue_data["complete_sets_qty"] == 600
    assert len(issue_data["lines"]) == 5

    # Verify 200 complete sets remain
    ready_after = auth_client.get(f"/api/v1/cms/supermarket/readiness/?cut_order={co.id}").json()
    assert ready_after["total_complete_sets_ready"] == 200

    # U13 / BR-20: Repeated issue of already-issued sequences [1, 2, 3] or over-issue (201 > 200) blocked (422)
    dup_issue = auth_client.post(
        "/api/v1/cms/supermarket/issue-sewing/",
        {
            "cut_order": str(co.id),
            "sewing_line_code": "LINE-01",
            "size_code": "M",
            "shade_group": "A",
            "sequence_ids": [1, 2, 3],
        },
        format="json",
    )
    assert dup_issue.status_code == 422

    over_issue = auth_client.post(
        "/api/v1/cms/supermarket/issue-sewing/",
        {
            "cut_order": str(co.id),
            "sewing_line_code": "LINE-01",
            "size_code": "M",
            "shade_group": "A",
            "sets_qty": 201,
        },
        format="json",
    )
    assert over_issue.status_code == 422

    # Ledger immutability check
    with pytest.raises(ValueError, match="append-only"):
        SupermarketMovementLedger.objects.first().delete()


def test_u12_non_overlapping_sequences_reduce_ready_sets(auth_client, cutting_principal) -> None:
    """U12 edge case: FR {1..800} and LS {201..1000} overlap only on {201..800} -> 600 ready sets, NOT 800."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    co, gb = _setup_supermarket_order(tid, bid)

    ranges = {"FR": (1, 800), "LS": (201, 1000), "BK": (1, 1000), "RS": (1, 1000), "CL": (1, 1000)}
    for comp_code, (s_start, s_end) in ranges.items():
        cb = ComponentBundle.objects.create(
            tenant_id=tid,
            branch_id=bid,
            component_bundle_code=f"CB-MIS-{comp_code}",
            garment_bundle=gb,
            component_code=comp_code,
            component_name=comp_code,
            quantity=s_end - s_start + 1,
            sequence_start=s_start,
            sequence_end=s_end,
            current_location=ComponentBundle.Location.SUPERMARKET,
        )
        auth_client.post("/api/v1/cms/supermarket/receive/", {"component_bundle": str(cb.id)}, format="json")

    ready = auth_client.get(f"/api/v1/cms/supermarket/readiness/?cut_order={co.id}").json()
    assert ready["total_complete_sets_ready"] == 600


def test_u05_auto_plan_preserves_locked_jobs_skips_maintenance_and_kpi_reports(auth_client, cutting_principal) -> None:
    """U05 + Section 13 KPIs: Maintenance table skipped; locked docket preserved; unplanned docket scheduled cleanly."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    t_down = CuttingTable.objects.create(
        tenant_id=tid,
        branch_id=bid,
        name="CT-DOWN",
        working_hours_per_day=Decimal("8.00"),
        operators=1,
        efficiency_pct=Decimal("100.00"),
        maintenance_blocked=True,
    )
    t_ok = CuttingTable.objects.create(
        tenant_id=tid,
        branch_id=bid,
        name="CT-01",
        working_hours_per_day=Decimal("7.00"),  # 420 min/day
        operators=1,
        efficiency_pct=Decimal("100.00"),
        maintenance_blocked=False,
    )

    plan_day = date(2026, 12, 14)  # Monday
    locked = CutDocket.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cutting_table=t_ok,
        docket_no="CD-LOCKED-01",
        qty=100,
        sam=Decimal("2.0000"),  # 200 min
        planned_date=plan_day,
        start_minute=Decimal("0.00"),
        status=CutDocket.Status.LOCKED,
    )
    CutDocketSegment.objects.create(
        tenant_id=tid,
        branch_id=bid,
        docket=locked,
        date=plan_day,
        qty=Decimal("100.00"),
        minutes=Decimal("200.00"),
        spread_minutes=Decimal("120.00"),
        inspect_minutes=Decimal("20.00"),
        cut_minutes=Decimal("60.00"),
        start_minute=Decimal("0.00"),
    )

    unplanned = CutDocket.objects.create(
        tenant_id=tid,
        branch_id=bid,
        docket_no="CD-AUTO-02",
        qty=50,
        sam=Decimal("2.0000"),  # 100 min -> fits after 200 min on CT-01 (total 300 <= 420)
        status=CutDocket.Status.UNPLANNED,
    )

    resp = auth_client.post(
        "/api/v1/cms/planning/auto-plan/",
        {"start_from": plan_day.isoformat()},
        format="json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["locked_preserved_count"] == 1
    assert len(data["scheduled_dockets"]) == 1
    assert data["scheduled_dockets"][0]["table_name"] == "CT-01"
    assert data["scheduled_dockets"][0]["table_name"] != t_down.name

    locked.refresh_from_db()
    assert locked.status == CutDocket.Status.LOCKED
    assert locked.start_minute == Decimal("0.00")

    unplanned.refresh_from_db()
    assert unplanned.status == CutDocket.Status.PLANNED
    assert unplanned.cutting_table_id == t_ok.id

    # Verify all 5 Section 13 KPI report endpoints respond 200
    for ep in (
        "/api/v1/cms/reports/oc-cutting-tracker/",
        "/api/v1/cms/reports/plan-achievement/",
        f"/api/v1/cms/reports/table-utilization/?date={plan_day.isoformat()}",
        "/api/v1/cms/reports/sewing-readiness/",
        "/api/v1/cms/reports/recut-dashboard/",
    ):
        r = auth_client.get(ep)
        assert r.status_code == 200, f"KPI endpoint {ep} failed with {r.status_code}"
