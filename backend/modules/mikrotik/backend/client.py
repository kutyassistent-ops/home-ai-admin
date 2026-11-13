"""Минимальный клиент RouterOS 7 REST.

Клиент не логирует URL с учётными данными и не возвращает сырые ответы
маршрутизатора наружу без нормализации.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import AppError
from backend.core.module_settings import get_setting

DEFAULT_TIMEOUT = 10
MAX_TIMEOUT = 60


@dataclass(frozen=True)
class RouterConfig:
    base_url: str
    username: str
    password: str
    verify_tls: bool
    timeout: float


def validate_base_url(value: str) -> str:
    value = (value or "").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AppError(
            "MIKROTIK_INVALID_URL",
            "Адрес RouterOS должен быть http(s) URL, например https://192.168.88.1",
            422,
        )
    return value


async def load_config(session: AsyncSession) -> RouterConfig:
    base_url = validate_base_url(await get_setting(session, "mikrotik", "base_url") or "")
    username = (await get_setting(session, "mikrotik", "username") or "").strip()
    password = await get_setting(session, "mikrotik", "password")
    verify_tls = bool(await get_setting(session, "mikrotik", "verify_tls") or False)
    timeout_value = await get_setting(session, "mikrotik", "timeout_seconds")
    try:
        timeout = float(timeout_value or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    timeout = max(1.0, min(timeout, MAX_TIMEOUT))

    if not username or not password:
        raise AppError(
            "MIKROTIK_NOT_CONFIGURED",
            "Задайте пользователя и пароль RouterOS в настройках модуля",
            409,
        )
    return RouterConfig(
        base_url=base_url,
        username=username,
        password=password,
        verify_tls=verify_tls,
        timeout=timeout,
    )


class RouterOSClient:
    def __init__(self, config: RouterConfig) -> None:
        self.config = config

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.config.base_url}{path}"
        try:
            async with httpx.AsyncClient(
                auth=httpx.BasicAuth(self.config.username, self.config.password),
                verify=self.config.verify_tls,
                timeout=self.config.timeout,
                follow_redirects=False,
            ) as client:
                response = await client.request(method, url, json=json)
        except httpx.TimeoutException as exc:
            raise AppError(
                "MIKROTIK_TIMEOUT", "RouterOS не ответил вовремя", 504
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                "MIKROTIK_UNAVAILABLE", f"Ошибка подключения к RouterOS: {exc}", 502
            ) from exc

        if response.status_code in (401, 403):
            raise AppError(
                "MIKROTIK_AUTH", "RouterOS отклонил учётные данные", 502
            )
        if response.status_code >= 400:
            raise AppError(
                "MIKROTIK_API_ERROR",
                f"RouterOS вернул HTTP {response.status_code}",
                502,
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise AppError(
                "MIKROTIK_INVALID_RESPONSE", "RouterOS вернул не JSON", 502
            ) from exc

    async def system_resource(self) -> dict[str, Any]:
        data = await self.request("GET", "/rest/system/resource")
        return data if isinstance(data, dict) else {}

    async def identity(self) -> dict[str, Any]:
        data = await self.request("GET", "/rest/system/identity")
        return data if isinstance(data, dict) else {}

    async def interfaces(self) -> list[dict[str, Any]]:
        data = await self.request("GET", "/rest/interface")
        if not isinstance(data, list):
            return []
        return [_interface_view(item) for item in data if isinstance(item, dict)]

    async def reboot(self) -> None:
        await self.request("POST", "/rest/system/reboot")


def _interface_view(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": item.get("name"),
        "type": item.get("type"),
        "running": item.get("running") == "true" or item.get("running") is True,
        "disabled": item.get("disabled") == "true" or item.get("disabled") is True,
        "comment": item.get("comment") or "",
        "mac_address": item.get("mac-address"),
        "mtu": item.get("mtu"),
        "rx_byte": item.get("rx-byte"),
        "tx_byte": item.get("tx-byte"),
    }


__all__ = ["RouterConfig", "RouterOSClient", "load_config", "validate_base_url"]
