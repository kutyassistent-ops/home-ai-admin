"""Инструменты MikroTik RouterOS для чата.

Только чтение: состояние роутера и интерфейсы. Перезагрузка остаётся в
API модуля и выполняется через подтверждение.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.core.module_tools import EmptyToolArgs, ModuleTool, ToolContext

from .client import RouterOSClient, load_config


class InterfacesArgs(BaseModel):
    """Фильтр интерфейсов."""

    model_config = ConfigDict(extra="forbid")

    only_running: bool = False


class DhcpArgs(BaseModel):
    """Фильтр DHCP-аренд."""

    model_config = ConfigDict(extra="forbid")

    only_active: bool = Field(
        default=False,
        description="Показать только аренды со статусом bound.",
    )
    limit: int = Field(default=100, ge=1, le=300)


class FirewallArgs(BaseModel):
    """Фильтр правил firewall."""

    model_config = ConfigDict(extra="forbid")

    chain: str | None = Field(
        default=None,
        max_length=64,
        description="Цепочка, например input, forward или output.",
    )
    only_enabled: bool = Field(
        default=False,
        description="Пропустить выключенные правила.",
    )


async def _status(context: ToolContext, _args: EmptyToolArgs) -> dict[str, Any]:
    config = await load_config(context.session)
    client = RouterOSClient(config)
    identity = await client.identity()
    resource = await client.system_resource()
    return {
        "base_url": config.base_url,
        "identity": identity.get("name"),
        "version": resource.get("version"),
        "uptime": resource.get("uptime"),
        "cpu_load_percent": resource.get("cpu-load"),
        "free_memory": resource.get("free-memory"),
        "total_memory": resource.get("total-memory"),
        "architecture": resource.get("architecture-name"),
    }


async def _interfaces(context: ToolContext, args: InterfacesArgs) -> dict[str, Any]:
    config = await load_config(context.session)
    interfaces = await RouterOSClient(config).interfaces()
    if args.only_running:
        interfaces = [item for item in interfaces if item.get("running")]
    return {
        "interfaces": [
            {
                "name": item.get("name"),
                "type": item.get("type"),
                "running": item.get("running"),
                "disabled": item.get("disabled"),
                "comment": item.get("comment"),
                "mac_address": item.get("mac_address"),
                "mtu": item.get("mtu"),
                "rx_byte": item.get("rx_byte"),
                "tx_byte": item.get("tx_byte"),
            }
            for item in interfaces[:100]
        ],
    }


async def _dhcp_leases(context: ToolContext, args: DhcpArgs) -> dict[str, Any]:
    config = await load_config(context.session)
    leases = await RouterOSClient(config).dhcp_leases()
    if args.only_active:
        leases = [item for item in leases if item.get("status") == "bound"]
    return {"leases": leases[: args.limit]}


async def _firewall(context: ToolContext, args: FirewallArgs) -> dict[str, Any]:
    config = await load_config(context.session)
    rules = await RouterOSClient(config).firewall_filter()
    if args.chain:
        chain = args.chain.strip().casefold()
        rules = [item for item in rules if str(item.get("chain", "")).casefold() == chain]
    if args.only_enabled:
        rules = [item for item in rules if not item.get("disabled")]
    return {"rules": rules[:200], "total": len(rules)}


async def _wireguard(context: ToolContext, _args: EmptyToolArgs) -> dict[str, Any]:
    config = await load_config(context.session)
    interfaces = await RouterOSClient(config).wireguard()
    return {"interfaces": interfaces[:100]}


TOOLS = [
    ModuleTool(
        name="mikrotik_status",
        title="Состояние MikroTik",
        description=(
            "Показывает имя, версию RouterOS, uptime, загрузку CPU, память и "
            "архитектуру роутера MikroTik. Используй для вопросов о состоянии "
            "роутера."
        ),
        permission="mikrotik.read",
        handler=_status,
    ),
    ModuleTool(
        name="mikrotik_interfaces",
        title="Интерфейсы MikroTik",
        description=(
            "Возвращает сетевые интерфейсы MikroTik: имя, тип, состояние, MTU "
            "и счётчики трафика. Используй для вопросов о портах и линках."
        ),
        permission="mikrotik.read",
        handler=_interfaces,
        args_model=InterfacesArgs,
    ),
    ModuleTool(
        name="mikrotik_dhcp_leases",
        title="DHCP-аренды MikroTik",
        description=(
            "Показывает DHCP-аренды роутера: IP, MAC, имя устройства, сервер "
            "и статус. Используй, когда нужно найти устройство в локальной сети."
        ),
        permission="mikrotik.read",
        handler=_dhcp_leases,
        args_model=DhcpArgs,
    ),
    ModuleTool(
        name="mikrotik_firewall",
        title="Правила firewall MikroTik",
        description=(
            "Возвращает правила /ip/firewall/filter: цепочку, действие, "
            "протокол, адреса, порты и счётчики. Только чтение."
        ),
        permission="mikrotik.read",
        handler=_firewall,
        args_model=FirewallArgs,
    ),
    ModuleTool(
        name="mikrotik_wireguard",
        title="WireGuard MikroTik",
        description=(
            "Показывает WireGuard-интерфейсы роутера: имя, порт, публичный "
            "ключ и состояние. Используй для вопросов о VPN."
        ),
        permission="mikrotik.read",
        handler=_wireguard,
    ),
]

__all__ = ["TOOLS"]
