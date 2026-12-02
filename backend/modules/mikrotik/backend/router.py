"""API модуля MikroTik.

Чтение разрешено роли с mikrotik.read. Перезагрузка проходит только
через общий шлюз подтверждений.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.confirmations import ActionContext, create_confirmation, register_action
from backend.core.db import get_session
from backend.core.errors import AppError
from backend.core.module_settings import get_setting
from backend.core.security import AuthContext, require_permission

from .client import RouterOSClient, load_config, validate_base_url

router = APIRouter()


async def _reboot(context: ActionContext) -> dict[str, Any]:
    config = await load_config(context.session)
    await RouterOSClient(config).reboot()
    return {"rebooted": True, "base_url": config.base_url}


register_action(
    module_id="mikrotik",
    action="mikrotik.reboot",
    permission="mikrotik.reboot",
    handler=_reboot,
    title="Перезагрузить роутер MikroTik",
    description="Отправляет RouterOS команду /system/reboot. Связь прервётся.",
    access_level="danger",
)


@router.get("/info")
async def mikrotik_info(
    auth: AuthContext = Depends(require_permission("mikrotik.read", module_id="mikrotik")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    password = await get_setting(session, "mikrotik", "password")
    username = await get_setting(session, "mikrotik", "username")
    raw_base_url = await get_setting(session, "mikrotik", "base_url") or ""
    try:
        base_url = validate_base_url(raw_base_url)
    except AppError:
        # /info must not echo malformed URLs that may contain pasted secrets.
        base_url = ""
    return {
        "module": "mikrotik",
        "user": auth.user.username,
        "base_url": base_url,
        "username": username,
        "verify_tls": bool(await get_setting(session, "mikrotik", "verify_tls")),
        "configured": bool(base_url and username and password),
    }


@router.get("/status")
async def mikrotik_status(
    auth: AuthContext = Depends(require_permission("mikrotik.read", module_id="mikrotik")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = await load_config(session)
    client = RouterOSClient(config)
    identity = await client.identity()
    resource = await client.system_resource()
    return {
        "base_url": config.base_url,
        "identity": identity.get("name"),
        "version": resource.get("version"),
        "uptime": resource.get("uptime"),
        "cpu_load": resource.get("cpu-load"),
        "free_memory": resource.get("free-memory"),
        "total_memory": resource.get("total-memory"),
        "architecture": resource.get("architecture-name"),
    }


@router.get("/interfaces")
async def mikrotik_interfaces(
    auth: AuthContext = Depends(require_permission("mikrotik.read", module_id="mikrotik")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = await load_config(session)
    return {"interfaces": await RouterOSClient(config).interfaces()}


@router.get("/dhcp/leases")
async def mikrotik_dhcp_leases(
    auth: AuthContext = Depends(require_permission("mikrotik.read", module_id="mikrotik")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = await load_config(session)
    return {"leases": await RouterOSClient(config).dhcp_leases()}


@router.get("/firewall")
async def mikrotik_firewall(
    auth: AuthContext = Depends(require_permission("mikrotik.read", module_id="mikrotik")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = await load_config(session)
    return {"rules": await RouterOSClient(config).firewall_filter()}


@router.get("/wireguard")
async def mikrotik_wireguard(
    auth: AuthContext = Depends(require_permission("mikrotik.read", module_id="mikrotik")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = await load_config(session)
    return {"interfaces": await RouterOSClient(config).wireguard()}


@router.post("/reboot", status_code=202)
async def mikrotik_reboot(
    request: Request,
    auth: AuthContext = Depends(
        require_permission("mikrotik.reboot", module_id="mikrotik")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    config = await load_config(session)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="mikrotik",
        action="mikrotik.reboot",
        payload={"base_url": config.base_url},
        request=request,
        title="Перезагрузить MikroTik",
        description=f"Устройство {config.base_url} уйдёт в перезагрузку.",
    )
    return await service.serialize(session, row)


__all__ = ["router"]
