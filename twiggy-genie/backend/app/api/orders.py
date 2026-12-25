"""Order preview, placement, listing, tracking, and cancellation REST endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedContext, get_auth_context
from app.db.session import get_db
from app.schemas.commerce import (
    CancelOrderRequest,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
    PlaceOrderRequest,
)
from app.services import order_service

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewResponse)
def preview_order_endpoint(
    payload: OrderPreviewRequest | None = None,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> OrderPreviewResponse:
    hv_ack = bool(payload.high_value_acknowledged) if payload else False
    return order_service.preview_order(
        db, ctx.user, ctx.profile, high_value_acknowledged=hv_ack
    )


@router.post("/preview/cancel")
def cancel_preview_endpoint(
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    return order_service.cancel_active_preview(db, ctx.user)


@router.post("", response_model=OrderResponse, status_code=201)
def place_order_endpoint(
    payload: PlaceOrderRequest,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> OrderResponse:
    return order_service.place_order(db, ctx.user, ctx.profile, payload.confirmation_id)


@router.get("", response_model=list[OrderResponse])
def list_orders_endpoint(
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[OrderResponse]:
    return order_service.list_orders(db, ctx.user)


@router.get("/{order_id}", response_model=OrderResponse)
def track_order_endpoint(
    order_id: str,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> OrderResponse:
    return order_service.track_order(db, ctx.user, order_id)


@router.post("/{order_id}/cancel", response_model=OrderResponse)
def cancel_order_endpoint(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> OrderResponse:
    reason = payload.reason if payload else None
    return order_service.cancel_order(db, ctx.user, order_id, reason=reason)
