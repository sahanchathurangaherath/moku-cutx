from django.db import migrations

from cutx_common.rbac.rls_sql import build_rls_migration_operation

RLS_TABLES = (
    "ems_component_routes",
    "ems_component_route_steps",
    "ems_ready_items",
    "ems_gate_passes",
    "ems_gate_pass_lines",
    "ems_gate_pass_receipts",
    "ems_gate_pass_receipt_lines",
    "ems_cpi_inspections",
)


class Migration(migrations.Migration):
    dependencies = [
        ("embellishment", "0001_initial"),
    ]

    operations = [
        build_rls_migration_operation(RLS_TABLES),
    ]
