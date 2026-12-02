"""Read-only API for the backup monitor module."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db import get_session
from backend.core.module_settings import get_setting
from backend.core.runtime_settings import get_int
from backend.core.security import AuthContext, require_permission

from .service import get_monitor_status, stale_after_hours, verify_backup

router = APIRouter()


@router.get("/status")
async def backup_monitor_status(
    auth: AuthContext = Depends(
        require_permission("backup_monitor.read", module_id="backup_monitor")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    threshold = stale_after_hours(
        await get_setting(session, "backup_monitor", "stale_after_hours")
    )
    status = await asyncio.to_thread(get_monitor_status, threshold)
    status["retention"] = await get_int(session, "backups.retention")
    return status


@router.get("/verify/{name}")
async def backup_monitor_verify(
    name: str,
    auth: AuthContext = Depends(
        require_permission("backup_monitor.read", module_id="backup_monitor")
    ),
) -> dict[str, Any]:
    return await asyncio.to_thread(verify_backup, name)


__all__ = ["router"]
