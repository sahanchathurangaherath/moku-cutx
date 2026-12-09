from __future__ import annotations

from decimal import Decimal
import uuid

import pytest

from apps.cutting.models import (
    Cut,
    CutBatch,
    CutBundle,
    CutOrder,
    FabricRoll,
    LayExecution,
    LaySheet,
    LaySheetRollLine,
    Marker,
    RecutRequest,
    RollLedger,
)

pytestmark = pytest.mark.django_db


def test_fabric_reconciliation_detects_unaccounted_gap(auth_client, cutting_principal) -> None:
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-REC-1",
        style_code="ST-100",
        fabric_code="FAB-REC",
        marker_length_m=Decimal("5.0000"),
        marker_end_allowance_cm=Decimal("2.54"),  # effective_length_m = 5.0254
        marker_width_mm=1480,
        status=Marker.ApprovalStatus.ACTIVE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-REC-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-2026-221",
        style_code="ST-100",
        fabric_code="FAB-REC",
        marker=marker,
        planned_qty=100,
    )
    cut = Cut.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order=co,
        cut_no=1,
        marker=marker,
        ply_count=10,
    )
    roll = FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-REC-1",
        fabric_code="FAB-REC",
        shade_group="A",
        shrinkage_group="SG1",
        tag_length_m=Decimal("100.0000"),
        available_length_m=Decimal("35.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    sheet = LaySheet.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order=co,
        cut=cut,
        cut_no=1,
        version_no=1,
        is_active_version=True,
    )
    LaySheetRollLine.objects.create(
        tenant_id=tid,
        branch_id=bid,
        lay_sheet=sheet,
        roll=roll,
        sequence_no=1,
        ply_count=10,
        qty_m=Decimal("65.0000"),
    )
    # Expected used = 5.0254 * 10 = 50.2540 m
    LayExecution.objects.create(
        tenant_id=tid,
        branch_id=bid,
        lay_sheet=sheet,
        actual_ply_count=10,
        leftover_balance_length_m=Decimal("5.0000"),
    )

    # Ledger: Issued 65m, Returned 5m end-bit, Scrap 2m -> Unaccounted = 65 - 50.254 - 5 - 2 = 7.7460m (11.92%)
    RollLedger.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll=roll,
        entry_type=RollLedger.EntryType.ISSUE,
        delta_length_m=Decimal("-65.0000"),
        balance_after_m=Decimal("35.0000"),
        reference_no=co.cut_order_no,
    )
    RollLedger.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll=roll,
        entry_type=RollLedger.EntryType.RETURN_END_BIT,
        delta_length_m=Decimal("5.0000"),
        balance_after_m=Decimal("40.0000"),
        reference_no=co.cut_order_no,
    )
    RollLedger.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll=roll,
        entry_type=RollLedger.EntryType.SCRAP,
        delta_length_m=Decimal("-2.0000"),
        balance_after_m=Decimal("38.0000"),
        reference_no=co.cut_order_no,
    )

    resp = auth_client.get(f"/api/v1/cms/analytics/fabric-reconciliation/?sales_order_no={co.sales_order_no}")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["cut_order_no"] == "CO-REC-1"
    assert row["issued_m"] == "65.0000"
    assert row["expected_used_m"] == "50.2540"
    assert row["returned_end_bit_m"] == "5.0000"
    assert row["scrap_m"] == "2.0000"
    assert row["unaccounted_m"] == "7.7460"
    assert row["unaccounted_pct"] == "11.92"
    assert row["exceeds_threshold"] is True
    assert len(row["anomalies"]) >= 1


def test_cut_to_bundle_audit_detects_missing_pieces_and_incomplete_components(auth_client, cutting_principal) -> None:
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-BND-1",
        style_code="ST-200",
        fabric_code="FAB-BND",
        status=Marker.ApprovalStatus.ACTIVE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-BND-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-2026-222",
        style_code="ST-200",
        fabric_code="FAB-BND",
        marker=marker,
        planned_qty=80,
    )
    cut = Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=10)
    sheet = LaySheet.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut=cut, cut_no=1, version_no=1)

    batch = CutBatch.objects.create(
        tenant_id=tid,
        branch_id=bid,
        batch_code="BATCH-01",
        cut_order=co,
        lay_sheet=sheet,
        accepted_qty_by_size={"M": 50, "L": 30},
    )
    CutBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        bundle_code="BND-M-1",
        cut_order=co,
        lay_sheet=sheet,
        cut_batch=batch,
        size_code="M",
        quantity=38,  # 12 missing vs CutBatch accepted 50
        required_components=["front", "back", "sleeve"],
        verified_components=["front", "back"],
    )
    CutBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        bundle_code="BND-L-1",
        cut_order=co,
        lay_sheet=sheet,
        cut_batch=batch,
        size_code="L",
        quantity=30,
        required_components=["front", "back"],
        verified_components=["front", "back"],
    )

    resp = auth_client.get(f"/api/v1/cms/analytics/cut-to-bundle-audit/?cut_order_id={co.id}")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["total_cut_accepted"] == 80
    assert row["total_bundled"] == 68
    assert row["total_missing_pieces"] == 12
    assert row["has_discrepancy"] is True
    assert row["size_discrepancies"][0]["size_code"] == "M"
    assert row["size_discrepancies"][0]["unbundled_delta"] == 12
    assert row["incomplete_bundles"][0]["missing_components"] == ["sleeve"]


def test_recut_matching_rolls_prioritizes_smallest_matching_remnant(auth_client, cutting_principal) -> None:
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-RCT-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-2026-223",
        style_code="ST-300",
        fabric_code="FAB-RCT",
        planned_qty=50,
    )
    FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-BIG",
        fabric_code="FAB-RCT",
        shade_group="A",
        shrinkage_group="SG1",
        available_length_m=Decimal("45.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-REMNANT",
        fabric_code="FAB-RCT",
        shade_group="A",
        shrinkage_group="SG1",
        available_length_m=Decimal("6.5000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-WRONG-SHADE",
        fabric_code="FAB-RCT",
        shade_group="B",
        shrinkage_group="SG1",
        available_length_m=Decimal("4.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    recut = RecutRequest.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order=co,
        shade_group="A",
        shrinkage_group="SG1",
        size_code="M",
        qty_to_recut=4,
    )

    resp = auth_client.get(f"/api/v1/cms/analytics/recut-matching-rolls/?recut_request_id={recut.id}")
    assert resp.status_code == 200
    data = resp.json()
    codes = [r["roll_code"] for r in data["matching_rolls"]]
    assert codes == ["R-REMNANT", "R-BIG"]


def test_scrap_anomalies_flags_uninspected_roll_scrap(auth_client, cutting_principal) -> None:
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    roll = FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-SCRAP-1",
        fabric_code="FAB-SCRAP",
        available_length_m=Decimal("20.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    RollLedger.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll=roll,
        entry_type=RollLedger.EntryType.SCRAP,
        delta_length_m=Decimal("-4.5000"),
        balance_after_m=Decimal("15.5000"),
        reference_no="CO-SCRAP-1",
        notes="Damaged edge",
    )

    resp = auth_client.get("/api/v1/cms/analytics/scrap-anomalies/?days=30")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["anomalies"]) == 1
    assert data["anomalies"][0]["roll_code"] == "R-SCRAP-1"
    assert "no prior FAILED Roll QC or Lay QC" in data["anomalies"][0]["reasons"][0]


def test_recut_matching_rolls_validation(auth_client) -> None:
    missing = auth_client.get("/api/v1/cms/analytics/recut-matching-rolls/")
    assert missing.status_code == 400

    not_found = auth_client.get(f"/api/v1/cms/analytics/recut-matching-rolls/?recut_request_id={uuid.uuid4()}")
    assert not_found.status_code == 404
