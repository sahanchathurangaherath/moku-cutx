from __future__ import annotations

import structlog
from django.db import connection
from django.http import HttpRequest, JsonResponse

logger = structlog.get_logger("cutx.health")


def health_live(_request: HttpRequest) -> JsonResponse:
    """Liveness probe — confirms the Python process is up without touching external deps."""
    return JsonResponse({"status": "alive"})


def health_ready(_request: HttpRequest) -> JsonResponse:
    """Readiness probe — verifies PostgreSQL connectivity via `SELECT 1`."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception as exc:
        logger.error("health_ready_db_failed", error=str(exc))
        return JsonResponse({"status": "not_ready", "database": "down"}, status=503)
    return JsonResponse({"status": "ready"})
