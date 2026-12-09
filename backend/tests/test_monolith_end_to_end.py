from __future__ import annotations

from decimal import Decimal
import uuid

from django.core.management import call_command
import pytest
from rest_framework.test import APIClient

from apps.cutting.models import (
    Cut,
    CutOrder,
    FabricRoll,
    LayExecution,
    LaySheet,
    LaySheetRollLine,
    Marker,
    RollLedger,
)
from apps.identity.models import Company

pytestmark = pytest.mark.django_db


def test_monolith_login_order_book_ai_ask_and_hitl_stale_guard(monkeypatch) -> None:
    monkeypatch.setenv("DISABLE_GEMINI", "1")
    monkeypatch.setenv("DISABLE_OLLAMA", "1")

    # 1. Seed multi-tenant demo users, roles, and order book
    call_command("seed_rbac")

    # 2. Login via unified monolith endpoint to get real RS256 JWT
    anon = APIClient()
    login_resp = anon.post(
        "/api/v1/core/auth/login/",
        {"email": "cutting.sup@acme.local", "password": "Test@1234"},
        format="json",
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]
    assert token

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    # 3. CMS Order Book hides commercial unit_fob_usd column
    ob_resp = client.get("/api/v1/cms/order-book/")
    assert ob_resp.status_code == 200
    orders = ob_resp.json()
    assert len(orders) >= 1
    assert "unit_fob_usd" not in orders[0]

    # 4. Create fabric leakage scenario under Acme tenant
    acme = Company.objects.get(code="ACME")
    tid = acme.id
    bid = uuid.UUID(login_resp.json()["context"]["active_branch_id"])

    marker = Marker.objects.create(
        tenant_id=tid,
        branch_id=bid,
        marker_code="MK-MONO-1",
        style_code="ST-MONO",
        fabric_code="FAB-MONO",
        marker_length_m=Decimal("5.0000"),
        marker_end_allowance_cm=Decimal("2.54"),
        marker_width_mm=1480,
        status=Marker.ApprovalStatus.ACTIVE,
    )
    co = CutOrder.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order_no="CO-MONO-1",
        order_book_id=uuid.uuid4(),
        sales_order_no="SO-2026-221",
        style_code="ST-MONO",
        fabric_code="FAB-MONO",
        marker=marker,
        planned_qty=100,
        version=3,
    )
    cut = Cut.objects.create(tenant_id=tid, branch_id=bid, cut_order=co, cut_no=1, marker=marker, ply_count=10)
    roll = FabricRoll.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll_code="R-MONO-1",
        fabric_code="FAB-MONO",
        tag_length_m=Decimal("100.0000"),
        available_length_m=Decimal("35.0000"),
        status=FabricRoll.Status.AVAILABLE,
    )
    sheet = LaySheet.objects.create(
        tenant_id=tid,
        branch_id=bid,
        cut_order=co,
        cut=cut,
        cut_no=1,
        version_no=1,
        is_active_version=True,
    )
    LaySheetRollLine.objects.create(
        tenant_id=tid, branch_id=bid, lay_sheet=sheet, roll=roll, sequence_no=1, ply_count=10, qty_m=Decimal("65.0000")
    )
    LayExecution.objects.create(
        tenant_id=tid, branch_id=bid, lay_sheet=sheet, actual_ply_count=10, leftover_balance_length_m=Decimal("5.0000")
    )
    RollLedger.objects.create(
        tenant_id=tid,
        branch_id=bid,
        roll=roll,
        entry_type=RollLedger.EntryType.ISSUE,
        delta_length_m=Decimal("-65.0000"),
        balance_after_m=Decimal("35.0000"),
        reference_no=co.cut_order_no,
    )

    # 5. Ask the unified AI supervisor -> creates a pending HITL approval request
    ask_resp = client.post(
        "/api/v1/ai/ask/",
        {"question": "Audit fabric leakage for SO-2026-221"},
        format="json",
    )
    assert ask_resp.status_code == 200
    ask_data = ask_resp.json()
    assert ask_data["risk_level"] == "critical"
    assert ask_data["agents_invoked"] == ["FabricReconciliationAgent"]
    assert ask_data["proposed_action"]["action_type"] == "HOLD_CUT_ORDER_AUDIT"
    approval_id = ask_data["approval_request_id"]
    assert approval_id is not None

    # 6. Stale-state guard returns 409 when ERP version changed while waiting for approval
    stale_resp = client.post(
        f"/api/v1/ai/approvals/{approval_id}/decide/",
        {"decision": "approved", "current_resource_version": 99},
        format="json",
    )
    assert stale_resp.status_code == 409
    assert stale_resp.json()["code"] == "APPROVAL_STALE"

    # 7. Fresh proposal approves cleanly with audit notes
    ask_resp_2 = client.post(
        "/api/v1/ai/ask/",
        {"question": "Audit fabric leakage for SO-2026-221"},
        format="json",
    )
    approval_id_2 = ask_resp_2.json()["approval_request_id"]
    ok_resp = client.post(
        f"/api/v1/ai/approvals/{approval_id_2}/decide/",
        {"decision": "approved", "current_resource_version": 3, "decision_notes": "Confirmed audit hold"},
        format="json",
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "approved"
    assert ok_resp.json()["decision_notes"] == "Confirmed audit hold"
