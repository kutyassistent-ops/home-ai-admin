"""API модуля hosts.

Все изменения создают подтверждение. Обработчики идемпотентны:
повторное выполнение не должно оставлять дубликаты.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.confirmations import ActionContext, create_confirmation, register_action
from backend.core.db import get_session
from backend.core.errors import AppError, conflict
from backend.core.models import Host
from backend.core.security import AuthContext, require_permission

from .models import HostCreate, HostUpdate, update_values

router = APIRouter()


def _host_view(host: Host) -> dict[str, Any]:
    return {
        "id": host.id,
        "name": host.name,
        "address": host.address,
        "kind": host.kind,
        "port": host.port,
        "username": host.username,
        "access_level": host.access_level,
        "verify_tls": host.verify_tls,
        "enabled": host.enabled,
        "tags": list(host.tags or []),
        "has_secret": bool(host.secret_id),
        "last_seen_at": host.last_seen_at.isoformat() if host.last_seen_at else None,
    }


async def _ensure_name_free(
    session: AsyncSession, name: str, *, except_id: str | None = None
) -> None:
    stmt = select(Host.id).where(Host.name == name)
    if except_id:
        stmt = stmt.where(Host.id != except_id)
    if (await session.execute(stmt)).scalar_one_or_none() is not None:
        raise conflict("Хост с таким именем уже существует")


async def _create_host(context: ActionContext) -> dict[str, Any]:
    data = HostCreate.model_validate(context.payload)
    await _ensure_name_free(context.session, data.name)
    host = Host(
        name=data.name,
        address=data.address,
        kind=data.kind,
        port=data.port,
        username=data.username,
        access_level=data.access_level,
        verify_tls=data.verify_tls,
        enabled=data.enabled,
        tags=data.tags,
        options_json={},
    )
    context.session.add(host)
    await context.session.flush()
    return {"host_id": host.id, "name": host.name}


async def _update_host(context: ActionContext) -> dict[str, Any]:
    payload = dict(context.payload)
    host_id = str(payload.pop("host_id", ""))
    if not host_id:
        raise AppError("INVALID_PAYLOAD", "Не указан host_id", 422)
    body = HostUpdate.model_validate(payload)
    values = update_values(body)
    if not values:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    host = await context.session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    if "name" in values and values["name"] != host.name:
        await _ensure_name_free(context.session, values["name"], except_id=host.id)
    for key, value in values.items():
        setattr(host, key, value)
    await context.session.flush()
    return {"host_id": host.id, "name": host.name}


async def _delete_host(context: ActionContext) -> dict[str, Any]:
    host_id = str(context.payload.get("host_id", ""))
    host = await context.session.get(Host, host_id)
    if host is None:
        # Идемпотентность: повторное удаление считается успехом.
        return {"host_id": host_id, "deleted": False}
    name = host.name
    await context.session.delete(host)
    await context.session.flush()
    return {"host_id": host_id, "name": name, "deleted": True}


register_action(
    module_id="hosts",
    action="hosts.create",
    permission="hosts.create",
    handler=_create_host,
    title="Добавить хост",
    description="Создаёт запись в инвентаре хостов.",
    access_level="confirm",
)

register_action(
    module_id="hosts",
    action="hosts.update",
    permission="hosts.update",
    handler=_update_host,
    title="Изменить хост",
    description="Обновляет параметры подключения хоста.",
    access_level="confirm",
)

register_action(
    module_id="hosts",
    action="hosts.delete",
    permission="hosts.delete",
    handler=_delete_host,
    title="Удалить хост",
    description="Удаляет хост из инвентаря. Секреты удаляются отдельно.",
    access_level="danger",
)


@router.get("/info")
async def hosts_info(
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    total = int(
        (await session.execute(select(func.count(Host.id)))).scalar_one()
    )
    enabled = int(
        (
            await session.execute(
                select(func.count(Host.id)).where(Host.enabled.is_(True))
            )
        ).scalar_one()
    )
    return {
        "module": "hosts",
        "user": auth.user.username,
        "total": total,
        "enabled": enabled,
        "kinds": ["ssh", "winrm", "routeros", "adguard", "http"],
    }


@router.get("")
async def list_hosts(
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (
        await session.execute(select(Host).order_by(Host.name))
    ).scalars()
    return {"hosts": [_host_view(host) for host in rows]}


@router.get("/{host_id}")
async def get_host(
    host_id: str,
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    return _host_view(host)


@router.post("", status_code=202)
async def create_host(
    body: HostCreate,
    request: Request,
    auth: AuthContext = Depends(require_permission("hosts.create", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.create",
        payload=body.model_dump(mode="json"),
        request=request,
        title=f"Добавить хост {body.name}",
        description=f"{body.kind} {body.address}",
    )
    return await service.serialize(session, row)


@router.patch("/{host_id}", status_code=202)
async def update_host(
    host_id: str,
    body: HostUpdate,
    request: Request,
    auth: AuthContext = Depends(require_permission("hosts.update", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    values = update_values(body)
    if not values:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.update",
        payload={"host_id": host_id, **values},
        request=request,
        title=f"Изменить хост {host.name}",
    )
    return await service.serialize(session, row)


@router.delete("/{host_id}", status_code=202)
async def delete_host(
    host_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("hosts.delete", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.delete",
        payload={"host_id": host_id},
        request=request,
        title=f"Удалить хост {host.name}",
        description=f"{host.kind} {host.address}",
    )
    return await service.serialize(session, row)


__all__ = ["router"]
