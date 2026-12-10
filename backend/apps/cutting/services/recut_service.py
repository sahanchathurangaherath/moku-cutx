from __future__ import annotations

from datetime import date
from decimal import Decimal
import math
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.cutting.models import (
    BundleMovementLedger,
    ComponentBundle,
    CutOrder,
    FabricRoll,
    Marker,
    RecutDocket,
    RecutLine,
    RecutRequest,
    ReplacementLink,
    RollLedger,
)
from apps.cutting.services.maker_checker import enforce_maker_checker
from apps.embellishment.models import ComponentRoute, GatePassLine
from apps.embellishment.services.gate_pass_service import queue_bundle_for_embellishment


class RecutError(ValueError):
    """Domain error for CUTX Recut Engine operations (FR-20)."""


_ACTIVE_RECUT_STATUSES = {
    RecutRequest.Status.DRAFT,
    RecutRequest.Status.SUBMITTED,
    RecutRequest.Status.OPEN,
    RecutRequest.Status.RAISED,
    RecutRequest.Status.APPROVED,
    RecutRequest.Status.MATERIAL_PENDING,
    RecutRequest.Status.PLANNED,
    RecutRequest.Status.MATERIAL_ASSIGNED,
    RecutRequest.Status.IN_PROGRESS,
    RecutRequest.Status.CUT,
    RecutRequest.Status.QC_PENDING,
    RecutRequest.Status.ROUTING_PENDING,
    RecutRequest.Status.INSPECTED,
}


@transaction.atomic
def create_structured_recut(
    *,
    tenant_id: UUID,
    branch_id: UUID | None,
    cut_order: CutOrder,
    source_type: str,
    reason: str,
    lines: list[dict[str, Any]],
    source_doc_id: str = "",
    gate_pass_line_id: UUID | str | None = None,
    requested_by: UUID | None = None,
) -> RecutRequest:
    """
    Create a structured RecutRequest with RecutLines (FR-20, RC-01, RC-U01..03).
    - RC-U03: Blocks recutting against still-open supplier returns unless approved final loss covers requested qty.
    - RC-01 / RC-U02: Locks existing lines (`select_for_update`), blocks overlapping `affected_sequence_ids`
      and blocks requesting more than the confirmed eligible shortage.
    """
    if not lines:
        raise RecutError("At least one recut line is required.")

    total_requested = sum(int(l["confirmed_shortage_qty"]) for l in lines)
    if total_requested <= 0:
        raise RecutError("confirmed_shortage_qty must be positive.")

    # RC-U03: Supplier pending return is NOT an automatic recut; require approved final loss
    if source_type == RecutRequest.SourceType.EMBELLISHMENT_CPI and gate_pass_line_id:
        gpl = GatePassLine.objects.select_for_update().get(id=gate_pass_line_id, tenant_id=tenant_id)
        if gpl.approved_final_loss_qty < total_requested:
            raise RecutError(
                f"Cannot recut {total_requested} pcs against pending supplier return "
                f"(open_qty={gpl.open_qty}, approved_final_loss_qty={gpl.approved_final_loss_qty}). "
                "Approve final loss first (RC-U03)."
            )

    # Validate RC-01 / RC-U02 duplicate sequence positions & excess commitments
    resolved_shade = ""
    first_size = str(lines[0]["size_code"])
    validated_lines: list[dict[str, Any]] = []

    for raw in lines:
        qty = int(raw["confirmed_shortage_qty"])
        if qty <= 0:
            raise RecutError("Each line's confirmed_shortage_qty must be positive.")
        comp_code = str(raw["component_code"]).strip()
        size_code = str(raw["size_code"]).strip()
        seq_ids = sorted(int(s) for s in (raw.get("affected_sequence_ids") or []))
        orig_cb = None

        if raw.get("original_component_bundle"):
            orig_cb = ComponentBundle.objects.select_for_update().select_related("garment_bundle").get(
                id=raw["original_component_bundle"], tenant_id=tenant_id
            )
            if not resolved_shade:
                resolved_shade = orig_cb.garment_bundle.shade_group

            existing_lines = list(
                RecutLine.objects.select_for_update().filter(
                    tenant_id=tenant_id,
                    original_component_bundle=orig_cb,
                    component_code=comp_code,
                    recut_request__status__in=_ACTIVE_RECUT_STATUSES,
                )
            )
            already_committed_qty = sum(
                (el.approved_qty or el.confirmed_shortage_qty) - el.accepted_replacement_qty
                for el in existing_lines
            )
            if already_committed_qty + qty > orig_cb.quantity:
                raise RecutError(
                    f"Duplicate or excess recut blocked for '{orig_cb.component_bundle_code}': "
                    f"committed ({already_committed_qty}) + requested ({qty}) > bundle qty ({orig_cb.quantity}) (RC-01, RC-U02)."
                )
            if seq_ids:
                existing_seqs = {int(s) for el in existing_lines for s in (el.affected_sequence_ids or [])}
                overlap = existing_seqs & set(seq_ids)
                if overlap:
                    raise RecutError(
                        f"Duplicate recut blocked: garment positions {sorted(overlap)} already committed (RC-01, RC-U02)."
                    )

        validated_lines.append(
            {
                "original_component_bundle": orig_cb,
                "component_code": comp_code,
                "size_code": size_code,
                "affected_sequence_ids": seq_ids,
                "confirmed_shortage_qty": qty,
            }
        )

    recut = RecutRequest.objects.create(
        tenant_id=tenant_id,
        branch_id=branch_id,
        created_by=requested_by,
        requested_by=requested_by,
        cut_order=cut_order,
        shade_group=resolved_shade or "A",
        size_code=first_size,
        qty_to_recut=total_requested,
        reason=reason,
        source_type=source_type,
        source_doc_id=source_doc_id,
        gate_pass_line_id=gate_pass_line_id or None,
        status=RecutRequest.Status.SUBMITTED,
    )

    for vl in validated_lines:
        RecutLine.objects.create(
            tenant_id=tenant_id,
            branch_id=branch_id,
            created_by=requested_by,
            recut_request=recut,
            **vl,
        )

    return recut


@transaction.atomic
def approve_recut_request(
    recut_request: RecutRequest,
    *,
    approver_id: UUID | None,
    is_super_admin: bool = False,
) -> RecutRequest:
    """Approve a RecutRequest enforcing Maker-Checker (RC-02)."""
    recut = RecutRequest.objects.select_for_update().get(pk=recut_request.pk)
    enforce_maker_checker(
        recut.requested_by,
        approver_id,
        action_name="recut_request_approve",
        allow_super_admin=False,
        is_super_admin=is_super_admin,
    )
    for line in recut.lines.all():
        if line.approved_qty == 0:
            line.approved_qty = line.confirmed_shortage_qty
            line.save(update_fields=["approved_qty", "updated_at"])

    recut.status = RecutRequest.Status.APPROVED
    recut.approved_by = approver_id
    recut.updated_by = approver_id
    recut.save(update_fields=["status", "approved_by", "updated_by", "updated_at"])
    return recut


@transaction.atomic
def create_recut_docket(
    recut_request: RecutRequest,
    *,
    marker: Marker,
    output_per_ply: int | None = None,
    due_date: date | None = None,
    user_id: UUID | None = None,
) -> RecutDocket:
    """
    Create a dedicated RecutDocket (RD-0001) with remnant-first atomic roll reservation (RC-U04, RC-U05, RC-U10).
    - planned_plies = ceil(approved_qty / output_per_ply)
    - Reserves smallest compatible remnant first (`available_length_m ASC`)
    - Holds docket as MATERIAL_PENDING if no compatible shade/width/length roll exists
    - Never modifies CutOrder.planned_qty
    """
    recut = RecutRequest.objects.select_for_update().select_related("cut_order").get(pk=recut_request.pk)
    if recut.status not in (
        RecutRequest.Status.APPROVED,
        RecutRequest.Status.MATERIAL_PENDING,
        RecutRequest.Status.OPEN,
    ):
        raise RecutError(f"RecutRequest in status '{recut.status}' cannot generate a RecutDocket.")
    if marker.status != Marker.ApprovalStatus.ACTIVE:
        raise RecutError(f"Recut marker '{marker.marker_code}' must be ACTIVE.")

    approved_qty = recut.lines.aggregate(total=Sum("approved_qty"))["total"] or recut.qty_to_recut
    per_ply = int(output_per_ply or marker.units_per_ply or 1)
    if per_ply <= 0:
        raise RecutError("output_per_ply must be positive.")

    planned_plies = math.ceil(approved_qty / per_ply)
    planned_length_m = (Decimal(planned_plies) * marker.effective_length_m).quantize(Decimal("0.0001"))

    # RC-U04: Remnant-first lookup (smallest compatible available roll matching fabric, shade, width)
    co = recut.cut_order
    roll_qs = (
        FabricRoll.objects.select_for_update()
        .filter(
            tenant_id=recut.tenant_id,
            fabric_code=co.fabric_code,
            is_active=True,
            status=FabricRoll.Status.AVAILABLE,
            cuttable_width_mm__gte=marker.required_cuttable_width_mm,
            available_length_m__gte=planned_length_m,
        )
        .order_by("available_length_m", "roll_code")
    )
    if recut.shade_group:
        roll_qs = roll_qs.filter(shade_group=recut.shade_group)

    chosen_roll = roll_qs.first()

    seq = RecutDocket.objects.filter(tenant_id=recut.tenant_id).count() + 1
    docket_no = f"RD-{seq:04d}"

    if chosen_roll is None:
        docket = RecutDocket.objects.create(
            tenant_id=recut.tenant_id,
            branch_id=recut.branch_id,
            created_by=user_id,
            docket_no=docket_no,
            recut_request=recut,
            cut_order=co,
            marker=marker,
            output_per_ply=per_ply,
            planned_plies=planned_plies,
            planned_length_m=planned_length_m,
            due_date=due_date,
            status=RecutDocket.Status.MATERIAL_PENDING,
        )
        recut.status = RecutRequest.Status.MATERIAL_PENDING
        recut.save(update_fields=["status", "updated_at"])
        return docket

    # Reserve exact planned_length_m atomically (e.g., 20m remnant - 9m = 11m remaining)
    chosen_roll.used_length_m = (chosen_roll.used_length_m + planned_length_m).quantize(Decimal("0.0001"))
    chosen_roll.recalculate_available()
    chosen_roll.status = (
        FabricRoll.Status.RESERVED
        if chosen_roll.available_length_m == Decimal("0.0000")
        else FabricRoll.Status.AVAILABLE
    )
    chosen_roll.version += 1
    chosen_roll.updated_by = user_id
    chosen_roll.save(
        update_fields=["used_length_m", "available_length_m", "status", "version", "updated_by", "updated_at"]
    )
    RollLedger.objects.create(
        tenant_id=recut.tenant_id,
        branch_id=recut.branch_id,
        created_by=user_id,
        roll=chosen_roll,
        entry_type=RollLedger.EntryType.SEQUENCE,
        delta_length_m=-planned_length_m,
        planned_qty_m=planned_length_m,
        balance_after_m=chosen_roll.available_length_m,
        reference_no=docket_no,
        notes=f"Remnant-first reservation for RecutDocket {docket_no}",
    )

    docket = RecutDocket.objects.create(
        tenant_id=recut.tenant_id,
        branch_id=recut.branch_id,
        created_by=user_id,
        docket_no=docket_no,
        recut_request=recut,
        cut_order=co,
        marker=marker,
        output_per_ply=per_ply,
        planned_plies=planned_plies,
        planned_length_m=planned_length_m,
        allocated_roll=chosen_roll,
        reserved_length_m=planned_length_m,
        due_date=due_date,
        status=RecutDocket.Status.PLANNED,
    )
    recut.status = RecutRequest.Status.PLANNED
    recut.save(update_fields=["status", "updated_at"])
    return docket


@transaction.atomic
def complete_recut_replacement(
    recut_docket: RecutDocket,
    *,
    recut_line: RecutLine,
    accepted_qty: int,
    accepted_sequence_ids: list[int] | None = None,
    route: ComponentRoute | None = None,
    user_id: UUID | None = None,
) -> ReplacementLink:
    """
    Generate an immutable replacement ComponentBundle tied to ReplacementLink (RC-U07..09).
    - Re-enters EMS (queue_bundle_for_embellishment at step 1) if embellishment is required (RC-U08).
    - Partial output closes only accepted positions (e.g., 18 of 20 closes 18 and leaves 2 open, RC-U07).
    """
    docket = RecutDocket.objects.select_for_update(of=("self",)).select_related("recut_request", "cut_order").get(pk=recut_docket.pk)
    line = RecutLine.objects.select_for_update(of=("self",)).select_related("original_component_bundle__garment_bundle").get(
        pk=recut_line.pk, recut_request=docket.recut_request
    )

    if accepted_qty <= 0 or accepted_qty > line.remaining_qty:
        raise RecutError(f"accepted_qty must be between 1 and remaining_qty ({line.remaining_qty}).")

    orig_cb = line.original_component_bundle
    if orig_cb is None:
        raise RecutError("RecutLine must reference an original_component_bundle to mint a replacement barcode.")

    seqs = sorted(int(s) for s in (accepted_sequence_ids or line.affected_sequence_ids[:accepted_qty]))
    seq_start = seqs[0] if seqs else orig_cb.sequence_start
    seq_end = seqs[-1] if seqs else min(orig_cb.sequence_end, seq_start + accepted_qty - 1)

    rep_idx = ReplacementLink.objects.filter(recut_line=line).count() + 1
    rep_code = f"CB-{docket.docket_no}-{line.component_code}-REP{rep_idx:02d}"

    needs_ems = bool(
        (route is not None and not route.is_direct_to_supermarket)
        or (route is None and orig_cb.requires_embellishment)
    )
    initial_loc = ComponentBundle.Location.EMB_READY if needs_ems else ComponentBundle.Location.SUPERMARKET

    rep_cb = ComponentBundle.objects.create(
        tenant_id=docket.tenant_id,
        branch_id=docket.branch_id,
        created_by=user_id,
        component_bundle_code=rep_code,
        garment_bundle=orig_cb.garment_bundle,
        component_code=line.component_code,
        component_name=orig_cb.component_name,
        quantity=accepted_qty,
        sequence_start=seq_start,
        sequence_end=seq_end,
        route_revision=orig_cb.route_revision,
        requires_embellishment=needs_ems,
        current_location=initial_loc,
        status=ComponentBundle.Status.ACTIVE,
        label_status=ComponentBundle.LabelStatus.ACTIVE,
    )

    BundleMovementLedger.objects.create(
        tenant_id=docket.tenant_id,
        branch_id=docket.branch_id,
        created_by=user_id,
        transaction_id=f"RECUT-REP-{rep_cb.id}",
        component_bundle=rep_cb,
        from_location=ComponentBundle.Location.CUTTING,
        to_location=initial_loc,
        qty=accepted_qty,
        source_doc_type="recut_docket",
        source_doc_id=docket.docket_no,
        actor_id=user_id,
    )

    if route is not None and not route.is_direct_to_supermarket:
        queue_bundle_for_embellishment(
            rep_cb,
            route=route,
            step_order=1,
            pending_qty=accepted_qty,
            user_id=user_id,
        )

    link = ReplacementLink.objects.create(
        tenant_id=docket.tenant_id,
        branch_id=docket.branch_id,
        created_by=user_id,
        recut_line=line,
        original_component_bundle=orig_cb,
        replacement_component_bundle=rep_cb,
        replaced_sequence_ids=seqs,
        accepted_qty=accepted_qty,
        reconciled_at=timezone.now() if not needs_ems else None,
    )

    line.accepted_replacement_qty += accepted_qty
    line.save(update_fields=["accepted_replacement_qty", "updated_at"])

    recut = docket.recut_request
    recut.qty_completed += accepted_qty
    all_lines_closed = all(l.remaining_qty == 0 for l in recut.lines.all())
    if needs_ems:
        recut.status = RecutRequest.Status.ROUTING_PENDING
    elif all_lines_closed:
        recut.status = RecutRequest.Status.CLOSED
        docket.status = RecutDocket.Status.COMPLETED
        docket.save(update_fields=["status", "updated_at"])
    else:
        recut.status = RecutRequest.Status.IN_PROGRESS
    recut.save(update_fields=["qty_completed", "status", "updated_at"])

    return link


@transaction.atomic
def cancel_recut_request(recut_request: RecutRequest, *, user_id: UUID | None = None) -> RecutRequest:
    """Cancel a RecutRequest and release any unused remnant/roll reservation (RC-U09)."""
    recut = RecutRequest.objects.select_for_update().get(pk=recut_request.pk)
    if recut.status == RecutRequest.Status.CLOSED:
        raise RecutError("Cannot cancel an already CLOSED RecutRequest.")

    for docket in recut.dockets.select_for_update().filter(
        status__in=[RecutDocket.Status.PLANNED, RecutDocket.Status.MATERIAL_PENDING]
    ):
        if docket.allocated_roll_id and docket.reserved_length_m > Decimal("0"):
            roll = FabricRoll.objects.select_for_update().get(pk=docket.allocated_roll_id)
            qty = Decimal(docket.reserved_length_m)
            roll.used_length_m = max(roll.used_length_m - qty, Decimal("0.0000")).quantize(Decimal("0.0001"))
            roll.recalculate_available()
            if roll.available_length_m > Decimal("0") and roll.status == FabricRoll.Status.RESERVED:
                roll.status = FabricRoll.Status.AVAILABLE
            roll.version += 1
            roll.updated_by = user_id
            roll.save(
                update_fields=["used_length_m", "available_length_m", "status", "version", "updated_by", "updated_at"]
            )
            RollLedger.objects.create(
                tenant_id=recut.tenant_id,
                branch_id=recut.branch_id,
                created_by=user_id,
                roll=roll,
                entry_type=RollLedger.EntryType.RESET,
                delta_length_m=qty,
                planned_qty_m=-qty,
                balance_after_m=roll.available_length_m,
                reference_no=docket.docket_no,
                notes=f"Released reservation on cancelled RecutDocket {docket.docket_no}",
            )
        docket.status = RecutDocket.Status.CANCELLED
        docket.save(update_fields=["status", "updated_at"])

    recut.status = RecutRequest.Status.CANCELLED
    recut.updated_by = user_id
    recut.save(update_fields=["status", "updated_by", "updated_at"])
    return recut
