from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(tags=["health"])


@router.get("/health/live/")
async def health_live() -> dict[str, str]:
    return {"status": "alive", "service": "cutx-ai-service"}


@router.get("/health/ready/")
async def health_ready(request: Request) -> dict[str, str]:
    ready = getattr(request.app.state, "supervisor_graph", None) is not None
    return {"status": "ready" if ready else "initializing", "service": "cutx-ai-service"}
