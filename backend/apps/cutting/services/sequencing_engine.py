from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import (
    Cut,
    CutOrder,
    FabricRoll,
    LaySheet,
    LaySheetRollLine,
    Marker,
    MiniMarker,
    RollLedger,
)
from apps.cutting.services import matching


class FabricShortage(Exception):
    """Raised when a cut order cannot be sequenced in full; carries structured shortage details."""

    def __init__(self, shortage: dict[str, Any]):
        self.shortage = shortage
        super().__init__("Cut order cannot be sequenced in full with available eligible fabric.")


@dataclass
class RollSnap:
    id: UUID
    roll_code: str
    fabric_code: str
    shade: str
    width_mm: int
    color: str
    item_description: str
    marker_type: str
    available: Decimal
    used: Decimal = Decimal("0.0000")
    unusable: Decimal = Decimal("0.0000")
    tag_length: Decimal = Decimal("0.0000")
    shrinkage_group: str = ""
    locked: bool = False
    active_ok: bool = True

    def clone(self) -> RollSnap:
        return deepcopy(self)


@dataclass
class MarkerSpec:
    marker: Marker
    length_m: Decimal
    width_mm: int
    shrinkage_group: str


@dataclass
class LineResult:
    roll_id: UUID
    roll_code: str
    ply_count: int
    qty_m: Decimal
    unusable_qty_m: Decimal
    marker_point_id: UUID | None
    shade: str
    width_mm: int
    cumulative_ply: int
    shrinkage_group: str = ""
    balance_after_m: Decimal = Decimal("0.0000")


@dataclass
class AllocationResult:
    lines: list[LineResult]
    unusable_m: Decimal
    last_shade: str | None
    shrinkage_group: str
    marker: Marker
    layering_type: str
    shortfall_ply: int = 0


def _layer_without_joint(
    roll: RollSnap,
    marker_length_m: Decimal,
    remaining_ply: int,
    mini_thresholds: list[tuple[int, Decimal]],
) -> dict[str, Any]:
    ply = 0
    used = Decimal("0.0000")
    unusable = Decimal("0.0000")
    available = Decimal(roll.available)
    complete = int(available / marker_length_m) if marker_length_m > Decimal("0") else 0
    ply = min(complete, remaining_ply)
    used = (Decimal(ply) * marker_length_m).quantize(Decimal("0.0001"))
    available = (available - used).quantize(Decimal("0.0001"))

    if available > Decimal("0") and not any(
        min_w <= roll.width_mm and min_len <= available for min_w, min_len in mini_thresholds
    ):
        unusable = available
        available = Decimal("0.0000")

    return {
        "ply_count": ply,
        "used_qty": used,
        "unusable_qty": unusable,
        "available_qty": available,
        "marker_point_id": None,
        "marker_point": None,
        "roll": roll,
    }


def _layer_with_joint(
    roll: RollSnap,
    spec: MarkerSpec,
    last_layer: dict[str, Any],
    last_roll: bool,
    remaining_ply: int,
    mini_thresholds: list[tuple[int, Decimal]],
) -> dict[str, Any]:
    marker_length = Decimal(spec.length_m)
    ply = 0
    used = Decimal("0.0000")
    unusable = Decimal("0.0000")
    available = Decimal(roll.available)
    max_ply = remaining_ply
    marker_point = None

    if last_layer and last_layer.get("marker_point"):
        back = Decimal(last_layer["marker_point"].back_point) / Decimal("100")
        first_piece = marker_length - back
        if available >= first_piece:
            used += first_piece
            available -= first_piece
            max_ply -= 1
            ply = 1

    complete = int(available / marker_length) if marker_length > Decimal("0") else 0
    if complete > max_ply:
        ply += max_ply
        used += Decimal(max_ply) * marker_length
        available -= Decimal(max_ply) * marker_length
        marker_point = None
    else:
        ply += complete
        initial_balance = available - marker_length * Decimal(complete)
        if last_roll:
            marker_point = None
            available = initial_balance
            used += marker_length * Decimal(complete)
        else:
            marker_point = spec.marker.get_max_cut_position(initial_balance)
            if marker_point:
                cut_m = Decimal(marker_point.cut_position) / Decimal("100")
                available = initial_balance - cut_m
                used += marker_length * Decimal(complete) + cut_m
            else:
                available = initial_balance
                used += marker_length * Decimal(complete)

    used = used.quantize(Decimal("0.0001"))
    available = max(available, Decimal("0.0000")).quantize(Decimal("0.0001"))

    if available > Decimal("0") and not any(
        min_w <= roll.width_mm and min_len <= available for min_w, min_len in mini_thresholds
    ):
        unusable = available
        available = Decimal("0.0000")

    return {
        "ply_count": ply,
        "used_qty": used,
        "unusable_qty": unusable,
        "available_qty": available,
        "marker_point_id": marker_point.id if marker_point else None,
        "marker_point": marker_point,
        "roll": roll,
    }


def _apply(result: dict[str, Any]) -> None:
    roll: RollSnap = result["roll"]
    roll.used = (roll.used + result["used_qty"]).quantize(Decimal("0.0001"))
    roll.unusable = (roll.unusable + result["unusable_qty"]).quantize(Decimal("0.0001"))
    roll.available = result["available_qty"]


_ATTRIBUTE = {
    matching.WIDTH: lambda roll: roll.width_mm,
    matching.SHADE: lambda roll: roll.shade,
    matching.SHRINKAGE_GROUP: lambda roll: roll.shrinkage_group,
}


def _ordered_values(pool: list[RollSnap], key: str, last_shade: str | None = None) -> list[Any]:
    read = _ATTRIBUTE[key]
    if key == matching.WIDTH:
        return sorted({read(roll) for roll in pool})
    totals: dict[Any, Decimal] = {}
    for roll in pool:
        val = read(roll)
        totals[val] = totals.get(val, Decimal("0.0000")) + roll.available
    values = sorted(totals, key=lambda v: (-totals[v], str(v)))
    if key == matching.SHADE and last_shade in totals:
        values.remove(last_shade)
        values.insert(0, last_shade)
    return values


def _bands(pool: list[RollSnap], priority: list[str], last_shade: str | None = None) -> list[dict[str, Any]]:
    if not pool:
        return []
    if not priority:
        return [{}]
    key, rest = priority[0], priority[1:]
    bands: list[dict[str, Any]] = []
    read = _ATTRIBUTE[key]
    for value in _ordered_values(pool, key, last_shade):
        subset = [roll for roll in pool if read(roll) == value]
        for tail in _bands(subset, rest, last_shade):
            bands.append({key: value, **tail})
    return bands


def _ratio_signature(marker: Marker) -> tuple[tuple[str, int], ...]:
    if marker.ratios.exists():
        return tuple(sorted((r.size_code, int(r.ratio)) for r in marker.ratios.all()))
    return tuple(sorted((str(k), int(v)) for k, v in (marker.size_ratios or {}).items()))


def _marker_specs(cut: Cut, allow_swap: bool) -> dict[str, MarkerSpec]:
    marker = cut.marker
    own = MarkerSpec(
        marker=marker,
        length_m=Decimal(cut.marker_length_m or marker.effective_length_m),
        width_mm=int(cut.marker_width_mm or marker.required_cuttable_width_mm),
        shrinkage_group=marker.shrinkage_group or "",
    )
    specs = {own.shrinkage_group: own}
    if not allow_swap or not marker.shrinkage_group:
        return specs

    signature = _ratio_signature(marker)
    siblings = (
        Marker.objects.filter(
            tenant_id=marker.tenant_id,
            style_code=marker.style_code,
            fabric_code=marker.fabric_code,
            marker_width_mm=marker.marker_width_mm,
            status=Marker.ApprovalStatus.ACTIVE,
        )
        .exclude(id=marker.id)
        .exclude(shrinkage_group="")
        .prefetch_related("ratios", "points")
    )
    for other in siblings:
        if other.shrinkage_group in specs or _ratio_signature(other) != signature:
            continue
        specs[other.shrinkage_group] = MarkerSpec(
            marker=other,
            length_m=other.effective_length_m,
            width_mm=other.required_cuttable_width_mm,
            shrinkage_group=other.shrinkage_group,
        )
    return specs


def _mini_thresholds_for(spec: MarkerSpec, tenant_id: UUID, fabric_code: str) -> list[tuple[int, Decimal]]:
    minis = list(
        MiniMarker.objects.filter(tenant_id=tenant_id, is_active=True)
        .filter(fabric_code__in=["", fabric_code])
        .values_list("min_width_mm", "min_length_m")
    )
    if minis:
        return [(int(w), Decimal(length)) for w, length in minis]
    return [(spec.width_mm, Decimal(spec.marker.marker_length_m))]


def _allocate(
    cut: Cut,
    rolls: list[RollSnap],
    *,
    with_joint: bool,
    last_shade: str | None = None,
    locked_ids: set[UUID] | None = None,
    objective: str = "min",
    priority: list[str] | None = None,
    allow_swap: bool = False,
) -> AllocationResult:
    locked_ids = locked_ids or set()
    priority = matching.normalize_priority(priority)
    remaining = int(cut.ply_count)
    cut_order = cut.cut_order
    specs = _marker_specs(cut, allow_swap)

    narrowest = min(spec.width_mm for spec in specs.values())
    shortest = min(spec.length_m for spec in specs.values())

    eligible = [
        roll
        for roll in rolls
        if roll.active_ok
        and roll.fabric_code == cut_order.fabric_code
        and (not cut_order.color_name or not roll.color or roll.color == cut_order.color_name)
        and (not cut_order.item_description or not roll.item_description or roll.item_description == cut_order.item_description)
        and roll.width_mm >= narrowest
        and roll.available >= shortest
        and roll.id not in locked_ids
        and not roll.locked
        and roll.shrinkage_group in specs
    ]

    lines: list[LineResult] = []
    cumulative = 0
    last_layer: dict[str, Any] = {}
    group_lock: str | None = None
    chosen = specs[next(iter(specs))]

    for band in _bands(eligible, priority, last_shade):
        if remaining <= 0:
            break
        group = band[matching.SHRINKAGE_GROUP]
        if group_lock is not None and group != group_lock:
            continue

        spec = specs[group]
        marker_length = spec.length_m
        mini_thresholds = _mini_thresholds_for(spec, cut_order.tenant_id, cut_order.fabric_code)

        candidates = [
            roll
            for roll in eligible
            if roll.width_mm == band[matching.WIDTH]
            and roll.shade == band[matching.SHADE]
            and roll.shrinkage_group == group
            and roll.available >= marker_length
        ]
        typed = [roll for roll in candidates if roll.marker_type == spec.marker.marker_type]
        if typed:
            candidates = typed

        last_roll_flag = len(candidates) == 1
        while candidates and remaining > 0:
            best: dict[str, Any] | None = None
            for roll in sorted(candidates, key=lambda r: r.roll_code):
                if with_joint:
                    data = _layer_with_joint(
                        roll.clone(), spec, last_layer, last_roll_flag, remaining, mini_thresholds
                    )
                else:
                    data = _layer_without_joint(roll.clone(), marker_length, remaining, mini_thresholds)
                data["roll"] = roll

                if best is None:
                    best = data
                else:
                    better = (
                        data["unusable_qty"] < best["unusable_qty"]
                        if objective == "min"
                        else data["unusable_qty"] > best["unusable_qty"]
                    )
                    if better:
                        best = data

            if not best or best["ply_count"] <= 0:
                break

            _apply(best)
            remaining -= best["ply_count"]
            cumulative += best["ply_count"]
            last_layer = best
            group_lock = group
            chosen = spec
            last_shade = best["roll"].shade

            lines.append(
                LineResult(
                    roll_id=best["roll"].id,
                    roll_code=best["roll"].roll_code,
                    ply_count=best["ply_count"],
                    qty_m=best["used_qty"],
                    unusable_qty_m=best["unusable_qty"],
                    marker_point_id=best.get("marker_point_id"),
                    shade=best["roll"].shade,
                    width_mm=best["roll"].width_mm,
                    shrinkage_group=best["roll"].shrinkage_group,
                    balance_after_m=best["available_qty"],
                    cumulative_ply=cumulative,
                )
            )
            candidates = [r for r in candidates if r.id != best["roll"].id and r.available >= marker_length]
            last_roll_flag = len(candidates) == 1

    unusable_total = sum((line.unusable_qty_m for line in lines), Decimal("0.0000"))
    return AllocationResult(
        lines=lines,
        unusable_m=unusable_total,
        last_shade=last_shade,
        shrinkage_group=group_lock or "",
        marker=chosen.marker,
        layering_type=Cut.Layering.WITH_JOINT if with_joint else Cut.Layering.WITHOUT_JOINT,
        shortfall_ply=max(remaining, 0),
    )


def reserved_by_cut_order(
    cut_order: CutOrder,
    *,
    cut_ids: list[UUID] | None = None,
    planned_only: bool = False,
) -> dict[UUID, dict[str, Decimal]]:
    """Return fabric quantities currently held by active non-void LaySheets for `cut_order`."""
    qs = LaySheetRollLine.objects.filter(
        lay_sheet__cut_order=cut_order,
        lay_sheet__is_active_version=True,
    ).exclude(lay_sheet__status=LaySheet.Status.VOID)
    if cut_ids is not None:
        qs = qs.filter(lay_sheet__cut_id__in=cut_ids)
    if planned_only:
        qs = qs.filter(lay_sheet__status__in=[LaySheet.Status.PLANNED, LaySheet.Status.OUT_OF_DATE])

    reserved: dict[UUID, dict[str, Decimal]] = {}
    for line in qs:
        entry = reserved.setdefault(line.roll_id, {"used": Decimal("0.0000"), "unusable": Decimal("0.0000")})
        entry["used"] += Decimal(line.qty_m)
        entry["unusable"] += Decimal(line.unusable_qty_m)
    return reserved


def release_planned_reservation(
    cut_order: CutOrder,
    *,
    user_id: UUID | None = None,
    cut_ids: list[UUID] | None = None,
) -> dict[UUID, dict[str, Decimal]]:
    """Hand back fabric held by PLANNED draft LaySheets and log immutable RESET ledger rows."""
    reserved = reserved_by_cut_order(cut_order, cut_ids=cut_ids, planned_only=True)
    if not reserved:
        return {}

    for roll_id in sorted(reserved.keys()):
        amounts = reserved[roll_id]
        roll = FabricRoll.objects.select_for_update().get(id=roll_id)
        restored = (amounts["used"] + amounts["unusable"]).quantize(Decimal("0.0001"))
        roll.used_length_m = max(roll.used_length_m - amounts["used"], Decimal("0.0000"))
        roll.unusable_length_m = max(roll.unusable_length_m - amounts["unusable"], Decimal("0.0000"))
        roll.recalculate_available()
        if roll.available_length_m > Decimal("0") and roll.status in (
            FabricRoll.Status.RESERVED,
            FabricRoll.Status.DEPLETED,
        ):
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
            tenant_id=cut_order.tenant_id,
            branch_id=cut_order.branch_id,
            created_by=user_id,
            roll=roll,
            entry_type=RollLedger.EntryType.RESET,
            delta_length_m=restored,
            planned_qty_m=-amounts["used"],
            actual_qty_m=Decimal("0.0000"),
            balance_after_m=roll.available_length_m,
            reference_no=cut_order.cut_order_no,
            notes=f"Released planned reservation for {cut_order.cut_order_no}",
        )
    return reserved


def _company_pools_across_orders(tenant_id: UUID) -> bool:
    from apps.identity.models import Company

    company = Company.objects.filter(id=tenant_id).only("pool_rolls_across_orders").first()
    return bool(company and company.pool_rolls_across_orders)


def _eligible_rolls_qs(cut_order: CutOrder):
    qs = FabricRoll.objects.filter(
        tenant_id=cut_order.tenant_id,
        fabric_code=cut_order.fabric_code,
        is_active=True,
    )
    if cut_order.main_oc_no and not _company_pools_across_orders(cut_order.tenant_id):
        qs = qs.filter(main_oc_no=cut_order.main_oc_no)
    return qs


def suggest_rolls_for(cut_order: CutOrder, *, limit: int = 5) -> list[dict[str, Any]]:
    """Suggest alternative available rolls (e.g. from other Main OCs) when a shortage occurs."""
    qs = (
        FabricRoll.objects.filter(
            tenant_id=cut_order.tenant_id,
            fabric_code=cut_order.fabric_code,
            is_active=True,
            status=FabricRoll.Status.AVAILABLE,
            available_length_m__gt=Decimal("0"),
        )
        .exclude(main_oc_no=cut_order.main_oc_no)
        .order_by("-available_length_m", "roll_code")[:limit]
    )
    return [
        {
            "roll_id": str(r.id),
            "roll_code": r.roll_code,
            "main_oc_no": r.main_oc_no,
            "shade_group": r.shade_group,
            "cuttable_width_mm": r.cuttable_width_mm,
            "available_length_m": str(r.available_length_m),
        }
        for r in qs
    ]


def _check_allocation_ceiling(cut_order: CutOrder, results: list[tuple[Cut, AllocationResult]]) -> dict[str, Any] | None:
    """Enforce OC FabricAllocation ceiling when an allocation with a budget exists."""
    from apps.cutting.models import FabricAllocation

    alloc = FabricAllocation.objects.filter(
        tenant_id=cut_order.tenant_id,
        order_book_id=cut_order.order_book_id,
    ).first()
    if not alloc or alloc.revised_qty_m is None:
        return None
    allowance_factor = Decimal("1") + (Decimal(alloc.allowance_percent) / Decimal("100"))
    ceiling_m = (
        Decimal(alloc.revised_qty_m) * allowance_factor + Decimal(alloc.approved_extra_qty_m)
    ).quantize(Decimal("0.0001"))
    planned_m = sum(
        (line.qty_m + line.unusable_qty_m for _, res in results for line in res.lines),
        Decimal("0.0000"),
    ).quantize(Decimal("0.0001"))
    if planned_m > ceiling_m:
        return {
            "ceiling_breached": True,
            "ceiling_m": str(ceiling_m),
            "planned_m": str(planned_m),
            "excess_m": str((planned_m - ceiling_m).quantize(Decimal("0.0001"))),
        }
    return None


def _load_snaps(
    cut_order: CutOrder,
    *,
    reserved: dict[UUID, dict[str, Decimal]] | None = None,
    locked_qs=None,
) -> list[RollSnap]:
    reserved = reserved or {}
    qs = locked_qs if locked_qs is not None else _eligible_rolls_qs(cut_order)

    eligible_statuses = {FabricRoll.Status.AVAILABLE}
    if reserved:
        eligible_statuses.update({FabricRoll.Status.RESERVED, FabricRoll.Status.DEPLETED})

    snaps: list[RollSnap] = []
    for roll in qs.order_by("roll_code"):
        held = reserved.get(roll.id)
        if roll.status not in eligible_statuses:
            continue
        if roll.status != FabricRoll.Status.AVAILABLE and not held:
            continue
        avail = Decimal(roll.available_length_m)
        used = Decimal(roll.used_length_m)
        unusable = Decimal(roll.unusable_length_m)
        if held:
            avail += held["used"] + held["unusable"]
            used = max(used - held["used"], Decimal("0.0000"))
            unusable = max(unusable - held["unusable"], Decimal("0.0000"))
        if avail <= Decimal("0"):
            continue
        snaps.append(
            RollSnap(
                id=roll.id,
                roll_code=roll.roll_code,
                fabric_code=roll.fabric_code,
                shade=roll.shade_group,
                width_mm=roll.cuttable_width_mm,
                color=roll.color_name,
                item_description=roll.item_description,
                marker_type=roll.marker_type,
                available=avail.quantize(Decimal("0.0001")),
                used=used.quantize(Decimal("0.0001")),
                unusable=unusable.quantize(Decimal("0.0001")),
                tag_length=Decimal(roll.tag_length_m),
                shrinkage_group=roll.shrinkage_group,
                active_ok=roll.is_active,
            )
        )
    return snaps


def simulate_cut_order(
    cut_order: CutOrder,
    *,
    objective: str = "min",
    priority: list[str] | None = None,
    allow_swap: bool = False,
    locked_ids: set[UUID] | None = None,
    cut_ids: list[UUID] | None = None,
    ignore_own_usage: bool = False,
    locked_qs=None,
) -> list[tuple[Cut, AllocationResult]]:
    """Run in-memory roll allocation across all cuts in `cut_order` without writing to DB."""
    priority = matching.validate_priority(priority) if priority else matching.default_priority()
    reserved = reserved_by_cut_order(cut_order, cut_ids=cut_ids, planned_only=not ignore_own_usage)
    snaps = _load_snaps(cut_order, reserved=reserved, locked_qs=locked_qs)

    cuts_qs = cut_order.cuts.select_related("marker").prefetch_related("marker__points", "marker__ratios")
    if cut_ids is not None:
        cuts_qs = cuts_qs.filter(id__in=cut_ids)

    results: list[tuple[Cut, AllocationResult]] = []
    last_shade: str | None = None

    for cut in cuts_qs.order_by("cut_no"):
        if cut.layering_type == Cut.Layering.AUTO and cut.marker.marker_type == Marker.MarkerKind.NORMAL:
            # Compare both with_joint and without_joint on clones, pick better by objective
            snaps_no = [s.clone() for s in snaps]
            res_no = _allocate(
                cut,
                snaps_no,
                with_joint=False,
                last_shade=last_shade,
                locked_ids=locked_ids,
                objective=objective,
                priority=priority,
                allow_swap=allow_swap,
            )
            snaps_yes = [s.clone() for s in snaps]
            res_yes = _allocate(
                cut,
                snaps_yes,
                with_joint=True,
                last_shade=last_shade,
                locked_ids=locked_ids,
                objective=objective,
                priority=priority,
                allow_swap=allow_swap,
            )
            pick_yes = (
                (res_yes.shortfall_ply, res_yes.unusable_m) < (res_no.shortfall_ply, res_no.unusable_m)
                if objective == "min"
                else (res_yes.shortfall_ply, -res_yes.unusable_m) < (res_no.shortfall_ply, -res_no.unusable_m)
            )
            if pick_yes:
                snaps, res = snaps_yes, res_yes
            else:
                snaps, res = snaps_no, res_no
        else:
            with_joint = (
                cut.layering_type == Cut.Layering.WITH_JOINT
                and cut.marker.marker_type != Marker.MarkerKind.CLOSE
            )
            res = _allocate(
                cut,
                snaps,
                with_joint=with_joint,
                last_shade=last_shade,
                locked_ids=locked_ids,
                objective=objective,
                priority=priority,
                allow_swap=allow_swap,
            )

        last_shade = res.last_shade
        results.append((cut, res))

    return results


@transaction.atomic
def generate_for_cut_order(
    cut_order: CutOrder,
    *,
    user_id: UUID | None = None,
    priority: list[str] | None = None,
    allow_swap: bool = False,
    locked_ids: set[UUID] | None = None,
    cut_ids: list[UUID] | None = None,
    reopt_run=None,
    apply_usage: bool = True,
) -> list[LaySheet]:
    """
    Atomically sequence `cut_order`, supersede previous PLANNED/OUT_OF_DATE LaySheets,
    lock rolls in sorted UUID order before simulating (preventing TOCTOU races),
    and optionally apply roll stock usage + immutable SEQUENCE ledger entries.
    """
    # Lock CutOrder row and eligible FabricRolls BEFORE simulation (deadlock-free UUID order)
    cut_order = CutOrder.objects.select_for_update().get(pk=cut_order.pk)
    validated_priority = matching.validate_priority(priority) if priority else matching.default_priority()

    # Validate markers are ACTIVE (Blueprint Stage 05 rule)
    cuts_qs = cut_order.cuts.select_related("marker")
    if cut_ids is not None:
        cuts_qs = cuts_qs.filter(id__in=cut_ids)
    for cut in cuts_qs:
        if cut.marker.status != Marker.ApprovalStatus.ACTIVE:
            raise ValueError(
                f"Marker '{cut.marker.marker_code}' is '{cut.marker.status}'; only ACTIVE markers can be sequenced."
            )

    locked_pool = list(_eligible_rolls_qs(cut_order).select_for_update().order_by("id"))
    locked_qs = _eligible_rolls_qs(cut_order).filter(id__in=[r.id for r in locked_pool])

    results = simulate_cut_order(
        cut_order,
        objective="min",
        priority=validated_priority,
        allow_swap=allow_swap,
        locked_ids=locked_ids,
        cut_ids=cut_ids,
        locked_qs=locked_qs,
    )

    shortages = [
        {"cut_no": cut.cut_no, "requested_ply": cut.ply_count, "shortfall_ply": res.shortfall_ply}
        for cut, res in results
        if res.shortfall_ply > 0
    ]
    if shortages:
        raise FabricShortage(
            {
                "cut_order_no": cut_order.cut_order_no,
                "shortages": shortages,
                "suggested_rolls": suggest_rolls_for(cut_order),
            }
        )

    ceiling_breach = _check_allocation_ceiling(cut_order, results)
    if ceiling_breach:
        raise FabricShortage(
            {
                "cut_order_no": cut_order.cut_order_no,
                **ceiling_breach,
            }
        )

    if apply_usage:
        # Release old PLANNED reservations before writing new ones
        release_planned_reservation(cut_order, user_id=user_id, cut_ids=cut_ids)

    # Refresh locked rolls in sorted UUID order
    roll_ids = sorted({line.roll_id for _, res in results for line in res.lines})
    locked_rolls = {
        r.id: r
        for r in FabricRoll.objects.select_for_update().filter(id__in=roll_ids).order_by("id")
    }

    created_sheets: list[LaySheet] = []
    for cut, res in results:
        if res.marker.id != cut.marker_id:
            cut.marker = res.marker
            cut.save()

        prev = LaySheet.objects.filter(cut=cut).order_by("-version_no").first()
        next_ver = (prev.version_no + 1) if prev else 1

        sheet = LaySheet.objects.create(
            tenant_id=cut_order.tenant_id,
            branch_id=cut_order.branch_id,
            created_by=user_id,
            cut_order=cut_order,
            cut=cut,
            cut_no=cut.cut_no,
            version_no=next_ver,
            status=LaySheet.Status.PLANNED,
            layering_type=res.layering_type,
            is_active_version=True,
            match_priority=validated_priority,
            shrinkage_group=res.shrinkage_group,
            reoptimization_run=reopt_run,
        )
        if prev:
            prev.is_active_version = False
            prev.superseded_by = sheet
            if prev.status in (LaySheet.Status.PLANNED, LaySheet.Status.OUT_OF_DATE):
                prev.status = LaySheet.Status.VOID
            prev.save(update_fields=["is_active_version", "superseded_by", "status", "updated_at"])

        for idx, line in enumerate(res.lines, start=1):
            roll = locked_rolls[line.roll_id]
            LaySheetRollLine.objects.create(
                tenant_id=cut_order.tenant_id,
                branch_id=cut_order.branch_id,
                created_by=user_id,
                lay_sheet=sheet,
                roll=roll,
                sequence_no=idx,
                ply_count=line.ply_count,
                cumulative_ply=line.cumulative_ply,
                qty_m=line.qty_m,
                unusable_qty_m=line.unusable_qty_m,
                balance_after_m=line.balance_after_m,
                shade_group=line.shade,
                cuttable_width_mm=line.width_mm,
                shrinkage_group=line.shrinkage_group,
                marker_point_id=line.marker_point_id,
            )
            if apply_usage:
                roll.used_length_m = (roll.used_length_m + line.qty_m).quantize(Decimal("0.0001"))
                roll.unusable_length_m = (roll.unusable_length_m + line.unusable_qty_m).quantize(Decimal("0.0001"))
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
                    tenant_id=cut_order.tenant_id,
                    branch_id=cut_order.branch_id,
                    created_by=user_id,
                    roll=roll,
                    entry_type=RollLedger.EntryType.SEQUENCE,
                    delta_length_m=-(line.qty_m + line.unusable_qty_m),
                    planned_qty_m=line.qty_m,
                    actual_qty_m=Decimal("0.0000"),
                    balance_after_m=roll.available_length_m,
                    reference_no=f"{cut_order.cut_order_no}-C{cut.cut_no}-V{next_ver}",
                    notes=f"Sequenced onto LaySheet v{next_ver} (unusable={line.unusable_qty_m}m)",
                )

        created_sheets.append(sheet)

    return created_sheets
