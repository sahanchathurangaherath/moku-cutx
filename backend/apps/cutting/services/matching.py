from __future__ import annotations

WIDTH = "width"
SHADE = "shade"
SHRINKAGE_GROUP = "shrinkage_group"

DEFAULT_PRIORITY = [WIDTH, SHADE, SHRINKAGE_GROUP]
PRIORITY_KEYS = frozenset(DEFAULT_PRIORITY)

LABELS = {
    WIDTH: "Width",
    SHADE: "Shade",
    SHRINKAGE_GROUP: "Shrinkage Group",
}


class InvalidPriority(ValueError):
    """Raised when the requested matching order is not a valid permutation of the 3 attributes."""


def default_priority() -> list[str]:
    return list(DEFAULT_PRIORITY)


def normalize_priority(value: list[str] | str | None, default: list[str] | None = None) -> list[str]:
    if not value:
        return list(default or DEFAULT_PRIORITY)
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",")]
    else:
        parts = list(value)
    order = [str(item or "").strip().lower() for item in parts if str(item or "").strip()]
    return order or list(default or DEFAULT_PRIORITY)


def validate_priority(value: list[str] | str | None) -> list[str]:
    order = normalize_priority(value)
    unknown = [item for item in order if item not in PRIORITY_KEYS]
    if unknown:
        raise InvalidPriority(f"Unknown matching attribute: {', '.join(sorted(set(unknown)))}")
    if len(order) != len(set(order)):
        raise InvalidPriority("Each matching attribute may appear only once.")
    if set(order) != set(PRIORITY_KEYS):
        missing = sorted(PRIORITY_KEYS - set(order))
        raise InvalidPriority(f"Matching order is missing: {', '.join(missing)}")
    return order


def describe(order: list[str] | str | None = None) -> list[dict[str, str]]:
    normalized = normalize_priority(order)
    return [{"key": key, "label": LABELS.get(key, key)} for key in normalized]
