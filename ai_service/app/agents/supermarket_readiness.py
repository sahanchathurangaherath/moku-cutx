from __future__ import annotations

import asyncio

from app.schemas.agents import AgentSuggestion, EvidenceCitation, ProposedERPAction
from app.tools.cms_client import CMSToolClient


async def run_supermarket_readiness_agent(
    *,
    cms: CMSToolClient,
) -> AgentSuggestion:
    """
    HITL-only SupermarketReadinessAgent:
    detects CutOrders with low complete-set sewing readiness due to missing/pending components.
    """
    readiness_res, tracker_res = await asyncio.gather(
        cms.call_tool("cms_get_sewing_readiness"),
        cms.call_tool("cms_get_oc_cutting_tracker"),
    )

    degraded = any(r.get("degraded") for r in (readiness_res, tracker_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    readiness_rows = (readiness_res.get("data") or []) if readiness_res.get("ok") else []
    at_risk = [
        r for r in readiness_rows
        if int(r.get("outstanding_sewing_req", 0)) > 0 and float(r.get("sewing_readiness_pct", 100)) < 80.0
    ]
    if at_risk:
        top = sorted(at_risk, key=lambda r: float(r.get("sewing_readiness_pct", 0)))[0]
        severity = "HIGH" if float(top["sewing_readiness_pct"]) < 50.0 else "MEDIUM"
        metrics["at_risk_orders_count"] = str(len(at_risk))
        metrics["lowest_sewing_readiness_pct"] = f"{top['sewing_readiness_pct']}%"
        findings.append(
            f"Sewing readiness alert on {top['cut_order_no']} ({top['sales_order_no']}): "
            f"only {top['complete_sets_ready']} matched sets ready vs {top['outstanding_sewing_req']} required "
            f"({top['sewing_readiness_pct']}%)."
        )
        citations.append(
            EvidenceCitation(
                source="cms:sewing_readiness",
                reference_id=str(top["cut_order_no"]),
                fact=f"ready={top['complete_sets_ready']}/{top['outstanding_sewing_req']} ({top['sewing_readiness_pct']}%)",
            )
        )
        proposed = ProposedERPAction(
            action_type="EXPEDITE_SUPERMARKET_MATCHING",
            target_service="cms",
            target_resource_id=str(top["cut_order_id"]),
            required_approver_role="cutting_planner",
            reason=f"Sewing readiness is {top['sewing_readiness_pct']}% on {top['cut_order_no']}; expedite pending EMS/recut components.",
            suggested_payload={"cut_order_no": top["cut_order_no"]},
        )

    if not findings:
        findings.append("Cutting Supermarket complete-set readiness is healthy across all active orders.")

    return AgentSuggestion(
        agent_name="SupermarketReadinessAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )
