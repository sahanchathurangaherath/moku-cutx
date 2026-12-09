from __future__ import annotations

from decimal import Decimal

METRE = "Mtrs"
YARD = "Yds"
INCH = "Inch"
CENTIMETRE = "Cm"
MILLIMETRE = "Mm"

UNIT_CHOICES = (
    (METRE, "Metres"),
    (YARD, "Yards"),
    (INCH, "Inches"),
    (CENTIMETRE, "Centimetres"),
    (MILLIMETRE, "Millimetres"),
)

DEFAULT_UNIT = METRE

# Metres in one of each unit.
FACTORS: dict[str, Decimal] = {
    METRE: Decimal("1"),
    YARD: Decimal("0.9144"),
    INCH: Decimal("0.0254"),
    CENTIMETRE: Decimal("0.01"),
    MILLIMETRE: Decimal("0.001"),
}

_ALIASES: dict[str, tuple[str, ...]] = {
    METRE: ("m", "mt", "mtr", "mtrs", "mts", "meter", "meters", "metre", "metres"),
    YARD: ("y", "yd", "yds", "yard", "yards"),
    INCH: ("in", "ins", "inch", "inches", '"'),
    CENTIMETRE: ("cm", "cms", "centimeter", "centimeters", "centimetre", "centimetres"),
    MILLIMETRE: ("mm", "mms", "millimeter", "millimeters", "millimetre", "millimetres"),
}

_LOOKUP: dict[str, str] = {alias: unit for unit, aliases in _ALIASES.items() for alias in aliases}


def is_valid_unit(unit: str | None) -> bool:
    if not unit:
        return False
    return str(unit).strip().lower().rstrip(".") in _LOOKUP


def normalize_unit(unit: str | None, *, strict: bool = False) -> str:
    if unit is None or not str(unit).strip():
        if strict:
            raise ValueError("Unit is required (e.g., Mtrs, Yds, Inch, Cm, Mm).")
        return DEFAULT_UNIT
    key = str(unit).strip().lower().rstrip(".")
    if key not in _LOOKUP:
        if strict:
            raise ValueError(f"Unrecognised unit: {unit!r}")
        return DEFAULT_UNIT
    return _LOOKUP[key]


def factor_for(unit: str | None, *, strict: bool = False) -> Decimal:
    return FACTORS[normalize_unit(unit, strict=strict)]


def convert_qty(qty: Decimal | str | int, from_unit: str, to_unit: str) -> Decimal:
    """Restate a length/width captured in `from_unit` as `to_unit`."""
    return Decimal(str(qty)) * factor_for(from_unit) / factor_for(to_unit)


def convert_rate(rate: Decimal | str | int, rate_unit: str, qty_unit: str) -> Decimal:
    """Restate a cost rate quoted per `rate_unit` as a rate per `qty_unit`."""
    return Decimal(str(rate)) / factor_for(rate_unit) * factor_for(qty_unit)


def to_mm(value: Decimal | str | int, from_unit: str) -> Decimal:
    return convert_qty(value, from_unit, MILLIMETRE).quantize(Decimal("0.01"))


def to_metres(value: Decimal | str | int, from_unit: str) -> Decimal:
    return convert_qty(value, from_unit, METRE).quantize(Decimal("0.0001"))
