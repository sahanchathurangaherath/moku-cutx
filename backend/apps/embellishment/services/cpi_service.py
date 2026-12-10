from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Sum

from apps.cutting.models import BundleMovementLedger, ComponentBundle, RecutRequest
from apps.embellishment.models import (
    CPIInspection,
    EmbellishmentReadyItem,
    GatePass,
    GatePassLine,
    GatePassReceipt,
    GatePassReceiptLine,
)
from apps.embellishment.services.gate_pass_service import EMSError, queue_bundle_for_embellishment


@transaction.atomic
def receive_gate_pass_lines(
    gate_pass: GatePass,
    *,
    line_returns: list[dict[str, Any]],
    notes: str = "",
    user_id: UUID | None = None,
) -> GatePassReceipt:
    """
    Record partial or full physical return against a dispatched Gate Pass (FR-16, BR-14, U10, U11).
    Blocks over-return (`returned_qty > line.open_qty`).
    """
    gp = GatePass.objects.select_for_update().get(pk=gate_pass.pk)
    if gp.status not in (GatePass.Status.DISPATCHED, GatePass.Status.PARTIALLY_RETURNED):
        raise EMSError(f"GatePass '{gp.gate_pass_no}' in status '{gp.status}' cannot receive returns.")
    if not line_returns:
        raise EMSError("line_returns list is required.")

    seq = GatePassReceipt.objects.filter(tenant_id=gp.tenant_id).count() + 1
    receipt = GatePassReceipt.objects.create(
        tenant_id=gp.tenant_id,
        branch_id=gp.branch_id,
        created_by=user_id,
        receipt_no=f"GPR-{gp.gate_pass_no}-{seq:03d}",
        gate_pass=gp,
        received_by=user_id,
        notes=notes,
    )

    for entry in line_returns:
        line_id = entry["gate_pass_line"]
        returned_qty = int(entry["returned_qty"])
        if returned_qty <= 0:
            raise EMSError("returned_qty must be a positive integer.")

        line = GatePassLine.objects.select_for_update().select_related("component_bundle").get(
            id=line_id, gate_pass=gp
        )
        if returned_qty > line.open_qty:
            raise EMSError(
                f"Over-return blocked for '{line.component_bundle.component_bundle_code}': "
                f"returned_qty ({returned_qty}) > open_qty ({line.open_qty}) (BR-14, U11)."
            )

        accepted_for_insp = int(entry.get("accepted_for_inspection_qty", returned_qty))
        if accepted_for_insp < 0 or accepted_for_insp > returned_qty:
            raise EMSError("accepted_for_inspection_qty must be between 0 and returned_qty.")

        rl = GatePassReceiptLine.objects.create(
            tenant_id=gp.tenant_id,
            branch_id=gp.branch_id,
            created_by=user_id,
            receipt=receipt,
            gate_pass_line=line,
            returned_qty=returned_qty,
            accepted_for_inspection_qty=accepted_for_insp,
            shortage_loss_qty=int(entry.get("shortage_loss_qty", 0)),
        )

        line.received_qty += returned_qty
        line.save(update_fields=["received_qty", "updated_at"])

        cb = ComponentBundle.objects.select_for_update().get(pk=line.component_bundle_id)
        prev_loc = cb.current_location
        cb.current_location = ComponentBundle.Location.CPI_PENDING
        cb.status = ComponentBundle.Status.ACTIVE
        cb.updated_by = user_id
        cb.save(update_fields=["current_location", "status", "updated_by", "updated_at"])

        BundleMovementLedger.objects.create(
            tenant_id=gp.tenant_id,
            branch_id=gp.branch_id,
            created_by=user_id,
            transaction_id=f"GP-RECV-{receipt.id}-{rl.id}",
            component_bundle=cb,
            from_location=prev_loc,
            to_location=ComponentBundle.Location.CPI_PENDING,
            qty=returned_qty,
            source_doc_type="gate_pass_receipt",
            source_doc_id=receipt.receipt_no,
            actor_id=user_id,
        )

    # Update GatePass header status based on remaining open_qty
    all_closed = all(l.open_qty == 0 for l in gp.lines.all())
    gp.status = GatePass.Status.CLOSED if all_closed else GatePass.Status.PARTIALLY_RETURNED
    gp.save(update_fields=["status", "updated_at"])
    return receipt


@transaction.atomic
def record_cpi_inspection(
    receipt_line: GatePassReceiptLine,
    *,
    inspected_qty: int,
    passed_qty: int,
    failed_qty: int = 0,
    held_qty: int = 0,
    defect_code: str = "",
    notes: str = "",
    inspector_id: UUID | None = None,
) -> CPIInspection:
    """
    Record CPI inspection against a GatePassReceiptLine (FR-17, BR-15, BR-16, U09, U10).
    - Enforces inspected_qty == passed_qty + failed_qty + held_qty.
    - Intermediate operation pass -> automatically queues next operation step (step_order + 1) in Ready Area.
    - Final operation pass -> transfers accepted pieces to Cutting Supermarket.
    """
    rl = GatePassReceiptLine.objects.select_for_update(of=("self",)).select_related(
        "gate_pass_line__route_step__route",
        "gate_pass_line__component_bundle__garment_bundle__cut_order",
        "gate_pass_line__ready_item",
    ).get(pk=receipt_line.pk)

    if inspected_qty <= 0:
        raise EMSError("inspected_qty must be positive.")
    if inspected_qty != passed_qty + failed_qty + held_qty:
        raise EMSError("inspected_qty must equal passed_qty + failed_qty + held_qty (FR-17).")

    already_inspected = (
        rl.cpi_inspections.aggregate(total=Sum("inspected_qty"))["total"] or 0
    )
    remaining_uninspected = rl.accepted_for_inspection_qty - already_inspected
    if inspected_qty > remaining_uninspected:
        raise EMSError(
            f"Cannot inspect {inspected_qty} pcs; only {remaining_uninspected} uninspected pcs remain on receipt line."
        )

    gp_line = rl.gate_pass_line
    step = gp_line.route_step
    route = step.route
    cb = ComponentBundle.objects.select_for_update().get(pk=gp_line.component_bundle_id)
    next_step = route.steps.filter(step_order=step.step_order + 1).first()

    if passed_qty > 0:
        disposition = (
            CPIInspection.Disposition.NEXT_OPERATION
            if next_step is not None
            else CPIInspection.Disposition.SUPERMARKET
        )
    elif failed_qty > 0:
        disposition = CPIInspection.Disposition.REWORK
    else:
        disposition = CPIInspection.Disposition.HOLD

    cpi = CPIInspection.objects.create(
        tenant_id=rl.tenant_id,
        branch_id=rl.branch_id,
        created_by=inspector_id,
        receipt_line=rl,
        component_bundle=cb,
        operation_name=step.operation_name,
        artwork_revision=step.artwork_revision,
        inspected_qty=inspected_qty,
        passed_qty=passed_qty,
        failed_qty=failed_qty,
        held_qty=held_qty,
        defect_code=defect_code,
        disposition=disposition,
        inspector_id=inspector_id,
        is_rework_reinspection=gp_line.is_rework,
        notes=notes,
    )

    if gp_line.ready_item and passed_qty > 0:
        gp_line.ready_item.status = EmbellishmentReadyItem.Status.COMPLETED
        gp_line.ready_item.save(update_fields=["status", "updated_at"])

    if passed_qty > 0:
        if next_step is not None:
            # BR-15 / U09: Intermediate step passed -> queue next operation (e.g., Printing -> Embroidery)
            queue_bundle_for_embellishment(
                cb,
                route=route,
                step_order=next_step.step_order,
                pending_qty=passed_qty,
                user_id=inspector_id,
            )
        else:
            # BR-15: Final step passed -> transfer accepted pieces to Cutting Supermarket
            prev_loc = cb.current_location
            cb.current_location = ComponentBundle.Location.SUPERMARKET
            cb.status = ComponentBundle.Status.ACTIVE
            cb.updated_by = inspector_id
            cb.save(update_fields=["current_location", "status", "updated_by", "updated_at"])
            BundleMovementLedger.objects.create(
                tenant_id=rl.tenant_id,
                branch_id=rl.branch_id,
                created_by=inspector_id,
                transaction_id=f"CPI-SM-{cpi.id}",
                component_bundle=cb,
                from_location=prev_loc,
                to_location=ComponentBundle.Location.SUPERMARKET,
                qty=passed_qty,
                source_doc_type="cpi_inspection",
                source_doc_id=str(cpi.id),
                actor_id=inspector_id,
            )
    elif held_qty > 0 or failed_qty > 0:
        cb.current_location = ComponentBundle.Location.HOLD
        cb.status = ComponentBundle.Status.HOLD
        cb.updated_by = inspector_id
        cb.save(update_fields=["current_location", "status", "updated_by", "updated_at"])

    return cpi


@transaction.atomic
def create_rework_gate_pass(
    cpi: CPIInspection,
    *,
    rework_qty: int | None = None,
    due_return_date: date | None = None,
    user_id: UUID | None = None,
) -> GatePass:
    """
    Dispatch repairable CPI failures under a linked rework GatePass (BR-16).
    Tracks `is_rework=True` & `parent_cpi=cpi` so accepted pieces are never double-counted.
    """
    if cpi.failed_qty <= 0:
        raise EMSError("CPI inspection has no failed_qty to rework.")

    already_reworked = cpi.rework_lines.aggregate(total=Sum("dispatched_qty"))["total"] or 0
    max_rework = cpi.failed_qty - already_reworked
    qty = int(rework_qty if rework_qty is not None else max_rework)
    if qty <= 0 or qty > max_rework:
        raise EMSError(f"rework_qty must be between 1 and {max_rework}.")

    orig_line = cpi.receipt_line.gate_pass_line
    step = orig_line.route_step
    seq = GatePass.objects.filter(tenant_id=cpi.tenant_id).count() + 1

    gp = GatePass.objects.create(
        tenant_id=cpi.tenant_id,
        branch_id=cpi.branch_id,
        created_by=user_id,
        gate_pass_no=f"GP-RW-{seq:04d}",
        vendor_code=step.vendor_code,
        vendor_name=step.vendor_name,
        operation_name=step.operation_name,
        due_return_date=due_return_date,
        status=GatePass.Status.APPROVED,
    )
    GatePassLine.objects.create(
        tenant_id=cpi.tenant_id,
        branch_id=cpi.branch_id,
        created_by=user_id,
        gate_pass=gp,
        cut_order=orig_line.cut_order,
        component_bundle=cpi.component_bundle,
        route_step=step,
        dispatched_qty=qty,
        is_rework=True,
        parent_cpi=cpi,
    )
    return gp


@transaction.atomic
def approve_final_loss(
    gate_pass_line: GatePassLine,
    *,
    loss_qty: int,
    reason: str,
    approved_by: UUID | None = None,
) -> dict[str, Any]:
    """
    Approve final supplier loss on an open GatePassLine (BR-14, BR-16).
    Reduces open supplier balance, closes GatePass if all lines reach 0,
    and atomically creates a linked RecutRequest in apps.cutting.
    """
    line = GatePassLine.objects.select_for_update().select_related(
        "gate_pass", "cut_order", "component_bundle__garment_bundle"
    ).get(pk=gate_pass_line.pk)

    if loss_qty <= 0 or loss_qty > line.open_qty:
        raise EMSError(f"loss_qty must be between 1 and open_qty ({line.open_qty}).")
    if not (reason or "").strip():
        raise EMSError("Approval reason is required for final loss.")

    line.approved_final_loss_qty += loss_qty
    line.save(update_fields=["approved_final_loss_qty", "updated_at"])

    gp = line.gate_pass
    if all(l.open_qty == 0 for l in gp.lines.all()):
        gp.status = GatePass.Status.CLOSED
        gp.save(update_fields=["status", "updated_at"])

    gb = line.component_bundle.garment_bundle
    recut = RecutRequest.objects.create(
        tenant_id=line.tenant_id,
        branch_id=line.branch_id,
        created_by=approved_by,
        cut_order=line.cut_order,
        lay_sheet=gb.lay_sheet,
        cut_batch=gb.cut_batch,
        shade_group=gb.shade_group,
        size_code=gb.size_code,
        qty_to_recut=loss_qty,
        reason=f"EMS Final Loss ({gp.gate_pass_no} / {line.component_bundle.component_bundle_code}): {reason}",
        status=RecutRequest.Status.OPEN,
    )
    return {
        "gate_pass_no": gp.gate_pass_no,
        "gate_pass_status": gp.status,
        "open_qty": line.open_qty,
        "recut_request_id": str(recut.id),
    }


def compute_supplier_aging(*, tenant_id: UUID | str | None = None) -> list[dict[str, Any]]:
    """Deterministic Supplier WIP & overdue aging report (Section 13)."""
    qs = GatePassLine.objects.select_related("gate_pass", "cut_order", "component_bundle").filter(
        gate_pass__status__in=[GatePass.Status.DISPATCHED, GatePass.Status.PARTIALLY_RETURNED]
    )
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)

    today = date.today()
    rows: list[dict[str, Any]] = []
    for line in qs:
        if line.open_qty <= 0:
            continue
        due = line.gate_pass.due_return_date
        overdue_days = max(0, (today - due).days) if due else 0
        rows.append(
            {
                "gate_pass_id": str(line.gate_pass_id),
                "gate_pass_no": line.gate_pass.gate_pass_no,
                "vendor_code": line.gate_pass.vendor_code,
                "operation_name": line.gate_pass.operation_name,
                "cut_order_no": line.cut_order.cut_order_no,
                "sales_order_no": line.cut_order.sales_order_no,
                "component_bundle_code": line.component_bundle.component_bundle_code,
                "dispatched_qty": line.dispatched_qty,
                "open_qty": line.open_qty,
                "due_return_date": due.isoformat() if due else None,
                "overdue_days": overdue_days,
            }
        )
    return sorted(rows, key=lambda r: (-r["overdue_days"], -r["open_qty"]))


def compute_cpi_summary(*, tenant_id: UUID | str | None = None) -> dict[str, Any]:
    """Deterministic CPI First-Pass Yield & Rework summary (Section 13)."""
    qs = CPIInspection.objects.all()
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)

    first_pass = qs.filter(is_rework_reinspection=False)
    fp_inspected = first_pass.aggregate(t=Sum("inspected_qty"))["t"] or 0
    fp_passed = first_pass.aggregate(t=Sum("passed_qty"))["t"] or 0
    fp_failed = first_pass.aggregate(t=Sum("failed_qty"))["t"] or 0
    fp_held = first_pass.aggregate(t=Sum("held_qty"))["t"] or 0
    rework_passed = qs.filter(is_rework_reinspection=True).aggregate(t=Sum("passed_qty"))["t"] or 0

    fpy_pct = round((fp_passed / fp_inspected) * 100, 2) if fp_inspected > 0 else 100.0
    return {
        "first_pass_inspected_qty": fp_inspected,
        "first_pass_passed_qty": fp_passed,
        "first_pass_failed_qty": fp_failed,
        "first_pass_held_qty": fp_held,
        "first_pass_yield_pct": fpy_pct,
        "rework_passed_qty": rework_passed,
    }
