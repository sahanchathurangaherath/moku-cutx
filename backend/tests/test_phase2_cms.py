from __future__ import annotations

from decimal import Decimal
import json
import uuid

import pytest

from apps.cutting.models import RollLedger

pytestmark = pytest.mark.django_db


def test_roll_creation_ledger_immutability_and_atomic_reserve(auth_client) -> None:
    # 1. Create roll -> auto-creates immutable RECEIPT ledger entry
    r1 = auth_client.post(
        "/api/v1/cms/rolls/",
        {
            "roll_code": "ROLL-001",
            "fabric_code": "FAB-PIQUE-220",
            "shade_group": "A",
            "cuttable_width_mm": 1520,
            "available_length_m": "80.00",
        },
        format="json",
    )
    assert r1.status_code == 201
    roll_id = r1.json()["id"]

    # 2. RollInspection log
    insp = auth_client.post(
        "/api/v1/cms/roll-inspections/",
        {"roll": roll_id, "actual_width_mm": 1515, "defect_points": 4, "result": "PASSED"},
        format="json",
    )
    assert insp.status_code == 201

    # 3. Negative-balance guard blocks over-issue with 422
    over = auth_client.post(
        "/api/v1/cms/rolls/reserve-atomic/",
        {"roll_ids": [roll_id], "length_to_issue_m": "95.00", "cut_order_no": "CO-OVER"},
        format="json",
    )
    assert over.status_code == 422
    assert over.json()["code"] == "INSUFFICIENT_FABRIC"

    # 4. Valid atomic reserve deducts Decimal length and appends ISSUE ledger row
    res = auth_client.post(
        "/api/v1/cms/rolls/reserve-atomic/",
        {"roll_ids": [roll_id], "length_to_issue_m": "35.50", "cut_order_no": "CO-2026-01"},
        format="json",
    )
    assert res.status_code == 200
    assert res.json()["issued_rolls"][0]["remaining_m"] == "44.50"

    ledger_resp = auth_client.get("/api/v1/cms/roll-ledger/")
    assert ledger_resp.status_code == 200
    entries = ledger_resp.json()
    assert len(entries) == 2
    assert {e["entry_type"] for e in entries} == {"RECEIPT", "ISSUE"}

    # 5. RollLedger is strictly immutable
    with pytest.raises(ValueError, match="immutable"):
        RollLedger.objects.first().delete()


def test_marker_cut_order_optimistic_lock_panel_qc_recut_and_bundle_qr(auth_client) -> None:
    # 1. Create Marker
    m = auth_client.post(
        "/api/v1/cms/markers/",
        {
            "marker_code": "MK-POLO-01",
            "style_code": "ST-POLO-88",
            "fabric_code": "FAB-PIQUE-220",
            "size_ratios": {"S": 1, "M": 2, "L": 2, "XL": 1},
            "efficiency_pct": "86.50",
            "marker_length_m": "7.20",
            "marker_width_mm": 1480,
        },
        format="json",
    )
    assert m.status_code == 201
    marker_id = m.json()["id"]

    # 2. Create CutOrder & verify optimistic locking (409 on stale version)
    co = auth_client.post(
        "/api/v1/cms/cut-orders/",
        {
            "cut_order_no": "CO-2026-88",
            "order_book_id": str(uuid.uuid4()),
            "sales_order_no": "SO-2026-221",
            "style_code": "ST-POLO-88",
            "fabric_code": "FAB-PIQUE-220",
            "marker": marker_id,
            "planned_qty": 600,
        },
        format="json",
    )
    assert co.status_code == 201
    co_id = co.json()["id"]

    stale = auth_client.post(f"/api/v1/cms/cut-orders/{co_id}/approve/", {"version": 99}, format="json")
    assert stale.status_code == 409

    ok = auth_client.post(f"/api/v1/cms/cut-orders/{co_id}/approve/", {"version": 1}, format="json")
    assert ok.status_code == 200
    assert ok.json()["status"] == "approved"
    assert ok.json()["version"] == 2

    # 3. Create CutBundle -> auto-generates barcode & QR JSON payload
    bundle = auth_client.post(
        "/api/v1/cms/bundles/",
        {"bundle_code": "BND-2026-001", "cut_order": co_id, "size_code": "M", "quantity": 50},
        format="json",
    )
    assert bundle.status_code == 201
    bdata = bundle.json()
    assert bdata["barcode_value"] == "AEGIS-BND-2026-001"
    qr = json.loads(bdata["qr_payload"])
    assert qr["bundle_code"] == "BND-2026-001"
    assert qr["sales_order_no"] == "SO-2026-221"

    # 4. Failed CutPanelQC automatically creates a defect-linked RecutRequest
    pqc = auth_client.post(
        "/api/v1/cms/panel-qc/",
        {
            "cut_order": co_id,
            "bundle": bdata["id"],
            "size_code": "M",
            "panels_inspected": 50,
            "defect_panels": 6,
            "defect_reason": "Shade bar defect",
            "result": "FAILED",
        },
        format="json",
    )
    assert pqc.status_code == 201

    recuts = auth_client.get("/api/v1/cms/recuts/").json()
    assert len(recuts) == 1
    assert recuts[0]["qty_to_recut"] == 6
    assert recuts[0]["reason"] == "Shade bar defect"


def test_rsms_v1_recommends_ranked_scenarios(auth_client) -> None:
    r1 = auth_client.post(
        "/api/v1/cms/rolls/",
        {
            "roll_code": "ROLL-R1",
            "fabric_code": "FAB-RSMS",
            "shade_group": "A",
            "cuttable_width_mm": 1500,
            "available_length_m": "60.00",
        },
        format="json",
    )
    r2 = auth_client.post(
        "/api/v1/cms/rolls/",
        {
            "roll_code": "ROLL-R2",
            "fabric_code": "FAB-RSMS",
            "shade_group": "A",
            "cuttable_width_mm": 1500,
            "available_length_m": "45.00",
        },
        format="json",
    )
    for roll_id in (r1.json()["id"], r2.json()["id"]):
        insp = auth_client.post(
            "/api/v1/cms/roll-inspections/",
            {"roll": roll_id, "actual_width_mm": 1500, "defect_points": 0, "result": "PASSED"},
            format="json",
        )
        assert insp.status_code == 201

    resp = auth_client.post(
        "/api/v1/cms/rsms/recommend/",
        {"fabric_code": "FAB-RSMS", "required_length_m": "40.00", "min_width_mm": 1450, "shade_group": "A"},
        format="json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["scenario_count"] >= 1
    assert Decimal(body["scenarios"][0]["expected_end_bit_m"]) == Decimal("5.00")
