from __future__ import annotations

from typing import Any

import httpx
import structlog

from app.config import Settings
from app.security import Principal

logger = structlog.get_logger("ai-django-client")


async def persist_deliberation(
    http_client: httpx.AsyncClient,
    *,
    settings: Settings,
    principal: Principal,
    synthesis: dict[str, Any],
    correlation_id: str = "",
) -> tuple[str | None, str | None]:
    """POST SupervisorSynthesis to Django `/api/v1/ai/deliberations/` for Postgres persistence."""
    url = f"{settings.cms_base_url.rstrip('/')}/api/v1/ai/deliberations/"
    headers = {"Authorization": f"Bearer {principal.raw_token}"}
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id
    try:
        resp = await http_client.post(
            url,
            json=synthesis,
            headers=headers,
            timeout=settings.cms_http_timeout_seconds,
        )
        if resp.status_code in (200, 201):
            body = resp.json()
            return body.get("deliberation_id"), body.get("approval_request_id")
        logger.warning("deliberation_persist_non_201", status=resp.status_code, body=resp.text[:200])
    except Exception as exc:
        logger.warning("deliberation_persist_failed", error=str(exc))
    return None, None
