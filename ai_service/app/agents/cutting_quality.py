from __future__ import annotations

import asyncio

from app.schemas.agents import AgentSuggestion, EvidenceCitation, ProposedERPAction
from app.tools.cms_client import CMSToolClient


async def run_cutting_quality_agent(
    *,
    cms: CMSToolClient,
) -> AgentSuggestion:
    """Audits Lay QC holds, Panel QC failures, and open Recut requests."""
    lay_qc_res, panel_qc_res, recut_res = await asyncio.gather(
        cms.call_tool("cms_list_lay_qc"),
        cms.call_tool("cms_list_panel_qc"),
        cms.call_tool("cms_list_recuts"),
    )

    degraded = any(r.get("degraded") for r in (lay_qc_res, panel_qc_res, recut_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    lay_qcs = (lay_qc_res.get("data") or []) if lay_qc_res.get("ok") else []
    failed_lays = [q for q in lay_qcs if q.get("result") in ("FAILED", "HOLD")]
    if failed_lays:
        severity = "HIGH"
        metrics["blocked_lay_qc_count"] = str(len(failed_lays))
        findings.append(f"{len(failed_lays)} lay sheet(s) blocked by FAILED/HOLD Lay QC.")
        citations.append(
            EvidenceCitation(
                source="cms:lay_qc",
                reference_id=str(failed_lays[0].get("id", "lay_qc")),
                fact=f"result={failed_lays[0].get('result')}",
            )
        )

    panel_qcs = (panel_qc_res.get("data") or []) if panel_qc_res.get("ok") else []
    failed_panels = [q for q in panel_qcs if q.get("result") == "FAILED"]
    if failed_panels:
        if severity == "LOW":
            severity = "MEDIUM"
        metrics["failed_panel_qc_count"] = str(len(failed_panels))
        findings.append(f"{len(failed_panels)} panel QC inspection(s) failed; recut review needed.")

    recuts = (recut_res.get("data") or []) if recut_res.get("ok") else []
    open_recuts = [r for r in recuts if r.get("status") in ("OPEN", "PENDING")]
    if open_recuts:
        top_r = open_recuts[0]
        if severity == "LOW":
            severity = "MEDIUM"
        metrics["open_recut_requests"] = str(len(open_recuts))
        findings.append(f"{len(open_recuts)} open recut request(s) awaiting matching-shade roll allocation.")
        citations.append(
            EvidenceCitation(
                source="cms:recuts",
                reference_id=str(top_r.get("id", "recut")),
                fact=f"status={top_r.get('status')}",
            )
        )
        proposed = ProposedERPAction(
            action_type="ALLOCATE_RECUT_SHADE_ROLL",
            target_resource_id=str(top_r.get("id", "")),
            required_approver_role="cutting_supervisor",
            reason="Open recut request requires matching shade/width roll allocation.",
            suggested_payload={"recut_id": str(top_r.get("id", ""))},
        )

    if not findings:
        findings.append("No Lay QC holds, failed Panel QC records, or open Recut requests.")

    return AgentSuggestion(
        agent_name="CuttingQualityAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )
