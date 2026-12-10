"""Phase 1 Security & Contract Regression Tests."""

from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import patch
import uuid

from django.urls import URLPattern, URLResolver, get_resolver
import httpx
import pytest
from rest_framework import permissions as drf_permissions
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework.views import APIView

from apps.ai_assistant.llm_gateway import _call_gemini
from apps.cutting.models import FabricRoll
from apps.identity.models import Branch, Company, Department
from apps.order_book.models import OrderBookEntry
from cutx_common.auth import CutxPrincipal
from cutx_common.rbac import HasBranchDeptPermission


def _tenantless_principal() -> CutxPrincipal:
    return CutxPrincipal(
        user_id=str(uuid.uuid4()),
        email="orphan@acme.local",
        is_super_admin=False,
        tenant_id=None,
        active_branch_id=None,
        entitled_modules=frozenset({"core", "cms", "ems", "ai"}),
        roles=frozenset({"cutting_supervisor"}),
        permissions=frozenset(
            {
                "core.order_book.view",
                "core.org.manage",
                "cms.roll.view",
                "cms.cut_order.view",
            }
        ),
    )


@pytest.mark.django_db
def test_fail_closed_tenant_scoping_blocks_tenantless_principal():
    """D1: A non-super-admin principal with tenant_id=None must NEVER see another tenant's rows."""
    company = Company.objects.create(code="TENANT-A", name="Tenant A Ltd")
    branch = Branch.objects.create(company=company, code="BR1", name="Plant 1")
    Department.objects.create(branch=branch, code="CUT", name="Cutting")
    OrderBookEntry.objects.create(
        tenant_id=company.id,
        branch_id=branch.id,
        sales_order_no="SO-SECRET-001",
        po_number="PO-SECRET-001",
        buyer_name="Secret Buyer",
        style_code="STY-1",
        color_name="BLACK",
        size_matrix={"M": 100},
        total_qty=100,
        ex_factory_date=date(2026, 12, 31),
    )
    FabricRoll.objects.create(
        tenant_id=company.id,
        branch_id=branch.id,
        roll_code="ROLL-SECRET-001",
        fabric_code="FAB-001",
        tag_length_m=100,
        available_length_m=100,
        status=FabricRoll.Status.AVAILABLE,
    )

    client = APIClient()
    client.force_authenticate(user=_tenantless_principal())

    # Order book & cutting endpoints run inside _run_scoped -> 403 TENANT_CONTEXT_REQUIRED
    ob_resp = client.get("/api/v1/core/order-book/")
    assert ob_resp.status_code == 403
    assert ob_resp.json()["code"] == "TENANT_CONTEXT_REQUIRED"

    roll_resp = client.get("/api/v1/cms/rolls/")
    assert roll_resp.status_code == 403
    assert roll_resp.json()["code"] == "TENANT_CONTEXT_REQUIRED"

    # Org endpoints filter via TenantScopedQuerysetMixin -> empty list, never other tenant's data
    branch_resp = client.get("/api/v1/core/org/branches/")
    assert branch_resp.status_code == 200
    assert branch_resp.json() == []

    dept_resp = client.get("/api/v1/core/org/departments/")
    assert dept_resp.status_code == 200
    assert dept_resp.json() == []


def test_default_deny_rbac_rejects_unconfigured_view(cutting_principal: CutxPrincipal):
    """D2: Views without required_permission / action_permissions / allow_any_authenticated deny non-super-admins."""

    class UnconfiguredView(APIView):
        pass

    request = APIRequestFactory().get("/api/v1/unconfigured/")
    request.user = cutting_principal

    perm = HasBranchDeptPermission()
    with pytest.raises(PermissionDenied) as exc_info:
        perm.has_permission(request, UnconfiguredView())
    assert exc_info.value.detail["code"] == "PERMISSION_NOT_CONFIGURED"


def _iter_url_callbacks(patterns, prefix=""):
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _iter_url_callbacks(pattern.url_patterns, prefix + str(pattern.pattern))
        elif isinstance(pattern, URLPattern):
            yield prefix + str(pattern.pattern), pattern.callback


def test_all_registered_api_views_declare_explicit_permissions():
    """D2: Every registered DRF view must declare RBAC permissions, AllowAny, IsSuperAdmin, or allow_any_authenticated."""
    resolver = get_resolver()
    missing: list[str] = []

    for route, callback in _iter_url_callbacks(resolver.url_patterns):
        view_cls = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
        if view_cls is None or not issubclass(view_cls, APIView):
            continue
        # Skip drf-spectacular schema/docs views
        if view_cls.__module__.startswith("drf_spectacular"):
            continue
        # Skip DRF router root views
        if view_cls.__module__.startswith("rest_framework.routers"):
            continue

        custom_perms = getattr(view_cls, "permission_classes", None)
        if custom_perms is not None and any(
            p is drf_permissions.AllowAny or p.__name__ == "IsSuperAdmin" for p in custom_perms
        ):
            continue

        has_rbac = bool(
            getattr(view_cls, "required_permission", None)
            or getattr(view_cls, "action_permissions", None)
            or getattr(view_cls, "allow_any_authenticated", False)
        )
        if not has_rbac:
            missing.append(f"{route} -> {view_cls.__module__}.{view_cls.__name__}")

    assert missing == [], f"Views missing explicit RBAC configuration: {missing}"


def test_gemini_api_key_sent_in_header_not_query_string():
    """D5: Django LLM gateway must pass Gemini API key in x-goog-api-key header, never in URL query params."""
    captured: dict[str, object] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["query"] = dict(request.url.params)
        captured["api_key_header"] = request.headers.get("x-goog-api-key")
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "OK"}]}}],
                "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2},
            },
        )

    async def _run():
        transport = httpx.MockTransport(_handler)
        async with httpx.AsyncClient(transport=transport) as client:
            res = await _call_gemini(
                client,
                prompt="test",
                model_name="gemini-2.5-flash",
                api_key="super-secret-gemini-key",
            )
            assert res is not None
            assert res.text == "OK"

    asyncio.run(_run())
    assert captured["api_key_header"] == "super-secret-gemini-key"
    assert "key" not in captured["query"]
    assert "super-secret-gemini-key" not in str(captured["url"])


def test_health_ready_sanitizes_db_error_message():
    """D10: /health/ready/ must not expose raw DB exception details to HTTP callers."""
    client = APIClient()
    with patch("cutx_common.health.views.connection.cursor", side_effect=RuntimeError("password=leak host=10.0.0.9")):
        resp = client.get("/health/ready/")
    assert resp.status_code == 503
    body = resp.json()
    assert body == {"status": "not_ready", "database": "down"}
    assert "password=leak" not in resp.content.decode("utf-8")


def test_invalid_jwt_returns_sanitized_error_message():
    """D10: Malformed Bearer JWT must return a generic 401 message without PyJWT internals."""
    client = APIClient()
    resp = client.get("/api/v1/core/me/context/", HTTP_AUTHORIZATION="Bearer not.a.valid.jwt")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid authentication token."
