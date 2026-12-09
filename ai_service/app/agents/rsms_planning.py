from __future__ import annotations

import asyncio

from app.schemas.agents import AgentSuggestion, EvidenceCitation, ProposedERPAction
from app.tools.cms_client import CMSToolClient


async def run_rsms_planning_agent(
    *,
    cms: CMSToolClient,
) -> AgentSuggestion:
    """Evaluates roll variances, cost-comparison savings, and available inventory."""
    var_res, cost_res, roll_res = await asyncio.gather(
        cms.call_tool("cms_list_variances"),
        cms.call_tool("cms_list_cost_comparisons"),
        cms.call_tool("cms_list_rolls"),
    )

    degraded = any(r.get("degraded") for r in (var_res, cost_res, roll_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    variances = (var_res.get("data") or []) if var_res.get("ok") else []
    high_vars = [v for v in variances if abs(float(v.get("variance_percent", 0))) >= 3.0]
    if high_vars:
        top_v = high_vars[0]
        severity = "HIGH" if abs(float(top_v.get("variance_percent", 0))) >= 5.0 else "MEDIUM"
        metrics["max_roll_variance_pct"] = f"{top_v['variance_percent']}%"
        findings.append(
            f"Roll length variance of {top_v['variance_m']}m ({top_v['variance_percent']}%) detected; "
            "re-optimization of remaining planned lays is recommended."
        )
        citations.append(
            EvidenceCitation(
                source="cms:variances",
                reference_id=str(top_v.get("id", "variance")),
                fact=f"variance={top_v['variance_m']}m ({top_v['variance_percent']}%)",
            )
        )
        proposed = ProposedERPAction(
            action_type="TRIGGER_REOPTIMIZATION_DRAFT",
            target_resource_id=str(top_v.get("lay_sheet", top_v.get("id", ""))),
            required_approver_role="cutting_planner",
            reason=f"Roll variance {top_v['variance_percent']}% exceeds 3% threshold.",
            suggested_payload={"lay_sheet_id": str(top_v.get("lay_sheet", ""))},
        )

    costs = (cost_res.get("data") or []) if cost_res.get("ok") else []
    if costs:
        latest = costs[0]
        metrics["latest_rsms_saving_pct"] = f"{latest.get('saving_percent', '0.00')}%"
        findings.append(
            f"Latest RSMS cost comparison saved {latest.get('saving_amount')} {latest.get('currency', 'USD')} "
            f"({latest.get('saving_percent')}%)."
        )
        citations.append(
            EvidenceCitation(
                source="cms:cost_comparisons",
                reference_id=str(latest.get("id", "cost")),
                fact=f"saving_pct={latest.get('saving_percent')}%",
            )
        )

    rolls = (roll_res.get("data") or []) if roll_res.get("ok") else []
    available_rolls = [r for r in rolls if r.get("status") == "available"]
    metrics["available_rolls_count"] = str(len(available_rolls))

    if not findings:
        findings.append(f"RSMS inventory healthy: {len(available_rolls)} available rolls, no severe roll variances.")

    return AgentSuggestion(
        agent_name="RSMSPlanningAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )
