"""Клиент локального API AdGuard Home.

Используется REST API самого AdGuard Home. MCP-адаптер появится
отдельно; этот клиент не зависит от внешних сервисов.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import AppError
from backend.core.module_settings import get_setting

DEFAULT_TIMEOUT = 10
MAX_TIMEOUT = 60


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


def normalize_query_log(data: Any, *, limit: int = 50) -> list[dict[str, Any]]:
    """Return a small, stable view of AdGuard Home query log records.

    Supports both the older array response and the current {data: [...]} shape.
    DNS answers and other verbose fields are intentionally omitted.
    """
    rows = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []

    blocked_reasons = {
        "FilteredBlackList",
        "FilteredSafeBrowsing",
        "FilteredParental",
        "FilteredBlockedService",
        "FilteredInvalid",
    }
    result: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        question = item.get("question")
        question = question if isinstance(question, dict) else {}
        domain = question.get("host")
        reason = item.get("reason")
        if not domain:
            continue
        try:
            duration_ms = float(item.get("elapsedMs"))
        except (TypeError, ValueError, OverflowError):
            duration_ms = None
        if duration_ms is not None and (not math.isfinite(duration_ms) or duration_ms < 0):
            duration_ms = None
        result.append(
            {
                "domain": str(domain),
                "query_type": str(question.get("type") or ""),
                "client": str(item.get("client") or ""),
                "status": str(item.get("status") or ""),
                "reason": str(reason or ""),
                "blocked": reason in blocked_reasons,
                "rule": str(item.get("rule") or ""),
                "time": str(item.get("time") or ""),
                "duration_ms": duration_ms,
            }
        )
        if len(result) >= max(1, min(limit, 100)):
            break
    return result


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
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise AppError(
            "ADGUARD_INVALID_URL",
            "Адрес AdGuard Home должен быть http(s) URL",
            422,
        ) from exc
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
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
        params: dict[str, Any] | None = None,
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
                    method,
                    f"{self.config.base_url}{path}",
                    json=json,
                    params=params,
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

    async def query_log(
        self, *, limit: int = 50, search: str | None = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 100))}
        normalized_search = (search or "").strip()[:253]
        if normalized_search:
            params["search"] = normalized_search
        data = await self.request("GET", "/control/querylog", params=params)
        return normalize_query_log(data, limit=params["limit"])

    async def set_protection(self, enabled: bool) -> None:
        await self.request("POST", "/control/protection", json={"enabled": enabled})


__all__ = [
    "AdGuardClient",
    "AdGuardConfig",
    "load_config",
    "normalize_query_log",
    "validate_base_url",
]
