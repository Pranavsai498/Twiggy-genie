"""Streaming SSE chat and session-history REST endpoints for Twiggy Genie."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agent.orchestrator import (
    delete_user_session,
    get_or_create_session,
    list_user_sessions,
    stream_agent_turn,
)
from app.api.deps import AuthenticatedContext, get_auth_context
from app.core.config import get_settings
from app.db.base import ensure_utc
from app.db.session import get_db
from app.schemas.commerce import AgentMessageSchema, AgentSessionSchema, ChatRequest

router = APIRouter(prefix="/api", tags=["agent"])


@router.post("/chat/stream")
async def chat_stream_endpoint(
    payload: ChatRequest,
    request: Request,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    # Validate session ownership BEFORE flushing SSE 200 headers so invalid/cross-user
    # session IDs return a clean HTTP 404 instead of aborting a chunked stream mid-flight.
    if payload.session_id:
        get_or_create_session(db, ctx.user.id, payload.session_id)

    # Optional ASGI test transport hook; on Vercel serverless (no localhost TCP listener),
    # invoke the exact same mounted `/mcp` ASGI app in-process with identical JWT + security middleware.
    mcp_transport = getattr(request.app.state, "mcp_http_transport", None)
    if mcp_transport is None and get_settings().is_vercel:
        import httpx2

        mcp_transport = httpx2.ASGITransport(app=request.app)
    generator = stream_agent_turn(
        user_id=ctx.user.id,
        bearer_token=ctx.raw_token,
        message=payload.message,
        session_id=payload.session_id,
        mcp_http_transport=mcp_transport,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions", response_model=list[AgentSessionSchema])
def list_sessions_endpoint(
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[AgentSessionSchema]:
    sessions = list_user_sessions(db, ctx.user.id)
    return [
        AgentSessionSchema(
            id=s.id,
            title=s.title,
            state=s.state,
            pending_confirmation_id=s.pending_confirmation_id,
            last_order_id=s.last_order_id,
            session_allergens=list(s.session_allergens or []),
            session_budget=s.session_budget,
            created_at=ensure_utc(s.created_at) or s.created_at,
            updated_at=ensure_utc(s.updated_at) or s.updated_at,
            messages=[],
        )
        for s in sessions
    ]


@router.get("/sessions/{session_id}", response_model=AgentSessionSchema)
def get_session_endpoint(
    session_id: str,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> AgentSessionSchema:
    s = get_or_create_session(db, ctx.user.id, session_id)
    return AgentSessionSchema(
        id=s.id,
        title=s.title,
        state=s.state,
        pending_confirmation_id=s.pending_confirmation_id,
        last_order_id=s.last_order_id,
        session_allergens=list(s.session_allergens or []),
        session_budget=s.session_budget,
        created_at=ensure_utc(s.created_at) or s.created_at,
        updated_at=ensure_utc(s.updated_at) or s.updated_at,
        messages=[
            AgentMessageSchema(
                id=m.id,
                role=m.role,
                content=m.content,
                tool_traces=m.tool_traces,
                state_after=m.state_after,
                token_usage=m.token_usage,
                created_at=ensure_utc(m.created_at) or m.created_at,
            )
            for m in s.messages
        ],
    )


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session_endpoint(
    session_id: str,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> None:
    delete_user_session(db, ctx.user.id, session_id)
