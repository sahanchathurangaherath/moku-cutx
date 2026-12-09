from __future__ import annotations

from decimal import Decimal
import uuid

import pytest
from rest_framework.test import APIClient

from aegis_common.auth import AegisPrincipal
from apps.cutting.models import (
    ComponentBundle,
    Cut,
    CutBatch,
    CutOrder,
    FabricRoll,
    GarmentBundle,
    LaySheet,
    Marker,
    RecutDocket,
    RecutRequest,
    RollLedger,
)
from apps.embellishment.models import ComponentRoute, ComponentRouteStep, GatePass, GatePassLine

pytestmark = pytest.mark.django_db


def _approver_client(cutting_principal: AegisPrincipal) -> APIClient:
    """Create a second distinct user (checker) for Maker-Checker tests (RC-02)."""
    checker = AegisPrincipal(
        user_id=str(uuid.uuid4()),
        email="cutting.planner@acme.local",
        is_super_admin=False,
        tenant_id=cutting_principal.tenant_id,
        active_branch_id=cutting_principal.active_branch_id,
        active_department_id=cutting_principal.active_department_id,
        active_department_code=cutting_principal.active_department_code,
        entitled_modules=cutting_principal.entitled_modules,
        roles=frozenset({"cutting_planner"}),
        permissions=cutting_principal.permissions,
    )
    client = APIClient()
    client.force_authenticate(user=checker)
    return client


def _setup_recut_base(tid: uuid.UUID, bid: uuid.UUID):
    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-RC-BASE",
        style_code="ST-RC",
        fabric_code="FAB-RC",
        size_ratios={"M": 2},
        marker_length_m=Decimal("0.8000"),
        marker_end_allowance_cm=Decimal("10.00"),  # effective 0.90m/ply
        marker_width_mm=1480,
        is_recut_marker=True,
        status=Marker.ApprovalStatus.ACTIVE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-RC-001",
        order_book_id=uuid.uuid4(),
        sales_order_no="OC-001",
        style_code="ST-RC",
        color_name="Navy",
        fabric_code="FAB-RC",
        marker=marker,
        planned_qty=1000,
    )
    cut = Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=10)
    sheet = LaySheet.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut=cut, cut_no=1, version_no=1)
    batch = CutBatch.objects.create(
        tenant_id=tid, branch_id=bid, batch_code="CBAT-RC-01", cut_order=co, lay_sheet=sheet, actual_plies=10
    )
    gb = GarmentBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        garment_bundle_code="GB-RC-001",
        cut_order=co,
        lay_sheet=sheet,
        cut_batch=batch,
        color_name="Navy",
        size_code="M",
        shade_group="A",
        sequence_start=1,
        sequence_end=20,
        garment_qty=20,
    )
    cb = ComponentBundle.objects.create(
        tenant_id=tid,
        branch_id=bid,
        component_bundle_code="CB-RC-001-FR",
        garment_bundle=gb,
        component_code="FR",
        component_name="Front Panel",
        quantity=20,
        sequence_start=1,
        sequence_end=20,
        requires_embellishment=True,
        current_location=ComponentBundle.Location.EMB_READY,
    )
    return marker, co, cb


def test_rc_u01_u02_maker_checker_and_duplicate_position_lock(auth_client, cutting_principal) -> None:
    """RC-U01 + RC-U02 + RC-02: Duplicate/overlapping sequence positions blocked; self-approval returns 403."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    _, co, cb = _setup_recut_base(tid, bid)

    payload = {
        "cut_order": str(co.id),
        "source_type": "cutting_bundling",
        "reason": "Damaged front panels during bundling",
        "lines": [
            {
                "original_component_bundle": str(cb.id),
                "component_code": "FR",
                "size_code": "M",
                "affected_sequence_ids": [1, 2, 3, 4, 5],
                "confirmed_shortage_qty": 5,
            }
        ],
    }
    r1 = auth_client.post("/api/v1/cms/recuts/create-structured/", payload, format="json")
    assert r1.status_code == 201
    recut_id = r1.json()["id"]

    # RC-U02: Overlapping sequence position [5, 6] blocked (422)
    dup_payload = {
        **payload,
        "lines": [{**payload["lines"][0], "affected_sequence_ids": [5, 6], "confirmed_shortage_qty": 2}],
    }
    r_dup = auth_client.post("/api/v1/cms/recuts/create-structured/", dup_payload, format="json")
    assert r_dup.status_code == 422

    # RC-02: Maker CANNOT self-approve (403 MAKER_CHECKER_VIOLATION)
    self_app = auth_client.post(f"/api/v1/cms/recuts/{recut_id}/approve/")
    assert self_app.status_code == 403
    assert self_app.json()["code"] == "MAKER_CHECKER_VIOLATION"

    # Distinct checker approves cleanly (200)
    checker_client = _approver_client(cutting_principal)
    ok_app = checker_client.post(f"/api/v1/cms/recuts/{recut_id}/approve/")
    assert ok_app.status_code == 200
    assert ok_app.json()["status"] == RecutRequest.Status.APPROVED


def test_rc_u03_supplier_pending_return_vs_approved_final_loss(auth_client, cutting_principal) -> None:
    """RC-U03: Pending supplier return cannot be auto-recut; approved final loss permits recut."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    _, co, cb = _setup_recut_base(tid, bid)

    route = ComponentRoute.objects.create(
        tenant_id=tid, branch_id=bid, style_code="ST-RC", revision=1, color_name="Navy", component_code="FR"
    )
    step = ComponentRouteStep.objects.create(
        tenant_id=tid, branch_id=bid, route=route, step_order=1, operation_name="Printing", vendor_code="SUP-A"
    )
    gp = GatePass.objects.create(
        tenant_id=tid, branch_id=bid, gate_pass_no="GP-RC-01", vendor_code="SUP-A", operation_name="Printing", status=GatePass.Status.DISPATCHED
    )
    gpl = GatePassLine.objects.create(
        tenant_id=tid, branch_id=bid, gate_pass=gp, cut_order=co, component_bundle=cb, route_step=step, dispatched_qty=20, approved_final_loss_qty=0
    )

    payload = {
        "cut_order": str(co.id),
        "source_type": "embellishment_cpi",
        "gate_pass_line_id": str(gpl.id),
        "reason": "Supplier delay",
        "lines": [{"original_component_bundle": str(cb.id), "component_code": "FR", "size_code": "M", "confirmed_shortage_qty": 5}],
    }
    # Blocked while approved_final_loss_qty == 0
    blocked = auth_client.post("/api/v1/cms/recuts/create-structured/", payload, format="json")
    assert blocked.status_code == 422

    # Once final loss is approved, recut request succeeds
    gpl.approved_final_loss_qty = 5
    gpl.save(update_fields=["approved_final_loss_qty"])
    ok = auth_client.post("/api/v1/cms/recuts/create-structured/", payload, format="json")
    assert ok.status_code == 201


def test_u14_rc_u04_to_u10_remnant_first_route_reentry_partial_closure_and_cancel(auth_client, cutting_principal) -> None:
    """U14 + RC-U04..U10: 20m remnant - 9m = 11m; OC stays 1000; replacement re-enters EMS; 18/20 leaves 2 open; cancel releases stock."""
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    marker, co, cb = _setup_recut_base(tid, bid)

    # 20m compatible remnant (Shade A) + 100m full roll (Shade A) + 15m wrong shade (Shade B)
    remnant = FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-REM-20",
        fabric_code="FAB-RC",
        shade_group="A",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("20.0000"),
        available_length_m=Decimal("20.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-FULL-100",
        fabric_code="FAB-RC",
        shade_group="A",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("100.0000"),
        available_length_m=Decimal("100.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-SHADE-B",
        fabric_code="FAB-RC",
        shade_group="B",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("15.0000"),
        available_length_m=Decimal("15.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )

    route = ComponentRoute.objects.create(
        tenant_id=tid, branch_id=bid, style_code="ST-RC", revision=1, color_name="Navy", component_code="FR"
    )
    ComponentRouteStep.objects.create(
        tenant_id=tid, branch_id=bid, route=route, step_order=1, operation_name="Printing", vendor_code="SUP-A"
    )

    # 1. Create recut for 20 M front panels (2 panels/ply -> 10 plies * 0.90m = 9.0000m)
    recut_resp = auth_client.post(
        "/api/v1/cms/recuts/create-structured/",
        {
            "cut_order": str(co.id),
            "source_type": "cutting_bundling",
            "reason": "20 irreparable front panels",
            "lines": [
                {
                    "original_component_bundle": str(cb.id),
                    "component_code": "FR",
                    "size_code": "M",
                    "affected_sequence_ids": list(range(1, 21)),
                    "confirmed_shortage_qty": 20,
                }
            ],
        },
        format="json",
    ).json()
    recut_id = recut_resp["id"]
    line_id = recut_resp["lines"][0]["id"]

    # 2. Approve via distinct checker
    checker = _approver_client(cutting_principal)
    assert checker.post(f"/api/v1/cms/recuts/{recut_id}/approve/").status_code == 200

    # 3. RC-U04 / RC-U05 / RC-U10: Create RecutDocket -> picks R-REM-20 (smallest Shade A), reserves 9m -> 11m left; OC stays 1000
    docket_resp = checker.post(
        f"/api/v1/cms/recuts/{recut_id}/create-docket/",
        {"marker": str(marker.id), "output_per_ply": 2},
        format="json",
    )
    assert docket_resp.status_code == 201
    docket = docket_resp.json()
    assert docket["planned_plies"] == 10
    assert Decimal(docket["planned_length_m"]) == Decimal("9.0000")
    assert docket["allocated_roll_code"] == "R-REM-20"

    remnant.refresh_from_db()
    assert remnant.available_length_m == Decimal("11.0000")
    co.refresh_from_db()
    assert co.planned_qty == 1000  # RC-U10: original OC qty unchanged

    # 4. RC-U07 / RC-U08: Complete 18 of 20 -> mints replacement barcode, re-enters EMS Ready Area, leaves 2 open
    rep_resp = checker.post(
        f"/api/v1/cms/recuts/{recut_id}/complete-replacement/",
        {
            "recut_docket": docket["id"],
            "recut_line": line_id,
            "accepted_qty": 18,
            "accepted_sequence_ids": list(range(1, 19)),
            "route": str(route.id),
        },
        format="json",
    )
    assert rep_resp.status_code == 201
    assert rep_resp.json()["replacement_location"] == ComponentBundle.Location.EMB_READY

    recut_after = checker.get(f"/api/v1/cms/recuts/{recut_id}/").json()
    assert recut_after["status"] == RecutRequest.Status.ROUTING_PENDING
    assert recut_after["lines"][0]["remaining_qty"] == 2

    # 5. RC-U09: Cancelling a planned recut releases unused roll reservation back to remnant
    recut2 = auth_client.post(
        "/api/v1/cms/recuts/create-structured/",
        {
            "cut_order": str(co.id),
            "source_type": "cutting_bundling",
            "reason": "Cancel test",
            "lines": [{"component_code": "BK", "size_code": "M", "confirmed_shortage_qty": 4}],
        },
        format="json",
    ).json()
    checker.post(f"/api/v1/cms/recuts/{recut2['id']}/approve/")
    d2 = checker.post(
        f"/api/v1/cms/recuts/{recut2['id']}/create-docket/",
        {"marker": str(marker.id), "output_per_ply": 2},
        format="json",
    ).json()
    assert d2["status"] == RecutDocket.Status.PLANNED
    remnant.refresh_from_db()
    before_cancel = remnant.available_length_m

    cancel_resp = checker.post(f"/api/v1/cms/recuts/{recut2['id']}/cancel/")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == RecutRequest.Status.CANCELLED
    remnant.refresh_from_db()
    assert remnant.available_length_m == before_cancel + Decimal(d2["reserved_length_m"])
    assert RollLedger.objects.filter(roll=remnant, entry_type=RollLedger.EntryType.RESET).exists()
