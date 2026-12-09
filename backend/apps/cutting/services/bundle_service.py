from __future__ import annotations

from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import (
    BarcodeReprintLog,
    BundleMovementLedger,
    ComponentBundle,
    CutBatch,
    GarmentBundle,
)


class BundleError(ValueError):
    """Domain error for two-level bundling and barcode operations."""


@transaction.atomic
def generate_bundle_guide(
    cut_batch: CutBatch,
    *,
    bundle_size: int = 20,
    shade_group: str = "",
    user_id: UUID | None = None,
) -> dict[str, Any]:
    """
    Generate two-level GarmentBundle -> ComponentBundle records from an accepted CutBatch (FR-12, U07).
    - Groups by (OC, lay, colour, size, shade) with contiguous garment sequence numbers.
    - Allows a final partial bundle with actual quantity.
    - Routes each ComponentBundle automatically to `emb_ready` (if requires_embellishment) or `supermarket`.
    """
    if bundle_size <= 0:
        raise BundleError("bundle_size must be a positive integer.")
    if cut_batch.garment_bundles.exists():
        raise BundleError(f"Bundle guide already generated for CutBatch '{cut_batch.batch_code}'.")

    accepted_by_size = cut_batch.accepted_qty_by_size or {}
    if not accepted_by_size:
        raise BundleError("CutBatch has no accepted_qty_by_size to bundle.")

    marker = cut_batch.lay_sheet.cut.marker
    components = list(marker.components.all().order_by("component_code"))
    if not components:
        raise BundleError(
            f"Marker '{marker.marker_code}' has no MarkerComponent BOM entries; add components before bundling."
        )

    co = cut_batch.cut_order
    lay_no = cut_batch.lay_sheet.cut_no
    resolved_shade = shade_group or (
        cut_batch.lay_sheet.lines.values_list("shade_group", flat=True).first() or "A"
    )

    garment_bundles: list[GarmentBundle] = []
    component_bundles: list[ComponentBundle] = []

    for size_code, raw_qty in sorted(accepted_by_size.items()):
        total_garments = int(raw_qty)
        if total_garments <= 0:
            continue

        last_gb = (
            GarmentBundle.objects.filter(tenant_id=co.tenant_id, cut_order=co, size_code=size_code)
            .order_by("-sequence_end")
            .first()
        )
        next_seq = (last_gb.sequence_end + 1) if last_gb else 1
        bundle_idx = (
            GarmentBundle.objects.filter(
                tenant_id=co.tenant_id, cut_order=co, lay_sheet=cut_batch.lay_sheet, size_code=size_code
            ).count()
            + 1
        )

        remaining = total_garments
        while remaining > 0:
            qty = min(bundle_size, remaining)
            seq_start = next_seq
            seq_end = next_seq + qty - 1
            gb_code = f"GB-{co.cut_order_no}-L{lay_no:02d}-{size_code}-{bundle_idx:03d}"

            gb = GarmentBundle.objects.create(
                tenant_id=co.tenant_id,
                branch_id=co.branch_id,
                created_by=user_id,
                garment_bundle_code=gb_code,
                cut_order=co,
                lay_sheet=cut_batch.lay_sheet,
                cut_batch=cut_batch,
                color_name=co.color_name,
                size_code=size_code,
                shade_group=resolved_shade,
                sequence_start=seq_start,
                sequence_end=seq_end,
                garment_qty=qty,
            )
            garment_bundles.append(gb)

            for comp in components:
                comp_qty = qty * comp.pieces_per_garment
                cb_code = f"CB-{co.cut_order_no}-L{lay_no:02d}-{size_code}-{bundle_idx:03d}-{comp.component_code}"
                next_loc = (
                    ComponentBundle.Location.EMB_READY
                    if comp.requires_embellishment
                    else ComponentBundle.Location.SUPERMARKET
                )
                cb = ComponentBundle.objects.create(
                    tenant_id=co.tenant_id,
                    branch_id=co.branch_id,
                    created_by=user_id,
                    component_bundle_code=cb_code,
                    garment_bundle=gb,
                    component_code=comp.component_code,
                    component_name=comp.component_name,
                    quantity=comp_qty,
                    sequence_start=seq_start,
                    sequence_end=seq_end,
                    requires_embellishment=comp.requires_embellishment,
                    current_location=next_loc,
                    status=ComponentBundle.Status.ACTIVE,
                    label_status=ComponentBundle.LabelStatus.ACTIVE,
                )
                component_bundles.append(cb)
                BundleMovementLedger.objects.create(
                    tenant_id=co.tenant_id,
                    branch_id=co.branch_id,
                    created_by=user_id,
                    transaction_id=f"INIT-{cb.id}",
                    component_bundle=cb,
                    from_location=ComponentBundle.Location.CUTTING,
                    to_location=next_loc,
                    qty=comp_qty,
                    source_doc_type="cut_batch",
                    source_doc_id=str(cut_batch.id),
                    actor_id=user_id,
                )

            next_seq = seq_end + 1
            bundle_idx += 1
            remaining -= qty

    return {
        "cut_batch_id": str(cut_batch.id),
        "garment_bundles_count": len(garment_bundles),
        "component_bundles_count": len(component_bundles),
        "total_component_pieces": sum(cb.quantity for cb in component_bundles),
        "garment_bundles": garment_bundles,
        "component_bundles": component_bundles,
    }


@transaction.atomic
def scan_component_bundle(
    *,
    tenant_id: UUID,
    component_bundle_code: str,
    transaction_id: str,
    to_location: str,
    source_doc_type: str = "",
    source_doc_id: str = "",
    actor_id: UUID | None = None,
) -> dict[str, Any]:
    """
    Idempotent barcode scan movement (BR-11, U11).
    Repeated scans with the same `transaction_id` return duplicate=True without posting a second movement.
    """
    if not (transaction_id or "").strip():
        raise BundleError("transaction_id is required for idempotent scan posting (BR-11).")

    existing = BundleMovementLedger.objects.select_related("component_bundle").filter(
        transaction_id=transaction_id
    ).first()
    if existing is not None:
        return {
            "duplicate": True,
            "movement_id": str(existing.id),
            "component_bundle": existing.component_bundle,
        }

    valid_locations = {c[0] for c in ComponentBundle.Location.choices}
    if to_location not in valid_locations:
        raise BundleError(f"Invalid to_location '{to_location}'.")

    cb = ComponentBundle.objects.select_for_update().filter(
        tenant_id=tenant_id,
        component_bundle_code=component_bundle_code,
    ).first()
    if cb is None:
        raise BundleError(f"ComponentBundle '{component_bundle_code}' not found.")
    if cb.label_status == ComponentBundle.LabelStatus.RETIRED:
        raise BundleError(f"ComponentBundle '{component_bundle_code}' label is RETIRED and cannot be scanned.")

    from_loc = cb.current_location
    cb.current_location = to_location
    cb.updated_by = actor_id
    cb.save(update_fields=["current_location", "updated_by", "updated_at"])

    mv = BundleMovementLedger.objects.create(
        tenant_id=cb.tenant_id,
        branch_id=cb.branch_id,
        created_by=actor_id,
        transaction_id=transaction_id,
        component_bundle=cb,
        from_location=from_loc,
        to_location=to_location,
        qty=cb.quantity,
        source_doc_type=source_doc_type,
        source_doc_id=source_doc_id,
        actor_id=actor_id,
    )
    return {"duplicate": False, "movement_id": str(mv.id), "component_bundle": cb}


@transaction.atomic
def split_component_bundle(
    bundle: ComponentBundle,
    *,
    split_qty: int,
    user_id: UUID | None = None,
) -> tuple[ComponentBundle, ComponentBundle]:
    """
    Controlled split preserving garment sequence ranges & parent/child genealogy (BR-12).
    Retires the parent label so it cannot be scanned again.
    """
    bundle = ComponentBundle.objects.select_for_update().get(pk=bundle.pk)
    if bundle.label_status != ComponentBundle.LabelStatus.ACTIVE:
        raise BundleError("Only ACTIVE component bundles can be split.")
    if split_qty <= 0 or split_qty >= bundle.quantity:
        raise BundleError(f"split_qty must be between 1 and {bundle.quantity - 1}.")

    seq_span = bundle.sequence_end - bundle.sequence_start + 1
    first_span = max(1, min(seq_span - 1, split_qty)) if seq_span > 1 else 1
    c1_end = bundle.sequence_start + first_span - 1
    c2_start = min(bundle.sequence_end, c1_end + 1)

    c1 = ComponentBundle.objects.create(
        tenant_id=bundle.tenant_id,
        branch_id=bundle.branch_id,
        created_by=user_id,
        component_bundle_code=f"{bundle.component_bundle_code}-S1",
        garment_bundle=bundle.garment_bundle,
        component_code=bundle.component_code,
        component_name=bundle.component_name,
        quantity=split_qty,
        sequence_start=bundle.sequence_start,
        sequence_end=c1_end,
        route_revision=bundle.route_revision,
        requires_embellishment=bundle.requires_embellishment,
        current_location=bundle.current_location,
        status=bundle.status,
        label_status=ComponentBundle.LabelStatus.ACTIVE,
        split_from=bundle,
    )
    c2 = ComponentBundle.objects.create(
        tenant_id=bundle.tenant_id,
        branch_id=bundle.branch_id,
        created_by=user_id,
        component_bundle_code=f"{bundle.component_bundle_code}-S2",
        garment_bundle=bundle.garment_bundle,
        component_code=bundle.component_code,
        component_name=bundle.component_name,
        quantity=bundle.quantity - split_qty,
        sequence_start=c2_start,
        sequence_end=bundle.sequence_end,
        route_revision=bundle.route_revision,
        requires_embellishment=bundle.requires_embellishment,
        current_location=bundle.current_location,
        status=bundle.status,
        label_status=ComponentBundle.LabelStatus.ACTIVE,
        split_from=bundle,
    )

    bundle.label_status = ComponentBundle.LabelStatus.RETIRED
    bundle.status = ComponentBundle.Status.RETIRED
    bundle.current_location = ComponentBundle.Location.RETIRED
    bundle.updated_by = user_id
    bundle.save(update_fields=["label_status", "status", "current_location", "updated_by", "updated_at"])
    return c1, c2


@transaction.atomic
def merge_component_bundles(
    bundle_ids: list[UUID],
    *,
    tenant_id: UUID,
    user_id: UUID | None = None,
) -> ComponentBundle:
    """
    Controlled merge of >=2 compatible ComponentBundles (same OC, colour, size, shade, component, location) (BR-12).
    """
    if len(bundle_ids) < 2:
        raise BundleError("At least 2 component bundles are required to merge.")

    bundles = list(
        ComponentBundle.objects.select_for_update()
        .select_related("garment_bundle")
        .filter(tenant_id=tenant_id, id__in=sorted(str(x) for x in bundle_ids))
        .order_by("sequence_start", "id")
    )
    if len(bundles) != len(set(str(x) for x in bundle_ids)):
        raise BundleError("One or more component bundles were not found.")

    first = bundles[0]
    first_gb = first.garment_bundle
    for b in bundles:
        if b.label_status != ComponentBundle.LabelStatus.ACTIVE:
            raise BundleError(f"Bundle '{b.component_bundle_code}' is not ACTIVE.")
        gb = b.garment_bundle
        if (
            gb.cut_order_id != first_gb.cut_order_id
            or gb.color_name != first_gb.color_name
            or gb.size_code != first_gb.size_code
            or gb.shade_group != first_gb.shade_group
            or b.component_code != first.component_code
            or b.current_location != first.current_location
        ):
            raise BundleError(
                "Merged bundles must share identical OC, colour, size, shade, component, and location (BR-12)."
            )

    merged_code = f"{first.component_bundle_code}-M{len(bundles)}"
    merged = ComponentBundle.objects.create(
        tenant_id=first.tenant_id,
        branch_id=first.branch_id,
        created_by=user_id,
        component_bundle_code=merged_code,
        garment_bundle=first_gb,
        component_code=first.component_code,
        component_name=first.component_name,
        quantity=sum(b.quantity for b in bundles),
        sequence_start=min(b.sequence_start for b in bundles),
        sequence_end=max(b.sequence_end for b in bundles),
        route_revision=first.route_revision,
        requires_embellishment=first.requires_embellishment,
        current_location=first.current_location,
        status=ComponentBundle.Status.ACTIVE,
        label_status=ComponentBundle.LabelStatus.ACTIVE,
    )

    for b in bundles:
        b.merged_into = merged
        b.label_status = ComponentBundle.LabelStatus.RETIRED
        b.status = ComponentBundle.Status.RETIRED
        b.current_location = ComponentBundle.Location.RETIRED
        b.updated_by = user_id
        b.save(update_fields=["merged_into", "label_status", "status", "current_location", "updated_by", "updated_at"])

    return merged


@transaction.atomic
def reprint_component_barcode(
    bundle: ComponentBundle,
    *,
    reason: str,
    user_id: UUID | None = None,
) -> BarcodeReprintLog:
    """Reprint existing barcode ID and record actor + reason without adding stock (BR-13)."""
    if not (reason or "").strip():
        raise BundleError("Reprint reason is required (BR-13).")
    if bundle.label_status != ComponentBundle.LabelStatus.ACTIVE:
        raise BundleError("Cannot reprint a RETIRED barcode label.")
    return BarcodeReprintLog.objects.create(
        tenant_id=bundle.tenant_id,
        branch_id=bundle.branch_id,
        created_by=user_id,
        component_bundle=bundle,
        reprinted_by=user_id,
        reason=reason.strip(),
    )
