from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Sum

from apps.cutting.events import emit_cms_event
from apps.cutting.models import CutOrder, FabricRoll, RollLedger


class ExcessReturnError(ValueError):
    """Raised when an end-bit return exceeds the total issued length for a roll/reference."""


@transaction.atomic
def return_end_bit(
    *,
    roll_id: UUID,
    return_length_m: Decimal,
    reference_no: str,
    tenant_id: UUID,
    branch_id: UUID,
    user_id: UUID | None = None,
    notes: str = "",
) -> FabricRoll:
    """
    Return a usable fabric end-bit back to stock.
    Blueprint Edge Case #15: returning an end-bit must NEVER create more stock than was issued.
    """
    roll = FabricRoll.objects.select_for_update().get(id=roll_id)
    return_qty = Decimal(str(return_length_m)).quantize(Decimal("0.0001"))

    issued_total = abs(
        RollLedger.objects.filter(
            roll=roll,
            entry_type__in=[RollLedger.EntryType.ISSUE, RollLedger.EntryType.SEQUENCE],
        ).aggregate(total=Sum("delta_length_m"))["total"]
        or Decimal("0.0000")
    )
    already_returned = (
        RollLedger.objects.filter(roll=roll, entry_type=RollLedger.EntryType.RETURN_END_BIT).aggregate(
            total=Sum("delta_length_m")
        )["total"]
        or Decimal("0.0000")
    )

    if already_returned + return_qty > issued_total:
        raise ExcessReturnError(
            f"Cannot return {return_qty}m: total returned ({already_returned + return_qty}m) "
            f"would exceed issued length ({issued_total}m)."
        )

    roll.used_length_m = max(roll.used_length_m - return_qty, Decimal("0.0000")).quantize(Decimal("0.0001"))
    roll.available_length_m = (roll.available_length_m + return_qty).quantize(Decimal("0.0001"))
    roll.status = FabricRoll.Status.AVAILABLE
    roll.version += 1
    roll.updated_by = user_id
    roll.save(
        update_fields=[
            "used_length_m",
            "available_length_m",
            "status",
            "version",
            "updated_by",
            "updated_at",
        ]
    )

    RollLedger.objects.create(
        tenant_id=tenant_id,
        branch_id=branch_id,
        created_by=user_id,
        roll=roll,
        entry_type=RollLedger.EntryType.RETURN_END_BIT,
        delta_length_m=return_qty,
        actual_qty_m=-return_qty,
        balance_after_m=roll.available_length_m,
        reference_no=reference_no,
        notes=notes or f"End-bit return for {reference_no}",
    )
    return roll


@transaction.atomic
def record_scrap(
    *,
    roll_id: UUID,
    scrap_length_m: Decimal,
    reference_no: str,
    reason: str,
    tenant_id: UUID,
    branch_id: UUID,
    user_id: UUID | None = None,
) -> FabricRoll:
    """Classify damaged/unusable fabric loss with supervisor reason and immutable ledger row."""
    roll = FabricRoll.objects.select_for_update().get(id=roll_id)
    scrap_qty = Decimal(str(scrap_length_m)).quantize(Decimal("0.0001"))

    if scrap_qty > roll.available_length_m:
        raise ValueError(f"Scrap length ({scrap_qty}m) exceeds available balance ({roll.available_length_m}m).")

    roll.unusable_length_m = (roll.unusable_length_m + scrap_qty).quantize(Decimal("0.0001"))
    roll.available_length_m = (roll.available_length_m - scrap_qty).quantize(Decimal("0.0001"))
    if roll.available_length_m == Decimal("0.0000"):
        roll.status = FabricRoll.Status.DEPLETED
    roll.version += 1
    roll.updated_by = user_id
    roll.save(
        update_fields=[
            "unusable_length_m",
            "available_length_m",
            "status",
            "version",
            "updated_by",
            "updated_at",
        ]
    )

    RollLedger.objects.create(
        tenant_id=tenant_id,
        branch_id=branch_id,
        created_by=user_id,
        roll=roll,
        entry_type=RollLedger.EntryType.SCRAP,
        delta_length_m=-scrap_qty,
        balance_after_m=roll.available_length_m,
        reference_no=reference_no,
        notes=reason or "Scrap/damage write-off",
    )
    return roll


@transaction.atomic
def reconcile_cut_order(
    cut_order: CutOrder,
    *,
    tolerance_m: Decimal = Decimal("1.0000"),
    close_order: bool = False,
    user_id: UUID | None = None,
    correlation_id: str = "",
) -> dict[str, Any]:
    """
    Blueprint Flowchart 05 Step 9-10:
    Roll-level reconciliation verifying `issued = consumed + returned + loss`.
    Emits `cms.reconciliation.variance.v1` when variance exceeds `tolerance_m`.
    """
    entries = RollLedger.objects.filter(
        tenant_id=cut_order.tenant_id,
        reference_no__startswith=cut_order.cut_order_no,
    )

    issued = abs(
        entries.filter(entry_type__in=[RollLedger.EntryType.ISSUE, RollLedger.EntryType.SEQUENCE]).aggregate(
            total=Sum("delta_length_m")
        )["total"]
        or Decimal("0.0000")
    )
    returned = (
        entries.filter(entry_type=RollLedger.EntryType.RETURN_END_BIT).aggregate(total=Sum("delta_length_m"))["total"]
        or Decimal("0.0000")
    )
    scrap_loss = abs(
        entries.filter(entry_type=RollLedger.EntryType.SCRAP).aggregate(total=Sum("delta_length_m"))["total"]
        or Decimal("0.0000")
    )
    actual_consumed = (
        entries.filter(entry_type=RollLedger.EntryType.ACTUAL).aggregate(total=Sum("actual_qty_m"))["total"]
        or Decimal("0.0000")
    )

    # If no floor ACTUAL capture exists yet, consumed defaults to net issued minus returns/scrap
    if actual_consumed == Decimal("0.0000") and issued > Decimal("0.0000"):
        consumed = max(issued - returned - scrap_loss, Decimal("0.0000"))
    else:
        consumed = actual_consumed

    accounted = (consumed + returned + scrap_loss).quantize(Decimal("0.0001"))
    variance = (issued - accounted).quantize(Decimal("0.0001"))
    within_tolerance = abs(variance) <= Decimal(str(tolerance_m))

    if not within_tolerance:
        emit_cms_event(
            event_type="cms.reconciliation.variance.v1",
            tenant_id=str(cut_order.tenant_id),
            branch_id=str(cut_order.branch_id),
            correlation_id=correlation_id,
            payload={
                "cut_order_no": cut_order.cut_order_no,
                "sales_order_no": cut_order.sales_order_no,
                "issued_m": str(issued),
                "consumed_m": str(consumed),
                "returned_m": str(returned),
                "loss_m": str(scrap_loss),
                "variance_m": str(variance),
            },
        )

    if close_order and within_tolerance:
        cut_order.reconciled = True
        cut_order.status = CutOrder.Status.CLOSED
        cut_order.updated_by = user_id
        cut_order.save(update_fields=["reconciled", "status", "updated_by", "updated_at"])

    return {
        "cut_order_no": cut_order.cut_order_no,
        "issued_m": str(issued.quantize(Decimal("0.0001"))),
        "consumed_m": str(consumed.quantize(Decimal("0.0001"))),
        "returned_m": str(returned.quantize(Decimal("0.0001"))),
        "loss_m": str(scrap_loss.quantize(Decimal("0.0001"))),
        "variance_m": str(variance),
        "within_tolerance": within_tolerance,
        "closed": cut_order.reconciled,
    }
