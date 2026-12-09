from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db.models import Sum
from django.utils import timezone

from apps.cutting.models import (
    CutBatch,
    CutBundle,
    CutOrder,
    FabricRoll,
    LayExecution,
    LayQCInspection,
    RecutRequest,
    RollInspection,
    RollLedger,
)

ZERO = Decimal("0.0000")
Q4 = Decimal("0.0001")
Q2 = Decimal("0.01")


def _q4(val: Decimal | int | float | None) -> Decimal:
    return Decimal(str(val or 0)).quantize(Q4)


def _q2(val: Decimal | int | float | None) -> Decimal:
    return Decimal(str(val or 0)).quantize(Q2)


def compute_fabric_reconciliation(
    *,
    cut_order_id: UUID | str | None = None,
    sales_order_no: str | None = None,
    tenant_id: UUID | str | None = None,
    threshold_pct: Decimal = Decimal("1.50"),
) -> list[dict[str, Any]]:
    """
    Deterministic Decimal reconciliation per CutOrder:
        Issued - Expected Used - Returned End-Bits - Approved Scrap = Unaccounted Gap
    """
    qs = CutOrder.objects.select_related("marker").prefetch_related(
        "lay_sheets__cut__marker",
        "lay_sheets__lines__roll",
    )
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)
    if cut_order_id:
        qs = qs.filter(id=cut_order_id)
    if sales_order_no:
        qs = qs.filter(sales_order_no__iexact=sales_order_no.strip())

    results: list[dict[str, Any]] = []
    for co in qs.order_by("-created_at")[:50]:
        active_sheets = [ls for ls in co.lay_sheets.all() if ls.is_active_version]
        sheet_ids = [ls.id for ls in active_sheets]

        # 1. Expected fabric used from actual spreading captures (LayExecution)
        executions = {
            ex.lay_sheet_id: ex
            for ex in LayExecution.objects.filter(lay_sheet_id__in=sheet_ids)
        }
        expected_used_m = ZERO
        roll_ids: set[UUID] = set()
        for ls in active_sheets:
            for line in ls.lines.all():
                roll_ids.add(line.roll_id)
            ex = executions.get(ls.id)
            if ex and ls.cut_id and ls.cut.marker_id:
                expected_used_m += _q4(ls.cut.marker.effective_length_m) * Decimal(ex.actual_ply_count)

        # 2. Ledger totals linked to this CutOrder's reference_no or rolls
        ledger_qs = RollLedger.objects.filter(reference_no=co.cut_order_no)
        if not ledger_qs.exists() and roll_ids:
            ledger_qs = RollLedger.objects.filter(roll_id__in=roll_ids)

        issued_raw = (
            ledger_qs.filter(
                entry_type__in=[RollLedger.EntryType.ISSUE, RollLedger.EntryType.SEQUENCE]
            ).aggregate(total=Sum("delta_length_m"))["total"]
            or ZERO
        )
        issued_m = _q4(abs(issued_raw))

        returned_end_bit_m = _q4(
            ledger_qs.filter(entry_type=RollLedger.EntryType.RETURN_END_BIT).aggregate(
                total=Sum("delta_length_m")
            )["total"]
            or ZERO
        )
        scrap_raw = (
            ledger_qs.filter(entry_type=RollLedger.EntryType.SCRAP).aggregate(
                total=Sum("delta_length_m")
            )["total"]
            or ZERO
        )
        scrap_m = _q4(abs(scrap_raw))

        # 3. Unaccounted gap
        unaccounted_m = _q4(issued_m - expected_used_m - returned_end_bit_m - scrap_m)
        unaccounted_pct = (
            _q2((unaccounted_m / issued_m) * Decimal("100"))
            if issued_m > ZERO
            else Decimal("0.00")
        )

        anomalies: list[str] = []
        if abs(unaccounted_pct) > threshold_pct and abs(unaccounted_m) > Decimal("1.0000"):
            anomalies.append(
                f"Unaccounted fabric gap of {unaccounted_m}m ({unaccounted_pct}%) exceeds {threshold_pct}% threshold."
            )
        if issued_m > expected_used_m + Decimal("2.0000") and returned_end_bit_m == ZERO and scrap_m == ZERO:
            anomalies.append("Issued fabric exceeds expected consumption with zero end-bit returns logged.")

        results.append(
            {
                "cut_order_id": str(co.id),
                "cut_order_no": co.cut_order_no,
                "cut_order_version": int(getattr(co, "version", 1)),
                "sales_order_no": co.sales_order_no,
                "fabric_code": co.fabric_code,
                "status": co.status,
                "issued_m": str(issued_m),
                "expected_used_m": str(_q4(expected_used_m)),
                "returned_end_bit_m": str(returned_end_bit_m),
                "scrap_m": str(scrap_m),
                "unaccounted_m": str(unaccounted_m),
                "unaccounted_pct": str(unaccounted_pct),
                "exceeds_threshold": bool(anomalies),
                "anomalies": anomalies,
            }
        )
    return results


def compute_cut_to_bundle_audit(
    *,
    cut_order_id: UUID | str | None = None,
    sales_order_no: str | None = None,
    tenant_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """
    Reconcile CutBatch accepted pieces vs CutBundle dispatched/created pieces by size,
    accounting for open RecutRequests and incomplete component sets.
    """
    qs = CutOrder.objects.all()
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)
    if cut_order_id:
        qs = qs.filter(id=cut_order_id)
    if sales_order_no:
        qs = qs.filter(sales_order_no__iexact=sales_order_no.strip())

    open_recut_statuses = {
        RecutRequest.Status.OPEN,
        RecutRequest.Status.RAISED,
        RecutRequest.Status.APPROVED,
        RecutRequest.Status.MATERIAL_ASSIGNED,
        RecutRequest.Status.IN_PROGRESS,
    }

    results: list[dict[str, Any]] = []
    for co in qs.order_by("-created_at")[:50]:
        cut_by_size: dict[str, int] = defaultdict(int)
        for batch in CutBatch.objects.filter(cut_order=co):
            for size_code, qty in (batch.accepted_qty_by_size or {}).items():
                cut_by_size[str(size_code)] += int(qty or 0)

        bundled_by_size: dict[str, int] = defaultdict(int)
        incomplete_bundles: list[dict[str, Any]] = []
        for bundle in CutBundle.objects.filter(cut_order=co):
            bundled_by_size[str(bundle.size_code)] += int(bundle.quantity or 0)
            if not bundle.is_complete:
                missing_components = sorted(
                    set(bundle.required_components or []) - set(bundle.verified_components or [])
                )
                incomplete_bundles.append(
                    {
                        "bundle_code": bundle.bundle_code,
                        "size_code": bundle.size_code,
                        "quantity": bundle.quantity,
                        "missing_components": missing_components,
                    }
                )

        open_recuts_by_size: dict[str, int] = defaultdict(int)
        for recut in RecutRequest.objects.filter(cut_order=co, status__in=open_recut_statuses):
            remaining = max(0, int(recut.qty_to_recut) - int(recut.qty_completed))
            open_recuts_by_size[str(recut.size_code)] += remaining

        all_sizes = sorted(set(cut_by_size.keys()) | set(bundled_by_size.keys()) | set(open_recuts_by_size.keys()))
        size_discrepancies: list[dict[str, Any]] = []
        total_missing_pieces = 0

        for sz in all_sizes:
            cut_qty = cut_by_size.get(sz, 0)
            bundled_qty = bundled_by_size.get(sz, 0)
            open_recut_qty = open_recuts_by_size.get(sz, 0)
            delta = cut_qty - bundled_qty
            if delta != 0:
                if delta > 0:
                    total_missing_pieces += delta
                size_discrepancies.append(
                    {
                        "size_code": sz,
                        "cut_accepted_qty": cut_qty,
                        "bundled_qty": bundled_qty,
                        "unbundled_delta": delta,
                        "open_recut_qty": open_recut_qty,
                    }
                )

        results.append(
            {
                "cut_order_id": str(co.id),
                "cut_order_no": co.cut_order_no,
                "cut_order_version": int(getattr(co, "version", 1)),
                "sales_order_no": co.sales_order_no,
                "total_cut_accepted": sum(cut_by_size.values()),
                "total_bundled": sum(bundled_by_size.values()),
                "total_missing_pieces": total_missing_pieces,
                "size_discrepancies": size_discrepancies,
                "incomplete_bundles": incomplete_bundles,
                "has_discrepancy": bool(size_discrepancies or incomplete_bundles),
            }
        )
    return results


def find_recut_matching_rolls(
    *,
    recut_request_id: UUID | str,
    tenant_id: UUID | str | None = None,
    min_length_m: Decimal = Decimal("0.5000"),
) -> dict[str, Any]:
    """
    Find AVAILABLE rolls matching a RecutRequest's exact fabric_code, shade_group,
    and shrinkage_group, prioritizing smaller usable end-bits first to reduce waste.
    """
    recut_qs = RecutRequest.objects.select_related("cut_order", "original_roll")
    if tenant_id:
        recut_qs = recut_qs.filter(tenant_id=tenant_id)
    recut = recut_qs.get(id=recut_request_id)
    fabric_code = recut.cut_order.fabric_code
    shade = recut.shade_group or (recut.original_roll.shade_group if recut.original_roll else "")
    shrinkage = recut.shrinkage_group or (recut.original_roll.shrinkage_group if recut.original_roll else "")

    qs = FabricRoll.objects.filter(
        fabric_code=fabric_code,
        status=FabricRoll.Status.AVAILABLE,
        is_active=True,
        available_length_m__gte=min_length_m,
    )
    if tenant_id:
        qs = qs.filter(tenant_id=tenant_id)
    if shade:
        qs = qs.filter(shade_group=shade)
    if shrinkage:
        qs = qs.filter(shrinkage_group=shrinkage)

    # Order ascending by available_length_m so usable remnants/end-bits are suggested first
    candidates = list(qs.order_by("available_length_m", "roll_code")[:10])

    return {
        "recut_request_id": str(recut.id),
        "recut_version": int(getattr(recut, "version", 1)),
        "cut_order_no": recut.cut_order.cut_order_no,
        "size_code": recut.size_code,
        "qty_to_recut": recut.qty_to_recut,
        "fabric_code": fabric_code,
        "required_shade_group": shade,
        "required_shrinkage_group": shrinkage,
        "matching_rolls": [
            {
                "roll_id": str(r.id),
                "roll_code": r.roll_code,
                "shade_group": r.shade_group,
                "shrinkage_group": r.shrinkage_group,
                "cuttable_width_mm": r.cuttable_width_mm,
                "available_length_m": str(_q4(r.available_length_m)),
                "location": r.location,
            }
            for r in candidates
        ],
    }


def detect_scrap_anomalies(
    *,
    days: int = 30,
    multiplier: Decimal = Decimal("2.00"),
    tenant_id: UUID | str | None = None,
) -> dict[str, Any]:
    """
    Flag SCRAP ledger entries that exceed `multiplier * average_scrap` OR occur on a roll
    that has zero FAILED RollInspection / LayQCInspection records.
    """
    since = timezone.now() - timedelta(days=days)
    scrap_qs = RollLedger.objects.select_related("roll").filter(
        entry_type=RollLedger.EntryType.SCRAP,
        created_at__gte=since,
    )
    if tenant_id:
        scrap_qs = scrap_qs.filter(tenant_id=tenant_id)

    entries = list(scrap_qs.order_by("-created_at")[:100])
    if not entries:
        return {"window_days": days, "average_scrap_m": "0.0000", "threshold_m": "0.0000", "anomalies": []}

    abs_lengths = [abs(_q4(e.delta_length_m)) for e in entries]
    avg_scrap = _q4(sum(abs_lengths, ZERO) / Decimal(len(abs_lengths)))
    threshold = _q4(avg_scrap * multiplier)

    roll_ids = {e.roll_id for e in entries}
    failed_roll_qc = set(
        RollInspection.objects.filter(
            roll_id__in=roll_ids, result=RollInspection.Result.FAILED
        ).values_list("roll_id", flat=True)
    )
    failed_lay_qc = set(
        LayQCInspection.objects.filter(
            roll_id__in=roll_ids, result=LayQCInspection.Result.FAILED
        ).values_list("roll_id", flat=True)
    )
    qc_flagged_rolls = failed_roll_qc | failed_lay_qc

    anomalies: list[dict[str, Any]] = []
    for e in entries:
        scrap_len = abs(_q4(e.delta_length_m))
        reasons: list[str] = []
        if scrap_len > threshold and threshold > ZERO:
            reasons.append(f"Scrap {scrap_len}m exceeds {multiplier}x rolling average ({avg_scrap}m).")
        if e.roll_id not in qc_flagged_rolls:
            reasons.append("Scrap logged on roll with no prior FAILED Roll QC or Lay QC record.")
        if reasons:
            anomalies.append(
                {
                    "ledger_id": str(e.id),
                    "roll_id": str(e.roll_id),
                    "roll_code": e.roll.roll_code,
                    "reference_no": e.reference_no,
                    "scrap_length_m": str(scrap_len),
                    "notes": e.notes,
                    "created_at": e.created_at.isoformat(),
                    "reasons": reasons,
                }
            )

    return {
        "window_days": days,
        "average_scrap_m": str(avg_scrap),
        "threshold_m": str(threshold),
        "anomalies": anomalies,
    }
