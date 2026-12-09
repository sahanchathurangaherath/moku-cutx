from __future__ import annotations

from decimal import Decimal
import uuid

import pytest

from apps.cutting.models import (
    Cut,
    CutOrder,
    FabricAllocation,
    FabricRoll,
    LayExecution,
    LaySheet,
    Marker,
    MarkerPoint,
    ReoptimizationRun,
    RollLedger,
)
from apps.cutting.services import units
from apps.cutting.services.costing import MixedCurrencyError, compute_cost_comparison
from apps.cutting.services.sequencing_engine import FabricShortage, generate_for_cut_order
from apps.cutting.services.variance import (
    apply_variance,
    approve_reoptimization,
    discard_reoptimization,
    prepare_reoptimization,
)
from apps.identity.models import Company

pytestmark = pytest.mark.django_db


def _setup_tenant_and_marker(
    *,
    marker_kind: str = Marker.MarkerKind.NORMAL,
    marker_length_m: Decimal = Decimal("5.0000"),
    pool_across: bool = False,
    default_cost_rate: Decimal | None = None,
    currency: str = "USD",
):
    company = Company.objects.create(
        code=f"T-{uuid.uuid4().hex[:6].upper()}",
        name="RMS Test Apparel",
        pool_rolls_across_orders=pool_across,
        default_cost_rate=default_cost_rate,
        currency=currency,
    )
    bid = uuid.uuid4()
    marker = Marker.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        marker_code=f"MK-{uuid.uuid4().hex[:6]}",
        style_code="ST-RMS",
        fabric_code="FAB-RMS",
        marker_type=marker_kind,
        marker_length_m=marker_length_m,
        marker_end_allowance_cm=Decimal("0.00"),
        marker_width_mm=1480,
        status=Marker.ApprovalStatus.ACTIVE,
    )
    return company, bid, marker


def test_main_oc_pool_isolation_prevents_cross_order_stealing() -> None:
    company, bid, marker = _setup_tenant_and_marker(pool_across=False)
    # Roll belongs to OC-OTHER, NOT OC-TARGET
    FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-OTHER-1",
        fabric_code="FAB-RMS",
        main_oc_no="OC-OTHER",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("100.0000"),
        available_length_m=Decimal("100.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    co = CutOrder.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        cut_order_no="CO-ISO-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-ISO-1",
        main_oc_no="OC-TARGET",
        style_code="ST-RMS",
        fabric_code="FAB-RMS",
        marker=marker,
        planned_qty=10,
    )
    Cut.objects.create(tenant_id=company.id, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=4)

    with pytest.raises(FabricShortage) as exc_info:
        generate_for_cut_order(co)

    assert exc_info.value.shortage["shortages"][0]["shortfall_ply"] == 4
    # Suggested alternative roll from OC-OTHER should be surfaced
    suggested = exc_info.value.shortage["suggested_rolls"]
    assert len(suggested) == 1
    assert suggested[0]["roll_code"] == "R-OTHER-1"


def test_close_marker_forces_without_joint_even_when_cut_requests_with_joint() -> None:
    company, bid, marker = _setup_tenant_and_marker(marker_kind=Marker.MarkerKind.CLOSE)
    MarkerPoint.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        marker=marker,
        cut_position=Decimal("250.00"),
        back_point=Decimal("50.00"),
    )
    FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-CLOSE-1",
        fabric_code="FAB-RMS",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("30.0000"),
        available_length_m=Decimal("30.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    co = CutOrder.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        cut_order_no="CO-CLOSE-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-CLOSE-1",
        style_code="ST-RMS",
        fabric_code="FAB-RMS",
        marker=marker,
        planned_qty=5,
    )
    Cut.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        cut_order=co,
        cut_no=1,
        marker=marker,
        ply_count=4,
        layering_type=Cut.Layering.WITH_JOINT,
    )

    sheets = generate_for_cut_order(co)
    assert len(sheets) == 1
    assert sheets[0].layering_type == Cut.Layering.WITHOUT_JOINT


def test_variance_and_reoptimization_draft_discard_preserves_roll_stock() -> None:
    company, bid, marker = _setup_tenant_and_marker(marker_length_m=Decimal("5.0000"))
    r1 = FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-VAR-1",
        fabric_code="FAB-RMS",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("25.0000"),
        available_length_m=Decimal("25.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    r2 = FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-VAR-2",
        fabric_code="FAB-RMS",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("30.0000"),
        available_length_m=Decimal("30.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    co = CutOrder.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        cut_order_no="CO-VAR-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-VAR-1",
        style_code="ST-RMS",
        fabric_code="FAB-RMS",
        marker=marker,
        planned_qty=8,
    )
    Cut.objects.create(tenant_id=company.id, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=4)
    Cut.objects.create(tenant_id=company.id, branch_id=bid, cut_order=co, cut_no=2, marker=marker, ply_count=4)

    sheets = generate_for_cut_order(co)
    s1, s2 = sheets[0], sheets[1]

    # Capture variance on cut 1
    execution = LayExecution.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        lay_sheet=s1,
        actual_ply_count=4,
        leftover_balance_length_m=Decimal("1.0000"),
    )
    apply_variance(execution)

    s1.refresh_from_db()
    s2.refresh_from_db()
    assert s1.status == LaySheet.Status.COMPLETED
    assert s2.status == LaySheet.Status.OUT_OF_DATE

    # Snapshot roll balances before draft re-opt
    r1.refresh_from_db()
    r2.refresh_from_db()
    stock_before = (r1.available_length_m, r2.available_length_m, r1.used_length_m, r2.used_length_m)

    # Create DRAFT re-optimization — must NOT mutate roll stock yet
    run = prepare_reoptimization(co, persist=True)
    assert isinstance(run, ReoptimizationRun)
    assert run.status == ReoptimizationRun.Status.DRAFT

    r1.refresh_from_db()
    r2.refresh_from_db()
    assert (r1.available_length_m, r2.available_length_m, r1.used_length_m, r2.used_length_m) == stock_before

    # Discard draft — previous sheet restored and roll stock untouched
    discard_reoptimization(run)
    run.refresh_from_db()
    s2.refresh_from_db()
    assert run.status == ReoptimizationRun.Status.DISCARDED
    assert s2.is_active_version is True
    r1.refresh_from_db()
    r2.refresh_from_db()
    assert (r1.available_length_m, r2.available_length_m, r1.used_length_m, r2.used_length_m) == stock_before

    # Now create another draft and APPROVE it
    run2 = prepare_reoptimization(co, persist=True)
    approve_reoptimization(run2)
    run2.refresh_from_db()
    assert run2.status == ReoptimizationRun.Status.APPROVED
    assert RollLedger.objects.filter(roll__in=[r1, r2], entry_type=RollLedger.EntryType.RESET).exists()


def test_cost_comparison_unit_conversion_and_mixed_currency() -> None:
    company, bid, marker = _setup_tenant_and_marker(marker_length_m=Decimal("5.0000"))
    # Roll quoted per Yard ($9.144/yd == $10.0000/m)
    FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-YD-1",
        fabric_code="FAB-RMS",
        cuttable_width_mm=1500,
        unit=units.YARD,
        tag_length_m=Decimal("20.0000"),
        available_length_m=Decimal("20.0000"),
        cost_rate=Decimal("9.1440"),
        cost_currency="USD",
        status=FabricRoll.Status.AVAILABLE,
    )
    co = CutOrder.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        cut_order_no="CO-COST-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-COST-1",
        style_code="ST-RMS",
        fabric_code="FAB-RMS",
        marker=marker,
        planned_qty=4,
    )
    Cut.objects.create(tenant_id=company.id, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=4)

    sheets = generate_for_cut_order(co)
    # Mark sheet ISSUED to prove ignore_own_usage + persisted-sheet baseline works after issue
    sheets[0].status = LaySheet.Status.ISSUED
    sheets[0].save(update_fields=["status"])

    comp = compute_cost_comparison(co)
    # 4 plies * 5m = 20m at $10.0000/m = $200.0000
    assert comp.optimized_cost == Decimal("200.0000")
    assert comp.currency == "USD"
    assert comp.detail["used_persisted_sheets"] is True

    # Add a EUR roll and ensure MixedCurrencyError is raised when both are used
    FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-EUR-2",
        fabric_code="FAB-RMS",
        cuttable_width_mm=1500,
        unit=units.METRE,
        tag_length_m=Decimal("25.0000"),
        available_length_m=Decimal("25.0000"),
        cost_rate=Decimal("8.0000"),
        cost_currency="EUR",
        status=FabricRoll.Status.AVAILABLE,
    )
    Cut.objects.create(tenant_id=company.id, branch_id=bid, cut_order=co, cut_no=2, marker=marker, ply_count=4)
    generate_for_cut_order(co, cut_ids=[co.cuts.get(cut_no=2).id])

    with pytest.raises(MixedCurrencyError):
        compute_cost_comparison(co)


def test_fabric_allocation_ceiling_blocks_over_consumption() -> None:
    company, bid, marker = _setup_tenant_and_marker(marker_length_m=Decimal("5.0000"))
    FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        roll_code="R-CEIL-1",
        fabric_code="FAB-RMS",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("100.0000"),
        available_length_m=Decimal("100.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    ob_id = uuid.uuid4()
    FabricAllocation.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        order_book_id=ob_id,
        sales_order_no="SO-CEIL-1",
        revised_qty_m=Decimal("10.0000"),
        allowance_percent=Decimal("10.00"),  # ceiling = 11.0000m
        approved_extra_qty_m=Decimal("0.0000"),
    )
    co = CutOrder.objects.create(
        tenant_id=company.id,
        branch_id=bid,
        cut_order_no="CO-CEIL-1",
        order_book_id=ob_id,
        sales_order_no="SO-CEIL-1",
        style_code="ST-RMS",
        fabric_code="FAB-RMS",
        marker=marker,
        planned_qty=4,
    )
    Cut.objects.create(tenant_id=company.id, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=4)  # 20m > 11m

    with pytest.raises(FabricShortage) as exc_info:
        generate_for_cut_order(co)

    assert exc_info.value.shortage["ceiling_breached"] is True
    assert exc_info.value.shortage["ceiling_m"] == "11.0000"


def test_cut_order_delete_releases_planned_reservation_and_blocks_if_issued(auth_client, cutting_principal) -> None:
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-DEL-1",
        style_code="ST-DEL",
        fabric_code="FAB-DEL",
        marker_length_m=Decimal("5.0000"),
        marker_end_allowance_cm=Decimal("0.00"),
        marker_width_mm=1480,
        status=Marker.ApprovalStatus.ACTIVE,
    )
    roll = FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-DEL-1",
        fabric_code="FAB-DEL",
        cuttable_width_mm=1500,
        tag_length_m=Decimal("20.0000"),
        available_length_m=Decimal("20.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-DEL-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-DEL-1",
        style_code="ST-DEL",
        fabric_code="FAB-DEL",
        marker=marker,
        planned_qty=4,
    )
    Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=4)
    sheets = generate_for_cut_order(co)
    roll.refresh_from_db()
    assert roll.available_length_m == Decimal("0.0000")

    # Deleting while PLANNED releases the reservation cleanly
    resp = auth_client.delete(f"/api/v1/cms/cut-orders/{co.id}/")
    assert resp.status_code == 204
    roll.refresh_from_db()
    assert roll.available_length_m == Decimal("20.0000")
    assert roll.status == FabricRoll.Status.AVAILABLE

    # Recreate, sequence, issue -> deleting must return 409
    co2 = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-DEL-2",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-DEL-2",
        style_code="ST-DEL",
        fabric_code="FAB-DEL",
        marker=marker,
        planned_qty=4,
    )
    Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co2, cut_no=1, marker=marker, ply_count=4)
    sheets2 = generate_for_cut_order(co2)
    sheets2[0].status = LaySheet.Status.ISSUED
    sheets2[0].save(update_fields=["status"])

    resp2 = auth_client.delete(f"/api/v1/cms/cut-orders/{co2.id}/")
    assert resp2.status_code == 409
    assert resp2.json()["code"] == "ISSUED_LAY_EXISTS"
