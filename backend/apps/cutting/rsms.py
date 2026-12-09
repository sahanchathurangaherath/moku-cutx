from __future__ import annotations

from decimal import Decimal
from typing import Any

from apps.cutting.models import FabricRoll


def _build_scenario(
    name: str,
    rolls: list[FabricRoll],
    required_m: Decimal,
    marker_length_m: Decimal | None = None,
) -> dict[str, Any] | None:
    selected: list[dict[str, Any]] = []
    allocated = Decimal("0.0000")
    total_end_bit = Decimal("0.0000")

    for r in rolls:
        if allocated >= required_m:
            break
        if r.available_length_m <= Decimal("0.0000"):
            continue
        selected.append(
            {
                "roll_id": str(r.id),
                "roll_code": r.roll_code,
                "shade_group": r.shade_group,
                "shrinkage_group": r.shrinkage_group,
                "cuttable_width_mm": r.cuttable_width_mm,
                "available_length_m": str(r.available_length_m.quantize(Decimal("0.01"))),
            }
        )
        allocated += r.available_length_m
        if marker_length_m and marker_length_m > Decimal("0"):
            plies = int(r.available_length_m / marker_length_m)
            total_end_bit += r.available_length_m - (Decimal(plies) * marker_length_m)

    if allocated < required_m:
        return None

    end_bit = (
        total_end_bit.quantize(Decimal("0.01"))
        if marker_length_m and marker_length_m > Decimal("0")
        else (allocated - required_m).quantize(Decimal("0.01"))
    )
    return {
        "scenario_name": name,
        "roll_count": len(selected),
        "total_allocated_m": str(allocated.quantize(Decimal("0.01"))),
        "expected_end_bit_m": str(end_bit),
        "rolls": selected,
    }


def generate_rsms_scenarios(
    *,
    fabric_code: str,
    required_length_m: Decimal,
    min_width_mm: int = 1450,
    shade_group: str | None = None,
    shrinkage_group: str | None = None,
    marker_length_m: Decimal | None = None,
) -> list[dict[str, Any]]:
    qs = FabricRoll.objects.filter(
        fabric_code=fabric_code,
        status=FabricRoll.Status.AVAILABLE,
        is_active=True,
        cuttable_width_mm__gte=min_width_mm,
        available_length_m__gt=Decimal("0.0000"),
    )
    if shade_group:
        qs = qs.filter(shade_group=shade_group)
    if shrinkage_group is not None and shrinkage_group != "":
        qs = qs.filter(shrinkage_group=shrinkage_group)

    rolls = list(qs.order_by("cuttable_width_mm", "roll_code"))
    if not rolls:
        return []

    scenarios: list[dict[str, Any]] = []

    by_narrow_longest = sorted(rolls, key=lambda r: (r.cuttable_width_mm, -r.available_length_m, r.roll_code))
    s1 = _build_scenario("fewest_rolls", by_narrow_longest, required_length_m, marker_length_m)
    if s1:
        scenarios.append(s1)

    by_narrow_smallest = sorted(rolls, key=lambda r: (r.cuttable_width_mm, r.available_length_m, r.roll_code))
    s2 = _build_scenario("min_end_bit", by_narrow_smallest, required_length_m, marker_length_m)
    if s2 and (not s1 or s2["rolls"] != s1["rolls"]):
        scenarios.append(s2)

    scenarios.sort(key=lambda s: (Decimal(s["expected_end_bit_m"]), s["roll_count"]))
    return scenarios
