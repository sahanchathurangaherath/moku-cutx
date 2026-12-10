from django.db import migrations

from cutx_common.rbac.rls_sql import build_rls_migration_operation

RLS_TABLES = (
    "order_book_entries",
)


class Migration(migrations.Migration):
    dependencies = [
        ("order_book", "0002_orderbookentry_approval_status_and_more"),
    ]

    operations = [
        build_rls_migration_operation(RLS_TABLES),
    ]
