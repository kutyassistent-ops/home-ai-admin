"""Единый формат ошибок API (RFC 7807)."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Ошибка, которую можно безопасно показать клиенту."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        *,
        title: str | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.title = title or code.replace("_", " ").title()
        self.details = details or {}
        self.headers = headers or {}

    def to_problem(self, correlation_id: str | None = None) -> dict[str, Any]:
        problem: dict[str, Any] = {
            "type": f"https://home-ai-admin.local/problems/{self.code.lower()}",
            "title": self.title,
            "status": self.status_code,
            "code": self.code,
            "detail": self.message,
        }
        if self.details:
            problem["details"] = self.details
        if correlation_id:
            problem["correlation_id"] = correlation_id
        return problem


def unauthorized(message: str = "Требуется авторизация") -> AppError:
    return AppError("AUTH_REQUIRED", message, 401)


def forbidden(message: str = "Недостаточно прав") -> AppError:
    return AppError("FORBIDDEN", message, 403)


def not_found(message: str = "Не найдено") -> AppError:
    return AppError("NOT_FOUND", message, 404)


def conflict(message: str) -> AppError:
    return AppError("CONFLICT", message, 409)


def validation_error(message: str, details: dict[str, Any] | None = None) -> AppError:
    return AppError("VALIDATION_ERROR", message, 422, details=details)
