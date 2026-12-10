from __future__ import annotations

from contextlib import asynccontextmanager
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
import httpx

from app.agents.supervisor import build_supervisor_graph
from app.config import get_settings
from app.routers import ask, health


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http_client = httpx.AsyncClient(
        limits=httpx.Limits(max_keepalive_connections=20, max_connections=100),
    )
    app.state.supervisor_graph = build_supervisor_graph()
    try:
        yield
    finally:
        await app.state.http_client.aclose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="ORIGIN by MOKU — CUTX Multi-Agent AI Service",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
        expose_headers=["X-Correlation-ID"],
    )

    @app.middleware("http")
    async def security_and_correlation_middleware(request: Request, call_next):
        raw_corr = request.headers.get("X-Correlation-ID") or ""
        cleaned = raw_corr.replace("\r", "").replace("\n", "").strip()[:128]
        corr_id = cleaned or str(uuid.uuid4())
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = corr_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    app.include_router(health.router)
    app.include_router(ask.router)
    return app


app = create_app()
