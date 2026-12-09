from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    endpoint: str
    required_module: str
    required_permission: str


TOOL_CATALOG: dict[str, ToolSpec] = {
    "cms_get_fabric_reconciliation": ToolSpec(
        name="cms_get_fabric_reconciliation",
        endpoint="/api/v1/cms/analytics/fabric-reconciliation/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_get_cut_to_bundle_audit": ToolSpec(
        name="cms_get_cut_to_bundle_audit",
        endpoint="/api/v1/cms/analytics/cut-to-bundle-audit/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_get_scrap_anomalies": ToolSpec(
        name="cms_get_scrap_anomalies",
        endpoint="/api/v1/cms/analytics/scrap-anomalies/",
        required_module="cms",
        required_permission="cms.roll.view",
    ),
    "cms_list_variances": ToolSpec(
        name="cms_list_variances",
        endpoint="/api/v1/cms/variances/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_list_cost_comparisons": ToolSpec(
        name="cms_list_cost_comparisons",
        endpoint="/api/v1/cms/cost-comparisons/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_list_rolls": ToolSpec(
        name="cms_list_rolls",
        endpoint="/api/v1/cms/rolls/",
        required_module="cms",
        required_permission="cms.roll.view",
    ),
    "cms_list_lay_qc": ToolSpec(
        name="cms_list_lay_qc",
        endpoint="/api/v1/cms/lay-qc/",
        required_module="cms",
        required_permission="cms.qc.view",
    ),
    "cms_list_panel_qc": ToolSpec(
        name="cms_list_panel_qc",
        endpoint="/api/v1/cms/panel-qc/",
        required_module="cms",
        required_permission="cms.qc.view",
    ),
    "cms_list_recuts": ToolSpec(
        name="cms_list_recuts",
        endpoint="/api/v1/cms/recuts/",
        required_module="cms",
        required_permission="cms.qc.view",
    ),
    "cms_find_recut_matching_rolls": ToolSpec(
        name="cms_find_recut_matching_rolls",
        endpoint="/api/v1/cms/analytics/recut-matching-rolls/",
        required_module="cms",
        required_permission="cms.roll.view",
    ),
    "cms_list_component_bundles": ToolSpec(
        name="cms_list_component_bundles",
        endpoint="/api/v1/cms/component-bundles/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "ems_get_open_gate_passes": ToolSpec(
        name="ems_get_open_gate_passes",
        endpoint="/api/v1/ems/gate-passes/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "ems_get_supplier_aging": ToolSpec(
        name="ems_get_supplier_aging",
        endpoint="/api/v1/ems/analytics/supplier-aging/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "ems_get_cpi_summary": ToolSpec(
        name="ems_get_cpi_summary",
        endpoint="/api/v1/ems/analytics/cpi-summary/",
        required_module="cms",
        required_permission="cms.qc.view",
    ),
    "cms_get_sewing_readiness": ToolSpec(
        name="cms_get_sewing_readiness",
        endpoint="/api/v1/cms/reports/sewing-readiness/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
    "cms_get_oc_cutting_tracker": ToolSpec(
        name="cms_get_oc_cutting_tracker",
        endpoint="/api/v1/cms/reports/oc-cutting-tracker/",
        required_module="cms",
        required_permission="cms.cut_order.view",
    ),
}
