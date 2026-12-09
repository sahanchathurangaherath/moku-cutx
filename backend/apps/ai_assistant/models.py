from __future__ import annotations

from django.db import models

from aegis_common.models import TenantBranchScopedModel


class AIAssessment(TenantBranchScopedModel):
    """Tier-1 reflex assessment generated from CMS operational events."""

    event_id = models.UUIDField(db_index=True)
    agent_name = models.CharField(max_length=64, default="system1_reflex")
    risk_level = models.CharField(max_length=16, default="low")
    escalated = models.BooleanField(default=False)
    findings = models.JSONField(default=dict, blank=True)
    recommendations = models.JSONField(default=list, blank=True)
    model_version = models.CharField(max_length=64, default="reflex-v1")

    class Meta:
        db_table = "ai_assessments"
        ordering = ["-created_at"]


class AIDeliberation(TenantBranchScopedModel):
    """Multi-agent executive synthesis saved per `/api/v1/ai/ask/` request."""

    user_id = models.UUIDField(null=True, blank=True)
    question = models.TextField()
    conclusion = models.TextField()
    citations = models.JSONField(default=list, blank=True)
    model_name = models.CharField(max_length=64, default="aegis-supervisor-deterministic-v3")

    class Meta:
        db_table = "ai_deliberations"
        ordering = ["-created_at"]


class AIApprovalRequest(TenantBranchScopedModel):
    """Human-in-the-Loop (HITL) advisory action awaiting authorized approval."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        STALE = "stale", "Stale"

    deliberation = models.ForeignKey(
        AIDeliberation,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="approval_requests",
    )
    target_service = models.CharField(max_length=64, default="cms")
    proposed_action = models.JSONField(default=dict)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING)
    agent_name = models.CharField(max_length=64, default="aegis_supervisor")
    severity = models.CharField(max_length=16, default="MEDIUM")
    target_resource_id = models.CharField(max_length=128, null=True, blank=True)
    target_resource_version = models.IntegerField(null=True, blank=True)
    required_approver_role = models.CharField(max_length=64, default="cutting_supervisor")
    decided_by = models.UUIDField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "ai_approval_requests"
        ordering = ["-created_at"]


class LLMUsageLedger(TenantBranchScopedModel):
    """Per-tenant outbound LLM token usage ledger."""

    user_id = models.UUIDField(null=True, blank=True)
    model_name = models.CharField(max_length=64)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    correlation_id = models.CharField(max_length=128, null=True, blank=True)

    class Meta:
        db_table = "ai_llm_usage_ledger"
        ordering = ["-created_at"]
