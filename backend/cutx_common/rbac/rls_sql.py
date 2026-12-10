"""PostgreSQL Row-Level Security (RLS) DDL builders for Django migrations."""

from __future__ import annotations

import re
from typing import Iterable

from django.db import migrations

_SAFE_TABLE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
POLICY_NAME = "cutx_tenant_isolation"


def _validate_table_name(table_name: str) -> str:
    if not _SAFE_TABLE_RE.match(table_name):
        raise ValueError(f"Invalid SQL table identifier for RLS: {table_name!r}")
    return table_name


def enable_rls_sql(table_name: str) -> list[str]:
    """Return idempotent PostgreSQL statements enabling & forcing tenant-scoped RLS."""
    t = _validate_table_name(table_name)
    predicate = (
        "current_setting('app.bypass_rls', true) = 'on' "
        "OR ("
        "NULLIF(current_setting('app.tenant_id', true), '') IS NOT NULL "
        "AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
        ")"
    )
    return [
        f'ALTER TABLE "{t}" ENABLE ROW LEVEL SECURITY;',
        f'ALTER TABLE "{t}" FORCE ROW LEVEL SECURITY;',
        f'DROP POLICY IF EXISTS {POLICY_NAME} ON "{t}";',
        f'CREATE POLICY {POLICY_NAME} ON "{t}" USING ({predicate}) WITH CHECK ({predicate});',
    ]


def disable_rls_sql(table_name: str) -> list[str]:
    """Return reversible PostgreSQL statements dropping the tenant RLS policy."""
    t = _validate_table_name(table_name)
    return [
        f'DROP POLICY IF EXISTS {POLICY_NAME} ON "{t}";',
        f'ALTER TABLE "{t}" NO FORCE ROW LEVEL SECURITY;',
        f'ALTER TABLE "{t}" DISABLE ROW LEVEL SECURITY;',
    ]


def build_rls_migration_operation(tables: Iterable[str]) -> migrations.RunPython:
    """
    Create a Django RunPython migration operation that applies PostgreSQL RLS
    for `tables` and cleanly no-ops on non-PostgreSQL backends (e.g. SQLite tests).
    """
    table_tuple = tuple(_validate_table_name(t) for t in tables)

    def _forwards(apps, schema_editor) -> None:
        if schema_editor.connection.vendor != "postgresql":
            return
        for table in table_tuple:
            for stmt in enable_rls_sql(table):
                schema_editor.execute(stmt)

    def _backwards(apps, schema_editor) -> None:
        if schema_editor.connection.vendor != "postgresql":
            return
        for table in reversed(table_tuple):
            for stmt in disable_rls_sql(table):
                schema_editor.execute(stmt)

    return migrations.RunPython(_forwards, _backwards)
