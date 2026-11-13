"""Действия ядра, требующие подтверждения.

Управление модулями намеренно проходит через тот же шлюз, что и
опасные операции модулей: включение/выключение изменения состояния
должны быть подтверждены и записаны в аудит.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .confirmations import ActionContext, register_action
from .errors import AppError
from .module_loader import module_loader

logger = logging.getLogger(__name__)

MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")
_registered = False


def _target_module(payload: dict[str, Any]) -> str:
    module_id = payload.get("module_id")
    if not isinstance(module_id, str) or not MODULE_ID_RE.fullmatch(module_id):
        raise AppError("INVALID_PAYLOAD", "Некорректный module_id", 422)
    return module_id


async def _enable(context: ActionContext) -> dict[str, Any]:
    module_id = _target_module(context.payload)
    module = await module_loader.set_enabled(module_id, True)
    return {
        "module_id": module.id,
        "enabled": module.enabled,
        "state": module.state,
    }


async def _disable(context: ActionContext) -> dict[str, Any]:
    module_id = _target_module(context.payload)
    if module_id == "core":
        raise AppError("CORE_PROTECTED", "Ядро нельзя отключить", 409)
    module = await module_loader.set_enabled(module_id, False)
    return {
        "module_id": module.id,
        "enabled": module.enabled,
        "state": module.state,
    }


def register_core_actions() -> None:
    global _registered
    if _registered:
        return
    register_action(
        module_id="core",
        action="module.enable",
        permission="modules.manage",
        handler=_enable,
        title="Включить модуль",
        description="Модуль станет доступен в интерфейсе и API.",
        access_level="confirm",
    )
    register_action(
        module_id="core",
        action="module.disable",
        permission="modules.manage",
        handler=_disable,
        title="Отключить модуль",
        description="Маршруты модуля начнут отвечать 404, вкладка исчезнет.",
        access_level="danger",
    )
    _registered = True
    logger.debug("Действия ядра зарегистрированы")


__all__ = ["register_core_actions"]
