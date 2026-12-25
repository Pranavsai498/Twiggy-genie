"""Cart domain service shared by REST API, MCP server, and Genie agent."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import ConflictError, NotFoundError, SafetyViolationError, ValidationError
from app.db.base import utcnow
from app.models.agent import AgentSession
from app.models.cart import Cart, CartItem
from app.models.catalog import Dish, Restaurant
from app.models.order import OrderConfirmation
from app.models.user import User, UserProfile
from app.schemas.commerce import (
    BudgetCheckSchema,
    CartItemSchema,
    CartMutationResponse,
    CartResponse,
    ETAResponseSchema,
    SafetyLedgerItemSchema,
)
from app.services.eta_service import calculate_delivery_eta
from app.services.safety_engine import (
    build_dish_safety_ledger,
    check_allergen_eligibility,
    check_budget_limit,
    check_diet_eligibility,
    check_restaurant_availability,
    normalize_allergens,
    normalize_diet,
    validate_cart,
)

MAX_ITEM_QUANTITY = 50


def get_or_create_cart(db: Session, user_id: str) -> Cart:
    """Load (or create) the single cart belonging to user_id."""
    cart = (
        db.execute(
            select(Cart)
            .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
            .where(Cart.user_id == user_id)
            .execution_options(populate_existing=True)
        )
        .scalar_one_or_none()
    )
    if cart is None:
        cart = Cart(user_id=user_id, version=0)
        db.add(cart)
        db.commit()
        db.refresh(cart)
    return cart


def invalidate_cart_confirmations(db: Session, cart: Cart) -> int:
    """Invalidate any unconsumed confirmation IDs tied to this cart after mutation."""
    now = utcnow()
    confirmations = (
        db.execute(
            select(OrderConfirmation).where(
                OrderConfirmation.cart_id == cart.id,
                OrderConfirmation.consumed_at.is_(None),
                OrderConfirmation.invalidated_at.is_(None),
            )
        )
        .scalars()
        .all()
    )
    for conf in confirmations:
        conf.invalidated_at = now
    # Keep agent sessions consistent when cart mutates via REST or MCP.
    sessions = (
        db.execute(
            select(AgentSession).where(
                AgentSession.user_id == cart.user_id,
                AgentSession.state.in_(("AWAITING_ORDER_CONFIRMATION", "AWAITING_HIGH_VALUE_APPROVAL")),
            )
        )
        .scalars()
        .all()
    )
    for sess in sessions:
        sess.pending_confirmation_id = None
        sess.pending_cart_version = None
        sess.high_value_approved_for_version = None
        sess.state = "EDITING_CART" if cart.items else "DISCOVERY"
    return len(confirmations)


def serialize_cart(
    db: Session,
    cart: Cart,
    profile: UserProfile,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> CartResponse:
    """Serialize live cart with recalculated prices, ETA, budget status, and Safety Ledger."""
    applied_diet = normalize_diet(profile.diet)
    applied_allergens = normalize_allergens(list(profile.allergens or []) + list(extra_allergens or []))
    budget = effective_budget if effective_budget is not None else profile.default_budget

    validation = validate_cart(
        db,
        profile,
        cart,
        extra_allergens=applied_allergens,
        effective_budget=budget,
        now=now,
    )

    ledger_by_dish = {entry.dish_id: entry for entry in validation.safety_ledger}
    restaurant = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None

    items_out: list[CartItemSchema] = []
    item_count = 0
    for item in cart.items:
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            continue
        line_total = round(float(dish.price) * int(item.quantity), 2)
        item_count += int(item.quantity)
        ledger_entry = ledger_by_dish.get(dish.id)
        items_out.append(
            CartItemSchema(
                dish_id=dish.id,
                dish_name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=bool(dish.jain_friendly),
                spice_level=int(dish.spice_level),
                allergens=list(dish.allergens or []),
                quantity=int(item.quantity),
                unit_price=float(dish.price),
                line_total=line_total,
                prep_minutes=int(dish.prep_minutes),
                safety_ledger=SafetyLedgerItemSchema(**ledger_entry.to_dict()) if ledger_entry else None,
            )
        )

    eta_schema = (
        ETAResponseSchema(
            eta_minutes=validation.eta.eta_minutes,
            prep_minutes=validation.eta.prep_minutes,
            travel_minutes=validation.eta.travel_minutes,
            distance_km=validation.eta.distance_km,
            used_city_centroid=validation.eta.used_city_centroid,
            speed_kmh=validation.eta.speed_kmh,
        )
        if validation.eta is not None
        else None
    )

    budget_schema = (
        BudgetCheckSchema(**validation.budget_check.to_dict()) if items_out else None
    )

    return CartResponse(
        cart_id=cart.id,
        version=cart.version,
        restaurant_id=restaurant.id if restaurant else None,
        restaurant_name=restaurant.name if restaurant else None,
        restaurant_is_open=restaurant.is_open if restaurant else None,
        restaurant_open_hours=restaurant.open_hours if restaurant else None,
        items=items_out,
        item_count=item_count,
        subtotal=validation.subtotal,
        eta=eta_schema,
        applied_diet=applied_diet,
        applied_allergens=applied_allergens,
        budget_check=budget_schema,
        safety_ledger=[SafetyLedgerItemSchema(**e.to_dict()) for e in validation.safety_ledger],
        warnings=validation.warnings,
    )


def add_to_cart(
    db: Session,
    user: User,
    profile: UserProfile,
    dish_id: str,
    quantity: int = 1,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> CartMutationResponse:
    """Safely add a dish to the authenticated user's cart after all policy checks."""
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1 or quantity > MAX_ITEM_QUANTITY:
        raise ValidationError(
            f"Quantity must be an integer between 1 and {MAX_ITEM_QUANTITY}.",
            code="INVALID_QUANTITY",
        )

    did = (dish_id or "").strip().upper()
    dish = db.get(Dish, did)
    if dish is None:
        raise NotFoundError(f"Dish '{dish_id}' not found.", code="DISH_NOT_FOUND")

    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise NotFoundError(f"Restaurant '{dish.restaurant_id}' not found.", code="RESTAURANT_NOT_FOUND")

    cart = get_or_create_cart(db, user.id)
    blocked_allergens = normalize_allergens(list(profile.allergens or []) + list(extra_allergens or []))
    budget = effective_budget if effective_budget is not None else profile.default_budget
    eta_res = calculate_delivery_eta(db, restaurant, profile, dish.prep_minutes)

    existing_item = next((i for i in cart.items if i.dish_id == dish.id), None)
    new_qty = (existing_item.quantity + quantity) if existing_item else quantity
    if new_qty > MAX_ITEM_QUANTITY:
        raise ValidationError(
            f"Total quantity for '{dish.name}' cannot exceed {MAX_ITEM_QUANTITY}.",
            code="INVALID_QUANTITY",
        )

    # Calculate current subtotal (excluding this dish's previous count when updating)
    other_subtotal = 0.0
    for it in cart.items:
        if it.dish_id == dish.id:
            continue
        other_dish = db.get(Dish, it.dish_id)
        if other_dish is not None:
            other_subtotal += float(other_dish.price) * int(it.quantity)

    ledger = build_dish_safety_ledger(
        dish,
        restaurant,
        profile,
        quantity=new_qty,
        current_cart_subtotal=other_subtotal,
        extra_allergens=blocked_allergens,
        effective_budget=budget,
        eta_minutes=eta_res.eta_minutes,
        now=now,
    )

    # 1. Restaurant availability (is_open + open_hours including overnight).
    avail_res = check_restaurant_availability(restaurant, now=now)
    if not avail_res.allowed:
        raise SafetyViolationError(
            avail_res.reason,
            code=avail_res.code,
            details={"safety_ledger": ledger.to_dict(), **avail_res.details},
        )

    # 2. Diet restriction enforcement.
    diet_res = check_diet_eligibility(dish, profile.diet)
    if not diet_res.allowed:
        raise SafetyViolationError(
            diet_res.reason,
            code=diet_res.code,
            details={"safety_ledger": ledger.to_dict(), **diet_res.details},
        )

    # 3. Allergen restriction enforcement.
    allergen_res = check_allergen_eligibility(dish, blocked_allergens)
    if not allergen_res.allowed:
        raise SafetyViolationError(
            allergen_res.reason,
            code=allergen_res.code,
            details={"safety_ledger": ledger.to_dict(), **allergen_res.details},
        )

    # 4. Prevent silently combining items from multiple restaurants.
    if cart.restaurant_id is not None and cart.restaurant_id != restaurant.id and cart.items:
        current_rest = db.get(Restaurant, cart.restaurant_id)
        current_name = current_rest.name if current_rest else cart.restaurant_id
        raise ConflictError(
            f"Your cart currently has items from '{current_name}' ({cart.restaurant_id}). "
            f"Clear your cart before adding '{dish.name}' from '{restaurant.name}' ({restaurant.id}).",
            code="MIXED_RESTAURANT_CART",
            details={
                "current_restaurant_id": cart.restaurant_id,
                "new_restaurant_id": restaurant.id,
            },
        )

    cart.restaurant_id = restaurant.id
    if existing_item is not None:
        existing_item.quantity = new_qty
        existing_item.unit_price = float(dish.price)
        existing_item.safety_note = ledger.to_dict()
    else:
        cart.items.append(
            CartItem(
                dish_id=dish.id,
                quantity=new_qty,
                unit_price=float(dish.price),
                safety_note=ledger.to_dict(),
            )
        )

    cart.version += 1
    invalidate_cart_confirmations(db, cart)
    db.commit()

    refreshed_cart = get_or_create_cart(db, user.id)
    cart_response = serialize_cart(
        db,
        refreshed_cart,
        profile,
        extra_allergens=blocked_allergens,
        effective_budget=budget,
        now=now,
    )
    msg = f"Added {quantity}x {dish.name} ({dish.id}) from {restaurant.name} to cart."
    if cart_response.budget_check and cart_response.budget_check.requires_high_value_approval:
        msg += f" Note: {cart_response.budget_check.reason}"
    elif cart_response.budget_check and not cart_response.budget_check.within_budget:
        msg += f" Note: {cart_response.budget_check.reason}"

    return CartMutationResponse(
        message=msg,
        dish_ledger=SafetyLedgerItemSchema(**ledger.to_dict()),
        cart=cart_response,
    )


def update_cart_item_quantity(
    db: Session,
    user: User,
    profile: UserProfile,
    dish_id: str,
    quantity: int,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> CartMutationResponse:
    """Set exact quantity for a cart item (quantity=0 removes it)."""
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0 or quantity > MAX_ITEM_QUANTITY:
        raise ValidationError(
            f"Quantity must be an integer between 0 and {MAX_ITEM_QUANTITY}.",
            code="INVALID_QUANTITY",
        )

    if quantity == 0:
        return remove_cart_item(db, user, profile, dish_id, extra_allergens=extra_allergens, effective_budget=effective_budget, now=now)

    did = (dish_id or "").strip().upper()
    cart = get_or_create_cart(db, user.id)
    existing = next((i for i in cart.items if i.dish_id == did), None)
    if existing is None:
        raise NotFoundError(f"Dish '{dish_id}' is not in your cart.", code="CART_ITEM_NOT_FOUND")

    dish = db.get(Dish, did)
    restaurant = db.get(Restaurant, dish.restaurant_id) if dish else None
    if dish is None or restaurant is None:
        raise NotFoundError(f"Dish '{dish_id}' no longer exists.", code="DISH_NOT_FOUND")

    blocked_allergens = normalize_allergens(list(profile.allergens or []) + list(extra_allergens or []))
    for check in (
        check_restaurant_availability(restaurant, now=now),
        check_diet_eligibility(dish, profile.diet),
        check_allergen_eligibility(dish, blocked_allergens),
    ):
        if not check.allowed:
            raise SafetyViolationError(check.reason, code=check.code, details=check.details)

    existing.quantity = quantity
    existing.unit_price = float(dish.price)
    eta_res = calculate_delivery_eta(db, restaurant, profile, dish.prep_minutes)
    other_subtotal = sum(
        float(d.price) * int(it.quantity)
        for it in cart.items
        if it.dish_id != did and (d := db.get(Dish, it.dish_id)) is not None
    )
    updated_ledger = build_dish_safety_ledger(
        dish,
        restaurant,
        profile,
        quantity=quantity,
        current_cart_subtotal=other_subtotal,
        extra_allergens=blocked_allergens,
        effective_budget=effective_budget if effective_budget is not None else profile.default_budget,
        eta_minutes=eta_res.eta_minutes,
        now=now,
    )
    existing.safety_note = updated_ledger.to_dict()
    cart.version += 1
    invalidate_cart_confirmations(db, cart)
    db.commit()

    refreshed = get_or_create_cart(db, user.id)
    cart_response = serialize_cart(db, refreshed, profile, extra_allergens=blocked_allergens, effective_budget=effective_budget, now=now)
    return CartMutationResponse(
        message=f"Updated {dish.name} ({dish.id}) quantity to {quantity}.",
        cart=cart_response,
    )


def remove_cart_item(
    db: Session,
    user: User,
    profile: UserProfile,
    dish_id: str,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> CartMutationResponse:
    """Remove a single dish from the authenticated user's cart."""
    did = (dish_id or "").strip().upper()
    cart = get_or_create_cart(db, user.id)
    existing = next((i for i in cart.items if i.dish_id == did), None)
    if existing is None:
        raise NotFoundError(f"Dish '{dish_id}' is not in your cart.", code="CART_ITEM_NOT_FOUND")

    cart.items.remove(existing)
    db.flush()
    if not cart.items:
        cart.restaurant_id = None
    cart.version += 1
    invalidate_cart_confirmations(db, cart)
    db.commit()
    db.expire(cart)

    refreshed = get_or_create_cart(db, user.id)
    cart_response = serialize_cart(db, refreshed, profile, extra_allergens=extra_allergens, effective_budget=effective_budget, now=now)
    return CartMutationResponse(
        message=f"Removed {did} from cart.",
        cart=cart_response,
    )


def clear_cart(
    db: Session,
    user: User,
    profile: UserProfile,
    *,
    now: datetime | None = None,
) -> CartMutationResponse:
    """Remove all items from the user's cart and invalidate pending confirmations."""
    cart = get_or_create_cart(db, user.id)
    cart.items.clear()
    cart.restaurant_id = None
    cart.version += 1
    invalidate_cart_confirmations(db, cart)
    db.commit()
    db.expire(cart)

    refreshed = get_or_create_cart(db, user.id)
    return CartMutationResponse(
        message="Cart cleared.",
        cart=serialize_cart(db, refreshed, profile, now=now),
    )


def view_cart(
    db: Session,
    user: User,
    profile: UserProfile,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> CartResponse:
    cart = get_or_create_cart(db, user.id)
    return serialize_cart(
        db,
        cart,
        profile,
        extra_allergens=extra_allergens,
        effective_budget=effective_budget,
        now=now,
    )
