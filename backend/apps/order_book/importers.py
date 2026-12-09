from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal, InvalidOperation
import io
import json
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import CutOrder
from apps.order_book.models import OrderBookEntry

ORDER_BOOK_COLUMNS = [
    "sales_order_no",
    "po_number",
    "buyer_name",
    "style_code",
    "color_name",
    "fabric_code",
    "size_matrix",
    "total_qty",
    "ex_factory_date",
    "sewing_input_date",
    "has_graphic",
    "unit_fob_usd",
    "approval_status",
]


def build_order_book_template_csv() -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(ORDER_BOOK_COLUMNS)
    writer.writerow(
        [
            "OC-001",
            "PO-2026-001",
            "Acme Buyer",
            "ST-001",
            "Navy",
            "FAB-001",
            json.dumps({"M": 600, "L": 400}),
            1000,
            "2026-12-30",
            "2026-12-20",
            "false",
            "12.50",
            "approved",
        ]
    )
    return buf.getvalue()


def parse_csv_bytes(raw_bytes: bytes) -> list[dict[str, Any]]:
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return [dict(row) for row in reader]


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes", "y")


def _parse_date(val: Any, *, required: bool) -> date | None:
    if val is None or str(val).strip() == "":
        if required:
            raise ValueError("Date is required (YYYY-MM-DD).")
        return None
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val).strip())


def _parse_size_matrix(raw: Any) -> dict[str, int]:
    if isinstance(raw, str):
        parsed = json.loads(raw) if raw.strip() else {}
    elif isinstance(raw, dict):
        parsed = raw
    else:
        raise ValueError('size_matrix must be a JSON object, e.g. {"M": 600, "L": 400}.')

    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("size_matrix must be a non-empty object of {size: positive_int}.")

    cleaned: dict[str, int] = {}
    for size, qty in parsed.items():
        size_key = str(size).strip()
        if not size_key:
            raise ValueError("Size key cannot be empty.")
        if isinstance(qty, bool) or not isinstance(qty, (int, float, str)):
            raise ValueError(f"Invalid quantity for size '{size_key}'.")
        qty_int = int(qty)
        if qty_int <= 0:
            raise ValueError(f"Quantity for size '{size_key}' must be a positive integer.")
        cleaned[size_key] = qty_int
    return cleaned


def preview_order_book_rows(rows: list[dict[str, Any]], *, tenant_id: UUID) -> dict[str, Any]:
    """
    Validate uploaded Order Book rows (FR-01, BR-01, U01) without writing to DB.
    Detects duplicates within the batch, validates positive size breakdown totals,
    and flags BR-01 revisions when an existing OC has active CutOrders.
    """
    valid_rows: list[dict[str, Any]] = []
    error_rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    existing_map = {
        (e.sales_order_no, e.style_code, e.color_name): e
        for e in OrderBookEntry.objects.filter(tenant_id=tenant_id)
    }

    for idx, raw in enumerate(rows, start=1):
        errors: list[str] = []
        sales_order_no = str(raw.get("sales_order_no") or "").strip()
        po_number = str(raw.get("po_number") or "").strip()
        buyer_name = str(raw.get("buyer_name") or "").strip()
        style_code = str(raw.get("style_code") or "").strip()
        color_name = str(raw.get("color_name") or "").strip()
        fabric_code = str(raw.get("fabric_code") or "").strip()

        if not sales_order_no:
            errors.append("sales_order_no is required.")
        if not style_code:
            errors.append("style_code is required.")
        if not color_name:
            errors.append("color_name is required.")
        if not buyer_name:
            errors.append("buyer_name is required.")

        key = (sales_order_no, style_code, color_name)
        if sales_order_no and style_code and color_name:
            if key in seen_keys:
                errors.append("Duplicate source line key (sales_order_no, style_code, color_name) in upload.")
            seen_keys.add(key)

        size_matrix: dict[str, int] = {}
        try:
            size_matrix = _parse_size_matrix(raw.get("size_matrix"))
        except Exception as exc:
            errors.append(str(exc))

        total_qty = 0
        try:
            raw_total = raw.get("total_qty")
            total_qty = int(raw_total) if raw_total not in (None, "") else sum(size_matrix.values())
            if total_qty <= 0:
                errors.append("total_qty must be a positive integer.")
            elif size_matrix and sum(size_matrix.values()) != total_qty:
                errors.append(
                    f"total_qty ({total_qty}) does not match size_matrix sum ({sum(size_matrix.values())})."
                )
        except (TypeError, ValueError):
            errors.append("total_qty must be an integer.")

        ex_factory_date = None
        sewing_input_date = None
        try:
            ex_factory_date = _parse_date(raw.get("ex_factory_date"), required=True)
        except Exception as exc:
            errors.append(f"ex_factory_date: {exc}")
        try:
            sewing_input_date = _parse_date(raw.get("sewing_input_date"), required=False)
        except Exception as exc:
            errors.append(f"sewing_input_date: {exc}")

        unit_fob_usd = Decimal("0.00")
        try:
            raw_fob = raw.get("unit_fob_usd")
            if raw_fob not in (None, ""):
                unit_fob_usd = Decimal(str(raw_fob)).quantize(Decimal("0.01"))
                if unit_fob_usd < Decimal("0"):
                    errors.append("unit_fob_usd cannot be negative.")
        except (InvalidOperation, ValueError):
            errors.append("unit_fob_usd must be a valid decimal.")

        approval_status = str(raw.get("approval_status") or OrderBookEntry.ApprovalStatus.APPROVED).strip().lower()
        valid_statuses = {c[0] for c in OrderBookEntry.ApprovalStatus.choices}
        if approval_status not in valid_statuses:
            errors.append(f"approval_status must be one of {sorted(valid_statuses)}.")

        if errors:
            error_rows.append({"row_number": idx, "raw": raw, "errors": errors})
            continue

        existing = existing_map.get(key)
        action = "create"
        next_revision = 1
        affected_cut_orders: list[str] = []
        requires_replan_approval = False

        if existing is not None:
            same_content = (
                existing.po_number == po_number
                and existing.buyer_name == buyer_name
                and existing.fabric_code == fabric_code
                and existing.size_matrix == size_matrix
                and existing.total_qty == total_qty
                and existing.ex_factory_date == ex_factory_date
                and existing.sewing_input_date == sewing_input_date
                and existing.approval_status == approval_status
            )
            if same_content:
                action = "unchanged"
                next_revision = existing.revision_no
            else:
                action = "revision"
                next_revision = existing.revision_no + 1
                affected_cut_orders = list(
                    CutOrder.objects.filter(
                        tenant_id=tenant_id,
                        sales_order_no=sales_order_no,
                    ).values_list("cut_order_no", flat=True)
                )
                requires_replan_approval = bool(affected_cut_orders)

        valid_rows.append(
            {
                "row_number": idx,
                "action": action,
                "next_revision": next_revision,
                "affected_cut_orders": affected_cut_orders,
                "requires_replan_approval": requires_replan_approval,
                "data": {
                    "sales_order_no": sales_order_no,
                    "po_number": po_number,
                    "buyer_name": buyer_name,
                    "style_code": style_code,
                    "color_name": color_name,
                    "fabric_code": fabric_code,
                    "size_matrix": size_matrix,
                    "total_qty": total_qty,
                    "has_graphic": _parse_bool(raw.get("has_graphic", False)),
                    "ex_factory_date": ex_factory_date.isoformat() if ex_factory_date else None,
                    "sewing_input_date": sewing_input_date.isoformat() if sewing_input_date else None,
                    "unit_fob_usd": str(unit_fob_usd),
                    "approval_status": approval_status,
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
            "revision_count": sum(1 for r in valid_rows if r["action"] == "revision"),
            "unchanged_count": sum(1 for r in valid_rows if r["action"] == "unchanged"),
        },
    }


@transaction.atomic
def commit_order_book_rows(
    rows: list[dict[str, Any]],
    *,
    tenant_id: UUID,
    branch_id: UUID | None,
    user_id: UUID | None,
) -> dict[str, Any]:
    """Validate and atomically commit Order Book rows (create / revise / skip unchanged)."""
    preview = preview_order_book_rows(rows, tenant_id=tenant_id)
    created_ids: list[str] = []
    revised_ids: list[str] = []
    unchanged_ids: list[str] = []

    for item in preview["valid_rows"]:
        data = item["data"]
        key = {
            "tenant_id": tenant_id,
            "sales_order_no": data["sales_order_no"],
            "style_code": data["style_code"],
            "color_name": data["color_name"],
        }
        if item["action"] == "unchanged":
            existing = OrderBookEntry.objects.get(**key)
            unchanged_ids.append(str(existing.id))
            continue

        defaults = {
            "branch_id": branch_id,
            "po_number": data["po_number"],
            "buyer_name": data["buyer_name"],
            "fabric_code": data["fabric_code"],
            "size_matrix": data["size_matrix"],
            "total_qty": data["total_qty"],
            "has_graphic": data["has_graphic"],
            "ex_factory_date": date.fromisoformat(data["ex_factory_date"]),
            "sewing_input_date": (
                date.fromisoformat(data["sewing_input_date"]) if data["sewing_input_date"] else None
            ),
            "unit_fob_usd": Decimal(data["unit_fob_usd"]),
            "approval_status": data["approval_status"],
            "revision_no": item["next_revision"],
            "requires_replan_approval": item["requires_replan_approval"],
            "updated_by": user_id,
        }
        if item["action"] == "create":
            obj = OrderBookEntry.objects.create(**key, created_by=user_id, **defaults)
            created_ids.append(str(obj.id))
        else:
            obj = OrderBookEntry.objects.select_for_update().get(**key)
            for field, val in defaults.items():
                setattr(obj, field, val)
            obj.save()
            revised_ids.append(str(obj.id))

    return {
        "created": created_ids,
        "revised": revised_ids,
        "unchanged": unchanged_ids,
        "error_rows": preview["error_rows"],
        "summary": preview["summary"],
    }
