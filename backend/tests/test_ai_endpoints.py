from __future__ import annotations

from decimal import Decimal
import uuid

import pytest

from apps.cutting.models import CutOrder, Marker

pytestmark = pytest.mark.django_db


def test_ai_deliberation_ingest_and_server_side_stale_version_check(auth_client, cutting_principal) -> None:
    tid = uuid.UUID(cutting_principal.tenant_id)
    bid = uuid.UUID(cutting_principal.active_branch_id)
    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-AI-1",
        style_code="ST-AI",
        fabric_code="FAB-AI",
        marker_length_m=Decimal("5.0000"),
        marker_width_mm=1480,
        status=Marker.ApprovalStatus.ACTIVE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-AI-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-2026-999",
        style_code="ST-AI",
        fabric_code="FAB-AI",
        marker=marker,
        planned_qty=10,
        version=2,
    )

    # 1. Standalone FastAPI ai_service posts synthesis to Django
    ingest_resp = auth_client.post(
        "/api/v1/ai/deliberations/",
        {
            "question": "Audit fabric leakage for SO-2026-999",
            "conclusion": "Risk: CRITICAL | 10m unaccounted.",
            "risk_level": "critical",
            "agents_invoked": ["FabricReconciliationAgent"],
            "citations": ["cms:fabric_reconciliation:CO-AI-1"],
            "model_name": "aegis-supervisor-deterministic-v3",
            "proposed_action": {
                "action_type": "HOLD_CUT_ORDER_AUDIT",
                "target_service": "cms",
                "target_resource_id": str(co.id),
                "target_resource_version": 2,
                "required_approver_role": "cutting_manager",
                "reason": "10m unaccounted",
            },
        },
        format="json",
    )
    assert ingest_resp.status_code == 201
    approval_id = ingest_resp.json()["approval_request_id"]
    assert approval_id is not None

    # 2. ERP record mutates while awaiting approval (version 2 -> 3)
    co.version = 3
    co.save(update_fields=["version"])

    # 3. Caller approves WITHOUT sending current_resource_version -> server detects live version mismatch (409)
    decide_resp = auth_client.post(
        f"/api/v1/ai/approvals/{approval_id}/decide/",
        {"decision": "approved"},
        format="json",
    )
    assert decide_resp.status_code == 409
    assert decide_resp.json()["code"] == "APPROVAL_STALE"
    assert decide_resp.json()["current_resource_version"] == 3
