from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone
import structlog

from aegis_common.rbac import rls_scope
from apps.cutting.models import CMSOutboxEvent

logger = structlog.get_logger("cms-events")


def _dispatch_in_process(
    event_id: str,
    event_type: str,
    tenant_id: str,
    branch_id: str | None,
    payload: dict[str, Any],
) -> None:
    try:
        with rls_scope(tenant_id=tenant_id, branch_id=branch_id):
            CMSOutboxEvent.objects.filter(event_id=event_id).update(published_at=timezone.now())
            from apps.ai_assistant.reflex import handle_cms_event

            handle_cms_event(
                event_id=event_id,
                event_type=event_type,
                tenant_id=tenant_id,
                branch_id=branch_id,
                payload=payload,
            )
        logger.info("cms_event_dispatched", event_id=event_id, event_type=event_type)
    except Exception as exc:
        logger.warning("cms_event_dispatch_failed", event_id=event_id, error=str(exc))


def emit_cms_event(
    *,
    event_type: str,
    tenant_id: str,
    branch_id: str | None,
    correlation_id: str,
    payload: dict[str, Any],
) -> CMSOutboxEvent:
    event = CMSOutboxEvent.objects.create(
        event_type=event_type,
        tenant_id=tenant_id,
        branch_id=branch_id,
        correlation_id=correlation_id,
        payload=payload,
    )
    transaction.on_commit(
        lambda: _dispatch_in_process(
            str(event.event_id),
            event_type,
            str(tenant_id),
            str(branch_id) if branch_id else None,
            payload,
        )
    )
    return event
