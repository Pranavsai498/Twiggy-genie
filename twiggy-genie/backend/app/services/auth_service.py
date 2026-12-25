"""Authentication, profile management, and evaluation-token domain service."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError, ConflictError, NotFoundError
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_unusable_password_hash,
    hash_password,
    verify_password,
)
from app.db.base import utcnow
from app.models.agent import AgentSession
from app.models.cart import Cart
from app.models.order import OrderConfirmation
from app.models.user import User, UserProfile
from app.schemas.auth import (
    EvalTokenRequest,
    LoginRequest,
    SignupRequest,
    UpdateProfileRequest,
    UserProfileSchema,
    UserResponse,
)
from app.services.safety_engine import normalize_allergens, normalize_city, normalize_diet

# Precomputed lazily to avoid timing side-channels when a login email does not exist.
_DUMMY_PASSWORD_HASH: str | None = None


def _get_dummy_password_hash() -> str:
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = generate_unusable_password_hash()
    return _DUMMY_PASSWORD_HASH


def serialize_user(user: User) -> UserResponse:
    profile = user.profile
    return UserResponse(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        is_eval=user.is_eval,
        created_at=user.created_at,
        profile=UserProfileSchema(
            delivery_address=profile.delivery_address,
            city=profile.city,
            lat=profile.lat,
            lng=profile.lng,
            diet=profile.diet,  # type: ignore[arg-type]
            allergens=list(profile.allergens or []),
            default_budget=profile.default_budget,
        ),
    )


def signup_user(db: Session, payload: SignupRequest) -> tuple[User, str]:
    """Register a standard user with Argon2id password hashing and initial profile."""
    email = payload.email.strip().lower()
    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("An account with this email already exists.", code="EMAIL_EXISTS")

    city = normalize_city(payload.city)
    diet = normalize_diet(payload.diet)
    allergens = normalize_allergens(payload.allergens)

    user = User(
        full_name=payload.full_name.strip(),
        email=email,
        password_hash=hash_password(payload.password),
        is_eval=False,
    )
    profile = UserProfile(
        user=user,
        delivery_address=payload.delivery_address.strip() or f"{city} (default city centroid)",
        city=city,
        lat=payload.lat,
        lng=payload.lng,
        diet=diet,
        allergens=allergens,
        default_budget=payload.default_budget,
    )
    cart = Cart(user=user, version=0)
    db.add_all([user, profile, cart])
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("An account with this email already exists.", code="EMAIL_EXISTS") from exc
    db.refresh(user)
    token = create_access_token(user.id, is_eval=False)
    return user, token


def login_user(db: Session, payload: LoginRequest) -> tuple[User, str]:
    """Verify email/password and mint a signed JWT access token."""
    email = payload.email.strip().lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None or user.is_eval:
        verify_password(payload.password, _get_dummy_password_hash())
        raise AuthenticationError("Invalid email or password.", code="INVALID_CREDENTIALS")
    if not verify_password(payload.password, user.password_hash):
        raise AuthenticationError("Invalid email or password.", code="INVALID_CREDENTIALS")

    token = create_access_token(user.id, is_eval=False)
    return user, token


def create_eval_user_and_token(db: Session, payload: EvalTokenRequest) -> str:
    """Create a fresh isolated evaluation user for every POST /api/eval/token request."""
    eval_uid = str(uuid.uuid4())
    city = normalize_city(payload.city)
    diet = normalize_diet(payload.diet)
    allergens = normalize_allergens(payload.allergens)

    user = User(
        id=eval_uid,
        full_name=f"Eval User {eval_uid[:8]}",
        email=f"eval-{eval_uid}@eval.twiggy.local",
        password_hash=generate_unusable_password_hash(),
        is_eval=True,
    )
    profile = UserProfile(
        user=user,
        delivery_address=f"{city} (eval default centroid)",
        city=city,
        lat=None,
        lng=None,
        diet=diet,
        allergens=allergens,
        default_budget=payload.budget,
    )
    cart = Cart(user=user, version=0)
    db.add_all([user, profile, cart])
    db.commit()

    return create_access_token(user.id, is_eval=True)


def get_user_from_token(db: Session, raw_token: str) -> User:
    """Resolve the authenticated User record strictly from a verified JWT token."""
    try:
        token_payload = decode_access_token(raw_token)
    except Exception as exc:
        raise AuthenticationError("Invalid or expired bearer token.", code="INVALID_TOKEN") from exc

    user = db.get(User, token_payload.user_id)
    if user is None or user.profile is None:
        raise AuthenticationError("User associated with token does not exist.", code="USER_NOT_FOUND")
    return user


def update_user_profile(db: Session, user: User, payload: UpdateProfileRequest) -> User:
    """Update profile fields; invalidate pending confirmations if safety or address changes."""
    profile = user.profile
    if profile is None:
        raise NotFoundError("User profile not found.")

    should_invalidate_confirmations = False

    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()

    if payload.delivery_address is not None:
        new_addr = payload.delivery_address.strip()
        if new_addr != profile.delivery_address:
            profile.delivery_address = new_addr
            should_invalidate_confirmations = True

    if payload.city is not None:
        new_city = normalize_city(payload.city)
        if new_city != profile.city:
            profile.city = new_city
            should_invalidate_confirmations = True

    if "lat" in payload.model_fields_set or "lng" in payload.model_fields_set:
        if payload.lat != profile.lat or payload.lng != profile.lng:
            profile.lat = payload.lat
            profile.lng = payload.lng
            should_invalidate_confirmations = True

    if payload.diet is not None:
        new_diet = normalize_diet(payload.diet)
        if new_diet != profile.diet:
            profile.diet = new_diet
            should_invalidate_confirmations = True

    if payload.allergens is not None:
        new_allergens = normalize_allergens(payload.allergens)
        if new_allergens != list(profile.allergens or []):
            profile.allergens = new_allergens
            should_invalidate_confirmations = True

    if "default_budget" in payload.model_fields_set:
        profile.default_budget = payload.default_budget

    if should_invalidate_confirmations:
        now = utcnow()
        confirmations = (
            db.execute(
                select(OrderConfirmation).where(
                    OrderConfirmation.user_id == user.id,
                    OrderConfirmation.consumed_at.is_(None),
                    OrderConfirmation.invalidated_at.is_(None),
                )
            )
            .scalars()
            .all()
        )
        for conf in confirmations:
            conf.invalidated_at = now
        # Also clear stale pending confirmations from agent sessions so state stays consistent.
        sessions = (
            db.execute(
                select(AgentSession).where(
                    AgentSession.user_id == user.id,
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
            sess.state = "EDITING_CART" if (user.cart and user.cart.items) else "DISCOVERY"

    db.commit()
    db.refresh(user)
    return user
