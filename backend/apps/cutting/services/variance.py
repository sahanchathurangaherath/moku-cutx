from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import (
    CutOrder,
    FabricRoll,
    LayExecution,
    LaySheet,
    ReoptimizationRun,
    RollLedger,
    VarianceRecord,
)
from apps.cutting.services.sequencing_engine import (
    generate_for_cut_order,
    release_planned_reservation,
    simulate_cut_order,
)


@transaction.atomic
def apply_variance(execution: LayExecution, *, user_id: UUID | None = None) -> list[VarianceRecord]:
    """
    Derive actual roll lengths from actual_ply_count * marker_length + leftover,
    persist VarianceRecords, update roll real/used/unusable/available lengths,
    mark the executed LaySheet COMPLETED, flag subsequent active lays OUT_OF_DATE,
    and append ACTUAL ledger entries.
    """
    sheet = execution.lay_sheet
    cut = sheet.cut
    actual_ply = Decimal(execution.actual_ply_count)
    leftover = Decimal(execution.leftover_balance_length_m)
    marker_length = Decimal(cut.marker_length_m)
    derived_total = (actual_ply * marker_length + leftover).quantize(Decimal("0.0001"))

    lines = list(sheet.lines.select_related("roll").order_by("sequence_no"))
    planned_total = sum((Decimal(line.qty_m) for line in lines), Decimal("0.0000"))

    roll_ids = sorted({line.roll_id for line in lines})
    locked_rolls = {
        r.id: r
        for r in FabricRoll.objects.select_for_update().filter(id__in=roll_ids).order_by("id")
    }

    records: list[VarianceRecord] = []
    for line in lines:
        share = (
            ((Decimal(line.qty_m) / planned_total) * derived_total).quantize(Decimal("0.0001"))
            if planned_total > Decimal("0")
            else Decimal("0.0000")
        )
        roll = locked_rolls[line.roll_id]
        tag = Decimal(roll.tag_length_m)
        variance = (share - tag).quantize(Decimal("0.0001"))
        pct = ((variance / tag) * Decimal("100")).quantize(Decimal("0.01")) if tag > Decimal("0") else Decimal("0.00")

        rec = VarianceRecord.objects.create(
            tenant_id=sheet.tenant_id,
            branch_id=sheet.branch_id,
            created_by=user_id,
            roll=roll,
            lay_sheet=sheet,
            tag_length_m=tag,
            derived_actual_length_m=share,
            variance_m=variance,
            variance_percent=pct,
        )
        records.append(rec)

        roll.real_length_m = share
        roll.used_length_m = share
        roll.unusable_length_m = Decimal("0.0000")
        roll.recalculate_available()
        roll.version += 1
        roll.updated_by = user_id
        roll.save(
            update_fields=[
                "real_length_m",
                "used_length_m",
                "unusable_length_m",
                "available_length_m",
                "version",
                "updated_by",
                "updated_at",
            ]
        )

        RollLedger.objects.create(
            tenant_id=sheet.tenant_id,
            branch_id=sheet.branch_id,
            created_by=user_id,
            roll=roll,
            entry_type=RollLedger.EntryType.ACTUAL,
            delta_length_m=variance,
            planned_qty_m=Decimal(line.qty_m),
            actual_qty_m=share,
            variance_m=variance,
            balance_after_m=roll.available_length_m,
            reference_no=f"{sheet.cut_order.cut_order_no}-C{sheet.cut_no}-V{sheet.version_no}",
            notes=f"Actual capture: {execution.actual_ply_count} plies, leftover {leftover}m",
        )

    # Mark executed sheet COMPLETED and flag downstream active lays OUT_OF_DATE
    sheet.status = LaySheet.Status.COMPLETED
    sheet.save(update_fields=["status", "updated_at"])

    LaySheet.objects.filter(
        cut_order=sheet.cut_order,
        is_active_version=True,
        cut_no__gt=sheet.cut_no,
        status__in=[LaySheet.Status.PLANNED, LaySheet.Status.APPROVED],
    ).update(status=LaySheet.Status.OUT_OF_DATE)

    return records


def _snapshot_plan(cut_order: CutOrder) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = []
    sheets = LaySheet.objects.filter(cut_order=cut_order, is_active_version=True).prefetch_related("lines__roll")
    for sheet in sheets.order_by("cut_no"):
        data.append(
            {
                "lay_sheet_id": str(sheet.id),
                "cut_no": sheet.cut_no,
                "version_no": sheet.version_no,
                "status": sheet.status,
                "ply_count": sheet.cut.ply_count,
                "lines": [
                    {
                        "roll_id": str(line.roll_id),
                        "roll_code": line.roll.roll_code,
                        "ply_count": line.ply_count,
                        "qty_m": str(line.qty_m),
                        "locked": line.locked,
                    }
                    for line in sheet.lines.all()
                ],
            }
        )
    return data


def _diff_rolls_moved(before_snap: list[dict[str, Any]], after_snap: list[dict[str, Any]]) -> list[dict[str, Any]]:
    before_by_cut = {s["cut_no"]: [l["roll_code"] for l in s["lines"]] for s in before_snap}
    after_by_cut = {s["cut_no"]: [l["roll_code"] for l in s["lines"]] for s in after_snap}
    moved: list[dict[str, Any]] = []
    for cut_no in sorted(set(before_by_cut) | set(after_by_cut)):
        b = before_by_cut.get(cut_no, [])
        a = after_by_cut.get(cut_no, [])
        if b != a:
            moved.append({"cut_no": cut_no, "before_rolls": b, "after_rolls": a})
    return moved


@transaction.atomic
def prepare_reoptimization(
    cut_order: CutOrder,
    *,
    user_id: UUID | None = None,
    persist: bool = False,
) -> dict[str, Any] | ReoptimizationRun:
    """
    Preview or persist a DRAFT ReoptimizationRun for remaining PLANNED / OUT_OF_DATE lays.
    Draft persistence uses `apply_usage=False` so roll stock is only mutated upon approval.
    """
    reopt_statuses = {LaySheet.Status.PLANNED, LaySheet.Status.OUT_OF_DATE}
    active_sheets = list(
        LaySheet.objects.filter(cut_order=cut_order, is_active_version=True).prefetch_related("lines")
    )
    planned_cut_ids = [s.cut_id for s in active_sheets if s.status in reopt_statuses]
    locked_roll_ids = {
        line.roll_id
        for s in active_sheets
        for line in s.lines.all()
        if line.locked or s.status not in reopt_statuses
    }
    inherited_priority = next(
        (s.match_priority for s in active_sheets if s.match_priority),
        None,
    )

    before_snap = _snapshot_plan(cut_order)

    if not persist:
        sim = simulate_cut_order(
            cut_order,
            objective="min",
            priority=inherited_priority,
            locked_ids=locked_roll_ids,
            cut_ids=planned_cut_ids,
        )
        projected_unusable = sum((res.unusable_m for _, res in sim), Decimal("0.0000"))
        return {
            "cut_order_no": cut_order.cut_order_no,
            "planned_cuts_count": len(planned_cut_ids),
            "locked_roll_ids": [str(rid) for rid in sorted(locked_roll_ids)],
            "projected_unusable_m": str(projected_unusable.quantize(Decimal("0.0001"))),
            "before_snapshot": before_snap,
        }

    run = ReoptimizationRun.objects.create(
        tenant_id=cut_order.tenant_id,
        branch_id=cut_order.branch_id,
        created_by=user_id,
        cut_order=cut_order,
        status=ReoptimizationRun.Status.DRAFT,
        rolls_locked=[str(rid) for rid in sorted(locked_roll_ids)],
        before_snapshot=before_snap,
    )
    new_sheets = generate_for_cut_order(
        cut_order,
        user_id=user_id,
        priority=inherited_priority,
        locked_ids=locked_roll_ids,
        cut_ids=planned_cut_ids,
        reopt_run=run,
        apply_usage=False,
    )
    projected_unusable = sum(
        (Decimal(line.unusable_qty_m) for s in new_sheets for line in s.lines.all()),
        Decimal("0.0000"),
    )
    after_snap = _snapshot_plan(cut_order)
    run.after_snapshot = after_snap
    run.rolls_moved = _diff_rolls_moved(before_snap, after_snap)
    run.projected_unusable_m = projected_unusable.quantize(Decimal("0.0001"))
    run.save(update_fields=["after_snapshot", "rolls_moved", "projected_unusable_m", "updated_at"])
    return run


@transaction.atomic
def approve_reoptimization(run: ReoptimizationRun, *, user_id: UUID | None = None) -> ReoptimizationRun:
    """
    Approve a DRAFT ReoptimizationRun: atomically release previous planned reservations
    for the replaced cuts and apply roll usage + SEQUENCE ledger entries for the draft sheets.
    """
    draft_sheets = list(
        LaySheet.objects.filter(reoptimization_run=run, is_active_version=True)
        .select_related("cut_order", "cut")
        .prefetch_related("lines")
    )
    replaced_cut_ids = [s.cut_id for s in draft_sheets]

    # Release reservations from the superseded previous versions (marked VOID when draft was created)
    prev_sheets = list(
        LaySheet.objects.filter(
            cut_id__in=replaced_cut_ids,
            superseded_by__in=draft_sheets,
        ).prefetch_related("lines")
    )
    prev_roll_totals: dict[UUID, dict[str, Decimal]] = {}
    for ps in prev_sheets:
        for line in ps.lines.all():
            bucket = prev_roll_totals.setdefault(
                line.roll_id, {"used": Decimal("0.0000"), "unusable": Decimal("0.0000")}
            )
            bucket["used"] += Decimal(line.qty_m)
            bucket["unusable"] += Decimal(line.unusable_qty_m)

    all_roll_ids = sorted(
        set(prev_roll_totals.keys())
        | {line.roll_id for s in draft_sheets for line in s.lines.all()}
    )
    locked_rolls = {
        r.id: r
        for r in FabricRoll.objects.select_for_update().filter(id__in=all_roll_ids).order_by("id")
    }

    # 1. Release previous reservations
    for rid, amounts in prev_roll_totals.items():
        roll = locked_rolls[rid]
        roll.used_length_m = max(roll.used_length_m - amounts["used"], Decimal("0.0000")).quantize(Decimal("0.0001"))
        roll.unusable_length_m = max(
            roll.unusable_length_m - amounts["unusable"], Decimal("0.0000")
        ).quantize(Decimal("0.0001"))
        roll.recalculate_available()
        if roll.status in (FabricRoll.Status.RESERVED, FabricRoll.Status.DEPLETED) and roll.available_length_m > Decimal("0"):
            roll.status = FabricRoll.Status.AVAILABLE
        roll.version += 1
        roll.updated_by = user_id
        roll.save(
            update_fields=[
                "used_length_m",
                "unusable_length_m",
                "available_length_m",
                "status",
                "version",
                "updated_by",
                "updated_at",
            ]
        )
        RollLedger.objects.create(
            tenant_id=run.tenant_id,
            branch_id=run.branch_id,
            created_by=user_id,
            roll=roll,
            entry_type=RollLedger.EntryType.RESET,
            delta_length_m=amounts["used"] + amounts["unusable"],
            planned_qty_m=-amounts["used"],
            actual_qty_m=Decimal("0.0000"),
            balance_after_m=roll.available_length_m,
            reference_no=run.cut_order.cut_order_no,
            notes=f"Re-optimization {run.id} approved: released superseded reservation",
        )

    # 2. Apply draft sheet reservations
    for sheet in draft_sheets:
        for line in sheet.lines.all():
            roll = locked_rolls[line.roll_id]
            roll.used_length_m = (roll.used_length_m + Decimal(line.qty_m)).quantize(Decimal("0.0001"))
            roll.unusable_length_m = (roll.unusable_length_m + Decimal(line.unusable_qty_m)).quantize(Decimal("0.0001"))
            roll.recalculate_available()
            roll.status = (
                FabricRoll.Status.RESERVED
                if roll.available_length_m == Decimal("0.0000")
                else FabricRoll.Status.AVAILABLE
            )
            roll.version += 1
            roll.updated_by = user_id
            roll.save(
                update_fields=[
                    "used_length_m",
                    "unusable_length_m",
                    "available_length_m",
                    "status",
                    "version",
                    "updated_by",
                    "updated_at",
                ]
            )
            RollLedger.objects.create(
                tenant_id=run.tenant_id,
                branch_id=run.branch_id,
                created_by=user_id,
                roll=roll,
                entry_type=RollLedger.EntryType.SEQUENCE,
                delta_length_m=-(Decimal(line.qty_m) + Decimal(line.unusable_qty_m)),
                planned_qty_m=Decimal(line.qty_m),
                actual_qty_m=Decimal("0.0000"),
                balance_after_m=roll.available_length_m,
                reference_no=f"{sheet.cut_order.cut_order_no}-C{sheet.cut_no}-V{sheet.version_no}",
                notes=f"Re-optimization {run.id} approved onto LaySheet v{sheet.version_no}",
            )

    run.status = ReoptimizationRun.Status.APPROVED
    run.approved_by = user_id
    run.updated_by = user_id
    run.save(update_fields=["status", "approved_by", "updated_by", "updated_at"])
    return run


@transaction.atomic
def discard_reoptimization(run: ReoptimizationRun, *, user_id: UUID | None = None) -> ReoptimizationRun:
    """
    Void draft sheets created by `run` and restore previous active versions.
    Because DRAFT re-opt sheets did not mutate roll stock (`apply_usage=False`),
    restoring previous sheets keeps FabricRoll balances 100% consistent.
    """
    for sheet in LaySheet.objects.filter(reoptimization_run=run):
        previous = (
            LaySheet.objects.filter(cut=sheet.cut, version_no=sheet.version_no - 1)
            .exclude(id=sheet.id)
            .first()
        )
        sheet.is_active_version = False
        sheet.status = LaySheet.Status.VOID
        sheet.save(update_fields=["is_active_version", "status", "updated_at"])
        if previous:
            previous.is_active_version = True
            previous.superseded_by = None
            if previous.status == LaySheet.Status.VOID:
                previous.status = LaySheet.Status.PLANNED
            previous.save(update_fields=["is_active_version", "superseded_by", "status", "updated_at"])

    run.status = ReoptimizationRun.Status.DISCARDED
    run.updated_by = user_id
    run.save(update_fields=["status", "updated_by", "updated_at"])
    return run
