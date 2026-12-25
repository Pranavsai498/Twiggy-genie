"""Password hashing (Argon2id) and JWT access-token creation & verification."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import Settings, get_settings

_password_hasher = PasswordHasher()


@dataclass(frozen=True)
class TokenPayload:
    """Verified identity extracted from a signed JWT access token."""

    user_id: str
    is_eval: bool
    jti: str
    expires_at: datetime
    scopes: tuple[str, ...] = ("twiggy:access",)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id with random per-password salt."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against its stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def generate_unusable_password_hash() -> str:
    """Create a random Argon2id hash for evaluation accounts that cannot password-login."""
    return hash_password(secrets.token_urlsafe(32))


def create_access_token(
    user_id: str,
    *,
    is_eval: bool = False,
    settings: Settings | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Mint a signed JWT access token bound to a specific user_id."""
    cfg = settings or get_settings()
    now = datetime.now(timezone.utc)
    delta = expires_delta or timedelta(minutes=cfg.jwt_access_token_expire_minutes)
    exp = now + delta

    claims: dict[str, Any] = {
        "sub": user_id,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": cfg.jwt_issuer,
        "aud": cfg.jwt_audience,
        "type": "access",
        "eval": bool(is_eval),
        "jti": secrets.token_urlsafe(16),
        "scopes": ["twiggy:access"],
    }
    return jwt.encode(claims, cfg.jwt_secret_key, algorithm=cfg.jwt_algorithm)


def decode_access_token(token: str, *, settings: Settings | None = None) -> TokenPayload:
    """Validate signature, issuer, audience, and expiry of a JWT access token."""
    cfg = settings or get_settings()
    if not token or not token.strip():
        raise ValueError("Missing bearer token.")

    claims = jwt.decode(
        token.strip(),
        cfg.jwt_secret_key,
        algorithms=[cfg.jwt_algorithm],
        issuer=cfg.jwt_issuer,
        audience=cfg.jwt_audience,
        options={"require": ["sub", "exp", "iat", "iss", "aud"]},
    )

    if claims.get("type") != "access":
        raise ValueError("Invalid token type.")

    user_id = claims.get("sub")
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("Token subject is missing.")

    exp_ts = int(claims["exp"])
    raw_scopes = claims.get("scopes")
    scopes = tuple(str(s) for s in raw_scopes) if isinstance(raw_scopes, list) else ("twiggy:access",)

    return TokenPayload(
        user_id=user_id,
        is_eval=bool(claims.get("eval", False)),
        jti=str(claims.get("jti", "")),
        expires_at=datetime.fromtimestamp(exp_ts, tz=timezone.utc),
        scopes=scopes,
    )
