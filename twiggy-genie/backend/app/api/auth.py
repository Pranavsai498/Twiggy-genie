"""Authentication, profile, and mandatory /api/eval/token endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedContext, get_auth_context
from app.db.session import get_db
from app.schemas.auth import (
    AuthResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    SignupRequest,
    UpdateProfileRequest,
    UserResponse,
)
from app.services import auth_service

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/auth/signup", response_model=AuthResponse, status_code=201)
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> AuthResponse:
    user, token = auth_service.signup_user(db, payload)
    return AuthResponse(token=token, user=auth_service.serialize_user(user))


@router.post("/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> AuthResponse:
    user, token = auth_service.login_user(db, payload)
    return AuthResponse(token=token, user=auth_service.serialize_user(user))


@router.get("/auth/me", response_model=UserResponse)
def get_me(ctx: AuthenticatedContext = Depends(get_auth_context)) -> UserResponse:
    return auth_service.serialize_user(ctx.user)


@router.put("/auth/profile", response_model=UserResponse)
def update_profile(
    payload: UpdateProfileRequest,
    ctx: AuthenticatedContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> UserResponse:
    user = auth_service.update_user_profile(db, ctx.user, payload)
    return auth_service.serialize_user(user)


@router.post("/eval/token", response_model=EvalTokenResponse)
def create_eval_token(
    payload: EvalTokenRequest,
    db: Session = Depends(get_db),
) -> EvalTokenResponse:
    """Create a fresh evaluation user and return strictly {\"token\": \"...\"}."""
    token = auth_service.create_eval_user_and_token(db, payload)
    return EvalTokenResponse(token=token)
