from __future__ import annotations

import asyncio

from app.schemas.agents import AgentSuggestion, EvidenceCitation, ProposedERPAction
from app.tools.cms_client import CMSToolClient


async def run_fabric_reconciliation_agent(
    *,
    cms: CMSToolClient,
    target_so: str | None,
) -> AgentSuggestion:
    """Audits Issued vs Expected vs End-Bits vs Scrap and Cut-to-Bundle pieces concurrently."""
    args = {"sales_order_no": target_so} if target_so else {}
    fab_res, bnd_res, scrap_res = await asyncio.gather(
        cms.call_tool("cms_get_fabric_reconciliation", args),
        cms.call_tool("cms_get_cut_to_bundle_audit", args),
        cms.call_tool("cms_get_scrap_anomalies", {"days": 30}),
    )

    degraded = any(r.get("degraded") for r in (fab_res, bnd_res, scrap_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    fab_rows = (fab_res.get("data") or []) if fab_res.get("ok") else []
    flagged_fab = [r for r in fab_rows if r.get("exceeds_threshold")]
    if flagged_fab:
        top = flagged_fab[0]
        severity = "CRITICAL" if abs(float(top.get("unaccounted_pct", 0))) >= 5.0 else "HIGH"
        metrics["unaccounted_m"] = str(top.get("unaccounted_m", "0.0000"))
        metrics["unaccounted_pct"] = f"{top.get('unaccounted_pct', '0.00')}%"
        findings.append(
            f"Fabric leakage alert on {top['cut_order_no']} ({top['sales_order_no']}): "
            f"{top['unaccounted_m']}m ({top['unaccounted_pct']}%) unaccounted "
            f"[Issued {top['issued_m']}m, Expected {top['expected_used_m']}m, "
            f"Returned {top['returned_end_bit_m']}m, Scrap {top['scrap_m']}m]."
        )
        citations.append(
            EvidenceCitation(
                source="cms:fabric_reconciliation",
                reference_id=top["cut_order_no"],
                fact=f"unaccounted={top['unaccounted_m']}m ({top['unaccounted_pct']}%)",
            )
        )
        proposed = ProposedERPAction(
            action_type="HOLD_CUT_ORDER_AUDIT",
            target_resource_id=str(top["cut_order_id"]),
            target_resource_version=top.get("cut_order_version"),
            required_approver_role="cutting_manager",
            reason=f"Unaccounted fabric gap of {top['unaccounted_m']}m ({top['unaccounted_pct']}%) on {top['cut_order_no']}.",
            suggested_payload={"cut_order_no": top["cut_order_no"], "recommended_status": "hold"},
        )

    bnd_rows = (bnd_res.get("data") or []) if bnd_res.get("ok") else []
    flagged_bnd = [r for r in bnd_rows if r.get("exceeds_threshold")]
    if flagged_bnd:
        top_b = flagged_bnd[0]
        if severity == "LOW":
            severity = "HIGH"
        metrics["missing_pieces"] = str(top_b.get("missing_pieces", 0))
        findings.append(
            f"Cut-to-bundle gap on {top_b['cut_order_no']}: {top_b['missing_pieces']} pieces missing "
            f"(cut {top_b['cut_pieces']} vs bundled {top_b['bundled_pieces']})."
        )
        citations.append(
            EvidenceCitation(
                source="cms:cut_to_bundle_audit",
                reference_id=top_b["cut_order_no"],
                fact=f"missing_pieces={top_b['missing_pieces']}",
            )
        )

    scrap_rows = (scrap_res.get("data") or []) if scrap_res.get("ok") else []
    if scrap_rows:
        top_s = scrap_rows[0]
        if severity == "LOW":
            severity = "MEDIUM"
        metrics["top_scrap_m"] = str(top_s.get("scrap_m", "0"))
        findings.append(
            f"Scrap spike: {top_s.get('scrap_m')}m recorded across {top_s.get('entries')} entries in last 30 days."
        )
        citations.append(
            EvidenceCitation(
                source="cms:scrap_anomalies",
                reference_id=str(top_s.get("branch_id", "branch")),
                fact=f"scrap_m={top_s.get('scrap_m')}",
            )
        )

    if not findings:
        findings.append("Fabric reconciliation, cut-to-bundle counts, and scrap trends are within tolerance.")

    return AgentSuggestion(
        agent_name="FabricReconciliationAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )
