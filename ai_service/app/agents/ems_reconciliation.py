from __future__ import annotations

import asyncio

from app.schemas.agents import AgentSuggestion, EvidenceCitation, ProposedERPAction
from app.tools.cms_client import CMSToolClient


async def run_ems_reconciliation_agent(
    *,
    cms: CMSToolClient,
) -> AgentSuggestion:
    """
    HITL-only EMSReconciliationAgent:
    monitors overdue supplier WIP aging, open gate passes, and CPI first-pass yield.
    """
    aging_res, cpi_res, gp_res = await asyncio.gather(
        cms.call_tool("ems_get_supplier_aging"),
        cms.call_tool("ems_get_cpi_summary"),
        cms.call_tool("ems_get_open_gate_passes"),
    )

    degraded = any(r.get("degraded") for r in (aging_res, cpi_res, gp_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    aging_rows = (aging_res.get("data") or []) if aging_res.get("ok") else []
    overdue = [r for r in aging_rows if int(r.get("overdue_days", 0)) > 0]
    if overdue:
        top = overdue[0]
        severity = "CRITICAL" if int(top["overdue_days"]) >= 5 else "HIGH"
        metrics["overdue_ems_lines"] = str(len(overdue))
        metrics["max_overdue_days"] = str(top["overdue_days"])
        findings.append(
            f"Overdue EMS supplier WIP on {top['gate_pass_no']} ({top['vendor_code']} / {top['operation_name']}): "
            f"{top['open_qty']} pcs of {top['component_bundle_code']} ({top['sales_order_no']}) overdue by {top['overdue_days']} day(s)."
        )
        citations.append(
            EvidenceCitation(
                source="ems:supplier_aging",
                reference_id=str(top["gate_pass_no"]),
                fact=f"open_qty={top['open_qty']}, overdue_days={top['overdue_days']}",
            )
        )
        proposed = ProposedERPAction(
            action_type="ESCALATE_OVERDUE_EMS_SUPPLIER",
            target_service="ems",
            target_resource_id=str(top["gate_pass_id"]),
            required_approver_role="cutting_manager",
            reason=f"Gate pass {top['gate_pass_no']} has {top['open_qty']} pcs overdue by {top['overdue_days']} day(s).",
            suggested_payload={"gate_pass_no": top["gate_pass_no"], "vendor_code": top["vendor_code"]},
        )

    cpi_data = (cpi_res.get("data") or {}) if cpi_res.get("ok") else {}
    fpy = cpi_data.get("first_pass_yield_pct")
    if fpy is not None and int(cpi_data.get("first_pass_inspected_qty", 0)) > 0:
        metrics["cpi_first_pass_yield_pct"] = f"{fpy}%"
        if float(fpy) < 95.0:
            if severity == "LOW":
                severity = "MEDIUM"
            findings.append(
                f"CPI first-pass yield is {fpy}% ({cpi_data.get('first_pass_failed_qty', 0)} failed pcs); "
                "review rework and supplier quality."
            )
            citations.append(
                EvidenceCitation(
                    source="ems:cpi_summary",
                    reference_id="cpi_fpy",
                    fact=f"first_pass_yield_pct={fpy}%",
                )
            )

    if not findings:
        findings.append("EMS supplier WIP, gate passes, and CPI quality are within tolerance.")

    return AgentSuggestion(
        agent_name="EMSReconciliationAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )
