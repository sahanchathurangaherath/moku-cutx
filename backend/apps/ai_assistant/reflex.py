from __future__ import annotations

import uuid
from typing import Any

from apps.ai_assistant.models import AIApprovalRequest, AIAssessment


def handle_cms_event(
    *,
    event_id: str | None = None,
    event_type: str,
    tenant_id: str,
    branch_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> AIAssessment | None:
    """
    Tier-1 deterministic threshold gate ($0 LLM cost) triggered in-process on CMS domain events.
    Records AIAssessment and creates a pending HITL AIApprovalRequest when a threshold breaches.
    """
    eid = uuid.UUID(str(event_id)) if event_id else uuid.uuid4()
    if AIAssessment.objects.filter(tenant_id=tenant_id, event_id=eid).exists():
        return None

    data = payload or {}
    high_risk_keywords = ("failed", "delayed", "shortage", "low", "leakage", "anomaly", "scrap")
    risk = "high" if any(k in event_type for k in high_risk_keywords) else "low"
    if "variance" in event_type:
        try:
            if abs(float(data.get("variance_percent", 0))) >= 3.0:
                risk = "high"
        except (TypeError, ValueError):
            pass
    escalated = risk in {"high", "critical"}

    assessment = AIAssessment.objects.create(
        tenant_id=tenant_id,
        branch_id=branch_id,
        event_id=eid,
        agent_name="system1_reflex",
        risk_level=risk,
        escalated=escalated,
        findings={"event_type": event_type, "payload": data},
        recommendations=["Review flagged operational event"] if escalated else [],
    )

    if escalated:
        resource_id = str(data.get("lay_sheet_id") or data.get("cut_order_id") or "")
        proposed = {
            "action_type": "HOLD_LAY_QC_REVIEW" if "lay_qc" in event_type else "HOLD_CUT_ORDER_AUDIT",
            "target_service": "cms",
            "target_resource_id": resource_id,
            "required_approver_role": "cutting_supervisor",
            "reason": f"Tier-1 automated gate flagged event `{event_type}` for human review.",
            "suggested_payload": data,
        }
        AIApprovalRequest.objects.create(
            tenant_id=tenant_id,
            branch_id=branch_id,
            target_service="cms",
            proposed_action=proposed,
            status=AIApprovalRequest.Status.PENDING,
            agent_name="system1_reflex",
            severity="HIGH",
            target_resource_id=resource_id or None,
            required_approver_role="cutting_supervisor",
        )

    return assessment
