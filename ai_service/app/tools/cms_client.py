from __future__ import annotations

from typing import Any

import httpx
import structlog

from app.config import Settings
from app.security import Principal
from app.tools.catalog import TOOL_CATALOG

logger = structlog.get_logger("ai-cms-client")


class CMSToolClient:
    """
    Read-only async HTTP client that calls Django CMS REST endpoints
    using the caller's forwarded Bearer JWT and X-Correlation-ID.
    Django enforces RBAC and tenant scoping on every request.
    """

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        settings: Settings,
        principal: Principal,
        correlation_id: str = "",
    ) -> None:
        self._client = http_client
        self._base_url = settings.cms_base_url.rstrip("/")
        self._timeout = settings.cms_http_timeout_seconds
        self._principal = principal
        self._correlation_id = correlation_id

    async def call_tool(
        self,
        tool_name: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec = TOOL_CATALOG.get(tool_name)
        if spec is None:
            return {"ok": False, "degraded": True, "error": f"Unknown tool: {tool_name}"}

        if not self._principal.has_module(spec.required_module):
            return {"ok": False, "degraded": False, "error": f"Not entitled to module '{spec.required_module}'."}
        if not self._principal.has_permission(spec.required_permission):
            return {"ok": False, "degraded": False, "error": f"Missing permission '{spec.required_permission}'."}

        headers = {"Authorization": f"Bearer {self._principal.raw_token}"}
        if self._correlation_id:
            headers["X-Correlation-ID"] = self._correlation_id

        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        url = f"{self._base_url}{spec.endpoint}"
        try:
            resp = await self._client.get(url, params=clean_params, headers=headers, timeout=self._timeout)
            if resp.status_code >= 400:
                logger.warning("cms_tool_http_error", tool=tool_name, status=resp.status_code)
                return {"ok": False, "degraded": resp.status_code >= 500, "status": resp.status_code}
            return {"ok": True, "degraded": False, "data": resp.json()}
        except Exception as exc:
            logger.warning("cms_tool_call_failed", tool=tool_name, error=str(exc))
            return {"ok": False, "degraded": True, "error": str(exc)}
