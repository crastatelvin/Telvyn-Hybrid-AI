"""Typed application errors and their HTTP envelope."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AppError(Exception):
    status_code: int
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class AuthError(AppError):
    def __init__(self, message: str = "Authentication required.", code: str = "unauthorized"):
        super().__init__(401, code, message)


class ForbiddenError(AppError):
    def __init__(self, message: str = "You do not have permission to do that."):
        super().__init__(403, "forbidden", message)


class NotFoundError(AppError):
    def __init__(self, message: str = "Not found."):
        super().__init__(404, "not_found", message)


class ConflictError(AppError):
    def __init__(self, message: str):
        super().__init__(409, "conflict", message)


class RateLimitError(AppError):
    def __init__(self, message: str = "Too many requests. Try again shortly."):
        super().__init__(429, "rate_limited", message, retryable=True)


class ProviderError(AppError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        retryable: bool = False,
        status_code: int = 502,
    ):
        super().__init__(status_code, code, message, retryable=retryable)
