"""Инструменты мониторинга доступности для чата.

Только чтение: сводка по целям и история проверок. Создание, изменение
и удаление целей остаются в API модуля и выполняются через подтверждение.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.core.diagnostics import redact_secrets
from backend.core.errors import AppError
from backend.core.module_tools import ModuleTool, ToolContext

from . import store


class StatusArgs(BaseModel):
    """Фильтр сводки по целям."""

    model_config = ConfigDict(extra="forbid")

    only_problems: bool = Field(
        default=False,
        description="Показать только цели со статусом down, paused или unknown.",
    )


class HistoryArgs(BaseModel):
    """Параметры истории одной цели."""

    model_config = ConfigDict(extra="forbid")

    target: str = Field(
        min_length=1,
        max_length=200,
        description="Название или id цели мониторинга.",
    )
    limit: int = Field(default=10, ge=1, le=50)


async def _find_target(session: Any, value: str) -> dict[str, Any]:
    """Ищет цель по id, точному имени, затем по подстроке имени."""
    needle = value.strip()
    targets = await store.list_targets(session)
    for target in targets:
        if str(target["id"]) == needle:
            return target

    lowered = needle.casefold()
    exact = [item for item in targets if str(item["name"]).casefold() == lowered]
    if len(exact) == 1:
        return exact[0]

    partial = [item for item in targets if lowered in str(item["name"]).casefold()]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        raise AppError("UPTIME_TARGET_NOT_FOUND", "Цель мониторинга не найдена", 404)
    raise AppError(
        "UPTIME_TARGET_AMBIGUOUS",
        "Найдено несколько целей, уточните название",
        409,
    )


async def _status(context: ToolContext, args: StatusArgs) -> dict[str, Any]:
    counts = await store.info_counts(context.session)
    targets = await store.list_targets(context.session)
    if args.only_problems:
        targets = [
            item
            for item in targets
            if item.get("effective_status")
            in ("down", "warning", "paused", "unknown")
        ]
    return {
        "counts": counts,
        "targets": [
            {
                "id": item["id"],
                "name": item["name"],
                "kind": item["kind"],
                "target": redact_secrets(item["target"]),
                "enabled": item["enabled"],
                "status": item["effective_status"],
                "latency_ms": item["last_latency_ms"],
                "uptime_percent_24h": item["uptime_percent"],
                "last_checked_at": item["last_checked_at"],
                "last_error": redact_secrets(item["last_error"]),
                "last_warning": redact_secrets(item["last_warning"]),
                "last_tls_expires_at": item["last_tls_expires_at"],
                "last_tls_days_remaining": item["last_tls_days_remaining"],
            }
            for item in targets[:100]
        ],
    }


async def _history(context: ToolContext, args: HistoryArgs) -> dict[str, Any]:
    target = await _find_target(context.session, args.target)
    checks = await store.recent_checks(context.session, target["id"], limit=args.limit)
    return {
        "target": {
            "id": target["id"],
            "name": target["name"],
            "kind": target["kind"],
            "target": redact_secrets(target["target"]),
            "status": target["effective_status"],
            "uptime_percent_24h": target["uptime_percent"],
        },
        "checks": [
            {
                **item,
                "error": redact_secrets(item.get("error")),
                "warning": redact_secrets(item.get("warning")),
            }
            for item in checks
        ],
    }


TOOLS = [
    ModuleTool(
        name="uptime_status",
        title="Состояние мониторинга",
        description=(
            "Показывает сводку по целям мониторинга: сколько целей включено, "
            "сколько доступно, какие сейчас недоступны, их задержку и "
            "доступность за 24 часа. Используй для вопросов о состоянии "
            "серверов и сервисов. Для вопроса о причине недоступности сначала "
            "получи эту сводку, затем запроси историю конкретной цели."
        ),
        permission="uptime.read",
        handler=_status,
        args_model=StatusArgs,
    ),
    ModuleTool(
        name="uptime_target_history",
        title="История проверок цели",
        description=(
            "Возвращает последние проверки выбранной цели мониторинга по "
            "названию или id: статус, задержку, HTTP-код и ошибку. Используй, "
            "когда нужно понять, почему цель недоступна; сопоставь имя или "
            "адрес с инвентарём servers, если инструмент hosts_list доступен."
        ),
        permission="uptime.read",
        handler=_history,
        args_model=HistoryArgs,
    ),
]

__all__ = ["TOOLS"]
