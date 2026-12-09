from __future__ import annotations

from datetime import date
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.cutting.models import BundleMovementLedger, ComponentBundle
from apps.embellishment.models import (
    ComponentRoute,
    EmbellishmentReadyItem,
    GatePass,
    GatePassLine,
)


class EMSError(ValueError):
    """Domain error for Cutting-side EMS execution operations."""


@transaction.atomic
def queue_bundle_for_embellishment(
    component_bundle: ComponentBundle,
    *,
    route: ComponentRoute,
    step_order: int = 1,
    pending_qty: int | None = None,
    due_date: date | None = None,
    user_id: UUID | None = None,
) -> EmbellishmentReadyItem:
    """
    Queue a ComponentBundle into the Embellishment Ready Area for `step_order` (FR-14).
    Strictly rejects direct-to-supermarket routes and unapproved routes.
    """
    if route.status != ComponentRoute.Status.APPROVED:
        raise EMSError(f"ComponentRoute '{route}' is '{route.status}'; only APPROVED routes can be used.")
    if route.is_direct_to_supermarket:
        raise EMSError(
            f"ComponentRoute '{route}' is direct-to-supermarket and must not appear in Embellishment Ready Area (FR-14)."
        )

    step = route.steps.filter(step_order=step_order).first()
    if step is None:
        raise EMSError(f"Route '{route}' has no step_order={step_order}.")

    qty = int(pending_qty if pending_qty is not None else component_bundle.quantity)
    if qty <= 0:
        raise EMSError("pending_qty must be positive.")

    item = EmbellishmentReadyItem.objects.create(
        tenant_id=component_bundle.tenant_id,
        branch_id=component_bundle.branch_id,
        created_by=user_id,
        cut_order=component_bundle.garment_bundle.cut_order,
        component_bundle=component_bundle,
        route=route,
        route_step=step,
        current_step_order=step_order,
        pending_qty=qty,
        due_date=due_date,
        status=EmbellishmentReadyItem.Status.READY,
    )

    if component_bundle.current_location != ComponentBundle.Location.EMB_READY:
        prev_loc = component_bundle.current_location
        component_bundle.current_location = ComponentBundle.Location.EMB_READY
        component_bundle.updated_by = user_id
        component_bundle.save(update_fields=["current_location", "updated_by", "updated_at"])
        BundleMovementLedger.objects.create(
            tenant_id=component_bundle.tenant_id,
            branch_id=component_bundle.branch_id,
            created_by=user_id,
            transaction_id=f"EMS-READY-{item.id}",
            component_bundle=component_bundle,
            from_location=prev_loc,
            to_location=ComponentBundle.Location.EMB_READY,
            qty=qty,
            source_doc_type="ems_ready_item",
            source_doc_id=str(item.id),
            actor_id=user_id,
        )

    return item


@transaction.atomic
def create_multi_oc_gate_pass(
    *,
    tenant_id: UUID,
    branch_id: UUID | None,
    vendor_code: str,
    vendor_name: str = "",
    operation_name: str,
    ready_item_ids: list[UUID | str],
    due_return_date: date | None = None,
    vehicle_no: str = "",
    driver_name: str = "",
    user_id: UUID | None = None,
) -> GatePass:
    """
    Create a Multi-OC Gate Pass from compatible READY items (FR-15, U08).
    All selected items must be READY and match the gate pass's vendor_code & operation_name.
    """
    if not ready_item_ids:
        raise EMSError("At least one ready_item_id is required to create a Gate Pass.")

    items = list(
        EmbellishmentReadyItem.objects.select_for_update()
        .select_related("cut_order", "component_bundle", "route_step")
        .filter(tenant_id=tenant_id, id__in=sorted(str(i) for i in ready_item_ids))
        .order_by("id")
    )
    if len(items) != len(set(str(i) for i in ready_item_ids)):
        raise EMSError("One or more EmbellishmentReadyItems were not found.")

    for item in items:
        if item.status != EmbellishmentReadyItem.Status.READY:
            raise EMSError(
                f"Ready item '{item.id}' ({item.component_bundle.component_bundle_code}) is '{item.status}', not READY."
            )
        if item.route_step.vendor_code != vendor_code or item.route_step.operation_name != operation_name:
            raise EMSError(
                f"Bundle '{item.component_bundle.component_bundle_code}' is routed to "
                f"{item.route_step.vendor_code}/{item.route_step.operation_name}, not {vendor_code}/{operation_name}."
            )

    seq = GatePass.objects.filter(tenant_id=tenant_id).count() + 1
    gp_no = f"GP-{seq:04d}"

    gp = GatePass.objects.create(
        tenant_id=tenant_id,
        branch_id=branch_id,
        created_by=user_id,
        gate_pass_no=gp_no,
        vendor_code=vendor_code,
        vendor_name=vendor_name or items[0].route_step.vendor_name,
        operation_name=operation_name,
        vehicle_no=vehicle_no,
        driver_name=driver_name,
        due_return_date=due_return_date,
        status=GatePass.Status.APPROVED,
    )

    for item in items:
        GatePassLine.objects.create(
            tenant_id=tenant_id,
            branch_id=branch_id,
            created_by=user_id,
            gate_pass=gp,
            cut_order=item.cut_order,
            component_bundle=item.component_bundle,
            ready_item=item,
            route_step=item.route_step,
            dispatched_qty=item.pending_qty,
        )

    return gp


@transaction.atomic
def dispatch_gate_pass(gate_pass: GatePass, *, user_id: UUID | None = None) -> GatePass:
    """
    Atomically dispatch an approved Gate Pass: Ready -> Supplier WIP + immutable movement ledger (FR-15).
    Prohibits duplicate dispatch.
    """
    gp = GatePass.objects.select_for_update().get(pk=gate_pass.pk)
    if gp.status not in (GatePass.Status.DRAFT, GatePass.Status.APPROVED):
        raise EMSError(f"GatePass '{gp.gate_pass_no}' is already '{gp.status}' and cannot be dispatched again.")

    lines = list(gp.lines.select_related("component_bundle", "ready_item").all())
    if not lines:
        raise EMSError(f"GatePass '{gp.gate_pass_no}' has no lines to dispatch.")

    gp.status = GatePass.Status.DISPATCHED
    gp.dispatched_at = timezone.now()
    gp.dispatched_by = user_id
    gp.updated_by = user_id
    gp.save(update_fields=["status", "dispatched_at", "dispatched_by", "updated_by", "updated_at"])

    for line in lines:
        if line.ready_item:
            line.ready_item.status = EmbellishmentReadyItem.Status.DISPATCHED
            line.ready_item.save(update_fields=["status", "updated_at"])

        cb = ComponentBundle.objects.select_for_update().get(pk=line.component_bundle_id)
        prev_loc = cb.current_location
        cb.current_location = ComponentBundle.Location.SUPPLIER_WIP
        cb.status = ComponentBundle.Status.IN_TRANSIT
        cb.updated_by = user_id
        cb.save(update_fields=["current_location", "status", "updated_by", "updated_at"])

        BundleMovementLedger.objects.create(
            tenant_id=gp.tenant_id,
            branch_id=gp.branch_id,
            created_by=user_id,
            transaction_id=f"GP-DISP-{gp.id}-{line.id}",
            component_bundle=cb,
            from_location=prev_loc,
            to_location=ComponentBundle.Location.SUPPLIER_WIP,
            qty=line.dispatched_qty,
            source_doc_type="gate_pass",
            source_doc_id=gp.gate_pass_no,
            actor_id=user_id,
        )

    return gp
