from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import (
    CutDocket,
    CutDocketSegment,
    CuttingTable,
    PlantHoliday,
)
from apps.order_book.models import OrderBookEntry


@transaction.atomic
def auto_plan_dockets(
    *,
    tenant_id: UUID,
    branch_id: UUID | None = None,
    default_ems_lead_days: int = 2,
    start_from: date | None = None,
    user_id: UUID | None = None,
) -> dict[str, Any]:
    """
    Backward-priority Cutting Capacity Auto-Plan (FR-07, FR-08, U05).
    - Preserves all LOCKED dockets and their segments untouched.
    - Excludes inactive or `maintenance_blocked=True` cutting tables and PlantHoliday dates.
    - Orders UNPLANNED dockets by earliest target cut finish (sewing_input_date - lead_days).
    - Allocates CutDocketSegments with spread (60%), inspect (10%), and cut (30%) minute splits
      without overlapping locked segments; flags conflicts if capacity is exhausted.
    """
    tables_qs = CuttingTable.objects.filter(
        tenant_id=tenant_id, is_active=True, maintenance_blocked=False
    ).order_by("sort_order", "name")
    if branch_id:
        tables_qs = tables_qs.filter(branch_id=branch_id)
    tables = list(tables_qs)

    if not tables:
        return {
            "scheduled_dockets": [],
            "locked_preserved_count": CutDocket.objects.filter(
                tenant_id=tenant_id, status=CutDocket.Status.LOCKED
            ).count(),
            "conflicts": [{"reason": "No active, non-maintenance cutting tables available."}],
        }

    holidays = set(
        PlantHoliday.objects.filter(tenant_id=tenant_id).values_list("date", flat=True)
    )

    # Track already-occupied minutes on (table_id, date) from LOCKED dockets ONLY
    occupied: dict[tuple[UUID, date], Decimal] = defaultdict(lambda: Decimal("0.00"))
    locked_dockets = list(
        CutDocket.objects.filter(tenant_id=tenant_id, status=CutDocket.Status.LOCKED)
        .prefetch_related("segments")
    )
    for ld in locked_dockets:
        if not ld.cutting_table_id:
            continue
        for seg in ld.segments.all():
            occupied[(ld.cutting_table_id, seg.date)] += Decimal(seg.minutes)

    # Map order_book_id -> sewing_input_date for backward priority
    ob_dates = {
        ob_id: sw_date
        for ob_id, sw_date in OrderBookEntry.objects.filter(
            tenant_id=tenant_id, sewing_input_date__isnull=False
        ).values_list("id", "sewing_input_date")
    }

    unplanned = list(
        CutDocket.objects.select_for_update(of=("self",))
        .select_related("cut_order")
        .filter(tenant_id=tenant_id, status=CutDocket.Status.UNPLANNED)
    )

    today = start_from or date.today()

    def _target_finish(docket: CutDocket) -> date:
        if docket.cut_order_id:
            sw = ob_dates.get(docket.cut_order.order_book_id)
            if sw:
                return sw - timedelta(days=default_ems_lead_days)
            if docket.cut_order.due_date:
                return docket.cut_order.due_date - timedelta(days=default_ems_lead_days)
        return today + timedelta(days=7)

    unplanned.sort(key=lambda d: (_target_finish(d), d.docket_no))

    scheduled: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    for docket in unplanned:
        needed_mins = docket.total_minutes if docket.total_minutes > Decimal("0") else Decimal("60.00")
        target_dt = _target_finish(docket)
        candidate_day = max(today, target_dt)
        placed = False

        # Search up to 14 working days forward from candidate_day for an available table slot
        for offset in range(14):
            day = candidate_day + timedelta(days=offset)
            if day in holidays or day.weekday() == 6:
                continue
            for tbl in tables:
                cap = tbl.minutes_per_day
                used = occupied[(tbl.id, day)]
                if used + needed_mins <= cap:
                    # Clear any stale non-locked segments and place cleanly
                    docket.segments.all().delete()
                    spread_m = (needed_mins * Decimal("0.60")).quantize(Decimal("0.01"))
                    inspect_m = (needed_mins * Decimal("0.10")).quantize(Decimal("0.01"))
                    cut_m = (needed_mins - spread_m - inspect_m).quantize(Decimal("0.01"))

                    CutDocketSegment.objects.create(
                        tenant_id=tenant_id,
                        branch_id=docket.branch_id,
                        created_by=user_id,
                        docket=docket,
                        date=day,
                        qty=Decimal(docket.qty),
                        minutes=needed_mins,
                        spread_minutes=spread_m,
                        inspect_minutes=inspect_m,
                        cut_minutes=cut_m,
                        start_minute=used,
                        day_sequence=1,
                    )
                    docket.cutting_table = tbl
                    docket.planned_date = day
                    docket.start_minute = used
                    docket.status = CutDocket.Status.PLANNED
                    docket.updated_by = user_id
                    docket.save(
                        update_fields=["cutting_table", "planned_date", "start_minute", "status", "updated_by", "updated_at"]
                    )
                    occupied[(tbl.id, day)] = used + needed_mins
                    scheduled.append(
                        {
                            "docket_id": str(docket.id),
                            "docket_no": docket.docket_no,
                            "table_name": tbl.name,
                            "planned_date": day.isoformat(),
                            "start_minute": str(used),
                            "minutes": str(needed_mins),
                            "spread_minutes": str(spread_m),
                            "inspect_minutes": str(inspect_m),
                            "cut_minutes": str(cut_m),
                        }
                    )
                    placed = True
                    break
            if placed:
                break

        if not placed:
            conflicts.append(
                {
                    "docket_id": str(docket.id),
                    "docket_no": docket.docket_no,
                    "needed_minutes": str(needed_mins),
                    "reason": "No table slot with sufficient remaining shift capacity within 14-day window.",
                }
            )

    return {
        "scheduled_dockets": scheduled,
        "locked_preserved_count": len(locked_dockets),
        "conflicts": conflicts,
    }
