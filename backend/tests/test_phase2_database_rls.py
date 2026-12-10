"""Phase 2 Database Hardening, Role Separation & PostgreSQL RLS Tests."""

from __future__ import annotations

from datetime import date
import importlib
from pathlib import Path
import uuid

from django.apps import apps
from django.db import connection
import pytest

from apps.order_book.models import OrderBookEntry
from config.database import build_database_config
from cutx_common.rbac.rls import rls_bypass_scope, rls_scope
from cutx_common.rbac.rls_sql import POLICY_NAME, disable_rls_sql, enable_rls_sql


def _clear_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DATABASE_URL",
        "DB_ENGINE",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
        "DB_HOST",
        "DB_PORT",
        "DB_SSL_MODE",
        "DB_CONN_MAX_AGE",
        "CONN_MAX_AGE",
        "DB_CONNECT_TIMEOUT_SECONDS",
        "DB_STATEMENT_TIMEOUT_MS",
        "ALLOW_INSECURE_DEV_DB",
    ):
        monkeypatch.delenv(key, raising=False)


def test_database_url_parsing_and_prod_hardening(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://cutx_app:S3cur3_Pr0d_P%40ss@db.prod.internal:5433/cutx_prod?sslmode=verify-full",
    )
    cfg = build_database_config(debug=False, base_dir=Path("/tmp"))

    assert cfg["ENGINE"] == "django.db.backends.postgresql"
    assert cfg["NAME"] == "cutx_prod"
    assert cfg["USER"] == "cutx_app"
    assert cfg["PASSWORD"] == "S3cur3_Pr0d_P@ss"
    assert cfg["HOST"] == "db.prod.internal"
    assert cfg["PORT"] == "5433"
    assert cfg["CONN_MAX_AGE"] == 60
    assert cfg["CONN_HEALTH_CHECKS"] is True
    assert cfg["OPTIONS"]["sslmode"] == "verify-full"
    assert cfg["OPTIONS"]["connect_timeout"] == 10
    assert cfg["OPTIONS"]["options"] == "-c statement_timeout=30000"


def test_sqlite_always_rejected_and_prod_blocks_placeholder_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DB_ENGINE", "sqlite3")
    with pytest.raises(RuntimeError, match="SQLite is not supported"):
        build_database_config(debug=True, base_dir=Path("/tmp"))
    with pytest.raises(RuntimeError, match="SQLite is not supported"):
        build_database_config(debug=False, base_dir=Path("/tmp"))

    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DB_ENGINE", "postgresql")
    monkeypatch.setenv("DB_PASSWORD", "cutx_dev_pass")
    with pytest.raises(RuntimeError, match="placeholder PostgreSQL password"):
        build_database_config(debug=False, base_dir=Path("/tmp"))

    monkeypatch.setenv("DB_PASSWORD", "Pr0d_Strong_Secret_99!")
    cfg = build_database_config(debug=False, base_dir=Path("/tmp"))
    assert cfg["OPTIONS"]["sslmode"] == "require"


def test_all_tenant_scoped_models_covered_by_rls_migrations() -> None:
    """Every model with a `tenant_id` column across business apps must be covered by an RLS migration."""
    migration_modules = [
        "apps.files.migrations.0002_enable_rls",
        "apps.order_book.migrations.0003_enable_rls",
        "apps.cutting.migrations.0008_enable_rls",
        "apps.embellishment.migrations.0002_enable_rls",
        "apps.ai_assistant.migrations.0003_enable_rls",
    ]
    covered_tables: set[str] = set()
    for mod_path in migration_modules:
        mod = importlib.import_module(mod_path)
        covered_tables.update(mod.RLS_TABLES)

    expected_tables: set[str] = set()
    for app_label in ("files", "order_book", "cutting", "embellishment", "ai_assistant"):
        for model in apps.get_app_config(app_label).get_models():
            field_names = {f.name for f in model._meta.concrete_fields}
            if "tenant_id" in field_names:
                expected_tables.add(model._meta.db_table)

    missing = expected_tables - covered_tables
    extra = covered_tables - expected_tables
    assert missing == set(), f"Tenant-scoped tables missing from RLS migrations: {sorted(missing)}"
    assert extra == set(), f"Non-existent or non-tenant tables in RLS migrations: {sorted(extra)}"
    assert len(covered_tables) == 62


def test_rls_sql_generation_and_reversibility() -> None:
    fwd = "\n".join(enable_rls_sql("order_book_entries"))
    assert 'ALTER TABLE "order_book_entries" ENABLE ROW LEVEL SECURITY;' in fwd
    assert 'ALTER TABLE "order_book_entries" FORCE ROW LEVEL SECURITY;' in fwd
    assert f'CREATE POLICY {POLICY_NAME} ON "order_book_entries"' in fwd
    assert "current_setting('app.bypass_rls', true) = 'on'" in fwd
    assert "current_setting('app.tenant_id', true)" in fwd

    rev = "\n".join(disable_rls_sql("order_book_entries"))
    assert f'DROP POLICY IF EXISTS {POLICY_NAME} ON "order_book_entries";' in rev
    assert 'ALTER TABLE "order_book_entries" NO FORCE ROW LEVEL SECURITY;' in rev
    assert 'ALTER TABLE "order_book_entries" DISABLE ROW LEVEL SECURITY;' in rev

    with pytest.raises(ValueError, match="Invalid SQL table identifier"):
        enable_rls_sql("order_book_entries; DROP TABLE users;--")


@pytest.mark.django_db
@pytest.mark.skipif(
    connection.vendor != "postgresql",
    reason="PostgreSQL RLS enforcement test runs only when TEST_WITH_POSTGRES=1.",
)
def test_postgres_rls_enforces_tenant_isolation_without_queryset_filter() -> None:
    """Under PostgreSQL, RLS blocks cross-tenant reads even on raw `.objects.all()` queries."""
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()

    with rls_bypass_scope(reason="pytest_seed"):
        OrderBookEntry.objects.create(
            tenant_id=tenant_a,
            branch_id=branch_a,
            sales_order_no="SO-RLS-A",
            po_number="PO-A",
            buyer_name="Buyer A",
            style_code="STY-A",
            color_name="RED",
            size_matrix={"M": 10},
            total_qty=10,
            ex_factory_date=date(2026, 12, 31),
        )
        OrderBookEntry.objects.create(
            tenant_id=tenant_b,
            branch_id=branch_b,
            sales_order_no="SO-RLS-B",
            po_number="PO-B",
            buyer_name="Buyer B",
            style_code="STY-B",
            color_name="BLUE",
            size_matrix={"M": 20},
            total_qty=20,
            ex_factory_date=date(2026, 12, 31),
        )

    # PostgreSQL SUPERUSER roles bypass RLS; test under a non-superuser NOBYPASSRLS role
    with connection.cursor() as cursor:
        cursor.execute(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cutx_rls_test_role') THEN "
            "CREATE ROLE cutx_rls_test_role NOLOGIN NOBYPASSRLS; END IF; END $$;"
        )
        cursor.execute("GRANT USAGE ON SCHEMA public TO cutx_rls_test_role;")
        cursor.execute("GRANT SELECT ON TABLE order_book_entries TO cutx_rls_test_role;")

    # Without tenant_id set, PostgreSQL RLS must return 0 rows
    with rls_scope(tenant_id=None):
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE cutx_rls_test_role")
        assert OrderBookEntry.objects.count() == 0

    # With tenant_a set, only tenant_a rows are visible even without .filter(tenant_id=...)
    with rls_scope(tenant_id=str(tenant_a)):
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE cutx_rls_test_role")
        so_list = list(OrderBookEntry.objects.values_list("sales_order_no", flat=True))
        assert so_list == ["SO-RLS-A"]
