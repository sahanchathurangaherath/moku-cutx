from django.db import migrations

from cutx_common.rbac.rls_sql import build_rls_migration_operation

RLS_TABLES = (
    "ai_assessments",
    "ai_deliberations",
    "ai_approval_requests",
    "ai_llm_usage_ledger",
)


class Migration(migrations.Migration):
    dependencies = [
        ("ai_assistant", "0002_rename_cutx_supervisor_defaults"),
    ]

    operations = [
        build_rls_migration_operation(RLS_TABLES),
    ]
