"""Локальные уведомления панели.

События модулей (например, падение цели мониторинга) складываются в
SQLite и показываются в колокольчике интерфейса. Это не аудит: записи
можно отметить прочитанными, но они не являются доказательством действий.

Сервис не создаёт собственных транзакций: вызывающий код передаёт
сессию и сам решает, когда зафиксировать изменения.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Notification, NotificationRead, utcnow

LEVELS = ("info", "success", "warning", "error")


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def serialize(row: Notification, state: NotificationRead | None) -> dict[str, Any]:
    return {
        "id": row.id,
        "created_at": _iso(row.created_at),
        "level": row.level,
        "module_id": row.module_id,
        "title": row.title,
        "body": row.body,
        "read_at": _iso(state.read_at) if state else None,
    }


async def push(
    session: AsyncSession,
    *,
    title: str,
    body: str = "",
    level: str = "info",
    module_id: str | None = None,
) -> Notification:
    """Добавляет уведомление в текущую сессию."""
    if level not in LEVELS:
        level = "info"
    row = Notification(
        title=title.strip()[:255] or "Событие",
        body=body.strip()[:4000],
        level=level,
        module_id=module_id,
    )
    session.add(row)
    await session.flush()
    return row


async def list_notifications(
    session: AsyncSession, *, user_id: str, limit: int = 50
) -> dict[str, Any]:
    user_state = and_(
        NotificationRead.notification_id == Notification.id,
        NotificationRead.user_id == user_id,
    )
    rows = (
        await session.execute(
            select(Notification, NotificationRead)
            .outerjoin(NotificationRead, user_state)
            .where(NotificationRead.dismissed_at.is_(None))
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
        )
    ).all()
    items = [serialize(row, state) for row, state in rows]
    unread = int(
        (
            await session.execute(
                select(func.count(Notification.id))
                .outerjoin(NotificationRead, user_state)
                .where(
                    NotificationRead.read_at.is_(None),
                    NotificationRead.dismissed_at.is_(None),
                )
            )
        ).scalar_one()
    )
    return {"items": items, "unread": unread}


async def mark_read(
    session: AsyncSession, *, user_id: str, notification_id: int
) -> bool:
    if await session.get(Notification, notification_id) is None:
        return False
    state = await session.get(NotificationRead, (notification_id, user_id))
    if state is not None and state.dismissed_at is not None:
        return False
    if state is None:
        session.add(
            NotificationRead(
                notification_id=notification_id,
                user_id=user_id,
                read_at=utcnow(),
            )
        )
    elif state.read_at is None:
        state.read_at = utcnow()
    return True


async def mark_all_read(session: AsyncSession, *, user_id: str) -> int:
    user_state = and_(
        NotificationRead.notification_id == Notification.id,
        NotificationRead.user_id == user_id,
    )
    rows = (
        await session.execute(
            select(Notification.id, NotificationRead)
            .outerjoin(NotificationRead, user_state)
            .where(
                NotificationRead.read_at.is_(None),
                NotificationRead.dismissed_at.is_(None),
            )
        )
    ).all()
    now = utcnow()
    for notification_id, state in rows:
        if state is None:
            session.add(
                NotificationRead(
                    notification_id=notification_id,
                    user_id=user_id,
                    read_at=now,
                )
            )
        else:
            state.read_at = now
    return len(rows)


async def clear_read(session: AsyncSession, *, user_id: str) -> int:
    rows = (
        await session.execute(
            select(NotificationRead).where(
                NotificationRead.user_id == user_id,
                NotificationRead.read_at.is_not(None),
                NotificationRead.dismissed_at.is_(None),
            )
        )
    ).scalars()
    now = utcnow()
    count = 0
    for row in rows:
        row.dismissed_at = now
        count += 1
    return count


__all__ = [
    "LEVELS",
    "clear_read",
    "list_notifications",
    "mark_all_read",
    "mark_read",
    "push",
    "serialize",
]
