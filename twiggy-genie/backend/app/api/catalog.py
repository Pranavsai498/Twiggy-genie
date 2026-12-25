"""Restaurant search and menu REST endpoints sharing catalog_service."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedContext, get_auth_context
from app.db.session import get_db
from app.schemas.commerce import MenuResponse, SearchRestaurantsResponse
from app.services import catalog_service

router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get("", response_model=SearchRestaurantsResponse)
def search_restaurants_endpoint(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    query: str | None = Query(default=None),
    diet: str | None = Query(default=None),
    max_price: float | None = Query(default=None, gt=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1, le=240),
    spice_level: int | None = Query(default=None, ge=0, le=5),
    open_only: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=120),
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> SearchRestaurantsResponse:
    return catalog_service.search_restaurants(
        db,
        ctx.profile,
        city=city,
        cuisine=cuisine,
        query=query,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        spice_level=spice_level,
        open_only=open_only,
        limit=limit,
    )


@router.get("/{restaurant_id}/menu", response_model=MenuResponse)
def get_menu_endpoint(
    restaurant_id: str,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MenuResponse:
    return catalog_service.get_restaurant_menu(db, restaurant_id, ctx.profile)
