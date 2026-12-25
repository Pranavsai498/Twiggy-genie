"""Order preview, confirmation lifecycle, atomic placement, tracking, and cancellation."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError, SafetyViolationError
from app.db.base import ensure_utc, utcnow
from app.models.agent import AgentSession
from app.models.cart import Cart
from app.models.catalog import Dish, Restaurant
from app.models.order import Order, OrderConfirmation, OrderItem, OrderStatusEvent
from app.models.user import User, UserProfile
from app.schemas.commerce import (
    BudgetCheckSchema,
    CartItemSchema,
    ETAResponseSchema,
    OrderItemSchema,
    OrderPreviewResponse,
    OrderResponse,
    OrderStatusEventSchema,
    SafetyLedgerItemSchema,
)
from app.services.cart_service import get_or_create_cart, invalidate_cart_confirmations
from app.services.safety_engine import (
    validate_cart,
    validate_order_confirmation,
)

CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})


def _lifecycle_schedule() -> list[tuple[str, int, str]]:
    cfg = get_settings()
    return [
        ("ACCEPTED", cfg.order_accept_seconds, "Restaurant accepted your order."),
        ("PREPARING", cfg.order_prepare_seconds, "Kitchen is preparing your food."),
        ("OUT_FOR_DELIVERY", cfg.order_out_for_delivery_seconds, "Delivery partner picked up your order."),
        ("DELIVERED", cfg.order_deliver_seconds, "Order delivered. Enjoy your meal!"),
    ]


def advance_order_status(db: Session, order: Order, *, now: datetime | None = None) -> Order:
    """Persist any due lifecycle transitions based on elapsed time since placed_at.

    Because transitions are derived from persisted `placed_at` timestamps and stored as
    idempotent `OrderStatusEvent` rows, order progress survives restarts and deploys.
    """
    if order.status in ("CANCELLED", "DELIVERED"):
        return order

    ref_now = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    placed_at = ensure_utc(order.placed_at)
    assert ref_now is not None and placed_at is not None

    existing_statuses = {ev.status for ev in order.status_events}
    changed = False

    for status, offset_seconds, note in _lifecycle_schedule():
        scheduled_at = placed_at + timedelta(seconds=offset_seconds)
        if ref_now >= scheduled_at:
            if status not in existing_statuses:
                db.add(
                    OrderStatusEvent(
                        order_id=order.id,
                        status=status,
                        note=note,
                        occurred_at=scheduled_at,
                    )
                )
                existing_statuses.add(status)
            if order.status != status:
                order.status = status
                changed = True
            if status == "DELIVERED" and order.delivered_at is None:
                order.delivered_at = scheduled_at
                changed = True

    if changed:
        try:
            db.commit()
            db.refresh(order)
        except IntegrityError:
            # Concurrent poll inserted the same (order_id, status) event first; reload cleanly.
            db.rollback()
            reloaded = (
                db.execute(
                    select(Order)
                    .options(selectinload(Order.items), selectinload(Order.status_events))
                    .where(Order.id == order.id)
                )
                .scalar_one_or_none()
            )
            if reloaded is not None:
                return reloaded
    return order


_STATUS_ORDER: dict[str, int] = {
    "PLACED": 0,
    "ACCEPTED": 1,
    "PREPARING": 2,
    "OUT_FOR_DELIVERY": 3,
    "DELIVERED": 4,
    "CANCELLED": 5,
}


def serialize_order(db: Session, order: Order) -> OrderResponse:
    restaurant = db.get(Restaurant, order.restaurant_id)
    ordered_events = sorted(
        order.status_events,
        key=lambda ev: (_STATUS_ORDER.get(ev.status, 99), ev.id or 0),
    )
    return OrderResponse(
        id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=restaurant.name if restaurant else order.restaurant_id,
        status=order.status,
        subtotal=float(order.subtotal),
        eta_minutes=int(order.eta_minutes),
        delivery_address=order.delivery_address,
        delivery_city=order.delivery_city,
        applied_diet=order.applied_diet,
        applied_allergens=list(order.applied_allergens or []),
        items=[
            OrderItemSchema(
                dish_id=it.dish_id,
                dish_name=it.dish_name,
                quantity=int(it.quantity),
                unit_price=float(it.unit_price),
                line_total=float(it.line_total),
                veg_type=it.veg_type,
                jain_friendly=bool(it.jain_friendly),
                allergens=list(it.allergens or []),
            )
            for it in order.items
        ],
        status_events=[
            OrderStatusEventSchema(
                status=ev.status,
                note=ev.note,
                occurred_at=ensure_utc(ev.occurred_at) or ev.occurred_at,
            )
            for ev in ordered_events
        ],
        safety_ledger=[
            SafetyLedgerItemSchema(**entry) for entry in (order.safety_ledger or [])
        ],
        cancellable=order.status in CANCELLABLE_STATUSES,
        placed_at=ensure_utc(order.placed_at) or order.placed_at,
        delivered_at=ensure_utc(order.delivered_at),
        cancelled_at=ensure_utc(order.cancelled_at),
        cancellation_reason=order.cancellation_reason,
    )


def _build_preview_items(db: Session, cart: Cart, ledger_list: list[SafetyLedgerItemSchema]) -> list[CartItemSchema]:
    ledger_by_dish = {l.dish_id: l for l in ledger_list}
    items_out: list[CartItemSchema] = []
    for item in cart.items:
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            continue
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
                line_total=round(float(dish.price) * int(item.quantity), 2),
                prep_minutes=int(dish.prep_minutes),
                safety_ledger=ledger_by_dish.get(dish.id),
            )
        )
    return items_out


def preview_order(
    db: Session,
    user: User,
    profile: UserProfile,
    *,
    high_value_acknowledged: bool = False,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> OrderPreviewResponse:
    """Revalidate cart, enforce > INR 2,000 gate, and mint a short-lived confirmation_id."""
    cart = get_or_create_cart(db, user.id)
    validation = validate_cart(
        db,
        profile,
        cart,
        extra_allergens=extra_allergens,
        effective_budget=effective_budget,
        high_value_acknowledged=high_value_acknowledged,
        now=now,
    )

    if not validation.valid or validation.eta is None:
        first_error = validation.errors[0]
        raise SafetyViolationError(
            first_error.reason,
            code=first_error.code,
            details={
                "errors": [e.to_dict() for e in validation.errors],
                "safety_ledger": [l.to_dict() for l in validation.safety_ledger],
            },
        )

    restaurant = db.get(Restaurant, cart.restaurant_id)
    assert restaurant is not None
    ledger_schemas = [SafetyLedgerItemSchema(**l.to_dict()) for l in validation.safety_ledger]
    items_out = _build_preview_items(db, cart, ledger_schemas)
    eta_schema = ETAResponseSchema(
        eta_minutes=validation.eta.eta_minutes,
        prep_minutes=validation.eta.prep_minutes,
        travel_minutes=validation.eta.travel_minutes,
        distance_km=validation.eta.distance_km,
        used_city_centroid=validation.eta.used_city_centroid,
        speed_kmh=validation.eta.speed_kmh,
    )
    budget_schema = BudgetCheckSchema(**validation.budget_check.to_dict())

    # Always invalidate prior unconsumed confirmations so only the latest preview is valid.
    invalidate_cart_confirmations(db, cart)

    # High-value orders (> INR 2,000) MUST capture explicit extra approval BEFORE issuing confirmation_id.
    if validation.budget_check.requires_high_value_approval:
        db.commit()
        return OrderPreviewResponse(
            status="HIGH_VALUE_APPROVAL_REQUIRED",
            confirmation_id=None,
            expires_at=None,
            requires_high_value_approval=True,
            high_value_acknowledged=False,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            items=items_out,
            subtotal=validation.subtotal,
            eta=eta_schema,
            delivery_address=profile.delivery_address,
            delivery_city=profile.city,
            applied_diet=validation.applied_diet,
            applied_allergens=validation.applied_allergens,
            budget_check=budget_schema,
            safety_ledger=ledger_schemas,
            warnings=validation.warnings,
            message=(
                f"This cart totals INR {validation.subtotal:.2f}, which exceeds "
                f"INR {validation.budget_check.high_value_threshold:.2f}. "
                "Please explicitly approve this high-value order first; no confirmation ID has been issued yet."
            ),
        )

    ref_now = ensure_utc(now) if now is not None else utcnow()
    assert ref_now is not None
    ttl = get_settings().confirmation_ttl_seconds
    expires_at = ref_now + timedelta(seconds=ttl)
    confirmation_id = f"conf_{secrets.token_urlsafe(24)}"

    confirmation = OrderConfirmation(
        id=confirmation_id,
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant.id,
        cart_version=cart.version,
        cart_snapshot_hash=validation.snapshot_hash,
        snapshot_json={
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "items": [it.model_dump() for it in items_out],
            "subtotal": validation.subtotal,
            "eta_minutes": validation.eta.eta_minutes,
            "applied_diet": validation.applied_diet,
            "applied_allergens": validation.applied_allergens,
        },
        subtotal=validation.subtotal,
        eta_minutes=validation.eta.eta_minutes,
        high_value_acknowledged=bool(high_value_acknowledged),
        expires_at=expires_at,
    )
    db.add(confirmation)
    db.commit()

    return OrderPreviewResponse(
        status="CONFIRMATION_REQUIRED",
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        requires_high_value_approval=False,
        high_value_acknowledged=bool(high_value_acknowledged),
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        items=items_out,
        subtotal=validation.subtotal,
        eta=eta_schema,
        delivery_address=profile.delivery_address,
        delivery_city=profile.city,
        applied_diet=validation.applied_diet,
        applied_allergens=validation.applied_allergens,
        budget_check=budget_schema,
        safety_ledger=ledger_schemas,
        warnings=validation.warnings,
        message=(
            f"Order preview ready for INR {validation.subtotal:.2f} (ETA {validation.eta.eta_minutes} mins). "
            f"Please confirm explicitly within {ttl // 60} minutes to place this order."
        ),
    )


def place_order(
    db: Session,
    user: User,
    profile: UserProfile,
    confirmation_id: str,
    *,
    extra_allergens: Iterable[str] | None = None,
    effective_budget: float | None = None,
    now: datetime | None = None,
) -> OrderResponse:
    """Atomically consume a valid confirmation_id, revalidate safety rules, and create the order."""
    conf_id = (confirmation_id or "").strip()
    if not conf_id:
        raise SafetyViolationError(
            "A valid confirmation_id from preview_order is required to place an order.",
            code="CONFIRMATION_REQUIRED",
        )

    cart = get_or_create_cart(db, user.id)
    confirmation = db.get(OrderConfirmation, conf_id)

    # Re-run full live safety & availability checks against current DB state.
    validation = validate_cart(
        db,
        profile,
        cart,
        extra_allergens=extra_allergens,
        effective_budget=effective_budget,
        high_value_acknowledged=bool(confirmation.high_value_acknowledged) if confirmation else False,
        now=now,
    )

    conf_check = validate_order_confirmation(
        confirmation,
        user_id=user.id,
        cart=cart,
        current_snapshot_hash=validation.snapshot_hash,
        now=now,
    )
    if not conf_check.allowed:
        status_code = 409 if conf_check.code in ("CONFIRMATION_ALREADY_USED", "CONFIRMATION_INVALIDATED", "CONFIRMATION_CART_CHANGED") else 400
        if status_code == 409:
            raise ConflictError(conf_check.reason, code=conf_check.code)
        raise SafetyViolationError(conf_check.reason, code=conf_check.code)

    if not validation.valid or validation.eta is None:
        first_error = validation.errors[0]
        raise SafetyViolationError(
            first_error.reason,
            code=first_error.code,
            details={
                "errors": [e.to_dict() for e in validation.errors],
                "safety_ledger": [l.to_dict() for l in validation.safety_ledger],
            },
        )

    if validation.budget_check.requires_high_value_approval:
        raise SafetyViolationError(
            validation.budget_check.reason,
            code="HIGH_VALUE_APPROVAL_REQUIRED",
        )

    assert confirmation is not None
    ref_now = ensure_utc(now) if now is not None else utcnow()
    assert ref_now is not None

    # Atomic conditional UPDATE prevents replay and concurrent duplicate orders.
    consume_stmt = (
        update(OrderConfirmation)
        .where(
            OrderConfirmation.id == conf_id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.invalidated_at.is_(None),
            OrderConfirmation.expires_at > ref_now,
        )
        .values(consumed_at=ref_now)
        .execution_options(synchronize_session=False)
    )
    consume_result = db.execute(consume_stmt)
    if consume_result.rowcount != 1:
        db.rollback()
        raise ConflictError(
            "This confirmation_id has already been consumed, invalidated, or expired.",
            code="CONFIRMATION_REPLAY_OR_EXPIRED",
        )

    restaurant_id = cart.restaurant_id
    assert restaurant_id is not None
    order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"

    order = Order(
        id=order_id,
        user_id=user.id,
        restaurant_id=restaurant_id,
        confirmation_id=conf_id,
        status="PLACED",
        subtotal=validation.subtotal,
        eta_minutes=validation.eta.eta_minutes,
        delivery_address=profile.delivery_address,
        delivery_city=profile.city,
        applied_diet=validation.applied_diet,
        applied_allergens=validation.applied_allergens,
        safety_ledger=[l.to_dict() for l in validation.safety_ledger],
        placed_at=ref_now,
    )
    db.add(order)

    for item in cart.items:
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            continue
        db.add(
            OrderItem(
                order_id=order_id,
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=int(item.quantity),
                unit_price=float(dish.price),
                line_total=round(float(dish.price) * int(item.quantity), 2),
                veg_type=dish.veg_type,
                jain_friendly=bool(dish.jain_friendly),
                allergens=list(dish.allergens or []),
            )
        )

    db.add(
        OrderStatusEvent(
            order_id=order_id,
            status="PLACED",
            note="Order placed and confirmed.",
            occurred_at=ref_now,
        )
    )

    # Clear cart atomically within the same transaction.
    cart.items.clear()
    cart.restaurant_id = None
    cart.version += 1

    # Sync any awaiting agent sessions so REST/MCP placements don't leave stale confirmation banners.
    stale_sessions = (
        db.execute(
            select(AgentSession).where(
                AgentSession.user_id == user.id,
                (
                    AgentSession.state.in_(("AWAITING_ORDER_CONFIRMATION", "AWAITING_HIGH_VALUE_APPROVAL"))
                    | (AgentSession.pending_confirmation_id == conf_id)
                ),
            )
        )
        .scalars()
        .all()
    )
    for sess in stale_sessions:
        sess.pending_confirmation_id = None
        sess.pending_cart_version = None
        sess.high_value_approved_for_version = None
        sess.last_order_id = order_id
        sess.state = "ORDER_PLACED"

    db.commit()

    saved_order = _load_user_order(db, user.id, order_id)
    return serialize_order(db, saved_order)


def cancel_active_preview(db: Session, user: User) -> dict[str, object]:
    """Invalidate any unconsumed preview confirmation and reset awaiting chat state."""
    cart = get_or_create_cart(db, user.id)
    invalidated = invalidate_cart_confirmations(db, cart)
    db.commit()
    return {
        "cancelled": True,
        "invalidated_confirmations": invalidated,
        "state": "EDITING_CART" if cart.items else "DISCOVERY",
    }


def _load_user_order(db: Session, user_id: str, order_id: str) -> Order:
    oid = (order_id or "").strip().upper()
    order = (
        db.execute(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.status_events))
            .where(Order.id == oid, Order.user_id == user_id)
        )
        .scalar_one_or_none()
    )
    if order is None:
        raise NotFoundError(f"Order '{order_id}' not found.", code="ORDER_NOT_FOUND")
    return order


def track_order(
    db: Session,
    user: User,
    order_id: str,
    *,
    now: datetime | None = None,
) -> OrderResponse:
    order = _load_user_order(db, user.id, order_id)
    order = advance_order_status(db, order, now=now)
    return serialize_order(db, order)


def list_orders(
    db: Session,
    user: User,
    *,
    now: datetime | None = None,
) -> list[OrderResponse]:
    orders = (
        db.execute(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.status_events))
            .where(Order.user_id == user.id)
            .order_by(Order.placed_at.desc())
        )
        .scalars()
        .all()
    )
    return [serialize_order(db, advance_order_status(db, o, now=now)) for o in orders]


def cancel_order(
    db: Session,
    user: User,
    order_id: str,
    *,
    reason: str | None = None,
    now: datetime | None = None,
) -> OrderResponse:
    order = _load_user_order(db, user.id, order_id)
    order = advance_order_status(db, order, now=now)

    if order.status == "CANCELLED":
        raise ConflictError(f"Order '{order.id}' is already cancelled.", code="ORDER_ALREADY_CANCELLED")
    if order.status not in CANCELLABLE_STATUSES:
        raise ConflictError(
            f"Order '{order.id}' cannot be cancelled because it is already in status '{order.status}'. "
            f"Cancellation is only allowed in: {', '.join(sorted(CANCELLABLE_STATUSES))}.",
            code="ORDER_NOT_CANCELLABLE",
        )

    ref_now = ensure_utc(now) if now is not None else utcnow()
    assert ref_now is not None
    clean_reason = (reason or "Cancelled by customer.").strip()[:255]
    order.status = "CANCELLED"
    order.cancelled_at = ref_now
    order.cancellation_reason = clean_reason
    db.add(
        OrderStatusEvent(
            order_id=order.id,
            status="CANCELLED",
            note=clean_reason,
            occurred_at=ref_now,
        )
    )
    db.commit()
    db.refresh(order)
    return serialize_order(db, order)
