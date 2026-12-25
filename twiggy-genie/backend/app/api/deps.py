"""FastAPI dependencies deriving identity strictly from verified JWT tokens."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError
from app.db.session import get_db
from app.models.user import User, UserProfile
from app.services.auth_service import get_user_from_token


@dataclass(frozen=True)
class AuthenticatedContext:
    user: User
    profile: UserProfile
    raw_token: str


def extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise AuthenticationError("Missing Authorization header.", code="MISSING_AUTH_HEADER")
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthenticationError("Authorization header must use Bearer <token> format.", code="INVALID_AUTH_HEADER")
    return parts[1].strip()


def get_auth_context(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
) -> AuthenticatedContext:
    token = extract_bearer_token(authorization)
    user = get_user_from_token(db, token)
    return AuthenticatedContext(user=user, profile=user.profile, raw_token=token)
