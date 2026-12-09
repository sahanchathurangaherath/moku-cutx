from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from django.db import connection, transaction


@contextmanager
def rls_scope(*, tenant_id: str, branch_id: str | None = None) -> Iterator[None]:
    """
    PgBouncer-safe Row-Level Security context manager.

    Always uses `SET LOCAL` inside `transaction.atomic()` so tenant/branch GUCs
    automatically reset when the transaction ends and NEVER bleed across pooled connections.
    """
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('app.tenant_id', %s, true)", [str(tenant_id)])
                if branch_id:
                    cursor.execute("SELECT set_config('app.branch_id', %s, true)", [str(branch_id)])
                else:
                    cursor.execute("SELECT set_config('app.branch_id', '', true)")
        yield
