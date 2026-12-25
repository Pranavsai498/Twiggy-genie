"""Restaurant discovery and menu retrieval shared by REST, MCP, and Genie agent."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.exceptions import NotFoundError, ValidationError
from app.models.catalog import Dish, Restaurant
from app.models.user import UserProfile
from app.schemas.commerce import (
    DishSchema,
    MenuResponse,
    RestaurantSummarySchema,
    SafetyLedgerItemSchema,
    SearchRestaurantsResponse,
)
from app.services.eta_service import calculate_delivery_eta, haversine_km, resolve_user_coordinates
from app.services.prompt_guard import inspect_untrusted_text
from app.services.safety_engine import (
    build_dish_safety_ledger,
    check_allergen_eligibility,
    check_diet_eligibility,
    check_restaurant_availability,
    normalize_allergens,
    normalize_city,
    normalize_diet,
)


def _to_restaurant_summary(
    db: Session,
    restaurant: Restaurant,
    profile: UserProfile,
    *,
    min_prep_minutes: int | None = None,
    matching_dish_count: int = 0,
    min_matching_price: float | None = None,
    now: datetime | None = None,
) -> RestaurantSummarySchema:
    avail = check_restaurant_availability(restaurant, now=now)
    inspection = inspect_untrusted_text(restaurant.description)

    prep_basis = min_prep_minutes if min_prep_minutes is not None else 15
    eta_res = calculate_delivery_eta(db, restaurant, profile, prep_basis)

    notice = None
    if inspection.injection_flagged:
        notice = (
            "Untrusted description contained instruction-like text and was neutralized "
            f"(rules: {', '.join(inspection.matched_rules)})."
        )

    return RestaurantSummarySchema(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        description=inspection.safe_text,
        injection_flagged=inspection.injection_flagged,
        security_notice=notice,
        lat=restaurant.lat,
        lng=restaurant.lng,
        rating=restaurant.rating,
        open_hours=restaurant.open_hours,
        is_open=restaurant.is_open,
        available_now=avail.allowed,
        availability_reason=avail.reason,
        price_band=restaurant.price_band,
        estimated_eta_minutes=eta_res.eta_minutes,
        distance_km=eta_res.distance_km,
        matching_dish_count=matching_dish_count,
        min_matching_price=min_matching_price,
    )


def search_restaurants(
    db: Session,
    profile: UserProfile,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    diet: str | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    spice_level: int | None = None,
    open_only: bool = False,
    extra_allergens: Iterable[str] | None = None,
    limit: int = 20,
    now: datetime | None = None,
) -> SearchRestaurantsResponse:
    """Search dataset restaurants applying safety, price, rating, spice, open, and ETA filters."""
    if max_price is not None and (not math.isfinite(float(max_price)) or float(max_price) <= 0):
        raise ValidationError("max_price must be a finite number greater than 0.", code="INVALID_FILTER")
    if min_rating is not None and (not math.isfinite(float(min_rating)) or not (0.0 <= float(min_rating) <= 5.0)):
        raise ValidationError("min_rating must be a finite number between 0 and 5.", code="INVALID_FILTER")
    if max_eta_minutes is not None and int(max_eta_minutes) <= 0:
        raise ValidationError("max_eta_minutes must be greater than 0.", code="INVALID_FILTER")
    if spice_level is not None and not (0 <= int(spice_level) <= 5):
        raise ValidationError("spice_level must be between 0 and 5.", code="INVALID_FILTER")

    effective_city = normalize_city(city) if city else None
    try:
        effective_diet = normalize_diet(diet) if diet else normalize_diet(profile.diet)
    except ValueError as exc:
        raise ValidationError(str(exc), code="INVALID_DIET") from exc
    blocked_allergens = normalize_allergens(list(profile.allergens or []) + list(extra_allergens or []))
    q = (query or "").strip().lower()
    speed_kmh = get_settings().delivery_avg_speed_kmh
    coord_cache: dict[str, tuple[float, float, bool]] = {}

    stmt = select(Restaurant).options(selectinload(Restaurant.dishes))
    if effective_city:
        stmt = stmt.where(func.lower(Restaurant.city) == effective_city.lower())
    if cuisine:
        stmt = stmt.where(func.lower(Restaurant.cuisine).contains(cuisine.strip().lower()))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= float(min_rating))
    if open_only:
        stmt = stmt.where(Restaurant.is_open.is_(True))

    restaurants = db.execute(stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())).scalars().all()

    results: list[RestaurantSummarySchema] = []
    for restaurant in restaurants:
        avail = check_restaurant_availability(restaurant, now=now)
        if open_only and not avail.allowed:
            continue

        rest_text_match = (
            not q
            or q in restaurant.name.lower()
            or q in restaurant.cuisine.lower()
            or q in restaurant.id.lower()
        )

        # Evaluate dish-level compatibility for accurate counts, pricing, and ETA.
        compatible_dishes: list[Dish] = []
        for dish in restaurant.dishes:
            if not check_diet_eligibility(dish, effective_diet).allowed:
                continue
            if not check_allergen_eligibility(dish, blocked_allergens).allowed:
                continue
            if max_price is not None and float(dish.price) > float(max_price):
                continue
            if spice_level is not None and int(dish.spice_level) < int(spice_level):
                continue
            if q and not rest_text_match and q not in dish.name.lower():
                continue
            compatible_dishes.append(dish)

        if not compatible_dishes:
            # Allow direct restaurant name/cuisine/id lookup when user didn't filter by dish constraints
            # only if no strict price/spice constraint eliminated everything, or skip when zero safe matches exist.
            if max_price is not None or spice_level is not None or (q and not rest_text_match):
                continue
            if effective_diet != "nonveg" or blocked_allergens:
                continue
            if not rest_text_match:
                continue

        min_prep = min((d.prep_minutes for d in compatible_dishes), default=15)
        min_price = min((float(d.price) for d in compatible_dishes), default=None)

        # Cache resolved user coordinates per city to eliminate N+1 city-centroid SQL queries.
        city_key = (profile.city or restaurant.city).strip().lower()
        if city_key not in coord_cache:
            coord_cache[city_key] = resolve_user_coordinates(db, profile, restaurant.city)
        u_lat, u_lng, _ = coord_cache[city_key]
        dist_km = haversine_km(restaurant.lat, restaurant.lng, u_lat, u_lng)
        travel_mins = math.ceil((dist_km / speed_kmh) * 60.0) if dist_km > 0 else 0

        if max_eta_minutes is not None:
            # Ensure at least one compatible dish meets the requested ETA ceiling.
            has_fast_dish = any((max(0, int(d.prep_minutes)) + travel_mins) <= int(max_eta_minutes) for d in compatible_dishes)
            if not has_fast_dish:
                continue

        avail = check_restaurant_availability(restaurant, now=now)
        inspection = inspect_untrusted_text(restaurant.description)
        notice = (
            "Untrusted description contained instruction-like text and was neutralized "
            f"(rules: {', '.join(inspection.matched_rules)})."
            if inspection.injection_flagged
            else None
        )
        summary = RestaurantSummarySchema(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            description=inspection.safe_text,
            injection_flagged=inspection.injection_flagged,
            security_notice=notice,
            lat=restaurant.lat,
            lng=restaurant.lng,
            rating=restaurant.rating,
            open_hours=restaurant.open_hours,
            is_open=restaurant.is_open,
            available_now=avail.allowed,
            availability_reason=avail.reason,
            price_band=restaurant.price_band,
            estimated_eta_minutes=max(0, int(min_prep)) + travel_mins,
            distance_km=round(dist_km, 2),
            matching_dish_count=len(compatible_dishes),
            min_matching_price=min_price,
        )
        results.append(summary)

    # Sort open restaurants first, then by highest rating and fastest ETA.
    results.sort(
        key=lambda r: (
            0 if r.available_now else 1,
            -r.rating,
            r.estimated_eta_minutes if r.estimated_eta_minutes is not None else 999,
            r.id,
        )
    )
    bounded = results[: max(1, min(int(limit), 120))]

    return SearchRestaurantsResponse(
        restaurants=bounded,
        total=len(results),
        applied_filters={
            "city": effective_city,
            "cuisine": cuisine,
            "query": query,
            "diet": effective_diet,
            "blocked_allergens": blocked_allergens,
            "max_price": max_price,
            "min_rating": min_rating,
            "max_eta_minutes": max_eta_minutes,
            "min_spice_level": spice_level,
            "open_only": open_only,
        },
    )


def get_restaurant_menu(
    db: Session,
    restaurant_id: str,
    profile: UserProfile,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> MenuResponse:
    """Return a restaurant's full menu with per-dish server-side Safety Ledger checks."""
    rid = (restaurant_id or "").strip().upper()
    restaurant = db.execute(
        select(Restaurant).options(selectinload(Restaurant.dishes)).where(Restaurant.id == rid)
    ).scalar_one_or_none()
    if restaurant is None:
        raise NotFoundError(f"Restaurant '{restaurant_id}' not found.", code="RESTAURANT_NOT_FOUND")

    budget = effective_budget if effective_budget is not None else profile.default_budget
    dishes_sorted = sorted(restaurant.dishes, key=lambda d: d.id)
    dish_schemas: list[DishSchema] = []

    # Resolve user coordinates and distance once per restaurant (avoids N+1 centroid queries).
    u_lat, u_lng, _ = resolve_user_coordinates(db, profile, restaurant.city)
    dist_km = haversine_km(restaurant.lat, restaurant.lng, u_lat, u_lng)
    speed_kmh = get_settings().delivery_avg_speed_kmh
    travel_mins = math.ceil((dist_km / speed_kmh) * 60.0) if dist_km > 0 else 0

    for dish in dishes_sorted:
        eta_minutes = max(0, int(dish.prep_minutes)) + travel_mins
        ledger = build_dish_safety_ledger(
            dish,
            restaurant,
            profile,
            quantity=1,
            extra_allergens=extra_allergens,
            effective_budget=budget,
            eta_minutes=eta_minutes,
            now=now,
        )
        dish_schemas.append(
            DishSchema(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=bool(dish.jain_friendly),
                spice_level=int(dish.spice_level),
                allergens=list(dish.allergens or []),
                price=float(dish.price),
                prep_minutes=int(dish.prep_minutes),
                rating=float(dish.rating),
                eligible=ledger.passed_final_check,
                safety_ledger=SafetyLedgerItemSchema(**ledger.to_dict()),
            )
        )

    min_prep = min((d.prep_minutes for d in dishes_sorted), default=15)
    summary = _to_restaurant_summary(
        db,
        restaurant,
        profile,
        min_prep_minutes=min_prep,
        matching_dish_count=sum(1 for d in dish_schemas if d.eligible),
        min_matching_price=min((d.price for d in dish_schemas if d.eligible), default=None),
        now=now,
    )
    return MenuResponse(restaurant=summary, dishes=dish_schemas, total_dishes=len(dish_schemas))
