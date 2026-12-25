"""Centralized environment-driven configuration for Twiggy Genie."""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent
DEFAULT_DATA_DIR = BACKEND_DIR / "data"
DEV_JWT_FALLBACK = "dev-only-change-me-use-a-long-random-secret-in-production-32bytes"


def _split_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Twiggy Genie"
    environment: str = "development"
    debug: bool = False
    app_timezone: str = "Asia/Kolkata"
    enforce_open_hours: bool = True
    data_dir: Path = Field(default=DEFAULT_DATA_DIR)

    # Database
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'twiggy_genie.db').as_posix()}"

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = value.strip()
        if cleaned.startswith("postgres://"):
            return "postgresql+psycopg://" + cleaned[len("postgres://") :]
        if cleaned.startswith("postgresql://"):
            return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
        return cleaned

    # Security / JWT
    jwt_secret_key: str = DEV_JWT_FALLBACK
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 1440
    jwt_issuer: str = "twiggy-genie"
    jwt_audience: str = "twiggy-genie-api"

    # CORS & MCP transport security
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    mcp_public_url: str = "http://127.0.0.1:8000/mcp"
    mcp_internal_url: str = "http://127.0.0.1:8000/mcp"
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*,[::1]:*"
    mcp_allowed_origins: str = "http://127.0.0.1:*,http://localhost:*,http://[::1]:*"
    # None = auto (True on Vercel serverless functions, False locally for stateful sessions).
    mcp_stateless_http: bool | None = None

    # Commerce & safety rules
    delivery_avg_speed_kmh: float = Field(default=25.0, gt=0)
    high_value_threshold_inr: float = Field(default=2000.0, gt=0)
    confirmation_ttl_seconds: int = Field(default=300, ge=30)

    # Persistent order lifecycle offsets (seconds from placed_at)
    order_accept_seconds: int = Field(default=15, ge=0)
    order_prepare_seconds: int = Field(default=45, ge=0)
    order_out_for_delivery_seconds: int = Field(default=90, ge=0)
    order_deliver_seconds: int = Field(default=150, ge=0)

    # LLM provider (backend only)
    llm_provider: str = "gemini"
    llm_api_key: str = ""
    llm_model: str = "gemini-3.5-flash-lite"
    llm_base_url: str = ""
    llm_timeout_seconds: float = Field(default=45.0, gt=0)
    llm_max_tool_rounds: int = Field(default=8, ge=1, le=20)
    llm_input_cost_per_1m: float | None = None
    llm_output_cost_per_1m: float | None = None

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        allowed_algs = {"HS256", "HS384", "HS512"}
        if self.jwt_algorithm.upper() not in allowed_algs:
            raise ValueError(
                f"Unsupported JWT_ALGORITHM '{self.jwt_algorithm}'. Allowed: {sorted(allowed_algs)}."
            )
        env = self.environment.lower().strip()
        if env == "production":
            if self.jwt_secret_key == DEV_JWT_FALLBACK or len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a strong random secret (>=32 chars) in production."
                )
            if "*" in self.cors_origin_list:
                raise ValueError(
                    "CORS_ORIGINS cannot contain '*' when credentials are enabled in production."
                )
        # Ensure lifecycle thresholds are monotonically non-decreasing.
        if not (
            self.order_accept_seconds
            <= self.order_prepare_seconds
            <= self.order_out_for_delivery_seconds
            <= self.order_deliver_seconds
        ):
            raise ValueError("Order lifecycle timing offsets must be non-decreasing.")
        return self

    @property
    def is_vercel(self) -> bool:
        return bool(os.getenv("VERCEL", "").strip())

    def _vercel_hosts(self) -> list[str]:
        hosts: list[str] = []
        for var in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL"):
            raw = os.getenv(var, "").strip()
            if raw:
                host = raw.replace("https://", "").replace("http://", "").split("/", 1)[0]
                if host and host not in hosts:
                    hosts.append(host)
        return hosts

    @property
    def cors_origin_list(self) -> list[str]:
        origins = _split_csv(self.cors_origins)
        for host in self._vercel_hosts():
            origin = f"https://{host}"
            if origin not in origins:
                origins.append(origin)
        return origins

    @property
    def effective_mcp_public_url(self) -> str:
        # On Vercel, avoid advertising localhost:8000 unless MCP_PUBLIC_URL was explicitly set to a public URL.
        if self.is_vercel and self.mcp_public_url.startswith("http://127.0.0.1:8000"):
            vhosts = self._vercel_hosts()
            if vhosts:
                return f"https://{vhosts[0]}/mcp"
        return self.mcp_public_url

    @property
    def effective_mcp_stateless_http(self) -> bool:
        if self.mcp_stateless_http is not None:
            return bool(self.mcp_stateless_http)
        return self.is_vercel

    @property
    def mcp_allowed_host_list(self) -> list[str]:
        hosts = _split_csv(self.mcp_allowed_hosts)
        for host in self._vercel_hosts():
            if host not in hosts:
                hosts.append(host)
        return hosts

    @property
    def mcp_allowed_origin_list(self) -> list[str]:
        origins = _split_csv(self.mcp_allowed_origins)
        for host in self._vercel_hosts():
            origin = f"https://{host}"
            if origin not in origins:
                origins.append(origin)
        return origins

    @property
    def is_production(self) -> bool:
        return self.environment.lower().strip() == "production"


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
