from django.db import migrations

from cutx_common.rbac.rls_sql import build_rls_migration_operation

RLS_TABLES = (
    "stored_files",
)


class Migration(migrations.Migration):
    dependencies = [
        ("files", "0001_initial"),
    ]

    operations = [
        build_rls_migration_operation(RLS_TABLES),
    ]
