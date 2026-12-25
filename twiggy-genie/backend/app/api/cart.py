"""Cart REST endpoints sharing cart_service."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedContext, get_auth_context
from app.db.session import get_db
from app.schemas.commerce import (
    AddToCartRequest,
    CartMutationResponse,
    CartResponse,
    UpdateCartItemRequest,
)
from app.services import cart_service

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartResponse)
def get_cart_endpoint(
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.view_cart(db, ctx.user, ctx.profile)


@router.post("/items", response_model=CartMutationResponse)
def add_item_endpoint(
    payload: AddToCartRequest,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> CartMutationResponse:
    return cart_service.add_to_cart(db, ctx.user, ctx.profile, payload.dish_id, payload.quantity)


@router.put("/items/{dish_id}", response_model=CartMutationResponse)
def update_item_endpoint(
    dish_id: str,
    payload: UpdateCartItemRequest,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> CartMutationResponse:
    return cart_service.update_cart_item_quantity(db, ctx.user, ctx.profile, dish_id, payload.quantity)


@router.delete("/items/{dish_id}", response_model=CartMutationResponse)
def remove_item_endpoint(
    dish_id: str,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> CartMutationResponse:
    return cart_service.remove_cart_item(db, ctx.user, ctx.profile, dish_id)


@router.delete("", response_model=CartMutationResponse)
def clear_cart_endpoint(
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> CartMutationResponse:
    return cart_service.clear_cart(db, ctx.user, ctx.profile)
