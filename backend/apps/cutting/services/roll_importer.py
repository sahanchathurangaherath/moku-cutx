from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import io
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import FabricRoll, RollLedger
from apps.cutting.services import units

ROLL_IMPORT_COLUMNS = [
    "roll_code",
    "fabric_code",
    "main_oc_no",
    "style_code",
    "color_name",
    "item_description",
    "shade_group",
    "shrinkage_group",
    "cuttable_width_mm",
    "unit",
    "tag_length",
    "weight_kg",
    "gsm",
    "approved_m_per_kg_factor",
    "cost_rate",
    "cost_currency",
    "location",
    "status",
    "barcode",
]


def build_roll_template_csv() -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(ROLL_IMPORT_COLUMNS)
    writer.writerow(
        [
            "R01",
            "FAB-001",
            "OC-001",
            "ST-001",
            "Navy",
            "Cotton Jersey",
            "A",
            "",
            1500,
            "Mtrs",
            "400.0000",
            "",
            "",
            "",
            "4.5000",
            "USD",
            "RM-A1",
            "available",
            "BC-R01",
        ]
    )
    return buf.getvalue()


def parse_roll_csv_bytes(raw_bytes: bytes) -> list[dict[str, Any]]:
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return [dict(row) for row in reader]


def _dec_or_none(val: Any, field_name: str) -> Decimal | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return Decimal(str(val).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid decimal.") from exc


def preview_roll_rows(rows: list[dict[str, Any]], *, tenant_id: UUID) -> dict[str, Any]:
    """
    Validate bulk roll upload rows (FR-02):
      - Unique roll_code within upload
      - Valid UOM converted to canonical metres
      - Weight-only rolls require approved_m_per_kg_factor
      - Strictly blocks overwriting any existing roll that already has RollLedger movements
    """
    valid_rows: list[dict[str, Any]] = []
    error_rows: list[dict[str, Any]] = []
    seen_codes: set[str] = set()

    existing_rolls = {
        r.roll_code: r for r in FabricRoll.objects.filter(tenant_id=tenant_id)
    }
    posted_roll_ids = set(
        RollLedger.objects.filter(tenant_id=tenant_id)
        .values_list("roll_id", flat=True)
        .distinct()
    )

    valid_statuses = {c[0] for c in FabricRoll.Status.choices}

    for idx, raw in enumerate(rows, start=1):
        errors: list[str] = []
        roll_code = str(raw.get("roll_code") or "").strip()
        fabric_code = str(raw.get("fabric_code") or "").strip()

        if not roll_code:
            errors.append("roll_code is required.")
        if not fabric_code:
            errors.append("fabric_code is required.")
        if roll_code:
            if roll_code in seen_codes:
                errors.append(f"Duplicate roll_code '{roll_code}' in upload.")
            seen_codes.add(roll_code)

        # UOM normalization
        raw_unit = raw.get("unit") or units.METRE
        try:
            norm_unit = units.normalize_unit(str(raw_unit), strict=True)
        except ValueError as exc:
            errors.append(str(exc))
            norm_unit = units.METRE

        # Length & weight conversion
        tag_length_in = None
        weight_kg = None
        gsm = None
        factor = None
        cost_rate = None
        try:
            tag_length_in = _dec_or_none(raw.get("tag_length") or raw.get("tag_length_m"), "tag_length")
            weight_kg = _dec_or_none(raw.get("weight_kg"), "weight_kg")
            gsm = _dec_or_none(raw.get("gsm"), "gsm")
            factor = _dec_or_none(raw.get("approved_m_per_kg_factor"), "approved_m_per_kg_factor")
            cost_rate = _dec_or_none(raw.get("cost_rate"), "cost_rate")
        except ValueError as exc:
            errors.append(str(exc))

        tag_length_m = Decimal("0.0000")
        if tag_length_in is not None:
            if tag_length_in < Decimal("0"):
                errors.append("tag_length cannot be negative.")
            else:
                tag_length_m = units.to_metres(tag_length_in, norm_unit)
        elif weight_kg is not None:
            if weight_kg <= Decimal("0"):
                errors.append("weight_kg must be positive.")
            elif factor is None or factor <= Decimal("0"):
                errors.append("Weight-only roll requires a positive approved_m_per_kg_factor (FR-02).")
            else:
                tag_length_m = (weight_kg * factor).quantize(Decimal("0.0001"))
        else:
            errors.append("Either tag_length or (weight_kg + approved_m_per_kg_factor) is required.")

        # Width
        try:
            width_mm = int(raw.get("cuttable_width_mm") or 1500)
            if width_mm <= 0:
                errors.append("cuttable_width_mm must be positive.")
        except (TypeError, ValueError):
            errors.append("cuttable_width_mm must be an integer.")
            width_mm = 1500

        # Status
        roll_status = str(raw.get("status") or FabricRoll.Status.QC_HOLD).strip().lower()
        if roll_status not in valid_statuses:
            errors.append(f"status must be one of {sorted(valid_statuses)}.")

        # Immutability check for existing rolls with posted ledger movements
        existing = existing_rolls.get(roll_code)
        action = "create"
        if existing is not None:
            if existing.id in posted_roll_ids:
                errors.append(
                    f"Roll '{roll_code}' already has posted RollLedger movements and cannot be overwritten by upload."
                )
            else:
                action = "update"

        if errors:
            error_rows.append({"row_number": idx, "roll_code": roll_code, "errors": errors})
            continue

        valid_rows.append(
            {
                "row_number": idx,
                "action": action,
                "data": {
                    "roll_code": roll_code,
                    "fabric_code": fabric_code,
                    "main_oc_no": str(raw.get("main_oc_no") or "").strip(),
                    "style_code": str(raw.get("style_code") or "").strip(),
                    "color_name": str(raw.get("color_name") or "").strip(),
                    "item_description": str(raw.get("item_description") or "").strip(),
                    "shade_group": str(raw.get("shade_group") or "A").strip(),
                    "shrinkage_group": str(raw.get("shrinkage_group") or "").strip(),
                    "nominal_width_mm": width_mm,
                    "cuttable_width_mm": width_mm,
                    "unit": norm_unit,
                    "tag_length_m": str(tag_length_m),
                    "available_length_m": str(tag_length_m),
                    "weight_kg": str(weight_kg) if weight_kg is not None else None,
                    "gsm": str(gsm) if gsm is not None else None,
                    "approved_m_per_kg_factor": str(factor) if factor is not None else None,
                    "cost_rate": str(cost_rate) if cost_rate is not None else None,
                    "cost_currency": str(raw.get("cost_currency") or "USD").strip().upper(),
                    "location": str(raw.get("location") or "").strip(),
                    "status": roll_status,
                    "barcode": str(raw.get("barcode") or roll_code).strip(),
                },
            }
        )

    return {
        "valid_rows": valid_rows,
        "error_rows": error_rows,
        "summary": {
            "total_rows": len(rows),
            "valid_count": len(valid_rows),
            "error_count": len(error_rows),
            "create_count": sum(1 for r in valid_rows if r["action"] == "create"),
            "update_count": sum(1 for r in valid_rows if r["action"] == "update"),
        },
    }


@transaction.atomic
def commit_roll_rows(
    rows: list[dict[str, Any]],
    *,
    tenant_id: UUID,
    branch_id: UUID | None,
    user_id: UUID | None,
) -> dict[str, Any]:
    """Validate and atomically create/update unposted FabricRolls (without overwriting posted rolls)."""
    preview = preview_roll_rows(rows, tenant_id=tenant_id)
    created_ids: list[str] = []
    updated_ids: list[str] = []

    for item in preview["valid_rows"]:
        d = item["data"]
        defaults = {
            "branch_id": branch_id,
            "fabric_code": d["fabric_code"],
            "main_oc_no": d["main_oc_no"],
            "style_code": d["style_code"],
            "color_name": d["color_name"],
            "item_description": d["item_description"],
            "shade_group": d["shade_group"],
            "shrinkage_group": d["shrinkage_group"],
            "nominal_width_mm": d["nominal_width_mm"],
            "cuttable_width_mm": d["cuttable_width_mm"],
            "unit": d["unit"],
            "tag_length_m": Decimal(d["tag_length_m"]),
            "available_length_m": Decimal(d["available_length_m"]),
            "weight_kg": Decimal(d["weight_kg"]) if d["weight_kg"] is not None else None,
            "gsm": Decimal(d["gsm"]) if d["gsm"] is not None else None,
            "approved_m_per_kg_factor": (
                Decimal(d["approved_m_per_kg_factor"]) if d["approved_m_per_kg_factor"] is not None else None
            ),
            "cost_rate": Decimal(d["cost_rate"]) if d["cost_rate"] is not None else None,
            "cost_currency": d["cost_currency"],
            "location": d["location"],
            "status": d["status"],
            "barcode": d["barcode"],
            "updated_by": user_id,
        }
        if item["action"] == "create":
            roll = FabricRoll.objects.create(
                tenant_id=tenant_id,
                roll_code=d["roll_code"],
                created_by=user_id,
                **defaults,
            )
            created_ids.append(str(roll.id))
        else:
            roll = FabricRoll.objects.select_for_update().get(
                tenant_id=tenant_id,
                roll_code=d["roll_code"],
            )
            for field, val in defaults.items():
                setattr(roll, field, val)
            roll.save()
            updated_ids.append(str(roll.id))

    return {
        "created": created_ids,
        "updated": updated_ids,
        "error_rows": preview["error_rows"],
        "summary": preview["summary"],
    }
