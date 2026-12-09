from __future__ import annotations

from typing import Any
import uuid

from django.db.backends.signals import connection_created
import pytest

from aegis_common.auth import AegisPrincipal


def _register_sqlite_set_config(sender: Any, connection: Any, **_kwargs: Any) -> None:
    if connection.vendor == "sqlite":
        connection.connection.create_function("set_config", 3, lambda _k, val, _local: val)


connection_created.connect(_register_sqlite_set_config)


@pytest.fixture()
def cutting_principal() -> AegisPrincipal:
    return AegisPrincipal(
        user_id=str(uuid.uuid4()),
        email="cutting.sup@acme.local",
        is_super_admin=False,
        tenant_id=str(uuid.uuid4()),
        active_branch_id=str(uuid.uuid4()),
        active_department_id=str(uuid.uuid4()),
        active_department_code="CUTTING",
        entitled_modules=frozenset({"core", "cms", "ems", "ai"}),
        roles=frozenset({"cutting_supervisor"}),
        permissions=frozenset(
            {
                "core.order_book.view",
                "cms.cut_order.view",
                "cms.cut_order.create",
                "cms.cut_order.approve",
                "cms.roll.view",
                "cms.roll.reserve",
                "cms.bundle.create",
                "cms.qc.view",
                "ai.assistant.ask",
                "ai.approval.decide",
            }
        ),
    )


@pytest.fixture()
def auth_client(cutting_principal: AegisPrincipal):
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(user=cutting_principal)
    return client
