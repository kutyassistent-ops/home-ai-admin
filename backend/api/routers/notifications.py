"""API локальных уведомлений панели."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import notifications as service
from ...core.db import get_session
from ...core.errors import AppError
from ...core.security import AuthContext, get_auth

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("")
async def list_notifications(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await service.list_notifications(session, user_id=auth.user.id, limit=limit)


@router.post("/{notification_id}/read")
async def read_notification(
    notification_id: int,
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if not await service.mark_read(
        session, user_id=auth.user.id, notification_id=notification_id
    ):
        raise AppError("NOTIFICATION_NOT_FOUND", "Уведомление не найдено", 404)
    await session.commit()
    return {"id": notification_id, "read": True}


@router.post("/read-all")
async def read_all(
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    count = await service.mark_all_read(session, user_id=auth.user.id)
    await session.commit()
    return {"read": count}


@router.post("/clear-read")
async def clear_read(
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    count = await service.clear_read(session, user_id=auth.user.id)
    await session.commit()
    return {"cleared": count}


__all__ = ["router"]
