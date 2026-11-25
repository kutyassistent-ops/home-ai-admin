"""Управление пользователями.

Все изменения доступны только роли с правом users.manage (admin).
Пароли никогда не попадают в ответы и аудит. Опасные сценарии —
понижение роли, отключение и сброс пароля — дополнительно защищены
проверкой «последний активный администратор» и отзывом сессий.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit
from ...core.db import get_session
from ...core.errors import AppError, conflict
from ...core.models import RolePermission, SessionModel, User, utcnow
from ...core.runtime_settings import get_int
from ...core.security import (
    AuthContext,
    clear_session_cookie,
    create_user,
    hash_password,
    require_permission,
    revoke_user_sessions,
    validate_password,
)
from ..schemas import PasswordResetRequest, UserCreateRequest, UserUpdateRequest

router = APIRouter(prefix="/api/users", tags=["users"])

ROLE_ORDER = ("admin", "operator", "viewer")
ROLE_LABELS = {
    "admin": "Администратор",
    "operator": "Оператор",
    "viewer": "Наблюдатель",
}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def user_view(
    user: User,
    *,
    current_user_id: str,
    active_sessions: int = 0,
) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
        "must_change_password": user.must_change_password,
        "created_at": _iso(user.created_at),
        "updated_at": _iso(user.updated_at),
        "last_login_at": _iso(user.last_login_at),
        "is_self": user.id == current_user_id,
        "active_sessions": active_sessions,
    }


async def _get_user(session: AsyncSession, user_id: str) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise AppError("USER_NOT_FOUND", "Пользователь не найден", 404)
    return user


async def _session_counts(
    session: AsyncSession, *, idle_hours: int
) -> dict[str, int]:
    now = utcnow()
    rows = await session.execute(
        select(SessionModel.user_id, func.count(SessionModel.id))
        .where(
            SessionModel.revoked_at.is_(None),
            SessionModel.expires_at > now,
            SessionModel.last_seen_at > now - timedelta(hours=idle_hours),
        )
        .group_by(SessionModel.user_id)
    )
    return {str(user_id): int(count) for user_id, count in rows}


async def _active_admin_count(session: AsyncSession) -> int:
    return int(
        (
            await session.execute(
                select(func.count(User.id)).where(
                    User.role == "admin",
                    User.is_active.is_(True),
                )
            )
        ).scalar_one()
    )


async def _guard_last_admin(session: AsyncSession, user: User) -> None:
    if user.role != "admin" or not user.is_active:
        return
    if await _active_admin_count(session) <= 1:
        raise conflict("Нельзя оставить систему без активного администратора")


@router.get("")
async def list_users(
    auth: AuthContext = Depends(require_permission("users.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    users = (
        await session.execute(select(User).order_by(User.created_at.asc()))
    ).scalars()
    idle_hours = max(1, await get_int(session, "sessions.idle_hours"))
    counts = await _session_counts(session, idle_hours=idle_hours)
    return {
        "items": [
            user_view(
                user,
                current_user_id=auth.user.id,
                active_sessions=counts.get(user.id, 0),
            )
            for user in users
        ]
    }


@router.get("/roles")
async def list_roles(
    auth: AuthContext = Depends(require_permission("users.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (
        await session.execute(
            select(RolePermission).order_by(RolePermission.role, RolePermission.permission)
        )
    ).scalars()
    permissions: dict[str, list[str]] = {role: [] for role in ROLE_ORDER}
    for row in rows:
        permissions.setdefault(row.role, []).append(row.permission)
    return {
        "roles": [
            {
                "role": role,
                "label": ROLE_LABELS[role],
                "permissions": sorted(permissions.get(role, [])),
            }
            for role in ROLE_ORDER
        ]
    }


@router.post("", status_code=201)
async def create_new_user(
    body: UserCreateRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("users.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    user = await create_user(
        session,
        username=body.username,
        password=body.password,
        display_name=body.display_name,
        role=body.role,
        must_change_password=body.must_change_password,
    )
    await audit.record(
        session,
        module_id="core",
        action="user.create",
        result="success",
        request=request,
        target=user.id,
        details={
            "username": user.username,
            "role": user.role,
            "must_change_password": user.must_change_password,
        },
    )
    await session.commit()
    return user_view(user, current_user_id=auth.user.id)


@router.patch("/{user_id}")
async def update_user(
    user_id: str,
    body: UserUpdateRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("users.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    fields = body.model_fields_set
    if not fields:
        raise AppError("EMPTY_UPDATE", "Нет полей для изменения", 422)

    user = await _get_user(session, user_id)
    is_self = user.id == auth.user.id
    changes: dict[str, dict[str, object]] = {}

    new_role = user.role
    if "role" in fields:
        if body.role is None:
            raise AppError("INVALID_ROLE", "Роль не может быть пустой", 422)
        new_role = body.role

    new_active = user.is_active
    if "is_active" in fields:
        if body.is_active is None:
            raise AppError("INVALID_ACTIVE", "is_active не может быть пустым", 422)
        new_active = body.is_active

    if is_self and new_role != user.role:
        raise conflict("Нельзя изменить собственную роль")
    if is_self and new_active is False:
        raise conflict("Нельзя отключить собственную учётную запись")

    if (new_role != "admin" or not new_active) and user.role == "admin" and user.is_active:
        await _guard_last_admin(session, user)

    if "display_name" in fields:
        display_name = (body.display_name or "").strip()[:128] or user.username
        if display_name != user.display_name:
            changes["display_name"] = {
                "before": user.display_name,
                "after": display_name,
            }
            user.display_name = display_name

    if new_role != user.role:
        changes["role"] = {"before": user.role, "after": new_role}
        user.role = new_role

    if new_active != user.is_active:
        changes["is_active"] = {"before": user.is_active, "after": new_active}
        user.is_active = new_active

    if not changes:
        return user_view(user, current_user_id=auth.user.id)

    revoked = 0
    if "role" in changes or new_active is False:
        revoked = await revoke_user_sessions(session, user.id)
    user.updated_at = utcnow()

    await audit.record(
        session,
        module_id="core",
        action="user.update",
        result="success",
        request=request,
        target=user.id,
        details={"username": user.username, "changes": changes, "revoked_sessions": revoked},
    )
    await session.commit()
    return user_view(user, current_user_id=auth.user.id)


@router.post("/{user_id}/reset-password")
async def reset_password(
    user_id: str,
    body: PasswordResetRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("users.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    user = await _get_user(session, user_id)
    if user.id == auth.user.id:
        raise conflict("Свой пароль меняйте через раздел безопасности")
    if not user.is_active:
        raise conflict("Нельзя сбросить пароль отключённому пользователю")

    validate_password(body.new_password, user.username)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = body.must_change_password
    user.updated_at = utcnow()
    revoked = await revoke_user_sessions(session, user.id)

    await audit.record(
        session,
        module_id="core",
        action="user.password_reset",
        result="success",
        request=request,
        target=user.id,
        details={
            "username": user.username,
            "must_change_password": body.must_change_password,
            "revoked_sessions": revoked,
        },
    )
    await session.commit()
    return {"ok": True, "revoked_sessions": revoked}


@router.post("/{user_id}/sessions/revoke")
async def revoke_all_user_sessions(
    user_id: str,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_permission("users.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    user = await _get_user(session, user_id)
    revoked = await revoke_user_sessions(session, user.id)
    is_self = user.id == auth.user.id

    await audit.record(
        session,
        module_id="core",
        action="user.sessions_revoke",
        result="success",
        request=request,
        target=user.id,
        details={"username": user.username, "revoked_sessions": revoked, "self": is_self},
    )
    await session.commit()

    if is_self:
        clear_session_cookie(response)
    return {"ok": True, "revoked_sessions": revoked, "self": is_self}


__all__ = ["router", "user_view"]
