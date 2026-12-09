from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class EvidenceCitation(BaseModel):
    source: str
    reference_id: str
    fact: str


class ProposedERPAction(BaseModel):
    action_type: str
    target_service: str = "cms"
    target_resource_id: str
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
    token_usage: dict[str, int] = Field(default_factory=dict)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)


class AskResponse(SupervisorSynthesis):
    deliberation_id: str | None = None
    approval_request_id: str | None = None
    department: str | None = None
