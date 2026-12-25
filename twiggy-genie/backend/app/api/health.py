"""Health check and metadata endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.catalog import Dish, Restaurant

router = APIRouter(tags=["health"])


@router.get("/health")
@router.get("/api/health")
def health_check(db: Session = Depends(get_db)) -> dict[str, object]:
    """Readiness check verifying DB connectivity and seeded catalog counts."""
    settings = get_settings()
    restaurant_count = int(db.execute(select(func.count(Restaurant.id))).scalar_one())
    dish_count = int(db.execute(select(func.count(Dish.id))).scalar_one())
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.environment,
        "restaurants_seeded": restaurant_count,
        "dishes_seeded": dish_count,
        "mcp_endpoint": "/mcp",
        "llm_configured": bool(settings.llm_api_key.strip()),
    }
