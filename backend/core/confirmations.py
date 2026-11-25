"""Центральный шлюз подтверждений.

Любое опасное действие проходит один путь:

    запрос → pending → approved/rejected → executing → executed/failed

Гарантии:
- payload фиксируется и хешируется; изменить его нельзя (триггер БД);
- действие выполняется только зарегистрированным обработчиком;
- перед выполнением проверяется целостность payload;
- каждое решение и результат попадают в аудит;
- просроченные запросы автоматически закрываются.

Модули регистрируют обработчики через register_action(). Само ядро
регистрирует module.enable/module.disable в core/module_actions.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from . import audit
from .db import session_scope
from .errors import AppError, conflict, forbidden
from .events import events
from .models import Confirmation, User, utcnow
from .module_registry import registry
from .runtime_settings import get_bool as get_runtime_bool
from .runtime_settings import get_int as get_runtime_int
from .security import AuthContext, as_utc

logger = logging.getLogger(__name__)

MAX_PAYLOAD_BYTES = 64 * 1024

ActionHandler = Callable[["ActionContext"], Awaitable[dict[str, Any] | None]]


@dataclass
class ActionContext:
    session: AsyncSession
    confirmation: Confirmation
    payload: dict[str, Any]
    request: Request | None = None

    @property
    def approver_id(self) -> str | None:
        return self.confirmation.approved_by


@dataclass(frozen=True)
class ActionSpec:
    module_id: str
    action: str
    permission: str
    handler: ActionHandler
    title: str = ""
    description: str = ""
    access_level: str = "confirm"
    allow_generic_request: bool = True


_ACTIONS: dict[tuple[str, str], ActionSpec] = {}


def register_action(
    *,
    module_id: str,
    action: str,
    handler: ActionHandler,
    permission: str | None = None,
    title: str = "",
    description: str = "",
    access_level: str = "confirm",
    allow_generic_request: bool = True,
) -> None:
    """Регистрирует обработчик опасного действия.

    permission по умолчанию совпадает с action: модуль обязан заранее
    объявить действие в manifest.dangerous_actions.
    """
    if access_level not in ("confirm", "danger"):
        raise ValueError("access_level должен быть confirm или danger")
    key = (module_id, action)
    if key in _ACTIONS:
        logger.warning("Повторная регистрация действия %s.%s", module_id, action)
    _ACTIONS[key] = ActionSpec(
        module_id=module_id,
        action=action,
        permission=permission or action,
        handler=handler,
        title=title or action,
        description=description,
        access_level=access_level,
        allow_generic_request=allow_generic_request,
    )


def get_action(module_id: str, action: str) -> ActionSpec | None:
    return _ACTIONS.get((module_id, action))


def list_actions() -> list[ActionSpec]:
    return sorted(_ACTIONS.values(), key=lambda item: (item.module_id, item.action))


def action_permission(module_id: str, action: str) -> str | None:
    spec = get_action(module_id, action)
    return spec.permission if spec else None


def canonical_payload(payload: dict[str, Any]) -> tuple[str, str]:
    """Возвращает (json, sha256) в каноническом виде."""
    if not isinstance(payload, dict):
        raise AppError("INVALID_PAYLOAD", "payload должен быть JSON-объектом", 422)
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise AppError(
            "INVALID_PAYLOAD", f"payload не сериализуется в JSON: {exc}", 422
        ) from exc
    if len(encoded.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise AppError("PAYLOAD_TOO_LARGE", "payload слишком большой", 413)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return encoded, digest


def _resolve_level(spec_level: str, requested: str | None) -> str:
    """Разрешает только повышение уровня, но не понижение.

    Динамические действия (например, выполнение команды) могут оказаться
    опаснее, чем базовое описание. Понизить уровень нельзя.
    """
    if requested is None:
        return spec_level
    if requested not in ("confirm", "danger"):
        raise AppError("INVALID_ACCESS_LEVEL", "Недопустимый уровень доступа", 422)
    if requested == spec_level:
        return spec_level
    if spec_level == "confirm" and requested == "danger":
        return "danger"
    raise AppError(
        "INVALID_ACCESS_LEVEL",
        "Нельзя понизить уровень подтверждения",
        422,
    )


async def create_confirmation(
    session: AsyncSession,
    *,
    auth: AuthContext,
    module_id: str,
    action: str,
    payload: dict[str, Any],
    request: Request | None = None,
    title: str | None = None,
    description: str | None = None,
    ttl_seconds: int | None = None,
    access_level: str | None = None,
) -> Confirmation:
    spec = get_action(module_id, action)
    if spec is None:
        raise AppError(
            "ACTION_NOT_FOUND",
            f"Действие {module_id}.{action} не зарегистрировано",
            404,
        )
    if not auth.has_permission(spec.permission):
        raise forbidden(f"Недостаточно прав для действия: {spec.permission}")
    if not registry.is_available(module_id):
        raise AppError("NOT_FOUND", "Модуль недоступен", 404)

    level = _resolve_level(spec.access_level, access_level)
    _, digest = canonical_payload(payload)
    ttl = ttl_seconds or await get_runtime_int(session, "confirmations.ttl_seconds")
    ttl = max(30, min(int(ttl), 3600))
    now = utcnow()
    confirmation = Confirmation(
        module_id=module_id,
        action=action,
        title=(title or spec.title)[:255],
        description=(description or spec.description)[:4000],
        payload_json=payload,
        payload_hash=digest,
        access_level=level,
        status="pending",
        requested_by=auth.user.id,
        created_at=now,
        expires_at=now + timedelta(seconds=ttl),
        correlation_id=getattr(request.state, "correlation_id", None)
        if request is not None
        else None,
    )
    session.add(confirmation)
    await session.flush()

    await audit.record(
        session,
        module_id=module_id,
        action="confirmation.request",
        result="success",
        request=request,
        target=confirmation.id,
        access_level=level,
        status_code=201,
        details={
            "confirmation_action": action,
            "payload_hash": digest,
            "expires_at": confirmation.expires_at.isoformat(),
        },
        confirmation_id=confirmation.id,
    )
    await session.commit()
    await events.publish(
        "confirmation.created",
        {"id": confirmation.id, "module_id": module_id, "action": action},
    )
    return confirmation


async def get_confirmation(session: AsyncSession, confirmation_id: str) -> Confirmation:
    row = await session.get(Confirmation, confirmation_id)
    if row is None:
        raise AppError("CONFIRMATION_NOT_FOUND", "Подтверждение не найдено", 404)
    return row


def _is_admin(auth: AuthContext) -> bool:
    return auth.has_permission("*") or auth.user.role == "admin"


def can_view(auth: AuthContext, row: Confirmation) -> bool:
    return _is_admin(auth) or row.requested_by == auth.user.id or row.approved_by == auth.user.id


async def decide(
    session: AsyncSession,
    *,
    confirmation_id: str,
    auth: AuthContext,
    approve: bool,
    comment: str | None = None,
    request: Request | None = None,
) -> Confirmation:
    """Фиксирует решение. При approve сразу выполняет действие."""
    row = await get_confirmation(session, confirmation_id)

    if row.status != "pending":
        raise conflict(f"Подтверждение уже в статусе {row.status}")
    if as_utc(row.expires_at) <= utcnow():
        result = await session.execute(
            update(Confirmation)
            .where(
                Confirmation.id == confirmation_id,
                Confirmation.status == "pending",
            )
            .values(status="expired", decided_at=utcnow())
        )
        if result.rowcount == 1:
            await audit.record(
                session,
                module_id=row.module_id,
                action="confirmation.expire",
                result="error",
                request=request,
                target=row.id,
                error="Истёк срок действия",
                confirmation_id=row.id,
            )
            await session.commit()
        else:
            await session.rollback()
        raise conflict("Срок действия подтверждения истёк")

    if not auth.has_permission("confirmations.approve") and not _is_admin(auth):
        raise forbidden("Нет права подтверждать действия")
    allow_self = await get_runtime_bool(
        session, "confirmations.allow_self_approval"
    )
    if not allow_self and row.requested_by == auth.user.id:
        raise forbidden("Нельзя подтверждать собственный запрос")

    now = utcnow()
    new_status = "approved" if approve else "rejected"
    # CAS-переход: два одновременных решения не могут оба победить.
    result = await session.execute(
        update(Confirmation)
        .where(
            Confirmation.id == confirmation_id,
            Confirmation.status == "pending",
        )
        .values(
            status=new_status,
            approved_by=auth.user.id,
            decision_comment=(comment or "")[:4000] or None,
            decided_at=now,
        )
    )
    if result.rowcount != 1:
        await session.rollback()
        raise conflict("Подтверждение уже было обработано другим запросом")

    if not approve:
        await audit.record(
            session,
            module_id=row.module_id,
            action="confirmation.reject",
            result="success",
            request=request,
            target=row.id,
            access_level=row.access_level,
            details={"confirmation_action": row.action},
            confirmation_id=row.id,
        )
        await session.commit()
        await session.refresh(row)
        await events.publish(
            "confirmation.rejected", {"id": row.id, "module_id": row.module_id}
        )
        return row

    await audit.record(
        session,
        module_id=row.module_id,
        action="confirmation.approve",
        result="success",
        request=request,
        target=row.id,
        access_level=row.access_level,
        details={"confirmation_action": row.action},
        confirmation_id=row.id,
    )
    await session.commit()
    await events.publish(
        "confirmation.approved", {"id": row.id, "module_id": row.module_id}
    )

    return await execute(confirmation_id, request=request)


async def execute(
    confirmation_id: str, *, request: Request | None = None
) -> Confirmation:
    """Выполняет одобренное действие.

    Статус executing фиксируется отдельной транзакцией, чтобы сбой
    процесса не оставил подтверждение в неопределённом состоянии.
    """
    async with session_scope() as session:
        row = await session.get(Confirmation, confirmation_id)
        if row is None:
            raise AppError("CONFIRMATION_NOT_FOUND", "Подтверждение не найдено", 404)
        result = await session.execute(
            update(Confirmation)
            .where(
                Confirmation.id == confirmation_id,
                Confirmation.status == "approved",
            )
            .values(status="executing")
        )
        if result.rowcount != 1:
            raise conflict(
                f"Нельзя выполнить подтверждение в статусе {row.status}"
            )

    spec = get_action(row.module_id, row.action)
    if spec is None:
        return await _fail(confirmation_id, "Обработчик действия не зарегистрирован")

    # Проверяем, что payload не подменили в обход триггера.
    _, digest = canonical_payload(row.payload_json)
    if digest != row.payload_hash:
        return await _fail(confirmation_id, "Хеш payload не совпадает")

    try:
        async with session_scope() as session:
            row = await session.get(Confirmation, confirmation_id)
            if row is None:
                raise AppError("CONFIRMATION_NOT_FOUND", "Подтверждение не найдено", 404)
            context = ActionContext(
                session=session,
                confirmation=row,
                payload=row.payload_json,
                request=request,
            )
            result = await spec.handler(context) or {}
            if not isinstance(result, dict):
                raise TypeError("Обработчик действия должен вернуть dict или None")
            row.status = "executed"
            row.result_json = result
            row.executed_at = utcnow()
            await audit.record(
                session,
                module_id=row.module_id,
                action="confirmation.execute",
                result="success",
                request=request,
                user_id=row.approved_by,
                target=row.id,
                access_level=row.access_level,
                details={
                    "confirmation_action": row.action,
                    # Полный результат может содержать секреты и вывод
                    # команд; он остаётся в confirmation.result_json.
                    "result_keys": sorted(result),
                },
                confirmation_id=row.id,
            )
    except Exception as exc:
        logger.exception("Ошибка выполнения подтверждения %s", confirmation_id)
        return await _fail(confirmation_id, f"{type(exc).__name__}: {exc}")

    await events.publish(
        "confirmation.executed",
        {"id": confirmation_id, "module_id": row.module_id, "action": row.action},
    )
    async with session_scope() as session:
        return await get_confirmation(session, confirmation_id)


async def _fail(confirmation_id: str, error: str) -> Confirmation:
    async with session_scope() as session:
        row = await session.get(Confirmation, confirmation_id)
        if row is None:
            raise AppError("CONFIRMATION_NOT_FOUND", "Подтверждение не найдено", 404)
        row.status = "failed"
        row.error = error[:4000]
        row.executed_at = utcnow()
        await audit.record(
            session,
            module_id=row.module_id,
            action="confirmation.execute",
            result="error",
            user_id=row.approved_by,
            target=row.id,
            access_level=row.access_level,
            error=error,
            details={"confirmation_action": row.action},
            confirmation_id=row.id,
        )
        await session.flush()
        return row


async def cancel(
    session: AsyncSession,
    *,
    confirmation_id: str,
    auth: AuthContext,
    request: Request | None = None,
) -> Confirmation:
    row = await get_confirmation(session, confirmation_id)
    if row.status != "pending":
        raise conflict(f"Нельзя отменить подтверждение в статусе {row.status}")
    if row.requested_by != auth.user.id and not _is_admin(auth):
        raise forbidden("Можно отменять только свои запросы")
    result = await session.execute(
        update(Confirmation)
        .where(
            Confirmation.id == confirmation_id,
            Confirmation.status == "pending",
        )
        .values(status="cancelled", decided_at=utcnow())
    )
    if result.rowcount != 1:
        await session.rollback()
        raise conflict("Подтверждение уже было обработано")
    await audit.record(
        session,
        module_id=row.module_id,
        action="confirmation.cancel",
        result="success",
        request=request,
        target=row.id,
        details={"confirmation_action": row.action},
        confirmation_id=row.id,
    )
    await session.commit()
    await session.refresh(row)
    await events.publish(
        "confirmation.cancelled", {"id": row.id, "module_id": row.module_id}
    )
    return row


async def list_confirmations(
    session: AsyncSession,
    *,
    auth: AuthContext,
    status: str | None = None,
    module_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Confirmation]:
    stmt = select(Confirmation).order_by(Confirmation.created_at.desc())
    if status:
        stmt = stmt.where(Confirmation.status == status)
    if module_id:
        stmt = stmt.where(Confirmation.module_id == module_id)
    if not _is_admin(auth):
        stmt = stmt.where(
            (Confirmation.requested_by == auth.user.id)
            | (Confirmation.approved_by == auth.user.id)
        )
    stmt = stmt.limit(max(1, min(limit, 200))).offset(max(0, offset))
    return list((await session.execute(stmt)).scalars())


async def serialize(
    session: AsyncSession, row: Confirmation
) -> dict[str, Any]:
    requested_by = await session.get(User, row.requested_by) if row.requested_by else None
    approved_by = await session.get(User, row.approved_by) if row.approved_by else None
    return {
        "id": row.id,
        "module_id": row.module_id,
        "action": row.action,
        "title": row.title,
        "description": row.description,
        "payload": row.payload_json,
        "payload_hash": row.payload_hash,
        "access_level": row.access_level,
        "status": row.status,
        "requested_by": row.requested_by,
        "requested_by_username": requested_by.username if requested_by else None,
        "approved_by": row.approved_by,
        "approved_by_username": approved_by.username if approved_by else None,
        "decision_comment": row.decision_comment,
        "result": row.result_json,
        "error": row.error,
        "created_at": as_utc(row.created_at).isoformat(),
        "expires_at": as_utc(row.expires_at).isoformat(),
        "decided_at": as_utc(row.decided_at).isoformat() if row.decided_at else None,
        "executed_at": as_utc(row.executed_at).isoformat() if row.executed_at else None,
    }


async def expire_pending(*, limit: int = 100) -> int:
    """Закрывает просроченные подтверждения. Вызывается фоновой задачей."""
    now = utcnow()
    expired = 0
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(Confirmation)
                .where(Confirmation.status == "pending")
                .order_by(Confirmation.expires_at)
                .limit(limit)
            )
        ).scalars()
        for row in rows:
            if as_utc(row.expires_at) > now:
                break
            result = await session.execute(
                update(Confirmation)
                .where(
                    Confirmation.id == row.id,
                    Confirmation.status == "pending",
                )
                .values(status="expired", decided_at=now)
            )
            if result.rowcount != 1:
                continue
            await audit.record(
                session,
                module_id=row.module_id,
                action="confirmation.expire",
                result="error",
                target=row.id,
                details={"confirmation_action": row.action},
                error="Истёк срок действия",
                confirmation_id=row.id,
            )
            expired += 1
    if expired:
        logger.info("Просрочено подтверждений: %d", expired)
        await events.publish("confirmation.expired", {"count": expired})
    return expired


async def expiry_sweeper(interval_seconds: int = 30) -> None:
    while True:
        try:
            await expire_pending()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка фоновой очистки подтверждений")
        await asyncio.sleep(interval_seconds)


__all__ = [
    "ActionContext",
    "ActionSpec",
    "action_permission",
    "can_view",
    "cancel",
    "canonical_payload",
    "create_confirmation",
    "decide",
    "execute",
    "expire_pending",
    "expiry_sweeper",
    "get_action",
    "get_confirmation",
    "list_actions",
    "list_confirmations",
    "register_action",
    "serialize",
]
