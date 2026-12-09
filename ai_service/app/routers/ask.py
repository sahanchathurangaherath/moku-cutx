from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.agents.supervisor import run_cms_rms_supervisor
from app.clients.django_ai import persist_deliberation
from app.config import Settings, get_settings
from app.schemas.agents import AskRequest, AskResponse
from app.security import Principal, require_ai_ask_permission
from app.tools.cms_client import CMSToolClient

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])


@router.post("/ask/", response_model=AskResponse)
async def ask_supervisor(
    body: AskRequest,
    request: Request,
    principal: Principal = Depends(require_ai_ask_permission),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    correlation_id = request.headers.get("X-Correlation-ID", "")
    http_client = request.app.state.http_client
    graph = request.app.state.supervisor_graph

    cms = CMSToolClient(
        http_client=http_client,
        settings=settings,
        principal=principal,
        correlation_id=correlation_id,
    )
    synthesis = await run_cms_rms_supervisor(
        graph=graph,
        http_client=http_client,
        settings=settings,
        cms=cms,
        question=body.question,
    )

    deliberation_id, approval_request_id = await persist_deliberation(
        http_client,
        settings=settings,
        principal=principal,
        synthesis=synthesis,
        correlation_id=correlation_id,
    )

    return AskResponse(
        deliberation_id=deliberation_id,
        approval_request_id=approval_request_id,
        department=principal.active_department_code,
        **synthesis,
    )
