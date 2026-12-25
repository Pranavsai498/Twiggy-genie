"""Centralized server-side safety, policy, availability, and confirmation engine.

Every ordering entrypoint (REST API, MCP tools, and Genie agent) calls these exact
functions so safety rules can never be bypassed by prompts or LLM hallucinations.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import ensure_utc
from app.models.cart import Cart
from app.models.catalog import Dish, Restaurant
from app.models.order import OrderConfirmation
from app.models.user import UserProfile
from app.services.eta_service import ETAResult, calculate_delivery_eta

SUPPORTED_DIETS: frozenset[str] = frozenset({"veg", "nonveg", "jain", "eggetarian"})
SUPPORTED_CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
)

_CITY_ALIASES: dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
}

_ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "mungfali": "peanut",
    "tree_nut": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "hazelnut": "tree_nut",
    "hazelnuts": "tree_nut",
    "pecan": "tree_nut",
    "pecans": "tree_nut",
    "kaju": "tree_nut",
    "badam": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cream": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "paneer": "dairy",
    "curd": "dairy",
    "yogurt": "dairy",
    "yoghurt": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "maida": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tofu": "soy",
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "shrimps": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "mussel": "shellfish",
    "mussels": "shellfish",
    "oyster": "shellfish",
    "squid": "shellfish",
    "calamari": "shellfish",
}

_HOURS_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")


def normalize_diet(diet: str) -> str:
    """Normalize and validate user diet string."""
    cleaned = (diet or "").strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if cleaned in ("vegetarian", "veggie"):
        cleaned = "veg"
    elif cleaned in ("nonvegetarian", "nonveg"):
        cleaned = "nonveg"
    elif cleaned in ("egg", "eggitarian", "eggetarian", "ovo"):
        cleaned = "eggetarian"
    if cleaned not in SUPPORTED_DIETS:
        raise ValueError(f"Unsupported diet '{diet}'. Supported: {sorted(SUPPORTED_DIETS)}.")
    return cleaned


def normalize_city(city: str) -> str:
    """Normalize city casing and common aliases (e.g. Bangalore -> Bengaluru)."""
    cleaned = (city or "").strip().lower()
    if cleaned in _CITY_ALIASES:
        return _CITY_ALIASES[cleaned]
    return city.strip()


def normalize_allergen(raw: str) -> str:
    """Map allergen text variants to canonical dataset allergen keys."""
    token = re.sub(r"[\s\-]+", "_", (raw or "").strip().lower())
    token = re.sub(r"_+", "_", token).strip("_")
    if not token:
        return ""
    if token in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[token]
    de_spaced = token.replace("_", "")
    if de_spaced in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[de_spaced]
    if token.endswith("s") and token[:-1] in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[token[:-1]]
    return token


def normalize_allergens(values: Iterable[str] | None) -> list[str]:
    """Return sorted deduplicated canonical allergen list."""
    if not values:
        return []
    result: set[str] = set()
    for val in values:
        norm = normalize_allergen(str(val))
        if norm:
            result.add(norm)
    return sorted(result)


@dataclass(frozen=True)
class SafetyCheckResult:
    """Typed outcome of a single server-side safety check."""

    allowed: bool
    code: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "reason": self.reason,
            "details": self.details,
        }


@dataclass(frozen=True)
class BudgetCheckResult:
    """Typed outcome of budget & high-value (> INR 2,000) evaluation."""

    within_budget: bool
    requires_high_value_approval: bool
    subtotal: float
    effective_budget: float | None
    high_value_threshold: float
    high_value_acknowledged: bool
    code: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "within_budget": self.within_budget,
            "requires_high_value_approval": self.requires_high_value_approval,
            "subtotal": round(self.subtotal, 2),
            "effective_budget": self.effective_budget,
            "high_value_threshold": self.high_value_threshold,
            "high_value_acknowledged": self.high_value_acknowledged,
            "code": self.code,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class SafetyLedgerEntry:
    """Verifiable backend policy outcome surfaced in tool traces and cart UI."""

    dish_id: str
    dish_name: str
    restaurant_id: str
    diet_status: str
    allergen_status: str
    availability_status: str
    budget_status: str
    eta_minutes: int | None
    passed_final_check: bool
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dish_id": self.dish_id,
            "dish_name": self.dish_name,
            "restaurant_id": self.restaurant_id,
            "diet_status": self.diet_status,
            "allergen_status": self.allergen_status,
            "availability_status": self.availability_status,
            "budget_status": self.budget_status,
            "eta_minutes": self.eta_minutes,
            "passed_final_check": self.passed_final_check,
            "reasons": self.reasons,
        }


@dataclass(frozen=True)
class CartValidationResult:
    """Full result of revalidating a user's cart before preview or placement."""

    valid: bool
    errors: list[SafetyCheckResult]
    warnings: list[str]
    subtotal: float
    max_prep_minutes: int
    eta: ETAResult | None
    budget_check: BudgetCheckResult
    applied_diet: str
    applied_allergens: list[str]
    safety_ledger: list[SafetyLedgerEntry]
    snapshot_hash: str


def check_diet_eligibility(dish: Dish, diet: str) -> SafetyCheckResult:
    """Enforce veg / eggetarian / jain / nonveg diet restrictions."""
    norm_diet = normalize_diet(diet)
    veg_type = (dish.veg_type or "").strip().lower()

    if norm_diet == "veg":
        if veg_type != "veg":
            return SafetyCheckResult(
                allowed=False,
                code="DIET_VIOLATION",
                reason=f"Blocked by diet (veg): '{dish.name}' is '{veg_type}'.",
                details={"diet": norm_diet, "dish_veg_type": veg_type, "dish_id": dish.id},
            )
    elif norm_diet == "eggetarian":
        if veg_type not in ("veg", "egg"):
            return SafetyCheckResult(
                allowed=False,
                code="DIET_VIOLATION",
                reason=f"Blocked by diet (eggetarian): '{dish.name}' is '{veg_type}'.",
                details={"diet": norm_diet, "dish_veg_type": veg_type, "dish_id": dish.id},
            )
    elif norm_diet == "jain":
        if veg_type != "veg" or not bool(dish.jain_friendly):
            return SafetyCheckResult(
                allowed=False,
                code="DIET_VIOLATION",
                reason=(
                    f"Blocked by diet (jain): '{dish.name}' must be veg and jain-friendly "
                    f"(got veg_type='{veg_type}', jain_friendly={bool(dish.jain_friendly)})."
                ),
                details={
                    "diet": norm_diet,
                    "dish_veg_type": veg_type,
                    "jain_friendly": bool(dish.jain_friendly),
                    "dish_id": dish.id,
                },
            )
    # nonveg permits veg, egg, and nonveg.
    return SafetyCheckResult(
        allowed=True,
        code="DIET_OK",
        reason=f"Allowed by diet ({norm_diet}).",
        details={"diet": norm_diet, "dish_veg_type": veg_type, "jain_friendly": bool(dish.jain_friendly)},
    )


def check_allergen_eligibility(dish: Dish, blocked_allergens: Iterable[str]) -> SafetyCheckResult:
    """Reject dishes containing any normalized prohibited allergen."""
    blocked = set(normalize_allergens(blocked_allergens))
    dish_allergens = set(normalize_allergens(dish.allergens or []))
    # Defensive invariant: any egg-typed dish implicitly carries 'egg'.
    if (dish.veg_type or "").strip().lower() == "egg":
        dish_allergens.add("egg")

    overlap = sorted(blocked & dish_allergens)
    if overlap:
        joined = ", ".join(overlap)
        return SafetyCheckResult(
            allowed=False,
            code="ALLERGEN_VIOLATION",
            reason=f"Blocked because of allergen ({joined}): '{dish.name}' contains {joined}.",
            details={
                "dish_id": dish.id,
                "blocked_allergens": overlap,
                "dish_allergens": sorted(dish_allergens),
            },
        )
    return SafetyCheckResult(
        allowed=True,
        code="ALLERGEN_OK",
        reason="No blocked allergens detected." if blocked else "No allergen restrictions set.",
        details={"dish_allergens": sorted(dish_allergens), "checked_against": sorted(blocked)},
    )


def _parse_open_hours(open_hours: str) -> tuple[time, time] | None:
    match = _HOURS_RE.match((open_hours or "").strip())
    if not match:
        return None
    h1, m1, h2, m2 = (int(g) for g in match.groups())
    if h2 == 24 and m2 == 0:
        return time(0, 0), time(0, 0)
    if not (0 <= h1 <= 23 and 0 <= m1 <= 59 and 0 <= h2 <= 23 and 0 <= m2 <= 59):
        return None
    return time(h1, m1), time(h2, m2)


def is_within_open_hours(open_hours: str, local_dt: datetime) -> bool:
    """Evaluate HH:MM-HH:MM including overnight windows such as 18:00-02:00."""
    parsed = _parse_open_hours(open_hours)
    if parsed is None:
        return False
    start, end = parsed
    if start == end:
        return True  # 00:00-00:00 or 00:00-24:00 represents 24h operation.
    current = local_dt.time()
    if start < end:
        return start <= current < end
    # Overnight window (e.g. 18:00-02:00): open from 18:00..23:59 or 00:00..01:59.
    return current >= start or current < end


def check_restaurant_availability(
    restaurant: Restaurant,
    *,
    now: datetime | None = None,
    enforce_hours: bool | None = None,
    tz_name: str | None = None,
) -> SafetyCheckResult:
    """Enforce both dataset is_open flag and operating hours (including overnight)."""
    cfg = get_settings()
    if not bool(restaurant.is_open):
        return SafetyCheckResult(
            allowed=False,
            code="RESTAURANT_CLOSED",
            reason=f"Blocked because restaurant '{restaurant.name}' ({restaurant.id}) is currently closed.",
            details={"restaurant_id": restaurant.id, "is_open": False, "open_hours": restaurant.open_hours},
        )

    should_check_hours = cfg.enforce_open_hours if enforce_hours is None else enforce_hours
    if should_check_hours:
        zone = ZoneInfo(tz_name or cfg.app_timezone)
        ref_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        assert ref_utc is not None
        local_dt = ref_utc.astimezone(zone)
        if not is_within_open_hours(restaurant.open_hours, local_dt):
            return SafetyCheckResult(
                allowed=False,
                code="RESTAURANT_OUTSIDE_HOURS",
                reason=(
                    f"Blocked because restaurant '{restaurant.name}' ({restaurant.id}) is outside "
                    f"operating hours ({restaurant.open_hours}, local time {local_dt.strftime('%H:%M')} "
                    f"{zone.key})."
                ),
                details={
                    "restaurant_id": restaurant.id,
                    "is_open": True,
                    "open_hours": restaurant.open_hours,
                    "local_time": local_dt.strftime("%H:%M"),
                    "timezone": zone.key,
                },
            )

    return SafetyCheckResult(
        allowed=True,
        code="RESTAURANT_OPEN",
        reason=f"Restaurant is open ({restaurant.open_hours}).",
        details={"restaurant_id": restaurant.id, "is_open": True, "open_hours": restaurant.open_hours},
    )


def check_budget_limit(
    subtotal: float,
    effective_budget: float | None,
    *,
    high_value_threshold: float | None = None,
    high_value_acknowledged: bool = False,
) -> BudgetCheckResult:
    """Evaluate user/request budget and mandatory > INR 2,000 high-value gate."""
    threshold = (
        high_value_threshold
        if high_value_threshold is not None
        else get_settings().high_value_threshold_inr
    )
    within_budget = True if effective_budget is None else subtotal <= float(effective_budget)
    exceeds_high_value = subtotal > float(threshold)
    needs_hv_approval = exceeds_high_value and not high_value_acknowledged

    if needs_hv_approval:
        code = "HIGH_VALUE_APPROVAL_REQUIRED"
        reason = (
            f"Cart total INR {subtotal:.2f} exceeds INR {threshold:.2f}. "
            "Explicit additional approval is required before issuing an order confirmation."
        )
    elif not within_budget:
        code = "BUDGET_EXCEEDED"
        reason = (
            f"Cart total INR {subtotal:.2f} exceeds budget of INR {float(effective_budget):.2f}."
        )
    elif exceeds_high_value and high_value_acknowledged:
        code = "HIGH_VALUE_APPROVED"
        reason = (
            f"High-value total INR {subtotal:.2f} (> INR {threshold:.2f}) explicitly approved; "
            "final order confirmation is still required."
        )
    else:
        code = "BUDGET_OK"
        reason = (
            f"Within budget (INR {subtotal:.2f} <= INR {float(effective_budget):.2f})."
            if effective_budget is not None
            else f"No budget cap applied (INR {subtotal:.2f})."
        )

    return BudgetCheckResult(
        within_budget=within_budget,
        requires_high_value_approval=needs_hv_approval,
        subtotal=round(subtotal, 2),
        effective_budget=float(effective_budget) if effective_budget is not None else None,
        high_value_threshold=float(threshold),
        high_value_acknowledged=bool(high_value_acknowledged),
        code=code,
        reason=reason,
    )


def compute_cart_snapshot_hash(
    restaurant_id: str,
    items: list[tuple[str, int, float]],
    delivery_city: str,
    delivery_address: str,
) -> str:
    """Compute a deterministic SHA-256 fingerprint of the exact orderable cart state."""
    canonical = {
        "restaurant_id": restaurant_id,
        "items": [[did, int(qty), round(float(price), 2)] for did, qty, price in sorted(items)],
        "city": delivery_city.strip().lower(),
        "address": delivery_address.strip(),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_dish_safety_ledger(
    dish: Dish,
    restaurant: Restaurant,
    profile: UserProfile,
    *,
    quantity: int = 1,
    current_cart_subtotal: float = 0.0,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    eta_minutes: int | None = None,
    now: datetime | None = None,
) -> SafetyLedgerEntry:
    """Build a real backend Safety Ledger record for a single dish evaluation."""
    blocked_allergens = normalize_allergens(list(profile.allergens or []) + list(extra_allergens or []))
    diet_res = check_diet_eligibility(dish, profile.diet)
    allergen_res = check_allergen_eligibility(dish, blocked_allergens)
    avail_res = check_restaurant_availability(restaurant, now=now)

    projected_total = current_cart_subtotal + float(dish.price) * max(1, int(quantity))
    budget_res = check_budget_limit(projected_total, effective_budget)

    reasons = [diet_res.reason, allergen_res.reason, avail_res.reason, budget_res.reason]
    if eta_minutes is not None:
        reasons.append(f"Estimated delivery ETA: {eta_minutes} mins.")

    passed = diet_res.allowed and allergen_res.allowed and avail_res.allowed
    return SafetyLedgerEntry(
        dish_id=dish.id,
        dish_name=dish.name,
        restaurant_id=restaurant.id,
        diet_status=diet_res.code,
        allergen_status=allergen_res.code,
        availability_status=avail_res.code,
        budget_status=budget_res.code,
        eta_minutes=eta_minutes,
        passed_final_check=passed,
        reasons=reasons,
    )


def validate_cart(
    db: Session,
    profile: UserProfile,
    cart: Cart,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    high_value_acknowledged: bool = False,
    now: datetime | None = None,
) -> CartValidationResult:
    """Revalidate every cart invariant against live DB records and user safety rules."""
    applied_diet = normalize_diet(profile.diet)
    applied_allergens = normalize_allergens(list(profile.allergens or []) + list(extra_allergens or []))
    budget = effective_budget if effective_budget is not None else profile.default_budget
    errors: list[SafetyCheckResult] = []
    warnings: list[str] = []
    ledger: list[SafetyLedgerEntry] = []

    if not cart.items:
        errors.append(
            SafetyCheckResult(
                allowed=False,
                code="CART_EMPTY",
                reason="Your cart is empty. Add at least one dish before previewing an order.",
            )
        )
        return CartValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            subtotal=0.0,
            max_prep_minutes=0,
            eta=None,
            budget_check=check_budget_limit(0.0, budget, high_value_acknowledged=high_value_acknowledged),
            applied_diet=applied_diet,
            applied_allergens=applied_allergens,
            safety_ledger=ledger,
            snapshot_hash="",
        )

    restaurant = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    if restaurant is None:
        errors.append(
            SafetyCheckResult(
                allowed=False,
                code="RESTAURANT_NOT_FOUND",
                reason="The restaurant associated with this cart could not be found.",
            )
        )
        return CartValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            subtotal=0.0,
            max_prep_minutes=0,
            eta=None,
            budget_check=check_budget_limit(0.0, budget, high_value_acknowledged=high_value_acknowledged),
            applied_diet=applied_diet,
            applied_allergens=applied_allergens,
            safety_ledger=ledger,
            snapshot_hash="",
        )

    avail_res = check_restaurant_availability(restaurant, now=now)
    if not avail_res.allowed:
        errors.append(avail_res)

    subtotal = 0.0
    max_prep = 0
    snapshot_items: list[tuple[str, int, float]] = []

    for item in cart.items:
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            errors.append(
                SafetyCheckResult(
                    allowed=False,
                    code="DISH_NOT_FOUND",
                    reason=f"Dish '{item.dish_id}' is no longer available.",
                )
            )
            continue

        if dish.restaurant_id != restaurant.id:
            errors.append(
                SafetyCheckResult(
                    allowed=False,
                    code="MIXED_RESTAURANT_CART",
                    reason=(
                        f"Dish '{dish.name}' ({dish.id}) belongs to {dish.restaurant_id}, "
                        f"not {restaurant.id}."
                    ),
                )
            )

        if item.quantity <= 0:
            errors.append(
                SafetyCheckResult(
                    allowed=False,
                    code="INVALID_QUANTITY",
                    reason=f"Invalid quantity {item.quantity} for '{dish.name}'.",
                )
            )
            continue

        line_total = float(dish.price) * int(item.quantity)
        subtotal += line_total
        max_prep = max(max_prep, int(dish.prep_minutes))
        snapshot_items.append((dish.id, int(item.quantity), float(dish.price)))

        diet_res = check_diet_eligibility(dish, applied_diet)
        allergen_res = check_allergen_eligibility(dish, applied_allergens)
        if not diet_res.allowed:
            errors.append(diet_res)
        if not allergen_res.allowed:
            errors.append(allergen_res)

        ledger.append(
            SafetyLedgerEntry(
                dish_id=dish.id,
                dish_name=dish.name,
                restaurant_id=restaurant.id,
                diet_status=diet_res.code,
                allergen_status=allergen_res.code,
                availability_status=avail_res.code,
                budget_status="PENDING_TOTAL",
                eta_minutes=None,
                passed_final_check=diet_res.allowed and allergen_res.allowed and avail_res.allowed,
                reasons=[diet_res.reason, allergen_res.reason, avail_res.reason],
            )
        )

    eta: ETAResult | None = None
    if max_prep > 0:
        eta = calculate_delivery_eta(db, restaurant, profile, max_prep)

    budget_check = check_budget_limit(
        subtotal,
        budget,
        high_value_acknowledged=high_value_acknowledged,
    )
    if not budget_check.within_budget:
        warnings.append(budget_check.reason)
    if budget_check.requires_high_value_approval:
        warnings.append(budget_check.reason)

    # Update ledger entries with final total budget status and ETA.
    final_ledger = [
        SafetyLedgerEntry(
            dish_id=entry.dish_id,
            dish_name=entry.dish_name,
            restaurant_id=entry.restaurant_id,
            diet_status=entry.diet_status,
            allergen_status=entry.allergen_status,
            availability_status=entry.availability_status,
            budget_status=budget_check.code,
            eta_minutes=eta.eta_minutes if eta else None,
            passed_final_check=entry.passed_final_check,
            reasons=entry.reasons
            + [budget_check.reason]
            + ([f"Estimated delivery ETA: {eta.eta_minutes} mins."] if eta else []),
        )
        for entry in ledger
    ]

    snapshot_hash = compute_cart_snapshot_hash(
        restaurant.id,
        snapshot_items,
        profile.city,
        profile.delivery_address,
    )

    return CartValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        subtotal=round(subtotal, 2),
        max_prep_minutes=max_prep,
        eta=eta,
        budget_check=budget_check,
        applied_diet=applied_diet,
        applied_allergens=applied_allergens,
        safety_ledger=final_ledger,
        snapshot_hash=snapshot_hash,
    )


def validate_order_confirmation(
    confirmation: OrderConfirmation | None,
    *,
    user_id: str,
    cart: Cart,
    current_snapshot_hash: str,
    now: datetime | None = None,
) -> SafetyCheckResult:
    """Validate ownership, single-use state, expiry, and cart snapshot binding."""
    if confirmation is None:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_NOT_FOUND",
            reason="Invalid confirmation_id. Run preview_order first to generate a valid confirmation.",
        )
    if confirmation.user_id != user_id:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_WRONG_USER",
            reason="This confirmation_id does not belong to the authenticated user.",
        )
    if confirmation.consumed_at is not None:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_ALREADY_USED",
            reason="This confirmation_id has already been used to place an order.",
        )
    if confirmation.invalidated_at is not None:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_INVALIDATED",
            reason="This confirmation_id was invalidated because the cart changed. Run preview_order again.",
        )

    ref_now = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    expires_at = ensure_utc(confirmation.expires_at)
    assert ref_now is not None and expires_at is not None
    if ref_now >= expires_at:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_EXPIRED",
            reason="This confirmation_id has expired. Run preview_order again for a fresh confirmation.",
        )
    if confirmation.cart_id != cart.id or confirmation.cart_version != cart.version:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_CART_CHANGED",
            reason="The cart was modified after preview_order. Run preview_order again.",
        )
    if confirmation.cart_snapshot_hash != current_snapshot_hash:
        return SafetyCheckResult(
            allowed=False,
            code="CONFIRMATION_SNAPSHOT_MISMATCH",
            reason="Cart contents, prices, or delivery details changed after preview_order.",
        )

    return SafetyCheckResult(
        allowed=True,
        code="CONFIRMATION_VALID",
        reason="Confirmation is valid and matches the current cart snapshot.",
    )
