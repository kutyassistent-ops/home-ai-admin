"""Клиент локального API AdGuard Home.

Используется REST API самого AdGuard Home. MCP-адаптер появится
отдельно; этот клиент не зависит от внешних сервисов.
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
class AdGuardConfig:
    base_url: str
    username: str
    password: str
    verify_tls: bool
    timeout: float


def validate_base_url(value: str) -> str:
    value = (value or "").strip().rstrip("/")
    if not value:
        raise AppError(
            "ADGUARD_NOT_CONFIGURED",
            "Задайте адрес AdGuard Home в настройках модуля",
            409,
        )
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AppError(
            "ADGUARD_INVALID_URL",
            "Адрес AdGuard Home должен быть http(s) URL",
            422,
        )
    return value


async def load_config(session: AsyncSession) -> AdGuardConfig:
    base_url = validate_base_url(
        await get_setting(session, "adguard", "base_url") or ""
    )
    username = (await get_setting(session, "adguard", "username") or "").strip()
    password = await get_setting(session, "adguard", "password") or ""
    verify_tls = bool(await get_setting(session, "adguard", "verify_tls") or False)
    timeout_value = await get_setting(session, "adguard", "timeout_seconds")
    try:
        timeout = float(timeout_value or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    timeout = max(1.0, min(timeout, MAX_TIMEOUT))
    return AdGuardConfig(
        base_url=base_url,
        username=username,
        password=password,
        verify_tls=verify_tls,
        timeout=timeout,
    )


class AdGuardClient:
    def __init__(self, config: AdGuardConfig) -> None:
        self.config = config

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        auth = None
        if self.config.username or self.config.password:
            auth = httpx.BasicAuth(self.config.username, self.config.password)
        try:
            async with httpx.AsyncClient(
                auth=auth,
                verify=self.config.verify_tls,
                timeout=self.config.timeout,
                follow_redirects=False,
            ) as client:
                response = await client.request(
                    method, f"{self.config.base_url}{path}", json=json
                )
        except httpx.TimeoutException as exc:
            raise AppError(
                "ADGUARD_TIMEOUT", "AdGuard Home не ответил вовремя", 504
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                "ADGUARD_UNAVAILABLE",
                f"Ошибка подключения к AdGuard Home: {exc}",
                502,
            ) from exc

        if response.status_code in (401, 403):
            raise AppError(
                "ADGUARD_AUTH", "AdGuard Home отклонил учётные данные", 502
            )
        if response.status_code >= 400:
            raise AppError(
                "ADGUARD_API_ERROR",
                f"AdGuard Home вернул HTTP {response.status_code}",
                502,
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise AppError(
                "ADGUARD_INVALID_RESPONSE", "AdGuard Home вернул не JSON", 502
            ) from exc

    async def status(self) -> dict[str, Any]:
        data = await self.request("GET", "/control/status")
        return data if isinstance(data, dict) else {}

    async def stats(self) -> dict[str, Any]:
        data = await self.request("GET", "/control/stats")
        return data if isinstance(data, dict) else {}

    async def filtering(self) -> dict[str, Any]:
        data = await self.request("GET", "/control/filtering/status")
        return data if isinstance(data, dict) else {}

    async def set_protection(self, enabled: bool) -> None:
        await self.request("POST", "/control/protection", json={"enabled": enabled})


__all__ = ["AdGuardClient", "AdGuardConfig", "load_config", "validate_base_url"]
