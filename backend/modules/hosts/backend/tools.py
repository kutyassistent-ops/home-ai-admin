"""Инструменты инвентаря серверов для чата.

Только чтение: список хостов без учётных данных и секретов. Создание,
изменение, удаление и выполнение команд остаются в API модуля и требуют
подтверждения.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.core.models import Host
from backend.core.module_tools import ModuleTool, ToolContext


class HostsArgs(BaseModel):
    """Фильтры списка хостов."""

    model_config = ConfigDict(extra="forbid")

    kind: str | None = Field(
        default=None,
        max_length=32,
        description="Тип хоста: ssh, winrm, routeros, adguard или http.",
    )
    query: str | None = Field(
        default=None,
        max_length=200,
        description="Поиск по названию, адресу или тегу.",
    )
    limit: int = Field(default=50, ge=1, le=200)


def _matches(host: Host, needle: str) -> bool:
    haystack = " ".join(
        [
            host.name or "",
            host.address or "",
            " ".join(str(tag) for tag in (host.tags or [])),
        ]
    ).casefold()
    return needle in haystack


async def _list_hosts(context: ToolContext, args: HostsArgs) -> dict[str, Any]:
    statement = select(Host).order_by(Host.name)
    if args.kind:
        statement = statement.where(Host.kind == args.kind.strip().lower())
    hosts = list((await context.session.execute(statement)).scalars())

    if args.query and args.query.strip():
        needle = args.query.strip().casefold()
        hosts = [host for host in hosts if _matches(host, needle)]

    return {
        "total": len(hosts),
        "hosts": [
            {
                "id": host.id,
                "name": host.name,
                "address": host.address,
                "kind": host.kind,
                "port": host.port,
                "access_level": host.access_level,
                "enabled": bool(host.enabled),
                "tags": list(host.tags or []),
                "last_seen_at": (
                    host.last_seen_at.isoformat() if host.last_seen_at else None
                ),
            }
            for host in hosts[: args.limit]
        ],
    }


TOOLS = [
    ModuleTool(
        name="hosts_list",
        title="Список серверов",
        description=(
            "Возвращает инвентарь серверов и устройств: название, адрес, тип "
            "подключения, доступность и теги. Учётные данные и секреты не "
            "возвращаются. Используй для вопросов о том, какие хосты есть в "
            "инфраструктуре; при диагностике недоступного сервера ищи по его "
            "имени или адресу и сопоставляй результат с uptime."
        ),
        permission="hosts.read",
        handler=_list_hosts,
        args_model=HostsArgs,
    ),
]

__all__ = ["TOOLS"]
