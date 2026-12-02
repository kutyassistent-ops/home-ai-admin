"""Проверка живости приложения."""

from __future__ import annotations

import time

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import desc, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.db import get_session
from ...core.diagnostics import recent_diagnostic_errors, redact_secrets
from ...core.models import AuditLog
from ...core.module_registry import registry
from ...core.runtime_settings import get_str as get_runtime_str
from ...core.security import AuthContext, require_permission

router = APIRouter(prefix="/api/health", tags=["health"])
_started_at = time.monotonic()


@router.get("")
async def health(session: AsyncSession = Depends(get_session)) -> dict:
    try:
        await session.execute(text("SELECT 1"))
        database = "ok"
    except Exception:
        database = "error"

    modules = registry.all()
    return {
        "status": "ok" if database == "ok" else "degraded",
        "version": settings.app_version,
        "database": database,
        "uptime_seconds": int(time.monotonic() - _started_at),
        "modules": {
            "total": len(modules),
            "enabled": sum(1 for item in modules if item.enabled),
            "errors": sum(1 for item in modules if item.state == "error"),
        },
    }


@router.get("/diagnostics")
async def diagnostics(
    session: AsyncSession = Depends(get_session),
    _auth: AuthContext = Depends(
        require_permission("settings.manage", module_id="core")
    ),
) -> dict:
    """Подробная диагностика для администратора без возврата настроек/секретов."""
    try:
        await session.execute(text("SELECT 1"))
        sqlite = {"status": "ok", "detail": "Соединение с SQLite работает."}
    except Exception:
        sqlite = {
            "status": "error",
            "detail": "Не удалось выполнить запрос к SQLite.",
        }
        await session.rollback()

    try:
        ollama_url = await get_runtime_str(session, "ollama.base_url")
    except Exception:
        ollama_url = settings.ollama_base_url
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(2.5, connect=1.0), follow_redirects=False
        ) as client:
            response = await client.get(f"{ollama_url.rstrip('/')}/api/version")
        ollama = (
            {"status": "ok", "detail": "Ollama отвечает."}
            if response.is_success
            else {
                "status": "error",
                "detail": f"Ollama вернула HTTP {response.status_code}.",
            }
        )
    except Exception:
        ollama = {
            "status": "error",
            "detail": "Не удалось подключиться к Ollama по заданному адресу.",
        }

    modules = registry.all()
    module_items = [
        {
            "id": item.id,
            "name": item.manifest.name,
            "enabled": item.enabled,
            "state": item.state,
            "available": registry.is_available(item.id),
            "error": redact_secrets(item.error) if item.error else None,
        }
        for item in modules
    ]
    discovery_errors = [
        {
            "id": item.get("id", "unknown"),
            "error": redact_secrets(item.get("error", "")),
        }
        for item in registry.discovery_errors[-20:]
    ]
    module_errors = sum(
        1 for item in modules if item.enabled and item.state == "error"
    ) + len(discovery_errors)
    module_status = "error" if module_errors else "ok"

    recent_errors = recent_diagnostic_errors(12)
    if sqlite["status"] == "ok":
        try:
            rows = (
                await session.execute(
                    select(AuditLog)
                    .where(AuditLog.result == "error")
                    .order_by(desc(AuditLog.created_at))
                    .limit(12)
                )
            ).scalars()
            recent_errors.extend(
                {
                    "occurred_at": row.created_at.isoformat(),
                    "source": f"audit:{row.module_id or 'core'}/{row.action}",
                    "message": redact_secrets(row.error or "Операция завершилась ошибкой."),
                }
                for row in rows
            )
        except Exception:
            await session.rollback()

    recent_errors.sort(key=lambda item: item.get("occurred_at", ""), reverse=True)
    unique_errors: list[dict[str, str]] = []
    seen_errors: set[tuple[str, str, str]] = set()
    for item in recent_errors:
        key = (
            item.get("occurred_at", ""),
            item.get("source", ""),
            item.get("message", ""),
        )
        if key in seen_errors:
            continue
        seen_errors.add(key)
        unique_errors.append(item)
        if len(unique_errors) == 20:
            break

    recommendations: list[str] = []
    if sqlite["status"] != "ok":
        recommendations.append(
            "Проверьте доступ к файлу SQLite и свободное место на диске."
        )
    if ollama["status"] != "ok":
        recommendations.append(
            "Проверьте, что Ollama запущена и адрес задан в настройках приложения."
        )
    if module_errors:
        recommendations.append(
            "Откройте раздел «Модули» и проверьте состояние и зависимости модулей."
        )
    if not recommendations:
        recommendations.append("Критических проблем не обнаружено.")

    status = (
        "ok"
        if sqlite["status"] == "ok"
        and ollama["status"] == "ok"
        and module_status == "ok"
        else "degraded"
    )
    return {
        "status": status,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": {
            "sqlite": sqlite,
            "ollama": ollama,
            "modules": {
                "status": module_status,
                "total": len(modules),
                "enabled": sum(1 for item in modules if item.enabled),
                "errors": module_errors,
                "items": module_items,
                "discovery_errors": discovery_errors,
            },
        },
        "recent_errors": unique_errors,
        "recommendations": recommendations,
    }


__all__ = ["router"]
