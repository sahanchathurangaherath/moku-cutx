from __future__ import annotations

import asyncio
import json

import httpx

from app.agents.supervisor import build_supervisor_graph, extract_sales_order, route_intent, run_cms_rms_supervisor
from app.config import Settings
from app.llm.pseudonymizer import Pseudonymizer
from app.security import Principal
from app.tools.cms_client import CMSToolClient


def _principal(*, permissions: set[str] | None = None) -> Principal:
    return Principal(
        user_id="11111111-1111-1111-1111-111111111111",
        email="cutting.sup@acme.local",
        is_super_admin=False,
        tenant_id="22222222-2222-2222-2222-222222222222",
        active_branch_id="33333333-3333-3333-3333-333333333333",
        active_department_id="44444444-4444-4444-4444-444444444444",
        active_department_code="CUTTING",
        entitled_modules=frozenset({"core", "cms", "ai"}),
        roles=frozenset({"cutting_supervisor"}),
        permissions=frozenset(
            permissions
            if permissions is not None
            else {"cms.cut_order.view", "cms.roll.view", "cms.qc.view", "ai.assistant.ask"}
        ),
        raw_token="dummy-jwt-token",
    )


def test_pseudonymizer_redacts_emails_and_buyer_entities() -> None:
    p = Pseudonymizer(sensitive_terms=["Acme Buyer Corp"])
    redacted = p.redact("Email cutting.sup@acme.local about Acme Buyer Corp leakage.")
    assert "cutting.sup@acme.local" not in redacted
    assert "Acme Buyer Corp" not in redacted
    restored = p.restore(redacted)
    assert "cutting.sup@acme.local" in restored
    assert "Acme Buyer Corp" in restored


def test_route_intent_and_sales_order_extraction() -> None:
    assert extract_sales_order("Audit fabric leakage for so-2026-221") == "SO-2026-221"
    r1 = route_intent({"question": "Audit fabric leakage for SO-2026-221"})
    assert r1["routes"] == ["fabric_reconciliation"]
    assert r1["target_so"] == "SO-2026-221"

    r2 = route_intent({"question": "Give me a full overview"})
    assert r2["routes"] == ["fabric_reconciliation", "rsms_planning", "cutting_quality"]


def test_cms_tool_client_enforces_permissions_and_calls_rest_api() -> None:
    async def _run() -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["Authorization"] == "Bearer dummy-jwt-token"
            if request.url.path == "/api/v1/cms/analytics/fabric-reconciliation/":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "cut_order_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                            "cut_order_no": "CO-221",
                            "cut_order_version": 3,
                            "sales_order_no": "SO-2026-221",
                            "issued_m": "65.0000",
                            "expected_used_m": "50.0000",
                            "returned_end_bit_m": "5.0000",
                            "scrap_m": "0.0000",
                            "unaccounted_m": "10.0000",
                            "unaccounted_pct": "15.38",
                            "exceeds_threshold": True,
                        }
                    ],
                )
            return httpx.Response(200, json=[])

        transport = httpx.MockTransport(_handler)
        settings = Settings(
            cms_base_url="http://cms.local",
            disable_gemini=True,
        )
        async with httpx.AsyncClient(transport=transport) as client:
            # Missing permission must be denied before HTTP call
            restricted = CMSToolClient(client, settings, _principal(permissions=set()))
            denied = await restricted.call_tool("cms_get_fabric_reconciliation")
            assert denied["ok"] is False
            assert "Missing permission" in denied["error"]

            # Full supervisor graph run against mocked CMS REST APIs
            cms = CMSToolClient(client, settings, _principal())
            graph = build_supervisor_graph()
            synthesis = await run_cms_rms_supervisor(
                graph=graph,
                http_client=client,
                settings=settings,
                cms=cms,
                question="Audit fabric leakage for SO-2026-221",
            )
            assert synthesis["risk_level"] == "critical"
            assert synthesis["agents_invoked"] == ["FabricReconciliationAgent"]
            assert synthesis["proposed_action"]["action_type"] == "HOLD_CUT_ORDER_AUDIT"
            assert synthesis["proposed_action"]["target_resource_version"] == 3
            assert synthesis["model_name"] == "cutx-supervisor-deterministic-v3"
            assert json.dumps(synthesis)  # JSON serializable

    asyncio.run(_run())


def test_get_principal_reads_nested_active_department_and_sanitizes_errors():
    """D3 & D10: ai_service extracts Django's nested active_department claim and sanitizes invalid JWT errors."""
    from datetime import UTC, datetime, timedelta

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi import HTTPException
    import jwt
    import pytest

    from app.security import get_principal

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )

    now = datetime.now(tz=UTC)
    token = jwt.encode(
        {
            "sub": "u-42",
            "email": "sup@acme.local",
            "tenant_id": "t-1",
            "active_branch_id": "b-1",
            "active_department": {"id": "dept-99", "code": "CUTTING"},
            "entitled_modules": ["ai"],
            "roles": ["cutting_supervisor"],
            "permissions": ["ai.assistant.ask"],
            "iss": "cutx-core",
            "aud": "cutx-services",
            "iat": now,
            "exp": now + timedelta(minutes=15),
        },
        priv_pem,
        algorithm="RS256",
    )

    settings = Settings(jwt_public_key_pem=pub_pem, jwt_issuer="cutx-core", jwt_audience="cutx-services")
    principal = get_principal(authorization=f"Bearer {token}", settings=settings)
    assert principal.active_department_id == "dept-99"
    assert principal.active_department_code == "CUTTING"

    with pytest.raises(HTTPException) as exc_info:
        get_principal(authorization="Bearer invalid.token.here", settings=settings)
    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid or expired JWT."


def test_ai_service_production_config_and_security_headers():
    """Phase 3: production env validator rejects wildcard CORS/localhost and middleware adds security headers."""
    from fastapi.testclient import TestClient
    from pydantic import ValidationError
    import pytest

    from app.main import create_app

    with pytest.raises(ValidationError, match="CORS_ALLOW_ORIGINS"):
        Settings(
            environment="production",
            cors_allow_origins="*",
            cms_base_url="https://api.cutx.example.com",
            jwks_url="https://api.cutx.example.com/api/v1/core/.well-known/jwks.json",
        )

    with pytest.raises(ValidationError, match="CMS_BASE_URL"):
        Settings(
            environment="production",
            cors_allow_origins="https://app.cutx.example.com",
            cms_base_url="http://localhost:8000",
            jwks_url="https://api.cutx.example.com/api/v1/core/.well-known/jwks.json",
        )

    client = TestClient(create_app())
    resp = client.get("/health/live", headers={"X-Correlation-ID": "c-" + ("a" * 200)})
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert len(resp.headers["x-correlation-id"]) == 128
