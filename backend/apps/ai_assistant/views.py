from __future__ import annotations

from typing import Any

from asgiref.sync import async_to_sync
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from pydantic import BaseModel, Field
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from cutx_common.auth import CutxPrincipal
from cutx_common.rbac import RLSDispatchMixin, rls_scope
from apps.ai_assistant.graph import run_cms_rms_supervisor
from apps.ai_assistant.models import AIApprovalRequest, AIAssessment, AIDeliberation, LLMUsageLedger


class _AskInput(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)


class _ApprovalDecisionInput(BaseModel):
    decision: str
    decision_notes: str = Field(default="", max_length=1000)
    current_resource_version: int | None = None


class _ScopedAIView(RLSDispatchMixin, APIView):
    module_code = "ai"

    def _run_scoped(self, request: Request, fn):
        p: CutxPrincipal = request.user
        if p.tenant_id:
            with rls_scope(tenant_id=str(p.tenant_id), branch_id=p.active_branch_id):
                return fn()
        return fn()


class AIAskView(_ScopedAIView):
    """Run the 4-agent HITL CMS+RMS supervisor and log deliberation + pending approval draft."""

    required_permission = "ai.assistant.ask"

    @extend_schema(request=dict, responses={200: dict})
    def post(self, request: Request) -> Response:
        p: CutxPrincipal = request.user
        try:
            req_data = _AskInput(**(request.data or {}))
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        synthesis = async_to_sync(run_cms_rms_supervisor)(
            question=req_data.question,
            principal=p,
        )

        deliberation_id: str | None = None
        approval_request_id: str | None = None
        if p.tenant_id:
            def _persist() -> tuple[str | None, str | None]:
                delib = AIDeliberation.objects.create(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    created_by=p.user_id,
                    user_id=p.user_id,
                    question=req_data.question,
                    conclusion=synthesis["conclusion"],
                    citations=synthesis.get("citations", []),
                    model_name=synthesis.get("model_name", "cutx-supervisor-deterministic-v3"),
                )
                usage = synthesis.get("token_usage") or {}
                if usage.get("input_tokens") or usage.get("output_tokens"):
                    LLMUsageLedger.objects.create(
                        tenant_id=p.tenant_id,
                        branch_id=p.active_branch_id,
                        user_id=p.user_id,
                        model_name=synthesis.get("model_name", "unknown"),
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        correlation_id=request.headers.get("X-Correlation-ID"),
                    )
                approval_id: str | None = None
                proposed = synthesis.get("proposed_action")
                if proposed:
                    agents_used = synthesis.get("agents_invoked") or ["cutx_supervisor"]
                    approval = AIApprovalRequest.objects.create(
                        tenant_id=p.tenant_id,
                        branch_id=p.active_branch_id,
                        deliberation=delib,
                        target_service=proposed.get("target_service", "cms"),
                        proposed_action=proposed,
                        status=AIApprovalRequest.Status.PENDING,
                        agent_name=agents_used[0],
                        severity=str(synthesis.get("risk_level", "medium")).upper(),
                        target_resource_id=proposed.get("target_resource_id") or None,
                        target_resource_version=proposed.get("target_resource_version"),
                        required_approver_role=proposed.get("required_approver_role", "cutting_supervisor"),
                    )
                    approval_id = str(approval.id)
                return str(delib.id), approval_id

            deliberation_id, approval_request_id = self._run_scoped(request, _persist)

        return Response(
            {
                "deliberation_id": deliberation_id,
                "approval_request_id": approval_request_id,
                "department": p.active_department_code,
                **synthesis,
            }
        )


class AIAssessmentListView(_ScopedAIView):
    """List tenant-scoped Tier-1 reflex assessments."""

    required_permission = "ai.assistant.ask"

    def get(self, request: Request) -> Response:
        p: CutxPrincipal = request.user
        if not p.tenant_id:
            return Response([])

        def _list() -> Response:
            qs = AIAssessment.objects.all()
            if not p.is_super_admin:
                qs = qs.filter(tenant_id=p.tenant_id)
            rows = [
                {
                    "id": str(a.id),
                    "event_id": str(a.event_id),
                    "agent_name": a.agent_name,
                    "risk_level": a.risk_level,
                    "escalated": a.escalated,
                    "findings": a.findings,
                    "recommendations": a.recommendations,
                    "created_at": a.created_at.isoformat(),
                }
                for a in qs.order_by("-created_at")[:50]
            ]
            return Response(rows)

        return self._run_scoped(request, _list)


class AIApprovalListView(_ScopedAIView):
    """List tenant-scoped HITL approval proposals."""

    required_permission = "ai.assistant.ask"

    def get(self, request: Request) -> Response:
        p: CutxPrincipal = request.user
        if not p.tenant_id:
            return Response([])

        def _list() -> Response:
            qs = AIApprovalRequest.objects.all()
            if not p.is_super_admin:
                qs = qs.filter(tenant_id=p.tenant_id)
            rows = [
                {
                    "id": str(r.id),
                    "deliberation_id": str(r.deliberation_id) if r.deliberation_id else None,
                    "target_service": r.target_service,
                    "agent_name": r.agent_name,
                    "severity": r.severity,
                    "target_resource_id": r.target_resource_id,
                    "target_resource_version": r.target_resource_version,
                    "required_approver_role": r.required_approver_role,
                    "proposed_action": r.proposed_action,
                    "status": r.status,
                    "decided_by": str(r.decided_by) if r.decided_by else None,
                    "decided_at": r.decided_at.isoformat() if r.decided_at else None,
                    "decision_notes": r.decision_notes,
                    "created_at": r.created_at.isoformat(),
                }
                for r in qs.order_by("-created_at")[:50]
            ]
            return Response(rows)

        return self._run_scoped(request, _list)


class AIApprovalDecideView(_ScopedAIView):
    """Approve or reject a pending AI proposal with stale-state version verification."""

    required_permission = "ai.approval.decide"

    def post(self, request: Request, approval_id: str) -> Response:
        p: CutxPrincipal = request.user
        if not p.tenant_id:
            return Response({"detail": "Tenant context required."}, status=status.HTTP_400_BAD_REQUEST)

        payload = request.data or {}
        decision = payload.get("decision")
        if decision not in ("approved", "rejected"):
            return Response(
                {"detail": "decision must be 'approved' or 'rejected'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        decision_notes = str(payload.get("decision_notes") or "")[:1000]
        current_version = payload.get("current_resource_version")

        def _decide() -> Response:
            with transaction.atomic():
                qs = AIApprovalRequest.objects.select_for_update().filter(
                    id=approval_id,
                    status=AIApprovalRequest.Status.PENDING,
                )
                if not p.is_super_admin:
                    qs = qs.filter(tenant_id=p.tenant_id)
                row = qs.first()
                if row is None:
                    return Response(
                        {"detail": "Pending approval request not found for your tenant."},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                live_version = current_version
                if live_version is None and row.target_resource_id and row.target_service == "cms":
                    from apps.cutting.models import CutOrder

                    co = CutOrder.objects.filter(id=row.target_resource_id, tenant_id=row.tenant_id).only("version").first()
                    if co is not None:
                        live_version = co.version

                if (
                    decision == "approved"
                    and row.target_resource_version is not None
                    and live_version is not None
                    and int(row.target_resource_version) != int(live_version)
                ):
                    row.status = AIApprovalRequest.Status.STALE
                    row.decided_by = p.user_id
                    row.decided_at = timezone.now()
                    row.decision_notes = (
                        f"Stale state: expected version {row.target_resource_version}, live version {live_version}."
                    )
                    row.save(update_fields=["status", "decided_by", "decided_at", "decision_notes", "updated_at"])
                    return Response(
                        {
                            "code": "APPROVAL_STALE",
                            "expected_version": row.target_resource_version,
                            "current_resource_version": int(live_version),
                            "message": "ERP record changed since AI suggestion was created. Re-run analysis.",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                row.status = decision
                row.decided_by = p.user_id
                row.decided_at = timezone.now()
                row.decision_notes = decision_notes
                row.save(update_fields=["status", "decided_by", "decided_at", "decision_notes", "updated_at"])
                return Response(
                    {
                        "id": str(row.id),
                        "target_service": row.target_service,
                        "proposed_action": row.proposed_action,
                        "status": row.status,
                        "decided_by": str(row.decided_by),
                        "decided_at": row.decided_at.isoformat(),
                        "decision_notes": row.decision_notes,
                    }
                )

        return self._run_scoped(request, _decide)


class AIDeliberationIngestView(_ScopedAIView):
    """
    Persist a SupervisorSynthesis produced by the standalone FastAPI `ai_service`
    into Django Postgres (AIDeliberation + LLMUsageLedger + pending AIApprovalRequest).
    """

    required_permission = "ai.assistant.ask"

    @extend_schema(request=dict, responses={201: dict})
    def post(self, request: Request) -> Response:
        p: CutxPrincipal = request.user
        if not p.tenant_id:
            return Response({"detail": "Tenant context required."}, status=status.HTTP_400_BAD_REQUEST)

        synthesis = request.data or {}
        question = str(synthesis.get("question") or "").strip()
        conclusion = str(synthesis.get("conclusion") or "").strip()
        if not question or not conclusion:
            return Response(
                {"detail": "Both 'question' and 'conclusion' are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        def _persist() -> tuple[str, str | None]:
            with transaction.atomic():
                delib = AIDeliberation.objects.create(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    created_by=p.user_id,
                    user_id=p.user_id,
                    question=question,
                    conclusion=conclusion,
                    citations=synthesis.get("citations") or [],
                    model_name=str(synthesis.get("model_name") or "cutx-supervisor-deterministic-v3"),
                )
                usage = synthesis.get("token_usage") or {}
                if usage.get("input_tokens") or usage.get("output_tokens"):
                    LLMUsageLedger.objects.create(
                        tenant_id=p.tenant_id,
                        branch_id=p.active_branch_id,
                        user_id=p.user_id,
                        model_name=delib.model_name,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        correlation_id=request.headers.get("X-Correlation-ID"),
                    )
                approval_id: str | None = None
                proposed = synthesis.get("proposed_action")
                if proposed:
                    agents_used = synthesis.get("agents_invoked") or ["cutx_supervisor"]
                    approval = AIApprovalRequest.objects.create(
                        tenant_id=p.tenant_id,
                        branch_id=p.active_branch_id,
                        deliberation=delib,
                        target_service=proposed.get("target_service", "cms"),
                        proposed_action=proposed,
                        status=AIApprovalRequest.Status.PENDING,
                        agent_name=agents_used[0],
                        severity=str(synthesis.get("risk_level", "medium")).upper(),
                        target_resource_id=proposed.get("target_resource_id") or None,
                        target_resource_version=proposed.get("target_resource_version"),
                        required_approver_role=proposed.get("required_approver_role", "cutting_supervisor"),
                    )
                    approval_id = str(approval.id)
                return str(delib.id), approval_id

        delib_id, approval_id = self._run_scoped(request, _persist)
        return Response(
            {"deliberation_id": delib_id, "approval_request_id": approval_id},
            status=status.HTTP_201_CREATED,
        )
