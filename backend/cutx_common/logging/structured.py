from __future__ import annotations

import uuid
from typing import Any, Callable

import structlog


def configure_structlog(service_name: str) -> None:
    """Configure structured JSON logging bound with service name and correlation IDs."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        cache_logger_on_first_use=True,
    )
    structlog.contextvars.bind_contextvars(service=service_name)


class CorrelationIDMiddleware:
    """Extracts or generates `X-Correlation-ID` on every HTTP request and binds it to structlog."""

    header_name = "HTTP_X_CORRELATION_ID"
    response_header = "X-Correlation-ID"

    def __init__(self, get_response: Callable[[Any], Any]) -> None:
        self.get_response = get_response

    def __call__(self, request: Any) -> Any:
        raw_id = request.META.get(self.header_name) or ""
        cleaned = str(raw_id).replace("\r", "").replace("\n", "").strip()[:128]
        correlation_id = cleaned or str(uuid.uuid4())
        request.correlation_id = correlation_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)

        response = self.get_response(request)
        response[self.response_header] = correlation_id
        return response
