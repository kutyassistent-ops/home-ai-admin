"""Активные сессии: просмотр и принудительный отзыв.

Токены и их хеши никогда не возвращаются. Администратор видит только
метаданные: пользователь, IP, User-Agent и время активности.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit
from ...core.db import get_session
from ...core.errors import AppError, conflict
from ...core.models import SessionModel, User, utcnow
from ...core.runtime_settings import get_int
from ...core.security import (
    AuthContext,
    as_utc,
    clear_session_cookie,
    require_permission,
)
from ..routers.users import _iso

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def session_view(
    row: SessionModel,
    user: User,
    *,
    current_session_id: str,
    idle_hours: int,
) -> dict:
    last_seen = as_utc(row.last_seen_at)
    return {
        "id": row.id,
        "user_id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": _iso(row.created_at),
        "last_seen_at": _iso(row.last_seen_at),
        "expires_at": _iso(row.expires_at),
        "idle_expires_at": (last_seen + timedelta(hours=idle_hours)).isoformat(),
        "ip_address": row.ip_address,
        "user_agent": (row.user_agent or "")[:512] or None,
        "is_current": row.id == current_session_id,
    }


@router.get("")
async def list_sessions(
    user_id: str | None = Query(default=None, max_length=36),
    limit: int = Query(default=100, ge=1, le=500),
    auth: AuthContext = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    now = utcnow()
    idle_hours = max(1, await get_int(session, "sessions.idle_hours"))
    conditions = [
        SessionModel.revoked_at.is_(None),
        SessionModel.expires_at > now,
        SessionModel.last_seen_at > now - timedelta(hours=idle_hours),
    ]
    if user_id:
        conditions.append(SessionModel.user_id == user_id)

    rows = (
        await session.execute(
            select(SessionModel, User)
            .join(User, SessionModel.user_id == User.id)
            .where(*conditions)
            .order_by(SessionModel.last_seen_at.desc())
            .limit(limit)
        )
    ).all()
    return {
        "items": [
            session_view(
                row,
                user,
                current_session_id=auth.session_row.id,
                idle_hours=idle_hours,
            )
            for row, user in rows
        ]
    }


@router.post("/{session_id}/revoke")
async def revoke_session_endpoint(
    session_id: str,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await session.get(SessionModel, session_id)
    if row is None:
        raise AppError("SESSION_NOT_FOUND", "Сессия не найдена", 404)
    if row.revoked_at is not None:
        raise conflict("Сессия уже завершена")

    user = await session.get(User, row.user_id)
    is_current = row.id == auth.session_row.id
    row.revoked_at = utcnow()

    await audit.record(
        session,
        module_id="core",
        action="session.revoke",
        result="success",
        request=request,
        target=row.id,
        details={
            "username": user.username if user else None,
            "self": is_current,
        },
    )
    await session.commit()

    if is_current:
        clear_session_cookie(response)
    return {"ok": True, "self_revoked": is_current}


__all__ = ["router", "session_view"]
