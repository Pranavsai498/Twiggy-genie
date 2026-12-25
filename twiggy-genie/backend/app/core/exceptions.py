"""Typed domain exceptions mapped cleanly by REST API and MCP tools."""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    """Base error carrying a machine-readable code and optional details."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "DOMAIN_ERROR",
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class AuthenticationError(DomainError):
    def __init__(self, message: str = "Authentication required.", code: str = "UNAUTHORIZED") -> None:
        super().__init__(message, code=code, status_code=401)


class ForbiddenError(DomainError):
    def __init__(self, message: str = "Access denied.", code: str = "FORBIDDEN") -> None:
        super().__init__(message, code=code, status_code=403)


class NotFoundError(DomainError):
    def __init__(self, message: str, code: str = "NOT_FOUND") -> None:
        super().__init__(message, code=code, status_code=404)


class ConflictError(DomainError):
    def __init__(self, message: str, code: str = "CONFLICT", details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code=code, status_code=409, details=details)


class SafetyViolationError(DomainError):
    def __init__(
        self,
        message: str,
        code: str = "SAFETY_VIOLATION",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, status_code=400, details=details)


class ValidationError(DomainError):
    def __init__(
        self,
        message: str,
        code: str = "VALIDATION_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, status_code=422, details=details)
