from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from django.db import transaction

from apps.cutting.models import CostComparison, CutOrder, FabricRoll, LaySheet
from apps.cutting.services import units
from apps.cutting.services.sequencing_engine import simulate_cut_order
from apps.identity.models import Company


class MixedCurrencyError(ValueError):
    """Raised when rolls involved in a cost comparison carry different currencies."""


def _company_defaults(tenant_id: UUID) -> tuple[Decimal | None, str]:
    company = Company.objects.filter(id=tenant_id).only("default_cost_rate", "currency").first()
    if not company:
        return None, "USD"
    return company.default_cost_rate, (company.currency or "USD")


def _rate_for_roll(
    roll: FabricRoll | None,
    *,
    override_rate: Decimal | None,
    company_rate: Decimal | None,
    company_currency: str,
) -> tuple[Decimal, str, str]:
    """
    Per-roll rate precedence (returns rate converted to per-metre, currency, source):
      1. Explicit request override_rate
      2. FabricRoll.cost_rate (converted from roll.unit -> Mtrs via units.convert_rate)
      3. Company.default_cost_rate
      4. 0.0000 ("none")
    """
    if override_rate is not None:
        return Decimal(str(override_rate)), company_currency, "override"
    if roll is not None and roll.cost_rate is not None:
        rate_per_m = units.convert_rate(roll.cost_rate, roll.unit or units.METRE, units.METRE)
        return rate_per_m, (roll.cost_currency or company_currency), "roll"
    if company_rate is not None:
        return Decimal(str(company_rate)), company_currency, "company"
    return Decimal("0.0000"), company_currency, "none"


def _cost_from_lines(
    line_items: list[tuple[UUID, Decimal, Decimal]],
    rolls_by_id: dict[UUID, FabricRoll],
    *,
    override_rate: Decimal | None,
    company_rate: Decimal | None,
    company_currency: str,
) -> tuple[Decimal, Decimal, Decimal, str, str]:
    used = Decimal("0.0000")
    unusable = Decimal("0.0000")
    total_cost = Decimal("0.0000")
    currencies: set[str] = set()
    sources: set[str] = set()

    for roll_id, qty_m, unusable_m in line_items:
        used += qty_m
        unusable += unusable_m
        roll = rolls_by_id.get(roll_id)
        rate_m, currency, source = _rate_for_roll(
            roll,
            override_rate=override_rate,
            company_rate=company_rate,
            company_currency=company_currency,
        )
        if rate_m > Decimal("0"):
            currencies.add(currency)
        sources.add(source)
        total_cost += (qty_m + unusable_m) * rate_m

    if len(currencies) > 1:
        raise MixedCurrencyError(
            f"Mixed currencies detected across rolls in cost comparison: {sorted(currencies)}"
        )

    final_currency = next(iter(currencies), company_currency)
    final_source = (
        next(iter(sources)) if len(sources) == 1 else ("mixed" if sources else "none")
    )
    return (
        used.quantize(Decimal("0.0001")),
        unusable.quantize(Decimal("0.0001")),
        total_cost.quantize(Decimal("0.0001")),
        final_currency,
        final_source,
    )


@transaction.atomic
def compute_cost_comparison(
    cut_order: CutOrder,
    *,
    user_id: UUID | None = None,
    cost_rate: Decimal | None = None,
    priority: list[str] | None = None,
    allow_swap: bool = False,
) -> CostComparison:
    """
    Compare worst-case (max waste) vs optimized (min waste) on identical pre-plan pool state.
    Uses persisted active LaySheets for the optimized baseline when they exist; resolves
    per-roll rates with unit conversion and rejects mixed currencies.
    """
    company_rate, company_currency = _company_defaults(cut_order.tenant_id)

    active_sheets = list(
        LaySheet.objects.filter(cut_order=cut_order, is_active_version=True).prefetch_related("lines")
    )
    if active_sheets:
        opt_lines = [
            (line.roll_id, Decimal(line.qty_m), Decimal(line.unusable_qty_m))
            for sheet in active_sheets
            for line in sheet.lines.all()
        ]
    else:
        opt_results = simulate_cut_order(
            cut_order,
            objective="min",
            priority=priority,
            allow_swap=allow_swap,
            ignore_own_usage=True,
        )
        opt_lines = [
            (line.roll_id, line.qty_m, line.unusable_qty_m)
            for _, res in opt_results
            for line in res.lines
        ]

    worst_results = simulate_cut_order(
        cut_order,
        objective="max",
        priority=priority,
        allow_swap=allow_swap,
        ignore_own_usage=True,
    )
    worst_lines = [
        (line.roll_id, line.qty_m, line.unusable_qty_m)
        for _, res in worst_results
        for line in res.lines
    ]

    all_roll_ids = {rid for rid, _, _ in opt_lines} | {rid for rid, _, _ in worst_lines}
    rolls_by_id = {r.id: r for r in FabricRoll.objects.filter(id__in=all_roll_ids)}

    opt_used, opt_unusable, opt_cost, opt_curr, opt_src = _cost_from_lines(
        opt_lines,
        rolls_by_id,
        override_rate=cost_rate,
        company_rate=company_rate,
        company_currency=company_currency,
    )
    worst_used, worst_unusable, worst_cost, worst_curr, worst_src = _cost_from_lines(
        worst_lines,
        rolls_by_id,
        override_rate=cost_rate,
        company_rate=company_rate,
        company_currency=company_currency,
    )

    if opt_cost > Decimal("0") and worst_cost > Decimal("0") and opt_curr != worst_curr:
        raise MixedCurrencyError(f"Mixed currencies between optimized ({opt_curr}) and worst ({worst_curr}) runs.")

    currency = opt_curr if opt_cost > Decimal("0") else worst_curr
    rate_source = opt_src if opt_src == worst_src else ("mixed" if opt_src != "none" else worst_src)

    opt_total = opt_used + opt_unusable
    worst_total = worst_used + worst_unusable
    saving_qty = max(worst_total - opt_total, Decimal("0.0000"))
    saving_amount = max(worst_cost - opt_cost, Decimal("0.0000")).quantize(Decimal("0.0001"))

    if worst_cost > Decimal("0"):
        saving_pct = ((saving_amount / worst_cost) * Decimal("100")).quantize(Decimal("0.01"))
    elif worst_total > Decimal("0"):
        saving_pct = ((saving_qty / worst_total) * Decimal("100")).quantize(Decimal("0.01"))
    else:
        saving_pct = Decimal("0.00")

    active_sheet_ids = [str(s.id) for s in active_sheets]

    return CostComparison.objects.create(
        tenant_id=cut_order.tenant_id,
        branch_id=cut_order.branch_id,
        created_by=user_id,
        cut_order=cut_order,
        worst_used_qty_m=worst_used,
        worst_unusable_qty_m=worst_unusable,
        worst_cost=worst_cost,
        optimized_used_qty_m=opt_used,
        optimized_unusable_qty_m=opt_unusable,
        optimized_cost=opt_cost,
        saving_amount=saving_amount,
        saving_percent=saving_pct,
        currency=currency,
        rate_source=rate_source,
        detail={
            "saving_qty_m": str(saving_qty.quantize(Decimal("0.0001"))),
            "optimized_unusable_m": str(opt_unusable),
            "worst_unusable_m": str(worst_unusable),
            "used_persisted_sheets": bool(active_sheets),
        },
        optimized_sheet_ids=active_sheet_ids,
    )
