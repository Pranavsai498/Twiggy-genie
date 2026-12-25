"""Haversine distance and dynamic delivery ETA calculation."""

from __future__ import annotations

import math
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.catalog import Restaurant
from app.models.user import UserProfile

logger = get_logger(__name__)
EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class ETAResult:
    """Computed ETA breakdown: prep minutes + distance-based travel minutes."""

    eta_minutes: int
    prep_minutes: int
    travel_minutes: int
    distance_km: float
    used_city_centroid: bool
    speed_kmh: float


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance between two WGS84 coordinates in kilometres."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def get_city_centroid(db: Session, city: str) -> tuple[float, float] | None:
    """Calculate the average (lat, lng) of supplied restaurants in a city."""
    row = db.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(
            func.lower(Restaurant.city) == city.strip().lower()
        )
    ).one()
    avg_lat, avg_lng = row
    if avg_lat is None or avg_lng is None:
        return None
    return float(avg_lat), float(avg_lng)


def resolve_user_coordinates(db: Session, profile: UserProfile, fallback_city: str) -> tuple[float, float, bool]:
    """Return (lat, lng, used_city_centroid) for a user's delivery destination."""
    if profile.lat is not None and profile.lng is not None:
        return float(profile.lat), float(profile.lng), False

    centroid = get_city_centroid(db, profile.city or fallback_city)
    if centroid is not None:
        return centroid[0], centroid[1], True

    fallback_centroid = get_city_centroid(db, fallback_city)
    if fallback_centroid is not None:
        logger.warning(
            "Unrecognized user city fell back to restaurant city centroid",
            extra={"context": {"user_city": profile.city, "fallback_city": fallback_city}},
        )
        return fallback_centroid[0], fallback_centroid[1], True

    raise ValueError(f"Could not resolve delivery coordinates for city '{profile.city or fallback_city}'.")


def calculate_delivery_eta(
    db: Session,
    restaurant: Restaurant,
    profile: UserProfile,
    prep_minutes: int,
    *,
    speed_kmh: float | None = None,
) -> ETAResult:
    """Compute ETA = prep_minutes + ceil((distance_km / speed_kmh) * 60)."""
    effective_speed = speed_kmh if speed_kmh is not None else get_settings().delivery_avg_speed_kmh
    if effective_speed <= 0:
        raise ValueError("Delivery travel speed must be positive.")

    user_lat, user_lng, used_centroid = resolve_user_coordinates(db, profile, restaurant.city)
    distance_km = haversine_km(restaurant.lat, restaurant.lng, user_lat, user_lng)
    travel_minutes = math.ceil((distance_km / effective_speed) * 60.0) if distance_km > 0 else 0
    safe_prep = max(0, int(prep_minutes))
    eta_minutes = safe_prep + travel_minutes

    return ETAResult(
        eta_minutes=eta_minutes,
        prep_minutes=safe_prep,
        travel_minutes=travel_minutes,
        distance_km=round(distance_km, 2),
        used_city_centroid=used_centroid,
        speed_kmh=effective_speed,
    )
