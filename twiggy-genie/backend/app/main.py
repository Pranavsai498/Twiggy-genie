"""FastAPI application entrypoint mounting REST API and official MCP /mcp server."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import agent, auth, cart, catalog, health, orders
from app.core.config import get_settings
from app.core.exceptions import DomainError
from app.core.logging import configure_logging, get_logger
from app.db.base import Base
from app.db.seed import seed_database
from app.db.session import get_engine, session_scope
from app.mcp.server import create_mcp_asgi_app

logger = get_logger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    mcp_server, mcp_asgi_app = create_mcp_asgi_app()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging("DEBUG" if settings.debug else "INFO")

        # Local/dev/test convenience only; production relies on explicit `alembic upgrade head` & `app.db.seed`.
        if not settings.is_production:
            Base.metadata.create_all(bind=get_engine())
            with session_scope() as db:
                seed_database(db)

        # Start official MCP Streamable HTTP session manager inside FastAPI lifespan.
        async with mcp_server.session_manager.run():
            logger.info(
                "Twiggy Genie started",
                extra={"context": {"environment": settings.environment, "mcp": "/mcp"}},
            )
            yield

    app = FastAPI(
        title="Twiggy Genie API",
        version="1.0.0",
        description="Production-quality commerce backend, official MCP v2 server, and AI ordering agent.",
        lifespan=lifespan,
    )
    app.state.mcp_server = mcp_server

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Mcp-Session-Id"],
    )

    def _sanitize_non_finite(value: Any) -> Any:
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        if isinstance(value, dict):
            return {k: _sanitize_non_finite(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_sanitize_non_finite(item) for item in value]
        if isinstance(value, tuple):
            return [_sanitize_non_finite(item) for item in value]
        return value

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Sanitize non-finite floats (inf/-inf/nan) before JSON encoding so Pydantic
        # finite_number rejections return HTTP 422 instead of crashing with HTTP 500.
        safe_errors = _sanitize_non_finite(jsonable_encoder(exc.errors(), custom_encoder={float: lambda v: str(v) if not math.isfinite(v) else v}))
        return JSONResponse(status_code=422, content={"detail": safe_errors})

    @app.exception_handler(DomainError)
    async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    # Register REST routers BEFORE mounting the MCP ASGI app at root so `/mcp` works
    # directly with NO 307 trailing-slash redirect and RFC 9728 well-known routes resolve cleanly.
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(catalog.router)
    app.include_router(cart.router)
    app.include_router(orders.router)
    app.include_router(agent.router)

    # Expose official MCP v2 Streamable HTTP app (serves /mcp & OAuth resource metadata).
    app.mount("/", mcp_asgi_app)
    return app


app = create_app()
