from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import (
    ComponentBundle,
    CutOrder,
    SewingIssue,
    SewingIssueLine,
    SupermarketMovementLedger,
    SupermarketStock,
)


class SupermarketError(ValueError):
    """Domain error for Cutting Supermarket matching and atomic sewing issue (FR-18, FR-19)."""


@transaction.atomic
def receive_into_supermarket(
    component_bundle: ComponentBundle,
    *,
    bin_location: str = "SM-A1",
    movement_type: str = SupermarketMovementLedger.MovementType.RECEIPT_DIRECT,
    sequence_ids: list[int] | None = None,
    reference_no: str = "",
    user_id: UUID | None = None,
) -> SupermarketStock:
    """
    Credit an accepted ComponentBundle into Cutting Supermarket with exact garment sequence IDs.
    """
    cb = ComponentBundle.objects.select_for_update().select_related("garment_bundle__cut_order").get(
        pk=component_bundle.pk
    )
    if cb.label_status != ComponentBundle.LabelStatus.ACTIVE:
        raise SupermarketError(f"ComponentBundle '{cb.component_bundle_code}' is RETIRED and cannot be received.")

    gb = cb.garment_bundle
    seqs = sorted(
        set(int(s) for s in sequence_ids)
        if sequence_ids is not None
        else range(cb.sequence_start, cb.sequence_end + 1)
    )
    if not seqs:
        raise SupermarketError("At least one garment sequence ID is required for supermarket receipt.")

    stock, created = SupermarketStock.objects.select_for_update().get_or_create(
        component_bundle=cb,
        defaults={
            "tenant_id": cb.tenant_id,
            "branch_id": cb.branch_id,
            "created_by": user_id,
            "cut_order": gb.cut_order,
            "component_code": cb.component_code,
            "size_code": gb.size_code,
            "shade_group": gb.shade_group,
            "bin_location": bin_location,
            "available_sequence_ids": seqs,
            "status": SupermarketStock.Status.AVAILABLE,
        },
    )
    if not created:
        merged = sorted(set(stock.available_sequence_ids or []) | set(seqs))
        stock.available_sequence_ids = merged
        stock.bin_location = bin_location or stock.bin_location
        stock.status = SupermarketStock.Status.AVAILABLE
        stock.updated_by = user_id
        stock.save(update_fields=["available_sequence_ids", "bin_location", "status", "updated_by", "updated_at"])

    if cb.current_location != ComponentBundle.Location.SUPERMARKET:
        cb.current_location = ComponentBundle.Location.SUPERMARKET
        cb.updated_by = user_id
        cb.save(update_fields=["current_location", "updated_by", "updated_at"])

    SupermarketMovementLedger.objects.create(
        tenant_id=cb.tenant_id,
        branch_id=cb.branch_id,
        created_by=user_id,
        supermarket_stock=stock,
        movement_type=movement_type,
        qty=len(seqs),
        sequence_ids=seqs,
        reference_no=reference_no or cb.component_bundle_code,
        actor_id=user_id,
    )
    return stock


def _required_components_for(cut_order: CutOrder) -> list[str]:
    if cut_order.marker_id:
        comps = list(cut_order.marker.components.order_by("component_code").values_list("component_code", flat=True))
        if comps:
            return comps
    # Fallback to distinct component codes present in supermarket stocks for this cut order
    return sorted(
        SupermarketStock.objects.filter(cut_order=cut_order).values_list("component_code", flat=True).distinct()
    )


def compute_supermarket_readiness(cut_order: CutOrder) -> dict[str, Any]:
    """
    Exact garment-sequence intersection readiness engine (BR-17, BR-18, U12).
    For each (size_code, shade_group), intersects `available_sequence_ids` across ALL required
    components from MarkerComponent so non-overlapping positions never inflate ready sets.
    """
    required_components = _required_components_for(cut_order)
    stocks = list(SupermarketStock.objects.filter(cut_order=cut_order))

    # Group available sequence sets by (size_code, shade_group) -> component_code -> set[int]
    grouped: dict[tuple[str, str], dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    component_totals: dict[str, int] = defaultdict(int)
    for st in stocks:
        avail = set(int(s) for s in (st.available_sequence_ids or []))
        grouped[(st.size_code, st.shade_group)][st.component_code].update(avail)
        component_totals[st.component_code] += len(avail)

    groups_report: list[dict[str, Any]] = []
    total_complete_sets = 0

    for (size_code, shade_group), comp_map in sorted(grouped.items()):
        if not required_components:
            matched_seqs: list[int] = []
        else:
            sets_per_comp = [comp_map.get(c, set()) for c in required_components]
            intersection = set.intersection(*sets_per_comp) if sets_per_comp else set()
            matched_seqs = sorted(intersection)

        ready_count = len(matched_seqs)
        total_complete_sets += ready_count
        groups_report.append(
            {
                "size_code": size_code,
                "shade_group": shade_group,
                "complete_sets_ready": ready_count,
                "matched_sequence_count": ready_count,
                "component_available_counts": {c: len(comp_map.get(c, set())) for c in required_components},
            }
        )

    return {
        "cut_order_id": str(cut_order.id),
        "cut_order_no": cut_order.cut_order_no,
        "sales_order_no": cut_order.sales_order_no,
        "planned_qty": cut_order.planned_qty,
        "required_components": required_components,
        "total_complete_sets_ready": total_complete_sets,
        "component_totals": {c: component_totals.get(c, 0) for c in required_components},
        "groups": groups_report,
    }


@transaction.atomic
def issue_complete_sets_to_sewing(
    cut_order: CutOrder,
    *,
    sewing_line_code: str,
    size_code: str,
    shade_group: str = "A",
    sets_qty: int | None = None,
    sequence_ids: list[int] | None = None,
    sewing_plan_date: date | None = None,
    user_id: UUID | None = None,
) -> SewingIssue:
    """
    Atomically issue matched complete garment sets to a Sewing Line (FR-19, BR-19, BR-20, U13).
    Locks SupermarketStock rows (`select_for_update`), verifies every required component has
    the exact same garment sequences available, blocks duplicate issue / negative stock,
    and appends immutable SupermarketMovementLedger entries.
    """
    if not (sewing_line_code or "").strip():
        raise SupermarketError("sewing_line_code is required.")

    required_components = _required_components_for(cut_order)
    if not required_components:
        raise SupermarketError("No required MarkerComponent BOM entries found for this CutOrder.")

    locked_stocks = list(
        SupermarketStock.objects.select_for_update()
        .filter(
            tenant_id=cut_order.tenant_id,
            cut_order=cut_order,
            size_code=size_code,
            shade_group=shade_group,
            component_code__in=required_components,
        )
        .order_by("id")
    )

    comp_to_stocks: dict[str, list[SupermarketStock]] = defaultdict(list)
    comp_avail_seqs: dict[str, set[int]] = defaultdict(set)
    for st in locked_stocks:
        comp_to_stocks[st.component_code].append(st)
        comp_avail_seqs[st.component_code].update(int(s) for s in (st.available_sequence_ids or []))

    matched_set = set.intersection(*(comp_avail_seqs.get(c, set()) for c in required_components))
    matched_sorted = sorted(matched_set)

    if sequence_ids is not None:
        requested_seqs = sorted(set(int(s) for s in sequence_ids))
        if not requested_seqs:
            raise SupermarketError("sequence_ids cannot be empty.")
        missing = set(requested_seqs) - matched_set
        if missing:
            raise SupermarketError(
                f"Cannot issue to sewing: {len(missing)} requested garment positions are missing or already issued (BR-19, BR-20)."
            )
        chosen_seqs = requested_seqs
    else:
        qty = int(sets_qty or 0)
        if qty <= 0:
            raise SupermarketError("sets_qty must be a positive integer.")
        if qty > len(matched_sorted):
            raise SupermarketError(
                f"Insufficient complete matched sets: requested {qty}, available {len(matched_sorted)} (BR-19, BR-20)."
            )
        chosen_seqs = matched_sorted[:qty]

    chosen_set = set(chosen_seqs)
    seq_no = SewingIssue.objects.filter(tenant_id=cut_order.tenant_id).count() + 1
    issue_no = f"SI-{seq_no:04d}"

    issue = SewingIssue.objects.create(
        tenant_id=cut_order.tenant_id,
        branch_id=cut_order.branch_id,
        created_by=user_id,
        issue_no=issue_no,
        cut_order=cut_order,
        sewing_line_code=sewing_line_code.strip(),
        sewing_plan_date=sewing_plan_date,
        size_code=size_code,
        shade_group=shade_group,
        complete_sets_qty=len(chosen_seqs),
        issued_sequence_ids=chosen_seqs,
        status=SewingIssue.Status.ISSUED,
    )

    for comp_code in required_components:
        remaining_for_comp = set(chosen_set)
        for st in comp_to_stocks[comp_code]:
            if not remaining_for_comp:
                break
            avail_set = set(int(s) for s in (st.available_sequence_ids or []))
            take = sorted(avail_set & remaining_for_comp)
            if not take:
                continue
            take_set = set(take)
            st.available_sequence_ids = sorted(avail_set - take_set)
            st.issued_sequence_ids = sorted(set(int(s) for s in (st.issued_sequence_ids or [])) | take_set)
            if not st.available_sequence_ids:
                st.status = SupermarketStock.Status.ISSUED
            st.updated_by = user_id
            st.save(update_fields=["available_sequence_ids", "issued_sequence_ids", "status", "updated_by", "updated_at"])

            SewingIssueLine.objects.create(
                tenant_id=cut_order.tenant_id,
                branch_id=cut_order.branch_id,
                created_by=user_id,
                sewing_issue=issue,
                supermarket_stock=st,
                component_bundle=st.component_bundle,
                component_code=comp_code,
                issued_qty=len(take),
                sequence_ids=take,
            )
            SupermarketMovementLedger.objects.create(
                tenant_id=cut_order.tenant_id,
                branch_id=cut_order.branch_id,
                created_by=user_id,
                supermarket_stock=st,
                movement_type=SupermarketMovementLedger.MovementType.ISSUE_SEWING,
                qty=-len(take),
                sequence_ids=take,
                reference_no=issue_no,
                actor_id=user_id,
                notes=f"Issued to sewing line {sewing_line_code}",
            )
            remaining_for_comp -= take_set

    return issue


@transaction.atomic
def return_from_sewing(
    sewing_issue: SewingIssue,
    *,
    sequence_ids: list[int],
    condition_ok: bool = True,
    user_id: UUID | None = None,
) -> SewingIssue:
    """Linked return from sewing line with condition check (BR-20)."""
    issue = SewingIssue.objects.select_for_update().get(pk=sewing_issue.pk)
    ret_set = set(int(s) for s in sequence_ids)
    issued_set = set(int(s) for s in (issue.issued_sequence_ids or []))
    if not ret_set or not ret_set.issubset(issued_set):
        raise SupermarketError("Returned sequence_ids must be a non-empty subset of issued_sequence_ids.")

    for line in issue.lines.select_related("supermarket_stock").all():
        overlap = sorted(set(int(s) for s in (line.sequence_ids or [])) & ret_set)
        if not overlap:
            continue
        overlap_set = set(overlap)
        st = SupermarketStock.objects.select_for_update().get(pk=line.supermarket_stock_id)
        st.issued_sequence_ids = sorted(set(int(s) for s in (st.issued_sequence_ids or [])) - overlap_set)
        if condition_ok:
            st.available_sequence_ids = sorted(set(int(s) for s in (st.available_sequence_ids or [])) | overlap_set)
            st.status = SupermarketStock.Status.AVAILABLE
        else:
            st.held_sequence_ids = sorted(set(int(s) for s in (st.held_sequence_ids or [])) | overlap_set)
        st.updated_by = user_id
        st.save(
            update_fields=[
                "available_sequence_ids",
                "issued_sequence_ids",
                "held_sequence_ids",
                "status",
                "updated_by",
                "updated_at",
            ]
        )
        SupermarketMovementLedger.objects.create(
            tenant_id=issue.tenant_id,
            branch_id=issue.branch_id,
            created_by=user_id,
            supermarket_stock=st,
            movement_type=SupermarketMovementLedger.MovementType.RETURN_FROM_SEWING,
            qty=len(overlap),
            sequence_ids=overlap,
            reference_no=issue.issue_no,
            actor_id=user_id,
            notes="Returned OK" if condition_ok else "Returned damaged -> HELD",
        )

    issue.status = SewingIssue.Status.PARTIALLY_RETURNED
    issue.save(update_fields=["status", "updated_at"])
    return issue
