from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class EvidenceCitation(BaseModel):
    source: str = Field(..., description="MCP tool or ERP source name, e.g. cms:fabric_reconciliation")
    reference_id: str = Field(..., description="Order, CutOrder, Roll, or Bundle identifier")
    fact: str = Field(..., description="Verified deterministic fact from ERP data")


class ProposedERPAction(BaseModel):
    action_type: Literal[
        "HOLD_CUT_ORDER_AUDIT",
        "APPROVE_REOPTIMIZATION",
        "ASSIGN_RECUT_ROLL",
        "HOLD_LAY_QC_REVIEW",
        "FLAG_BUNDLE_DISCREPANCY",
        "NO_ACTION_INFO_ONLY",
    ]
    target_service: Literal["cms"] = "cms"
    target_resource_id: str = ""
    target_resource_version: int | None = None
    required_approver_role: str = "cutting_supervisor"
    reason: str
    suggested_payload: dict[str, Any] = Field(default_factory=dict)


class AgentSuggestion(BaseModel):
    agent_name: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "LOW"
    findings: list[str] = Field(default_factory=list)
    metrics: dict[str, str] = Field(default_factory=dict)
    citations: list[EvidenceCitation] = Field(default_factory=list)
    proposed_action: ProposedERPAction | None = None
    degraded: bool = False


class SupervisorSynthesis(BaseModel):
    question: str
    target_sales_order: str | None = None
    risk_level: Literal["low", "medium", "high", "critical"] = "low"
    degraded: bool = False
    model_name: str = "aegis-supervisor-deterministic-v3"
    agents_invoked: list[str] = Field(default_factory=list)
    conclusion: str
    findings: list[str] = Field(default_factory=list)
    metrics: dict[str, str] = Field(default_factory=dict)
    citations: list[str] = Field(default_factory=list)
    structured_citations: list[EvidenceCitation] = Field(default_factory=list)
    proposed_action: dict[str, Any] | None = None
    token_usage: dict[str, int] = Field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
