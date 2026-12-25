"""Authentication, user profile, and evaluation-token schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

DietType = Literal["veg", "nonveg", "jain", "eggetarian"]


def _require_non_blank(value: str, field_name: str, min_len: int = 1) -> str:
    cleaned = value.strip()
    if len(cleaned) < min_len:
        raise ValueError(f"{field_name} must contain at least {min_len} non-whitespace character(s).")
    return cleaned


class SignupRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    delivery_address: str = Field(default="", max_length=300)
    city: str = Field(default="Bengaluru", min_length=2, max_length=80)
    lat: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @field_validator("full_name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return _require_non_blank(v, "full_name", 1)

    @field_validator("city")
    @classmethod
    def _clean_city(cls, v: str) -> str:
        return _require_non_blank(v, "city", 2)

    @field_validator("password")
    @classmethod
    def _reject_blank_password(cls, v: str) -> str:
        if not v.strip() or len(v.strip()) < 8:
            raise ValueError("password must contain at least 8 non-whitespace characters.")
        return v

    @field_validator("diet", mode="before")
    @classmethod
    def _clean_diet(cls, v: str) -> str:
        from app.services.safety_engine import normalize_diet

        return normalize_diet(v)

    @model_validator(mode="after")
    def _paired_coords(self) -> "SignupRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Provide both lat and lng together, or omit both.")
        return self


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class EvalTokenRequest(BaseModel):
    """Exact contract for POST /api/eval/token."""

    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(default="Bengaluru", min_length=2, max_length=80)
    budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @field_validator("city")
    @classmethod
    def _clean_city(cls, v: str) -> str:
        return _require_non_blank(v, "city", 2)

    @field_validator("diet", mode="before")
    @classmethod
    def _clean_diet(cls, v: str) -> str:
        from app.services.safety_engine import normalize_diet

        return normalize_diet(v)


class EvalTokenResponse(BaseModel):
    """Strict minimal response containing only the bearer token."""

    model_config = ConfigDict(extra="forbid")
    token: str


class UserProfileSchema(BaseModel):
    delivery_address: str
    city: str
    lat: float | None = None
    lng: float | None = None
    diet: DietType
    allergens: list[str]
    default_budget: float | None = None


class UserResponse(BaseModel):
    id: str
    full_name: str
    email: str
    is_eval: bool
    created_at: datetime
    profile: UserProfileSchema


class AuthResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserResponse


class UpdateProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    delivery_address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, min_length=2, max_length=80)
    lat: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    diet: DietType | None = None
    allergens: list[str] | None = None
    default_budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @field_validator("full_name")
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _require_non_blank(v, "full_name", 1)

    @field_validator("city")
    @classmethod
    def _clean_city(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _require_non_blank(v, "city", 2)

    @field_validator("diet", mode="before")
    @classmethod
    def _clean_diet(cls, v: str | None) -> str | None:
        if v is None:
            return None
        from app.services.safety_engine import normalize_diet

        return normalize_diet(v)

    @model_validator(mode="after")
    def _paired_coords(self) -> "UpdateProfileRequest":
        lat_set = "lat" in self.model_fields_set
        lng_set = "lng" in self.model_fields_set
        if lat_set or lng_set:
            if (self.lat is None) != (self.lng is None):
                raise ValueError("Provide both lat and lng together (or set both to null to clear).")
        return self
