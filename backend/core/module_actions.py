"""Действия ядра, требующие подтверждения.

Управление модулями намеренно проходит через тот же шлюз, что и
опасные операции модулей: включение/выключение изменения состояния
должны быть подтверждены и записаны в аудит.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from . import backups, module_installer
from .confirmations import ActionContext, register_action
from .errors import AppError
from .models import User
from .module_loader import module_loader
from .module_registry import registry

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


async def _install_module(context: ActionContext) -> dict[str, Any]:
    payload = context.payload
    staging_id = payload.get("staging_id")
    module_id = payload.get("module_id")
    manifest_sha256 = payload.get("manifest_sha256")
    if not isinstance(staging_id, str):
        raise AppError("INVALID_PAYLOAD", "Некорректный staging_id", 422)
    if not isinstance(module_id, str) or not MODULE_ID_RE.fullmatch(module_id):
        raise AppError("INVALID_PAYLOAD", "Некорректный module_id", 422)
    if not isinstance(manifest_sha256, str) or len(manifest_sha256) != 64:
        raise AppError("INVALID_PAYLOAD", "Некорректный хеш манифеста", 422)

    approver = None
    if context.approver_id:
        approver = await context.session.get(User, context.approver_id)
    return module_installer.commit_staged(
        staging_id,
        expected_module_id=module_id,
        expected_manifest_sha256=manifest_sha256,
        username=approver.username if approver else None,
    )


async def _uninstall_module(context: ActionContext) -> dict[str, Any]:
    module_id = _target_module(context.payload)
    module = registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
    if module.source != "installed":
        raise AppError(
            "MODULE_BUILTIN_PROTECTED",
            "Встроенный модуль нельзя удалить через интерфейс",
            409,
        )

    # Сразу закрываем API модуля, не дожидаясь рестарта. Код остаётся
    # загруженным, но gate-зависимость уже отвечает 404.
    if module.enabled:
        await module_loader.set_enabled(module_id, False)

    approver = None
    if context.approver_id:
        approver = await context.session.get(User, context.approver_id)
    return module_installer.uninstall(
        module_id,
        username=approver.username if approver else None,
    )


async def _restore_backup(context: ActionContext) -> dict[str, Any]:
    name = context.payload.get("name")
    expected_sha = context.payload.get("sha256")
    if not isinstance(name, str):
        raise AppError("INVALID_PAYLOAD", "Некорректное имя копии", 422)
    if not isinstance(expected_sha, str):
        raise AppError("INVALID_PAYLOAD", "Некорректная контрольная сумма", 422)

    approver = None
    if context.approver_id:
        approver = await context.session.get(User, context.approver_id)
    marker = await backups.stage_restore(
        name,
        expected_sha256=expected_sha,
        user_id=context.approver_id,
        username=approver.username if approver else None,
    )
    return {
        "backup": marker.get("backup"),
        "scheduled": True,
        "restart_required": True,
        "sha256": marker.get("sha256"),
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
    register_action(
        module_id="core",
        action="module.install",
        permission="modules.manage",
        handler=_install_module,
        title="Установить модуль из архива",
        description=(
            "Архив будет распакован в data/modules. Код модуля — "
            "доверенный: он запустится после перезапуска backend."
        ),
        access_level="danger",
    )
    register_action(
        module_id="core",
        action="module.uninstall",
        permission="modules.manage",
        handler=_uninstall_module,
        title="Удалить установленный модуль",
        description=(
            "Каталог модуля будет перемещён в data/modules/.trash. "
            "Для полной выгрузки кода требуется перезапуск backend."
        ),
        access_level="danger",
    )
    register_action(
        module_id="core",
        action="backup.restore",
        permission="backups.manage",
        handler=_restore_backup,
        title="Восстановить базу из копии",
        description=(
            "Копия будет применена при следующем запуске backend. "
            "Перед заменой создаётся страховочная копия текущей базы."
        ),
        access_level="danger",
    )
    _registered = True
    logger.debug("Действия ядра зарегистрированы")


__all__ = ["register_core_actions"]
