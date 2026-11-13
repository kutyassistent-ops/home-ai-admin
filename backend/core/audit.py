"""Аудит действий.

Журнал append-only на уровне БД (триггеры). Записи создаются в той же
транзакции, что и само действие, когда это возможно: если аудит не
записался, действие не должно считаться успешным.

Перед записью данные очищаются от секретов и токенов.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from .models import AuditLog, utcnow

logger = logging.getLogger(__name__)

_SENSITIVE_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "private_key",
    "csrf",
)
MAX_STRING = 4000
MAX_ITEMS = 50
MAX_DEPTH = 5


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Рекурсивно скрывает секреты и ограничивает размер данных."""
    if _depth > MAX_DEPTH:
        return "<truncated>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:MAX_STRING] + ("…" if len(value) > MAX_STRING else "")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return f"<binary {len(value)} bytes>"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_ITEMS:
                result["<truncated>"] = "…"
                break
            key_str = str(key)
            if any(part in key_str.lower() for part in _SENSITIVE_PARTS):
                result[key_str] = "***"
            else:
                result[key_str] = redact(item, _depth=_depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        result = [redact(item, _depth=_depth + 1) for item in items[:MAX_ITEMS]]
        if len(items) > MAX_ITEMS:
            result.append("…")
        return result
    return redact(str(value), _depth=_depth + 1)


def request_metadata(request: Request | None) -> dict[str, Any]:
    if request is None:
        return {}
    auth = getattr(request.state, "auth", None)
    correlation_id = getattr(request.state, "correlation_id", None)
    return {
        "ip_address": request.client.host if request.client else None,
        "user_agent": (request.headers.get("user-agent") or "")[:512] or None,
        "user_id": getattr(getattr(auth, "user", None), "id", None),
        "username": getattr(getattr(auth, "user", None), "username", None),
        "correlation_id": correlation_id,
    }


async def record(
    session: AsyncSession,
    *,
    module_id: str | None,
    action: str,
    result: str,
    request: Request | None = None,
    user_id: str | None = None,
    username: str | None = None,
    target: str | None = None,
    access_level: str | None = None,
    status_code: int | None = None,
    request_data: Any = None,
    details: Any = None,
    error: str | None = None,
    confirmation_id: str | None = None,
    correlation_id: str | None = None,
    duration_ms: int | None = None,
) -> AuditLog:
    if result not in ("success", "denied", "error"):
        raise ValueError(f"Недопустимый результат аудита: {result}")

    meta = request_metadata(request)
    entry = AuditLog(
        created_at=utcnow(),
        module_id=module_id,
        action=action,
        target=target,
        access_level=access_level,
        result=result,
        status_code=status_code,
        user_id=user_id or meta.get("user_id"),
        username=username or meta.get("username"),
        request_json=redact(request_data) if request_data is not None else None,
        details_json=redact(details) if details is not None else None,
        error=error[:MAX_STRING] if error else None,
        confirmation_id=confirmation_id,
        correlation_id=correlation_id or meta.get("correlation_id"),
        duration_ms=duration_ms,
        ip_address=meta.get("ip_address"),
        user_agent=meta.get("user_agent"),
    )
    session.add(entry)
    await session.flush()
    return entry


__all__ = ["record", "redact", "request_metadata"]
