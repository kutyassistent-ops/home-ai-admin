"""Проверка живости приложения."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.db import get_session
from ...core.module_registry import registry

router = APIRouter(prefix="/api/health", tags=["health"])
_started_at = time.monotonic()


@router.get("")
async def health(session: AsyncSession = Depends(get_session)) -> dict:
    try:
        await session.execute(text("SELECT 1"))
        database = "ok"
    except Exception:
        database = "error"

    modules = registry.all()
    return {
        "status": "ok" if database == "ok" else "degraded",
        "version": settings.app_version,
        "database": database,
        "uptime_seconds": int(time.monotonic() - _started_at),
        "modules": {
            "total": len(modules),
            "enabled": sum(1 for item in modules if item.enabled),
            "errors": sum(1 for item in modules if item.state == "error"),
        },
    }


__all__ = ["router"]
