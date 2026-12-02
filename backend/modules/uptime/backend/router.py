"""API модуля мониторинга доступности.

Чтение и ручная проверка выполняются напрямую и попадают в аудит.
Создание, изменение и удаление целей проходят через подтверждения:
они меняют фоновые сетевые проверки и должны быть осознанным действием.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import audit
from backend.core import confirmations as service
from backend.core.confirmations import (
    ActionContext,
    create_confirmation,
    register_action,
)
from backend.core.db import get_session
from backend.core.errors import AppError, conflict, validation_error
from backend.core.security import AuthContext, require_permission

from . import checks, scheduler, store
from .schemas import TargetCreate, TargetUpdate

router = APIRouter()

MODULE_ID = "uptime"


def _target_or_404(target: dict[str, Any] | None) -> dict[str, Any]:
    if target is None:
        raise AppError("UPTIME_TARGET_NOT_FOUND", "Цель мониторинга не найдена", 404)
    return target


def _describe(data: TargetCreate) -> str:
    address = data.target
    if data.kind == "tcp" and data.port:
        address = f"{address}:{data.port}"
    return f"{data.kind}: {address}"


def _merged_target(
    existing: dict[str, Any], changes: dict[str, Any]
) -> TargetCreate:
    """Собирает итоговую цель из текущей записи и PATCH-изменений."""
    merged = {field: existing.get(field) for field in store.TARGET_FIELDS}
    if changes.get("kind") and changes["kind"] != existing["kind"]:
        # Поля другого типа не должны протекать в новую цель: порт от
        # TCP-цели сломал бы HTTP-проверку, а статус-код — ping.
        merged.update(
            {
                "port": None,
                "method": "GET",
                "expected_status": "200-399",
                "verify_tls": True,
            }
        )
    merged.update(changes)
    try:
        return TargetCreate.model_validate(merged)
    except ValidationError as exc:
        details = [error["msg"] for error in exc.errors()]
        raise validation_error(
            "Параметры цели не согласованы", {"errors": details}
        ) from exc


async def _create_target(context: ActionContext) -> dict[str, Any]:
    data = TargetCreate.model_validate(context.payload)
    if await store.name_exists(context.session, data.name):
        raise conflict("Цель с таким названием уже существует")
    target_id = await store.insert_target(
        context.session,
        data,
        created_by=context.confirmation.requested_by,
    )
    return {
        "target_id": target_id,
        "name": data.name,
        "kind": data.kind,
        "target": data.target,
    }


async def _update_target(context: ActionContext) -> dict[str, Any]:
    payload = dict(context.payload)
    target_id = str(payload.pop("target_id", ""))
    if not target_id:
        raise AppError("INVALID_PAYLOAD", "Не указан target_id", 422)
    body = TargetUpdate.model_validate(payload)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    existing = _target_or_404(await store.get_target(context.session, target_id))
    data = _merged_target(existing, changes)
    if await store.name_exists(
        context.session, data.name, exclude_id=target_id
    ):
        raise conflict("Цель с таким названием уже существует")

    updated = await store.update_target(context.session, target_id, data)
    if not updated:
        raise AppError("UPTIME_TARGET_NOT_FOUND", "Цель мониторинга не найдена", 404)
    return {
        "target_id": target_id,
        "name": data.name,
        "kind": data.kind,
        "target": data.target,
    }


async def _delete_target(context: ActionContext) -> dict[str, Any]:
    target_id = str(context.payload.get("target_id", ""))
    if not target_id:
        raise AppError("INVALID_PAYLOAD", "Не указан target_id", 422)
    name = await store.delete_target(context.session, target_id)
    if name is None:
        return {"target_id": target_id, "deleted": False}
    return {"target_id": target_id, "name": name, "deleted": True}


register_action(
    module_id=MODULE_ID,
    action="uptime.create",
    permission="uptime.create",
    handler=_create_target,
    title="Добавить цель мониторинга",
    description="Создаёт регулярную HTTP, TCP или ICMP-проверку.",
    access_level="confirm",
)

register_action(
    module_id=MODULE_ID,
    action="uptime.update",
    permission="uptime.update",
    handler=_update_target,
    title="Изменить цель мониторинга",
    description="Меняет адрес, интервал или параметры проверки.",
    access_level="confirm",
)

register_action(
    module_id=MODULE_ID,
    action="uptime.delete",
    permission="uptime.delete",
    handler=_delete_target,
    title="Удалить цель мониторинга",
    description="Удаляет цель вместе со всей историей проверок.",
    access_level="danger",
)


@router.get("/info")
async def uptime_info(
    auth: AuthContext = Depends(
        require_permission("uptime.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    counts = await store.info_counts(session)
    settings = await store.runtime_settings(session)
    return {
        "module": MODULE_ID,
        "user": auth.user.username,
        **counts,
        "permissions": sorted(auth.permissions),
        "can_check": auth.has_permission("uptime.check"),
        "can_create": auth.has_permission("uptime.create"),
        "can_update": auth.has_permission("uptime.update"),
        "can_delete": auth.has_permission("uptime.delete"),
        "settings": settings,
        "scheduler": scheduler.status(),
    }


@router.get("/targets")
async def list_targets(
    auth: AuthContext = Depends(
        require_permission("uptime.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {"targets": await store.list_targets(session)}


@router.get("/targets/{target_id}")
async def get_target(
    target_id: str,
    auth: AuthContext = Depends(
        require_permission("uptime.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    target = _target_or_404(await store.get_target_view(session, target_id))
    return {"target": target}


@router.get("/targets/{target_id}/checks")
async def target_checks(
    target_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(
        require_permission("uptime.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    target = _target_or_404(await store.get_target(session, target_id))
    rows = await store.recent_checks(session, target_id, limit=limit)
    return {
        "target_id": target_id,
        "name": target["name"],
        "checks": rows,
    }


@router.post("/targets", status_code=202)
async def create_target(
    body: TargetCreate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("uptime.create", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if await store.name_exists(session, body.name):
        raise conflict("Цель с таким названием уже существует")
    row = await create_confirmation(
        session,
        auth=auth,
        module_id=MODULE_ID,
        action="uptime.create",
        payload=body.model_dump(mode="json"),
        request=request,
        title=f"Добавить цель {body.name}",
        description=_describe(body),
    )
    return await service.serialize(session, row)


@router.patch("/targets/{target_id}", status_code=202)
async def update_target(
    target_id: str,
    body: TargetUpdate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("uptime.update", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    changes = body.model_dump(exclude_unset=True, mode="json")
    if not changes:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    existing = _target_or_404(await store.get_target(session, target_id))
    data = _merged_target(existing, changes)
    if await store.name_exists(session, data.name, exclude_id=target_id):
        raise conflict("Цель с таким названием уже существует")

    row = await create_confirmation(
        session,
        auth=auth,
        module_id=MODULE_ID,
        action="uptime.update",
        payload={"target_id": target_id, **changes},
        request=request,
        title=f"Изменить цель {existing['name']}",
        description=_describe(data),
    )
    return await service.serialize(session, row)


@router.delete("/targets/{target_id}", status_code=202)
async def delete_target(
    target_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("uptime.delete", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    target = _target_or_404(await store.get_target(session, target_id))
    row = await create_confirmation(
        session,
        auth=auth,
        module_id=MODULE_ID,
        action="uptime.delete",
        payload={"target_id": target_id},
        request=request,
        title=f"Удалить цель {target['name']}",
        description="История проверок этой цели будет удалена.",
    )
    return await service.serialize(session, row)


@router.post("/targets/{target_id}/check")
async def check_target_now(
    target_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("uptime.check", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Ручная проверка: выполняется сразу, но фиксируется в аудите."""
    target = _target_or_404(await store.get_target(session, target_id))
    if not scheduler.reserve(target_id):
        raise conflict("Эта цель уже проверяется, попробуйте через несколько секунд")

    try:
        settings = await store.runtime_settings(session)
        result = await checks.run_check(
            target, allow_ping=bool(settings["ping_enabled"])
        )
        await store.apply_result(session, target, result)
        await audit.record(
            session,
            module_id=MODULE_ID,
            action="uptime.check",
            result="success",
            request=request,
            target=target_id,
            access_level="read_only",
            details={
                "target_id": target_id,
                "name": target["name"],
                "kind": target["kind"],
                "status": result.status,
                "latency_ms": result.latency_ms,
                "status_code": result.status_code,
                "error": result.error,
                "warning_codes": result.warning_codes,
                "warnings": result.warnings,
                "tls_expires_at": result.tls_expires_at,
                "tls_days_remaining": result.tls_days_remaining,
            },
        )
        await session.commit()
    finally:
        scheduler.release(target_id)

    view = await store.get_target_view(session, target_id)
    return {
        "target": view,
        "check": {
            "checked_at": view["last_checked_at"] if view else None,
            "status": result.status,
            "latency_ms": result.latency_ms,
            "status_code": result.status_code,
            "error": result.error,
            "warnings": list(result.warnings),
            "tls_expires_at": result.tls_expires_at,
            "tls_days_remaining": result.tls_days_remaining,
        },
    }


__all__ = ["router"]
