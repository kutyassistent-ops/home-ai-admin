"""API модуля AdGuard Home."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.confirmations import ActionContext, create_confirmation, register_action
from backend.core.db import get_session
from backend.core.module_settings import get_setting
from backend.core.security import AuthContext, require_permission

from .client import AdGuardClient, load_config

router = APIRouter()


def normalize_top(items: Any, *, limit: int = 10) -> list[dict[str, Any]]:
    """Приводит top-списки AdGuard к стабильному виду {name, count}.

    AdGuard Home отдаёт элементы как {"example.com": 42}, но некоторые
    версии и MCP-адаптеры используют {"domain_or_ip": "...", "count": 42}.
    Поддерживаем оба варианта, чтобы интерфейс не зависел от версии.
    """
    result: list[dict[str, Any]] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        if "domain_or_ip" in item:
            name = item.get("domain_or_ip")
            raw_count = item.get("count", 0)
        else:
            first = next(iter(item.items()), (None, 0))
            name, raw_count = first
        if not name:
            continue
        try:
            count = max(0, int(raw_count))
        except (TypeError, ValueError):
            count = 0
        result.append({"name": str(name), "count": count})
        if len(result) >= limit:
            break
    return result


class ProtectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


async def _set_protection(context: ActionContext) -> dict[str, Any]:
    body = ProtectionRequest.model_validate(context.payload)
    config = await load_config(context.session)
    await AdGuardClient(config).set_protection(body.enabled)
    return {"enabled": body.enabled, "base_url": config.base_url}


register_action(
    module_id="adguard",
    action="adguard.protection",
    permission="adguard.protection",
    handler=_set_protection,
    title="Изменить защиту AdGuard Home",
    description="Включает или выключает DNS-фильтрацию для всей сети.",
    access_level="danger",
)


@router.get("/info")
async def adguard_info(
    auth: AuthContext = Depends(require_permission("adguard.read", module_id="adguard")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    base_url = await get_setting(session, "adguard", "base_url")
    password = await get_setting(session, "adguard", "password")
    return {
        "module": "adguard",
        "user": auth.user.username,
        "base_url": base_url or "",
        "configured": bool(base_url),
        "has_password": bool(password),
    }


@router.get("/status")
async def adguard_status(
    auth: AuthContext = Depends(require_permission("adguard.read", module_id="adguard")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    client = AdGuardClient(await load_config(session))
    status = await client.status()
    stats = await client.stats()

    return {
        "running": bool(status.get("running")),
        "protection_enabled": bool(status.get("protection_enabled")),
        "version": status.get("version"),
        "dns_port": status.get("dns_port"),
        "http_port": status.get("http_port"),
        "start_time": status.get("start_time"),
        "stats": {
            "dns_queries": stats.get("num_dns_queries"),
            "blocked": stats.get("num_blocked_filtering"),
            "blocked_percent": (
                round(
                    (stats.get("num_blocked_filtering", 0) or 0)
                    / (stats.get("num_dns_queries") or 1)
                    * 100,
                    2,
                )
                if stats.get("num_dns_queries")
                else 0
            ),
            "avg_processing_time": stats.get("avg_processing_time"),
            "top_blocked": normalize_top(stats.get("top_blocked_domains")),
            "top_clients": normalize_top(stats.get("top_clients")),
        },
    }


@router.get("/filters")
async def adguard_filters(
    auth: AuthContext = Depends(require_permission("adguard.read", module_id="adguard")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    client = AdGuardClient(await load_config(session))
    filtering = await client.filtering()
    filters = filtering.get("filters")
    return {
        "enabled": bool(filtering.get("enabled")),
        "interval": filtering.get("interval"),
        "filters": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "enabled": item.get("enabled"),
                "rules_count": item.get("rules_count"),
                "last_updated": item.get("last_updated"),
            }
            for item in (filters if isinstance(filters, list) else [])
            if isinstance(item, dict)
        ],
    }


@router.post("/protection", status_code=202)
async def adguard_protection(
    body: ProtectionRequest,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("adguard.protection", module_id="adguard")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    config = await load_config(session)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="adguard",
        action="adguard.protection",
        payload={"enabled": body.enabled},
        request=request,
        title=("Включить" if body.enabled else "Выключить") + " защиту AdGuard Home",
        description=(
            "DNS-фильтрация будет "
            + ("включена" if body.enabled else "выключена")
            + f" на {config.base_url}."
        ),
    )
    return await service.serialize(session, row)


__all__ = ["normalize_top", "router"]
