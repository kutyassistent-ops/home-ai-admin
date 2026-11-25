"""Аутентификация, сессии, CSRF и проверка разрешений.

Модель безопасности:
- пароли — Argon2id;
- в cookie только случайный токен, в БД — его SHA-256;
- CSRF-токен выводится из токена сессии через HMAC(SECRET_KEY);
- все небезопасные методы требуют заголовок X-CSRF-Token;
- разрешения проверяются по роли из БД;
- отказ в доступе фиксируется в аудите.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets as pysecrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response as StarletteResponse

from . import audit
from .config import settings
from .db import get_session
from .errors import AppError, forbidden, unauthorized
from .models import RolePermission, SessionModel, User, utcnow
from .runtime_settings import get_int as get_runtime_int

logger = logging.getLogger(__name__)

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,63}$")
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 256
CSRF_HEADER = "X-CSRF-Token"

_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)
# Фиктивный хеш: проверяется при несуществующем пользователе, чтобы
# время ответа не выдавало наличие логина.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-only")


def normalize_username(value: str) -> str:
    return value.strip().lower()


def validate_username(value: str) -> str:
    username = normalize_username(value)
    if not USERNAME_RE.fullmatch(username):
        raise AppError(
            "INVALID_USERNAME",
            "Логин: 3–64 символа, латиница, цифры, '.', '_' или '-'",
            422,
        )
    return username


def validate_password(password: str, username: str) -> None:
    if not (PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH):
        raise AppError(
            "WEAK_PASSWORD",
            f"Пароль должен содержать от {PASSWORD_MIN_LENGTH} до "
            f"{PASSWORD_MAX_LENGTH} символов",
            422,
        )
    if password.lower() == username.lower():
        raise AppError("WEAK_PASSWORD", "Пароль не должен совпадать с логином", 422)
    if password.strip() != password:
        raise AppError(
            "WEAK_PASSWORD", "Пароль не должен начинаться или заканчиваться пробелом", 422
        )


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        _hasher.verify(password_hash, password)
        return True
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def create_user(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    display_name: str | None = None,
    role: str = "viewer",
    must_change_password: bool = False,
) -> User:
    username = validate_username(username)
    if role not in ("admin", "operator", "viewer"):
        raise AppError("INVALID_ROLE", "Неизвестная роль", 422)
    validate_password(password, username)

    existing = (
        await session.execute(select(User.id).where(User.username == username))
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError("USERNAME_TAKEN", "Пользователь с таким логином уже существует", 409)

    user = User(
        username=username,
        display_name=(display_name or username).strip()[:128] or username,
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        must_change_password=must_change_password,
    )
    session.add(user)
    await session.flush()
    return user


async def verify_credentials(
    session: AsyncSession, username: str, password: str
) -> User | None:
    username = normalize_username(username)
    user = (
        await session.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()

    if user is None:
        # Выравниваем время ответа.
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, user.password_hash):
        return None
    if not user.is_active:
        return None

    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    return user


async def count_users(session: AsyncSession) -> int:
    from sqlalchemy import func

    return int((await session.execute(select(func.count(User.id)))).scalar_one())


def as_utc(value: datetime) -> datetime:
    """SQLite возвращает naive datetimes; трактуем их как UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def csrf_token_for(token: str) -> str:
    return hmac.new(
        settings.secret_key.encode("utf-8"),
        f"csrf:{token}".encode(),
        hashlib.sha256,
    ).hexdigest()


def client_ip(request: Request) -> str | None:
    if settings.trusted_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()[:64] or None
    return request.client.host if request.client else None


@dataclass(frozen=True)
class SessionTokens:
    token: str
    csrf_token: str
    session_row: SessionModel
    ttl_seconds: int


async def create_session(
    session: AsyncSession, user: User, request: Request
) -> SessionTokens:
    raw_token = pysecrets.token_urlsafe(48)
    csrf = csrf_token_for(raw_token)
    now = utcnow()
    # Настройка читается из БД, поэтому срок можно менять без рестарта.
    ttl_seconds = max(1, await get_runtime_int(session, "sessions.ttl_hours")) * 3600
    row = SessionModel(
        user_id=user.id,
        token_hash=token_hash(raw_token),
        csrf_token_hash=hashlib.sha256(csrf.encode("utf-8")).hexdigest(),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        ip_address=client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:512] or None,
    )
    session.add(row)
    await session.flush()
    return SessionTokens(
        token=raw_token,
        csrf_token=csrf,
        session_row=row,
        ttl_seconds=ttl_seconds,
    )


async def revoke_session(session: AsyncSession, session_id: str) -> None:
    row = await session.get(SessionModel, session_id)
    if row is not None and row.revoked_at is None:
        row.revoked_at = utcnow()


async def revoke_user_sessions(
    session: AsyncSession, user_id: str, *, except_id: str | None = None
) -> int:
    """Отзывает сессии пользователя и возвращает их количество."""
    rows = (
        await session.execute(
            select(SessionModel).where(
                SessionModel.user_id == user_id,
                SessionModel.revoked_at.is_(None),
            )
        )
    ).scalars()
    now = utcnow()
    revoked = 0
    for row in rows:
        if except_id and row.id == except_id:
            continue
        row.revoked_at = now
        revoked += 1
    return revoked


def set_session_cookie(response: Response | StarletteResponse, tokens: SessionTokens) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=tokens.token,
        max_age=tokens.ttl_seconds,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response | StarletteResponse) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


@dataclass(frozen=True)
class AuthContext:
    user: User
    session_row: SessionModel
    permissions: frozenset[str]

    def has_permission(self, permission: str) -> bool:
        if "*" in self.permissions:
            return True
        if permission in self.permissions:
            return True
        for item in self.permissions:
            if item.endswith(".*") and permission.startswith(item[:-1]):
                return True
        return False

    def require(self, permission: str) -> None:
        if not self.has_permission(permission):
            raise forbidden(f"Недостаточно прав: {permission}")


async def _load_permissions(session: AsyncSession, role: str) -> frozenset[str]:
    rows = (
        await session.execute(
            select(RolePermission.permission).where(RolePermission.role == role)
        )
    ).scalars()
    return frozenset(rows)


def _unauthorized(message: str = "Требуется авторизация") -> AppError:
    error = unauthorized(message)
    error.headers["WWW-Authenticate"] = "Cookie"
    return error


async def get_auth(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> AuthContext:
    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token:
        raise _unauthorized()

    row = (
        await session.execute(
            select(SessionModel).where(
                SessionModel.token_hash == token_hash(raw_token)
            )
        )
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise _unauthorized()

    now = utcnow()
    expires_at = as_utc(row.expires_at)
    if expires_at <= now:
        row.revoked_at = now
        await session.commit()
        raise _unauthorized("Сессия истекла")

    last_seen = as_utc(row.last_seen_at)
    idle_hours = max(1, await get_runtime_int(session, "sessions.idle_hours"))
    if now - last_seen > timedelta(hours=idle_hours):
        row.revoked_at = now
        await session.commit()
        raise _unauthorized("Сессия неактивна слишком долго")

    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        row.revoked_at = now
        await session.commit()
        raise _unauthorized()

    # CSRF для всех методов, изменяющих состояние.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        provided = request.headers.get(CSRF_HEADER, "")
        expected = csrf_token_for(raw_token)
        if not provided or not hmac.compare_digest(provided, expected):
            raise forbidden("Неверный или отсутствующий CSRF-токен")
        stored = hashlib.sha256(expected.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(row.csrf_token_hash, stored):
            # Ключ SECRET_KEY изменился — сессию нужно пересоздать.
            row.revoked_at = now
            await session.commit()
            raise _unauthorized("Сессия устарела, войдите заново")

    permissions = await _load_permissions(session, user.role)
    context = AuthContext(user=user, session_row=row, permissions=permissions)
    request.state.auth = context

    if now - last_seen > timedelta(seconds=60):
        row.last_seen_at = now
        await session.commit()
    return context


async def get_optional_auth(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> AuthContext | None:
    if settings.session_cookie_name not in request.cookies:
        return None
    try:
        return await get_auth(request, session)
    except AppError:
        return None


async def require_authenticated(auth: AuthContext = Depends(get_auth)) -> AuthContext:
    """Зависимость для всех модульных маршрутов по умолчанию."""
    return auth


def require_permission(
    permission: str,
    *,
    module_id: str | None = None,
    audit_denials: bool = True,
):
    """Фабрика зависимостей проверки разрешения."""

    async def _dependency(
        request: Request,
        auth: AuthContext = Depends(get_auth),
        session: AsyncSession = Depends(get_session),
    ) -> AuthContext:
        if auth.has_permission(permission):
            return auth
        if audit_denials:
            try:
                await audit.record(
                    session,
                    module_id=module_id or permission.split(".", 1)[0],
                    action=f"permission:{permission}",
                    result="denied",
                    request=request,
                    status_code=403,
                    target=request.url.path,
                )
                await session.commit()
            except Exception:
                logger.exception("Не удалось записать отказ в аудит")
        raise forbidden(f"Недостаточно прав: {permission}")

    return _dependency


def require_any_permission(*permissions: str, module_id: str | None = None):
    async def _dependency(auth: AuthContext = Depends(get_auth)) -> AuthContext:
        if any(auth.has_permission(item) for item in permissions):
            return auth
        raise forbidden("Недостаточно прав")

    return _dependency


class LoginThrottle:
    """Простое ограничение попыток входа в памяти процесса.

    При нескольких worker'ах счётчики не разделяются; для MVP с одним
    worker этого достаточно. Ключ — IP + логин.
    """

    def __init__(self, *, max_attempts: int = 5, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._attempts[key]
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        return bucket

    def check(self, key: str) -> int:
        """Возвращает число секунд до разблокировки (0 — можно пробовать)."""
        now = time.monotonic()
        bucket = self._prune(key, now)
        if len(bucket) < self.max_attempts:
            return 0
        return max(1, int(self.window - (now - bucket[0])) + 1)

    def fail(self, key: str) -> None:
        now = time.monotonic()
        self._prune(key, now).append(now)

    def success(self, key: str) -> None:
        self._attempts.pop(key, None)


login_throttle = LoginThrottle()


__all__ = [
    "CSRF_HEADER",
    "AuthContext",
    "SessionTokens",
    "clear_session_cookie",
    "client_ip",
    "count_users",
    "create_session",
    "create_user",
    "csrf_token_for",
    "get_auth",
    "get_optional_auth",
    "login_throttle",
    "normalize_username",
    "require_any_permission",
    "require_authenticated",
    "require_permission",
    "revoke_session",
    "revoke_user_sessions",
    "set_session_cookie",
    "token_hash",
    "verify_credentials",
]
