"""Аутентификация: первичная настройка, вход, выход, смена пароля."""

from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit
from ...core.config import settings
from ...core.db import get_session
from ...core.errors import AppError
from ...core.models import RolePermission, User, utcnow
from ...core.security import (
    AuthContext,
    clear_session_cookie,
    client_ip,
    count_users,
    create_session,
    create_user,
    csrf_token_for,
    get_auth,
    get_optional_auth,
    hash_password,
    login_throttle,
    normalize_username,
    revoke_session,
    revoke_user_sessions,
    set_session_cookie,
    validate_password,
    verify_credentials,
    verify_password,
)
from ..schemas import ChangePasswordRequest, LoginRequest, SetupRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_public(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "must_change_password": user.must_change_password,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


async def _permissions(session: AsyncSession, role: str) -> list[str]:
    rows = (
        await session.execute(
            select(RolePermission.permission).where(RolePermission.role == role)
        )
    ).scalars()
    return sorted(rows)


def _session_payload(
    *,
    request: Request,
    user: User,
    csrf_token: str,
    permissions: list[str],
) -> dict:
    return {
        "authenticated": True,
        "user": user_public(user),
        "csrf_token": csrf_token,
        "permissions": permissions,
    }


@router.get("/status")
async def auth_status(
    request: Request,
    auth: AuthContext | None = Depends(get_optional_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Публичный статус: нужна ли первичная настройка и кто вошёл."""
    setup_required = await count_users(session) == 0
    if auth is None:
        return {
            "setup_required": setup_required,
            "authenticated": False,
            "user": None,
            "csrf_token": None,
            "permissions": [],
        }

    raw_token = request.cookies.get(settings.session_cookie_name, "")
    return {
        "setup_required": False,
        **_session_payload(
            request=request,
            user=auth.user,
            csrf_token=csrf_token_for(raw_token),
            permissions=sorted(auth.permissions),
        ),
    }


@router.post("/setup", status_code=201)
async def setup(
    body: SetupRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Создаёт первого администратора. Доступно только при пустой БД."""
    if await count_users(session) > 0:
        raise AppError("SETUP_COMPLETED", "Первичная настройка уже выполнена", 409)

    expected = getattr(request.app.state, "setup_token", "")
    if not expected:
        raise AppError("SETUP_DISABLED", "Первичная настройка недоступна", 503)
    if not hmac.compare_digest(body.setup_token, expected):
        await audit.record(
            session,
            module_id="core",
            action="auth.setup",
            result="denied",
            request=request,
            username=normalize_username(body.username),
            error="Неверный setup-токен",
        )
        await session.commit()
        raise AppError("INVALID_SETUP_TOKEN", "Неверный setup-токен", 403)

    user = await create_user(
        session,
        username=body.username,
        password=body.password,
        display_name=body.display_name,
        role="admin",
    )
    tokens = await create_session(session, user, request)
    await audit.record(
        session,
        module_id="core",
        action="auth.setup",
        result="success",
        request=request,
        user_id=user.id,
        username=user.username,
        status_code=201,
    )
    await session.commit()

    # Токен одноразовый.
    request.app.state.setup_token = ""
    set_session_cookie(response, tokens)
    response.status_code = 201
    return {
        "setup_required": False,
        **_session_payload(
            request=request,
            user=user,
            csrf_token=tokens.csrf_token,
            permissions=await _permissions(session, user.role),
        ),
    }


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> dict:
    username = normalize_username(body.username)
    ip = client_ip(request) or "unknown"
    throttle_key = f"{ip}:{username}"

    wait = login_throttle.check(throttle_key)
    if wait:
        raise AppError(
            "TOO_MANY_ATTEMPTS",
            "Слишком много попыток входа. Попробуйте позже.",
            429,
            headers={"Retry-After": str(wait)},
        )

    user = await verify_credentials(session, username, body.password)
    if user is None:
        login_throttle.fail(throttle_key)
        await audit.record(
            session,
            module_id="core",
            action="auth.login",
            result="denied",
            request=request,
            username=username,
            error="Неверный логин или пароль",
        )
        await session.commit()
        raise AppError(
            "INVALID_CREDENTIALS", "Неверный логин или пароль", 401
        )

    login_throttle.success(throttle_key)
    tokens = await create_session(session, user, request)
    await audit.record(
        session,
        module_id="core",
        action="auth.login",
        result="success",
        request=request,
        user_id=user.id,
        username=user.username,
    )
    await session.commit()

    set_session_cookie(response, tokens)
    return _session_payload(
        request=request,
        user=user,
        csrf_token=tokens.csrf_token,
        permissions=await _permissions(session, user.role),
    )


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    await revoke_session(session, auth.session_row.id)
    await audit.record(
        session,
        module_id="core",
        action="auth.logout",
        result="success",
        request=request,
    )
    await session.commit()
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/me")
async def me(request: Request, auth: AuthContext = Depends(get_auth)) -> dict:
    raw_token = request.cookies.get(settings.session_cookie_name, "")
    return _session_payload(
        request=request,
        user=auth.user,
        csrf_token=csrf_token_for(raw_token),
        permissions=sorted(auth.permissions),
    )


@router.post("/password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if not verify_password(body.current_password, auth.user.password_hash):
        await audit.record(
            session,
            module_id="core",
            action="auth.password",
            result="denied",
            request=request,
            error="Неверный текущий пароль",
        )
        await session.commit()
        raise AppError("INVALID_PASSWORD", "Текущий пароль неверен", 400)

    validate_password(body.new_password, auth.user.username)
    auth.user.password_hash = hash_password(body.new_password)
    auth.user.must_change_password = False
    auth.user.updated_at = utcnow()
    await revoke_user_sessions(
        session, auth.user.id, except_id=auth.session_row.id
    )
    await audit.record(
        session,
        module_id="core",
        action="auth.password",
        result="success",
        request=request,
    )
    await session.commit()
    return {"ok": True}


__all__ = ["router", "user_public"]
