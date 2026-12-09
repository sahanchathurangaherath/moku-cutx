from __future__ import annotations

from decimal import Decimal
import uuid

import pytest

from apps.cutting.models import RollLedger

pytestmark = pytest.mark.django_db


def _create_and_pass_roll(
    auth_client,
    *,
    roll_code: str,
    fabric_code: str,
    length_m: str,
    width_mm: int = 1520,
    shade: str = "A",
    shrinkage: str = "SG1",
    cost_rate: str = "5.00",
) -> dict:
    r = auth_client.post(
        "/api/v1/cms/rolls/",
        {
            "roll_code": roll_code,
            "fabric_code": fabric_code,
            "shade_group": shade,
            "shrinkage_group": shrinkage,
            "nominal_width_mm": width_mm,
            "cuttable_width_mm": width_mm,
            "available_length_m": length_m,
            "cost_rate": cost_rate,
        },
        format="json",
    )
    assert r.status_code == 201
    roll = r.json()
    assert roll["status"] == "qc_hold"

    insp = auth_client.post(
        "/api/v1/cms/roll-inspections/",
        {"roll": roll["id"], "actual_width_mm": width_mm, "selvedge_allowance_mm": 20, "result": "PASSED"},
        format="json",
    )
    assert insp.status_code == 201
    return auth_client.get(f"/api/v1/cms/rolls/{roll['id']}/").json()


def test_roll_qc_hold_gate_blocks_uninspected_and_failed_rolls(auth_client) -> None:
    # 1. New roll starts on qc_hold -> blocked from reserve-atomic
    r = auth_client.post(
        "/api/v1/cms/rolls/",
        {"roll_code": "R-HOLD-1", "fabric_code": "FAB-QC", "available_length_m": "50.00"},
        format="json",
    )
    assert r.status_code == 201
    roll_id = r.json()["id"]
    assert r.json()["status"] == "qc_hold"

    blocked = auth_client.post(
        "/api/v1/cms/rolls/reserve-atomic/",
        {"roll_ids": [roll_id], "length_to_issue_m": "10.00", "cut_order_no": "CO-QC-1"},
        format="json",
    )
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "ROLL_UNAVAILABLE"

    # 2. Failed inspection keeps roll blocked and inactive
    fail = auth_client.post(
        "/api/v1/cms/roll-inspections/",
        {"roll": roll_id, "actual_width_mm": 1500, "defect_points": 45, "result": "FAILED"},
        format="json",
    )
    assert fail.status_code == 201
    roll_after_fail = auth_client.get(f"/api/v1/cms/rolls/{roll_id}/").json()
    assert roll_after_fail["status"] == "qc_hold"
    assert roll_after_fail["is_active"] is False

    # 3. Passed re-inspection unlocks roll and applies selvedge allowance
    passed = auth_client.post(
        "/api/v1/cms/roll-inspections/",
        {"roll": roll_id, "actual_width_mm": 1520, "selvedge_allowance_mm": 20, "result": "PASSED"},
        format="json",
    )
    assert passed.status_code == 201
    roll_ok = auth_client.get(f"/api/v1/cms/rolls/{roll_id}/").json()
    assert roll_ok["status"] == "available"
    assert roll_ok["cuttable_width_mm"] == 1500
    assert roll_ok["width_verified"] is True


def test_marker_approval_supersede_and_sequencing_engine_with_cost_comparison(auth_client) -> None:
    # 1. Create Draft Marker -> blocked from Cut assignment
    m = auth_client.post(
        "/api/v1/cms/markers/",
        {
            "marker_code": "MK-RMS-01",
            "style_code": "ST-100",
            "fabric_code": "FAB-RMS",
            "shrinkage_group": "SG1",
            "size_ratios": {"S": 1, "M": 2, "L": 2, "XL": 1},
            "marker_length_m": "5.0000",
            "marker_end_allowance_cm": "0.00",
            "marker_width_mm": 1480,
        },
        format="json",
    )
    assert m.status_code == 201
    marker_id = m.json()["id"]
    assert m.json()["status"] == "draft"

    co = auth_client.post(
        "/api/v1/cms/cut-orders/",
        {
            "cut_order_no": "CO-RMS-01",
            "order_book_id": str(uuid.uuid4()),
            "sales_order_no": "SO-RMS-01",
            "style_code": "ST-100",
            "fabric_code": "FAB-RMS",
            "planned_qty": 120,
        },
        format="json",
    )
    assert co.status_code == 201
    co_id = co.json()["id"]

    # Draft marker rejected on Cut
    bad_cut = auth_client.post(
        "/api/v1/cms/cuts/",
        {"cut_order": co_id, "cut_no": 1, "marker": marker_id, "ply_count": 20, "layering_type": "without_joint"},
        format="json",
    )
    assert bad_cut.status_code == 422
    assert bad_cut.json()["code"] == "MARKER_NOT_ACTIVE"

    # Approve marker -> ACTIVE, then create Cut
    app_m = auth_client.post(f"/api/v1/cms/markers/{marker_id}/approve/", {"target_status": "active"}, format="json")
    assert app_m.status_code == 200
    assert app_m.json()["status"] == "active"

    cut = auth_client.post(
        "/api/v1/cms/cuts/",
        {"cut_order": co_id, "cut_no": 1, "marker": marker_id, "ply_count": 20, "layering_type": "without_joint"},
        format="json",
    )
    assert cut.status_code == 201

    # Add rolls: two exact-fit (50m = 10 plies, 0 waste) and one awkward (53m = 10 plies, 3m waste)
    _create_and_pass_roll(auth_client, roll_code="R-EXACT-1", fabric_code="FAB-RMS", length_m="50.00", shrinkage="SG1")
    _create_and_pass_roll(auth_client, roll_code="R-EXACT-2", fabric_code="FAB-RMS", length_m="50.00", shrinkage="SG1")
    _create_and_pass_roll(auth_client, roll_code="R-WASTE-3", fabric_code="FAB-RMS", length_m="53.00", shrinkage="SG1")

    # 2. Generate sequence -> picks exact-fit rolls (0 unusable waste)
    seq1 = auth_client.post(f"/api/v1/cms/cut-orders/{co_id}/generate-sequence/", {}, format="json")
    assert seq1.status_code == 201
    sheets = seq1.json()
    assert len(sheets) == 1
    assert sheets[0]["version_no"] == 1
    assert sum(Decimal(line["unusable_qty_m"]) for line in sheets[0]["lines"]) == Decimal("0.0000")

    # 3. Cost comparison compares worst-case (max waste = 3m) vs optimized (0m)
    comp = auth_client.post(f"/api/v1/cms/cut-orders/{co_id}/cost-comparison/", {"cost_rate": "10.00"}, format="json")
    assert comp.status_code == 201
    assert Decimal(comp.json()["worst_unusable_qty_m"]) > Decimal(comp.json()["optimized_unusable_qty_m"])
    assert Decimal(comp.json()["saving_amount"]) > Decimal("0")

    # 4. Re-sequence supersedes v1 -> v2 and writes RESET ledger rows
    seq2 = auth_client.post(f"/api/v1/cms/cut-orders/{co_id}/generate-sequence/", {}, format="json")
    assert seq2.status_code == 201
    assert seq2.json()[0]["version_no"] == 2
    assert RollLedger.objects.filter(entry_type=RollLedger.EntryType.RESET).exists()

    # 5. Supersede marker -> preserves old marker on existing Cut
    sup = auth_client.post(f"/api/v1/cms/markers/{marker_id}/supersede/", {"marker_length_m": "5.2000"}, format="json")
    assert sup.status_code == 201
    assert sup.json()["revision"] == 2
    assert auth_client.get(f"/api/v1/cms/markers/{marker_id}/").json()["status"] == "superseded"


def test_lay_qc_gate_cut_batch_47_vs_50_plies_and_recut_non_inflation(auth_client) -> None:
    roll = _create_and_pass_roll(auth_client, roll_code="R-GATE-1", fabric_code="FAB-GATE", length_m="300.00", shrinkage="SG1")
    m = auth_client.post(
        "/api/v1/cms/markers/",
        {
            "marker_code": "MK-GATE-1",
            "style_code": "ST-G",
            "fabric_code": "FAB-GATE",
            "shrinkage_group": "SG1",
            "size_ratios": {"S": 1, "M": 2, "L": 2, "XL": 1},
            "marker_length_m": "5.0000",
            "marker_end_allowance_cm": "0.00",
            "marker_width_mm": 1480,
        },
        format="json",
    ).json()
    auth_client.post(f"/api/v1/cms/markers/{m['id']}/approve/", {"target_status": "active"}, format="json")

    co = auth_client.post(
        "/api/v1/cms/cut-orders/",
        {
            "cut_order_no": "CO-GATE-1",
            "order_book_id": str(uuid.uuid4()),
            "sales_order_no": "SO-GATE-1",
            "style_code": "ST-G",
            "fabric_code": "FAB-GATE",
            "planned_qty": 300,
        },
        format="json",
    ).json()
    auth_client.post(
        "/api/v1/cms/cuts/",
        {"cut_order": co["id"], "cut_no": 1, "marker": m["id"], "ply_count": 50, "layering_type": "without_joint"},
        format="json",
    )
    sheet = auth_client.post(f"/api/v1/cms/cut-orders/{co['id']}/generate-sequence/", {}, format="json").json()[0]

    # 1. Start cutting BEFORE Lay QC -> blocked 422
    blocked_cut = auth_client.post(f"/api/v1/cms/lay-sheets/{sheet['id']}/start-cutting/", {}, format="json")
    assert blocked_cut.status_code == 422
    assert blocked_cut.json()["code"] == "LAY_QC_REQUIRED"

    # 2. Failed Lay QC puts LaySheet on HOLD
    fail_qc = auth_client.post(
        "/api/v1/cms/lay-qc/",
        {"cut_order": co["id"], "lay_sheet": sheet["id"], "roll": roll["id"], "result": "FAILED", "defect_count": 2},
        format="json",
    )
    assert fail_qc.status_code == 201
    assert auth_client.get(f"/api/v1/cms/lay-sheets/{sheet['id']}/").json()["status"] == "hold"

    # 3. Passed Lay QC clears LaySheet -> CutBatch allowed with 47 actual plies vs 50 planned
    pass_qc = auth_client.post(
        "/api/v1/cms/lay-qc/",
        {"cut_order": co["id"], "lay_sheet": sheet["id"], "roll": roll["id"], "result": "PASSED"},
        format="json",
    )
    assert pass_qc.status_code == 201

    batch = auth_client.post(
        "/api/v1/cms/cut-batches/",
        {"batch_code": "CB-01", "cut_order": co["id"], "lay_sheet": sheet["id"], "planned_plies": 50, "actual_plies": 47},
        format="json",
    )
    assert batch.status_code == 201
    assert batch.json()["expected_qty_by_size"] == {"S": 47, "M": 94, "L": 94, "XL": 47}

    # 4. Failed Panel QC (3 S rejected) lowers accepted S from 47 -> 44 and creates RecutRequest
    pqc = auth_client.post(
        "/api/v1/cms/panel-qc/",
        {
            "cut_order": co["id"],
            "cut_batch": batch.json()["id"],
            "size_code": "S",
            "panels_inspected": 47,
            "defect_panels": 3,
            "defect_reason": "Hole",
            "result": "FAILED",
        },
        format="json",
    )
    assert pqc.status_code == 201
    assert auth_client.get(f"/api/v1/cms/cut-batches/{batch.json()['id']}/").json()["accepted_qty_by_size"]["S"] == 44

    recut_id = auth_client.get("/api/v1/cms/recuts/").json()[0]["id"]
    # Inflation blocked (> qty_to_recut)
    inflate = auth_client.post(f"/api/v1/cms/recuts/{recut_id}/complete/", {"qty_completed": 5}, format="json")
    assert inflate.status_code == 422
    assert inflate.json()["code"] == "RECUT_INFLATION_BLOCKED"

    # Valid recut completion restores S back to 47 (never > 47)
    ok_recut = auth_client.post(f"/api/v1/cms/recuts/{recut_id}/complete/", {"qty_completed": 3}, format="json")
    assert ok_recut.status_code == 200
    assert auth_client.get(f"/api/v1/cms/cut-batches/{batch.json()['id']}/").json()["accepted_qty_by_size"]["S"] == 47


def test_end_bit_return_guard_reconciliation_and_bundle_receipt_discrepancy(auth_client) -> None:
    roll = _create_and_pass_roll(auth_client, roll_code="R-REC-1", fabric_code="FAB-REC", length_m="100.00")
    co = auth_client.post(
        "/api/v1/cms/cut-orders/",
        {
            "cut_order_no": "CO-REC-1",
            "order_book_id": str(uuid.uuid4()),
            "sales_order_no": "SO-REC-1",
            "style_code": "ST-R",
            "fabric_code": "FAB-REC",
            "planned_qty": 100,
        },
        format="json",
    ).json()

    # Issue 40m
    iss = auth_client.post(
        "/api/v1/cms/rolls/reserve-atomic/",
        {"roll_ids": [roll["id"]], "length_to_issue_m": "40.00", "cut_order_no": "CO-REC-1"},
        format="json",
    )
    assert iss.status_code == 200

    # Excess return (45m > 40m issued) -> blocked 422
    bad_ret = auth_client.post(
        "/api/v1/cms/roll-movements/return/",
        {"roll_id": roll["id"], "return_length_m": "45.00", "reference_no": "CO-REC-1"},
        format="json",
    )
    assert bad_ret.status_code == 422
    assert bad_ret.json()["code"] == "EXCESS_RETURN"

    # Valid 5m end-bit return -> balance goes 60m -> 65m
    ok_ret = auth_client.post(
        "/api/v1/cms/roll-movements/return/",
        {"roll_id": roll["id"], "return_length_m": "5.00", "reference_no": "CO-REC-1"},
        format="json",
    )
    assert ok_ret.status_code == 200
    assert Decimal(ok_ret.json()["available_length_m"]) == Decimal("65.0000")

    # Reconcile & close order
    rec = auth_client.post(
        f"/api/v1/cms/cut-orders/{co['id']}/reconcile/",
        {"tolerance_m": "1.0000", "close_order": True},
        format="json",
    )
    assert rec.status_code == 200
    assert rec.json()["within_tolerance"] is True
    assert rec.json()["closed"] is True

    # Bundle completeness check & two-sided receipt confirmation
    b = auth_client.post(
        "/api/v1/cms/bundles/",
        {
            "bundle_code": "BND-COMP-1",
            "cut_order": co["id"],
            "size_code": "M",
            "shade_group": "A",
            "quantity": 50,
            "required_components": ["front", "back", "sleeve"],
            "verified_components": ["front", "back"],
            "route_destination": "sewing",
        },
        format="json",
    ).json()

    # Incomplete bundle blocked from dispatch
    bad_disp = auth_client.post(f"/api/v1/cms/bundles/{b['id']}/dispatch/", {}, format="json")
    assert bad_disp.status_code == 422
    assert bad_disp.json()["code"] == "INCOMPLETE_BUNDLE"

    # Complete components -> dispatch succeeds
    auth_client.patch(
        f"/api/v1/cms/bundles/{b['id']}/",
        {"verified_components": ["front", "back", "sleeve"]},
        format="json",
    )
    ok_disp = auth_client.post(
        f"/api/v1/cms/bundles/{b['id']}/dispatch/", {"route_destination": "sewing"}, format="json"
    )
    assert ok_disp.status_code == 200
    assert ok_disp.json()["status"] == "issued"

    # Short receipt -> places bundle on HOLD
    short_rcpt = auth_client.post(
        f"/api/v1/cms/bundles/{b['id']}/confirm-receipt/",
        {"received_qty": 48, "missing_components": ["sleeve"]},
        format="json",
    )
    assert short_rcpt.status_code == 200
    assert short_rcpt.json()["status"] == "hold"
