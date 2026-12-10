from django.db import migrations

from cutx_common.rbac.rls_sql import build_rls_migration_operation

RLS_TABLES = (
    "cut_bundles",
    "outbox_events",
    "garment_bundles",
    "component_bundles",
    "bundle_movement_ledger",
    "barcode_reprint_logs",
    "lay_qc_inspections",
    "lay_executions",
    "variance_records",
    "reoptimization_runs",
    "cut_batches",
    "cut_panel_qc",
    "recut_requests",
    "lay_spreading_roll_usages",
    "cut_batch_component_outputs",
    "fabric_pools",
    "fabric_allocations",
    "fabric_rolls",
    "roll_inspections",
    "roll_ledger",
    "lay_sheets",
    "lay_sheet_roll_lines",
    "cost_comparisons",
    "markers",
    "marker_points",
    "marker_ratios",
    "mini_markers",
    "marker_components",
    "rsms_optimization_policies",
    "fabric_pickup_lists",
    "fabric_pickup_lines",
    "roll_substitution_logs",
    "recut_lines",
    "recut_dockets",
    "replacement_links",
    "supermarket_stocks",
    "sewing_issues",
    "sewing_issue_lines",
    "supermarket_movement_ledger",
    "cutting_tables",
    "plant_holidays",
    "table_day_overrides",
    "order_clubs",
    "order_club_members",
    "cut_orders",
    "cuts",
    "cut_dockets",
    "cut_docket_segments",
)


class Migration(migrations.Migration):
    dependencies = [
        ("cutting", "0007_cutdocketsegment_cut_minutes_and_more"),
    ]

    operations = [
        build_rls_migration_operation(RLS_TABLES),
    ]
