from __future__ import annotations

from decimal import Decimal
import uuid

import pytest

from apps.cutting.models import (
    ComponentBundle,
    Cut,
    CutBatch,
    CutOrder,
    GarmentBundle,
    LaySheet,
    Marker,
    RecutRequest,
)
from apps.embellishment.models import ComponentRoute, ComponentRouteStep, GatePass

pytestmark = pytest.mark.django_db


def _make_component_bundle(
    tid: uuid.UUID,
    bid: uuid.UUID,
    *,
    oc_no: str,
    co_no: str,
    cb_code: str,
    component_code: str = "FR",
    qty: int = 1000,
) -> tuple[CutOrder, ComponentBundle]:
    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code=f"MK-{co_no}",
        style_code="ST-EMS",
        fabric_code="FAB-EMS",
        marker_length_m=Decimal("5.0000"),
        status=Marker.ApprovalStatus.ACTIVE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no=co_no,
        order_book_id=uuid.uuid4(),
        sales_order_no=oc_no,
        style_code="ST-EMS",
        color_name="Navy",
        fabric_code="FAB-EMS",
        marker=marker,
        planned_qty=qty,
    )
    cut = Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=10)
    sheet = LaySheet.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut=cut, cut_no=1, version_no=1)
    batch = CutBatch.objects.create(
        tenant_id=tid, branch_id=bid, batch_code=f"CBAT-{co_no}", cut_order=co, lay_sheet=sheet, actual_plies=10
    )
    gb = GarmentBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        garment_bundle_code=f"GB-{co_no}-001",
        cut_order=co,
        lay_sheet=sheet,
        cut_batch=batch,
        color_name="Navy",
        size_code="M",
        shade_group="A",
        sequence_start=1,
        sequence_end=qty,
        garment_qty=qty,
    )
    cb = ComponentBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        component_bundle_code=cb_code,
        garment_bundle=gb,
        component_code=component_code,
        component_name="Front Panel",
        quantity=qty,
        sequence_start=1,
        sequence_end=qty,
        requires_embellishment=True,
        current_location=ComponentBundle.Location.CUTTING,
    )
    return co, cb


def test_u08_multi_oc_gate_pass_and_duplicate_dispatch_blocked(auth_client, cutting_principal) -> None:
    """U08: One Gate Pass supports multiple OCs for the same vendor/operation; duplicate dispatch blocked."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    route = ComponentRoute.objects.create(
        tenant_id=tid,
        branch_id=bid,
        external_ems_dev_id="ems-dev-ls-01",
        style_code="ST-EMS",
        revision=1,
        color_name="Navy",
        component_code="LS",
        is_direct_to_supermarket=False,
    )
    ComponentRouteStep.objects.create(
        tenant_id=tid,
        branch_id=bid,
        route=route,
        step_order=1,
        operation_name="Embroidery",
        vendor_code="SUP-B",
        vendor_name="Supplier B",
    )

    _, cb1 = _make_component_bundle(tid, bid, oc_no="OC-001", co_no="CO-U08-1", cb_code="CB-OC1-LS-01", component_code="LS", qty=500)
    _, cb2 = _make_component_bundle(tid, bid, oc_no="OC-002", co_no="CO-U08-2", cb_code="CB-OC2-LS-01", component_code="LS", qty=300)

    q1 = auth_client.post("/api/v1/ems/ready-area/queue/", {"component_bundle": str(cb1.id), "route": str(route.id)}, format="json")
    q2 = auth_client.post("/api/v1/ems/ready-area/queue/", {"component_bundle": str(cb2.id), "route": str(route.id)}, format="json")
    assert q1.status_code == 201 and q2.status_code == 201

    gp_resp = auth_client.post(
        "/api/v1/ems/gate-passes/",
        {
            "vendor_code": "SUP-B",
            "operation_name": "Embroidery",
            "ready_item_ids": [q1.json()["id"], q2.json()["id"]],
            "due_return_date": "2026-12-20",
        },
        format="json",
    )
    assert gp_resp.status_code == 201
    gp_id = gp_resp.json()["id"]
    assert {l["sales_order_no"] for l in gp_resp.json()["lines"]} == {"OC-001", "OC-002"}

    # Dispatch succeeds once, then duplicate dispatch returns 409
    d1 = auth_client.post(f"/api/v1/ems/gate-passes/{gp_id}/dispatch/")
    assert d1.status_code == 200
    assert d1.json()["status"] == GatePass.Status.DISPATCHED

    d2 = auth_client.post(f"/api/v1/ems/gate-passes/{gp_id}/dispatch/")
    assert d2.status_code == 409
    assert d2.json()["code"] == "ALREADY_DISPATCHED"


def test_u09_multi_operation_front_panel_print_then_embroidery_then_supermarket(auth_client, cutting_principal) -> None:
    """U09 / BR-15: Printing CPI pass routes to Embroidery Ready Area (Step 2); only final Embroidery CPI pass reaches Supermarket."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    route = ComponentRoute.objects.create(
        tenant_id=tid,
        branch_id=bid,
        external_ems_dev_id="ems-dev-fr-01",
        style_code="ST-EMS",
        revision=1,
        color_name="Navy",
        component_code="FR",
    )
    ComponentRouteStep.objects.create(
        tenant_id=tid, branch_id=bid, route=route, step_order=1, operation_name="Printing", vendor_code="SUP-A"
    )
    ComponentRouteStep.objects.create(
        tenant_id=tid, branch_id=bid, route=route, step_order=2, operation_name="Embroidery", vendor_code="SUP-B"
    )

    _, cb = _make_component_bundle(tid, bid, oc_no="OC-001", co_no="CO-U09", cb_code="CB-U09-FR-01", component_code="FR", qty=100)

    # Step 1: Printing (SUP-A)
    q1 = auth_client.post("/api/v1/ems/ready-area/queue/", {"component_bundle": str(cb.id), "route": str(route.id), "step_order": 1}, format="json")
    gp1 = auth_client.post(
        "/api/v1/ems/gate-passes/",
        {"vendor_code": "SUP-A", "operation_name": "Printing", "ready_item_ids": [q1.json()["id"]]},
        format="json",
    ).json()
    auth_client.post(f"/api/v1/ems/gate-passes/{gp1['id']}/dispatch/")
    recv1 = auth_client.post(
        f"/api/v1/ems/gate-passes/{gp1['id']}/receive/",
        {"lines": [{"gate_pass_line": gp1["lines"][0]["id"], "returned_qty": 100}]},
        format="json",
    ).json()

    # CPI Pass on Step 1 -> MUST route to Step 2 Ready Area (NOT Supermarket!)
    cpi1 = auth_client.post(
        "/api/v1/ems/cpi-inspections/",
        {"receipt_line": recv1["lines"][0]["id"], "inspected_qty": 100, "passed_qty": 100},
        format="json",
    )
    assert cpi1.status_code == 201
    assert cpi1.json()["disposition"] == "next_operation"
    cb.refresh_from_db()
    assert cb.current_location == ComponentBundle.Location.EMB_READY

    # Verify Step 2 Ready Item was auto-queued for SUP-B / Embroidery
    ready_step2 = auth_client.get("/api/v1/ems/ready-area/?vendor_code=SUP-B&operation_name=Embroidery&status=ready").json()
    assert len(ready_step2) == 1
    assert ready_step2[0]["current_step_order"] == 2

    # Step 2: Embroidery (SUP-B) -> CPI Pass -> SUPERMARKET
    gp2 = auth_client.post(
        "/api/v1/ems/gate-passes/",
        {"vendor_code": "SUP-B", "operation_name": "Embroidery", "ready_item_ids": [ready_step2[0]["id"]]},
        format="json",
    ).json()
    auth_client.post(f"/api/v1/ems/gate-passes/{gp2['id']}/dispatch/")
    recv2 = auth_client.post(
        f"/api/v1/ems/gate-passes/{gp2['id']}/receive/",
        {"lines": [{"gate_pass_line": gp2["lines"][0]["id"], "returned_qty": 100}]},
        format="json",
    ).json()
    cpi2 = auth_client.post(
        "/api/v1/ems/cpi-inspections/",
        {"receipt_line": recv2["lines"][0]["id"], "inspected_qty": 100, "passed_qty": 100},
        format="json",
    )
    assert cpi2.status_code == 201
    assert cpi2.json()["disposition"] == "supermarket"
    cb.refresh_from_db()
    assert cb.current_location == ComponentBundle.Location.SUPERMARKET


def test_u10_u11_partial_return_over_return_blocked_rework_and_final_loss(auth_client, cutting_principal) -> None:
    """U10 + U11: 800/1000 returned (200 open), over-return blocked, 780 CPI pass / 20 fail -> rework, final loss -> Recut."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)

    route = ComponentRoute.objects.create(
        tenant_id=tid, branch_id=bid, style_code="ST-EMS", revision=1, color_name="Navy", component_code="FR"
    )
    ComponentRouteStep.objects.create(
        tenant_id=tid, branch_id=bid, route=route, step_order=1, operation_name="Printing", vendor_code="SUP-A"
    )
    co, cb = _make_component_bundle(tid, bid, oc_no="OC-001", co_no="CO-U10", cb_code="CB-U10-FR-01", qty=1000)

    q = auth_client.post("/api/v1/ems/ready-area/queue/", {"component_bundle": str(cb.id), "route": str(route.id)}, format="json").json()
    gp = auth_client.post(
        "/api/v1/ems/gate-passes/",
        {"vendor_code": "SUP-A", "operation_name": "Printing", "ready_item_ids": [q["id"]]},
        format="json",
    ).json()
    auth_client.post(f"/api/v1/ems/gate-passes/{gp['id']}/dispatch/")
    gp_line_id = gp["lines"][0]["id"]

    # U10: Partial return 800 of 1,000 -> 200 remain open
    recv = auth_client.post(
        f"/api/v1/ems/gate-passes/{gp['id']}/receive/",
        {"lines": [{"gate_pass_line": gp_line_id, "returned_qty": 800}]},
        format="json",
    )
    assert recv.status_code == 201
    gp_after = auth_client.get(f"/api/v1/ems/gate-passes/{gp['id']}/").json()
    assert gp_after["status"] == GatePass.Status.PARTIALLY_RETURNED
    assert gp_after["lines"][0]["open_qty"] == 200

    # U11 / BR-14: Over-return (201 > 200 open) is blocked (422)
    over_ret = auth_client.post(
        f"/api/v1/ems/gate-passes/{gp['id']}/receive/",
        {"lines": [{"gate_pass_line": gp_line_id, "returned_qty": 201}]},
        format="json",
    )
    assert over_ret.status_code == 422

    # U10: CPI 800 -> 780 pass, 20 fail
    cpi = auth_client.post(
        "/api/v1/ems/cpi-inspections/",
        {"receipt_line": recv.json()["lines"][0]["id"], "inspected_qty": 800, "passed_qty": 780, "failed_qty": 20, "defect_code": "SMUDGE"},
        format="json",
    )
    assert cpi.status_code == 201
    assert cpi.json()["passed_qty"] == 780

    # BR-16: Rework dispatch for the 20 failed pieces
    rw = auth_client.post(
        f"/api/v1/ems/gate-passes/{gp['id']}/rework/",
        {"cpi_inspection": cpi.json()["id"], "rework_qty": 20},
        format="json",
    )
    assert rw.status_code == 201
    assert rw.json()["lines"][0]["is_rework"] is True

    # Approved Final Loss for 20 of the 200 open -> open_qty becomes 180 and linked RecutRequest is created
    loss = auth_client.post(
        f"/api/v1/ems/gate-passes/{gp['id']}/approve-final-loss/",
        {"gate_pass_line": gp_line_id, "loss_qty": 20, "reason": "Confirmed supplier scorch loss"},
        format="json",
    )
    assert loss.status_code == 200
    assert loss.json()["open_qty"] == 180
    assert RecutRequest.objects.filter(id=loss.json()["recut_request_id"], cut_order=co, qty_to_recut=20).exists()
