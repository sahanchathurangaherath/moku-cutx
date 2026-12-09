from __future__ import annotations

import asyncio
import re
from typing import Any, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

from app.agents.cutting_quality import run_cutting_quality_agent
from app.agents.ems_reconciliation import run_ems_reconciliation_agent
from app.agents.fabric_reconciliation import run_fabric_reconciliation_agent
from app.agents.rsms_planning import run_rsms_planning_agent
from app.agents.supermarket_readiness import run_supermarket_readiness_agent
from app.config import Settings
from app.llm.gateway import synthesize_executive_brief
from app.schemas.agents import AgentSuggestion, EvidenceCitation, ProposedERPAction, SupervisorSynthesis
from app.tools.cms_client import CMSToolClient

_SO_PATTERN = re.compile(r"\bSO-\d{4}-\d+\b", re.IGNORECASE)
_SEVERITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


def extract_sales_order(question: str) -> str | None:
    match = _SO_PATTERN.search(question or "")
    return match.group(0).upper() if match else None


class AegisGraphState(TypedDict, total=False):
    question: str
    cms: CMSToolClient
    http_client: httpx.AsyncClient
    settings: Settings
    target_so: str | None
    routes: list[str]
    suggestions: list[dict[str, Any]]
    synthesis: dict[str, Any]


def route_intent(state: AegisGraphState) -> dict[str, Any]:
    """Deterministic intent router — picks specialist agents without wasting an LLM call."""
    q = (state.get("question") or "").lower()
    target_so = extract_sales_order(state.get("question") or "")
    routes: list[str] = []

    if any(k in q for k in ("leak", "reconcil", "theft", "shrink", "scrap", "end-bit", "bundle", "missing", "audit")):
        routes.append("fabric_reconciliation")
    if any(k in q for k in ("roll", "rsms", "lay", "variance", "reopt", "marker", "sequence", "cost", "save")):
        routes.append("rsms_planning")
    if any(k in q for k in ("qc", "quality", "recut", "defect", "shade", "fail", "hold")):
        routes.append("cutting_quality")
    if any(k in q for k in ("embellish", "ems", "gate pass", "cpi", "supplier", "rework", "print", "embroid")):
        routes.append("ems_reconciliation")
    if any(k in q for k in ("supermarket", "sewing", "readiness", "set", "match", "line", "kpi")):
        routes.append("supermarket_readiness")

    if not routes:
        routes = [
            "fabric_reconciliation",
            "rsms_planning",
            "cutting_quality",
            "ems_reconciliation",
            "supermarket_readiness",
        ]

    return {"target_so": target_so, "routes": routes, "suggestions": []}


async def run_specialists_node(state: AegisGraphState) -> dict[str, Any]:
    """Execute all routed specialist agents concurrently using asyncio.gather."""
    cms = state["cms"]
    target_so = state.get("target_so")
    routes = state.get("routes") or []

    tasks = []
    for route in routes:
        if route == "fabric_reconciliation":
            tasks.append(run_fabric_reconciliation_agent(cms=cms, target_so=target_so))
        elif route == "rsms_planning":
            tasks.append(run_rsms_planning_agent(cms=cms))
        elif route == "cutting_quality":
            tasks.append(run_cutting_quality_agent(cms=cms))
        elif route == "ems_reconciliation":
            tasks.append(run_ems_reconciliation_agent(cms=cms))
        elif route == "supermarket_readiness":
            tasks.append(run_supermarket_readiness_agent(cms=cms))

    results: list[AgentSuggestion] = await asyncio.gather(*tasks) if tasks else []
    return {"suggestions": [r.model_dump() for r in results]}


async def synthesize_hitl_node(state: AegisGraphState) -> dict[str, Any]:
    suggestions = [AgentSuggestion(**raw) for raw in state.get("suggestions") or []]
    top_severity = "LOW"
    degraded = False
    agents_invoked: list[str] = []
    all_findings: list[str] = []
    all_metrics: dict[str, str] = {}
    all_structured_citations: list[EvidenceCitation] = []
    flat_citations: list[str] = []
    top_proposal: ProposedERPAction | None = None

    for s in suggestions:
        agents_invoked.append(s.agent_name)
        degraded = degraded or s.degraded
        all_findings.extend(s.findings)
        all_metrics.update(s.metrics)
        all_structured_citations.extend(s.citations)
        flat_citations.extend([f"{c.source}:{c.reference_id}" for c in s.citations])
        if _SEVERITY_RANK[s.severity] > _SEVERITY_RANK[top_severity]:
            top_severity = s.severity
            if s.proposed_action is not None:
                top_proposal = s.proposed_action
        elif top_proposal is None and s.proposed_action is not None:
            top_proposal = s.proposed_action

    risk_level = top_severity.lower()
    llm_res = await synthesize_executive_brief(
        state["http_client"],
        settings=state["settings"],
        question=state["question"],
        risk_level=risk_level,
        findings=all_findings,
        citations=flat_citations,
        use_pro_tier=(top_severity == "CRITICAL"),
    )

    synthesis = SupervisorSynthesis(
        question=state["question"],
        target_sales_order=state.get("target_so"),
        risk_level=risk_level,  # type: ignore[arg-type]
        degraded=degraded,
        model_name=llm_res.model_name,
        agents_invoked=agents_invoked,
        conclusion=llm_res.text,
        findings=all_findings,
        metrics=all_metrics,
        citations=flat_citations,
        structured_citations=all_structured_citations,
        proposed_action=top_proposal.model_dump() if top_proposal else None,
        token_usage={"input_tokens": llm_res.input_tokens, "output_tokens": llm_res.output_tokens},
    )
    return {"synthesis": synthesis.model_dump()}


def build_supervisor_graph():
    builder = StateGraph(AegisGraphState)
    builder.add_node("route_intent", route_intent)
    builder.add_node("run_specialists", run_specialists_node)
    builder.add_node("synthesize_hitl", synthesize_hitl_node)
    builder.add_edge(START, "route_intent")
    builder.add_edge("route_intent", "run_specialists")
    builder.add_edge("run_specialists", "synthesize_hitl")
    builder.add_edge("synthesize_hitl", END)
    return builder.compile()


async def run_cms_rms_supervisor(
    *,
    graph,
    http_client: httpx.AsyncClient,
    settings: Settings,
    cms: CMSToolClient,
    question: str,
) -> dict[str, Any]:
    initial_state: AegisGraphState = {
        "question": question,
        "cms": cms,
        "http_client": http_client,
        "settings": settings,
    }
    final_state = await graph.ainvoke(initial_state, config={"recursion_limit": 6})
    return final_state["synthesis"]
