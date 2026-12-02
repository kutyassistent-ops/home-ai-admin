"""Инструменты AdGuard Home для чата.

Только чтение: статистика, топ доменов и клиентов, состояние фильтров.
Управление защитой остаётся в API модуля и выполняется через
подтверждение — модель не может вызвать его напрямую.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.core.module_tools import EmptyToolArgs, ModuleTool, ToolContext

from .client import AdGuardClient, load_config, normalize_top


class TopArgs(BaseModel):
    """Сколько записей вернуть из top-списка."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=10, ge=1, le=50)


def _percent(blocked: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(blocked / total * 100, 2)


async def _status(_context: ToolContext, _args: EmptyToolArgs) -> dict[str, Any]:
    client = AdGuardClient(await load_config(_context.session))
    status = await client.status()
    stats = await client.stats()
    queries = int(stats.get("num_dns_queries") or 0)
    blocked = int(stats.get("num_blocked_filtering") or 0)
    return {
        "running": bool(status.get("running")),
        "protection_enabled": bool(status.get("protection_enabled")),
        "version": status.get("version"),
        "dns_queries": queries,
        "blocked": blocked,
        "blocked_percent": _percent(blocked, queries),
        "avg_processing_time": stats.get("avg_processing_time"),
    }


async def _top_blocked(context: ToolContext, args: TopArgs) -> dict[str, Any]:
    client = AdGuardClient(await load_config(context.session))
    stats = await client.stats()
    return {
        "domains": normalize_top(stats.get("top_blocked_domains"), limit=args.limit),
        "note": "Статистика AdGuard Home с момента последнего сброса счётчиков.",
    }


async def _top_clients(context: ToolContext, args: TopArgs) -> dict[str, Any]:
    client = AdGuardClient(await load_config(context.session))
    stats = await client.stats()
    return {
        "clients": normalize_top(stats.get("top_clients"), limit=args.limit),
        "note": "Клиенты по количеству DNS-запросов.",
    }


async def _filters(_context: ToolContext, _args: EmptyToolArgs) -> dict[str, Any]:
    client = AdGuardClient(await load_config(_context.session))
    filtering = await client.filtering()
    filters = filtering.get("filters")
    result = [
        {
            "id": item.get("id"),
            "name": item.get("name"),
            "enabled": bool(item.get("enabled")),
            "rules_count": item.get("rules_count"),
            "last_updated": item.get("last_updated"),
        }
        for item in (filters if isinstance(filters, list) else [])[:50]
        if isinstance(item, dict)
    ]
    return {
        "enabled": bool(filtering.get("enabled")),
        "interval": filtering.get("interval"),
        "filters": result,
    }


TOOLS = [
    ModuleTool(
        name="adguard_status",
        title="Состояние AdGuard Home",
        description=(
            "Показывает, запущен ли AdGuard Home, включена ли защита, "
            "сколько DNS-запросов обработано и заблокировано. Используй для "
            "вопросов о состоянии DNS-фильтра."
        ),
        permission="adguard.read",
        handler=_status,
    ),
    ModuleTool(
        name="adguard_top_blocked",
        title="Топ заблокированных доменов",
        description=(
            "Возвращает самые часто блокируемые домены по данным AdGuard Home "
            "за текущий период. Используй для вопросов вроде «топ "
            "заблокированных доменов» или «что чаще всего блокируется»."
        ),
        permission="adguard.read",
        handler=_top_blocked,
        args_model=TopArgs,
    ),
    ModuleTool(
        name="adguard_top_clients",
        title="Топ клиентов DNS",
        description=(
            "Возвращает клиентов с наибольшим числом DNS-запросов по данным "
            "AdGuard Home. Используй для вопросов об активности устройств в сети."
        ),
        permission="adguard.read",
        handler=_top_clients,
        args_model=TopArgs,
    ),
    ModuleTool(
        name="adguard_filters",
        title="Списки фильтрации AdGuard",
        description=(
            "Показывает включённые и выключенные списки фильтрации AdGuard "
            "Home и число правил в них. Используй для вопросов о фильтрах."
        ),
        permission="adguard.read",
        handler=_filters,
    ),
]

__all__ = ["TOOLS"]
