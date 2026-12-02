"""API управления модулями.

Включение и выключение не выполняются напрямую: создаётся запрос
подтверждения, который проходит через общий шлюз. Настройки меняет
только администратор, изменение фиксируется в аудите.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit, module_installer
from ...core import confirmations as confirmation_service
from ...core.db import get_session
from ...core.errors import AppError, conflict, forbidden
from ...core.module_loader import module_loader
from ...core.module_registry import registry
from ...core.module_settings import settings_view, update_settings
from ...core.security import AuthContext, get_auth, require_permission
from ..schemas import ModuleScaffoldRequest, ModuleSettingsRequest

router = APIRouter(prefix="/api/modules", tags=["modules"])


def _is_admin(auth: AuthContext) -> bool:
    return auth.has_permission("*") or auth.user.role == "admin"


def _public_list(auth: AuthContext) -> list[dict]:
    items = registry.public_list(include_disabled=True)
    if _is_admin(auth):
        return items
    # Ошибки загрузки могут содержать пути и внутренние детали.
    for item in items:
        if item["state"] == "error":
            item["error"] = "Модуль загрузился с ошибкой"
    return items


@router.get("")
async def list_modules(
    auth: AuthContext = Depends(get_auth),
) -> dict:
    pending = module_installer.pending_restart()
    return {
        "modules": _public_list(auth),
        "discovery_errors": registry.discovery_errors if _is_admin(auth) else [],
        "restart_required": pending is not None,
        "pending_restart": pending if _is_admin(auth) else None,
    }


@router.get("/{module_id}")
async def get_module(
    module_id: str,
    auth: AuthContext = Depends(get_auth),
) -> dict:
    module = registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
    data = module.public_dict(available=registry.is_available(module_id))
    if not _is_admin(auth) and data["state"] == "error":
        data["error"] = "Модуль загрузился с ошибкой"
    return data


@router.post("/install", status_code=202)
async def install_module(
    request: Request,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Загружает ZIP в staging и создаёт запрос подтверждения.

    Код модуля не запускается и не попадает в data/modules до одобрения.
    После одобрения модуль устанавливается, но активируется только
    после перезапуска backend.
    """
    filename = (file.filename or "module.zip").strip()
    if not filename.lower().endswith(".zip"):
        raise AppError(
            "MODULE_ARCHIVE_INVALID",
            "Ожидается файл с расширением .zip",
            422,
        )

    declared_length = request.headers.get("content-length")
    if (
        declared_length
        and declared_length.isdigit()
        and int(declared_length)
        > module_installer.MAX_ARCHIVE_BYTES + 1024 * 1024
    ):
        raise AppError(
            "MODULE_ARCHIVE_TOO_LARGE",
            "Архив слишком большой",
            413,
        )

    data = await file.read(module_installer.MAX_ARCHIVE_BYTES + 1)
    await file.close()
    if len(data) > module_installer.MAX_ARCHIVE_BYTES:
        raise AppError(
            "MODULE_ARCHIVE_TOO_LARGE",
            "Архив слишком большой",
            413,
        )

    try:
        staged = await asyncio.to_thread(
            module_installer.stage_archive, data, filename
        )
    except AppError as exc:
        await audit.record(
            session,
            module_id="core",
            action="module.install",
            result="denied",
            request=request,
            target=filename,
            access_level="danger",
            details={"filename": filename, "size": len(data)},
            error=exc.message,
        )
        await session.commit()
        raise

    try:
        confirmation = await confirmation_service.create_confirmation(
            session,
            auth=auth,
            module_id="core",
            action="module.install",
            payload={
                "staging_id": staged.token,
                "module_id": staged.module_id,
                "version": staged.version,
                "manifest_sha256": staged.manifest_sha256,
                "archive_sha256": staged.archive_sha256,
                "filename": filename,
            },
            request=request,
            title=f"Установить модуль {staged.name} v{staged.version}",
            description=(
                "Архив проверен и распакован во временный каталог. "
                "После подтверждения модуль будет установлен в data/modules "
                "и станет активен после перезапуска backend. "
                "Устанавливайте только код, которому доверяете."
            ),
        )
    except Exception:
        module_installer.discard_staged(staged.token)
        raise

    return {
        "staged": staged.public_dict(),
        "confirmation": await confirmation_service.serialize(
            session, confirmation
        ),
    }


@router.post("/scaffold", status_code=201)
async def scaffold_module(
    body: ModuleScaffoldRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Создаёт каталог нового модуля из встроенного шаблона.

    Шаблон не содержит пользовательского кода, поэтому подтверждение
    не требуется. Действие всё равно требует modules.manage и пишется
    в аудит; активируется модуль после перезапуска backend.
    """
    try:
        result = await asyncio.to_thread(
            module_installer.create_scaffold,
            module_id=body.id,
            name=body.name,
            description=body.description,
            author=body.author,
            icon=body.icon,
            username=auth.user.username,
        )
    except AppError as exc:
        await audit.record(
            session,
            module_id="core",
            action="module.scaffold",
            result="denied",
            request=request,
            target=body.id,
            access_level="danger",
            details={"module_id": body.id},
            error=exc.message,
        )
        await session.commit()
        raise

    await audit.record(
        session,
        module_id="core",
        action="module.scaffold",
        result="success",
        request=request,
        target=body.id,
        access_level="danger",
        details={"module_id": body.id, "path": result.get("path")},
    )
    await session.commit()
    return result


@router.post("/{module_id}/uninstall", status_code=202)
async def uninstall_module(
    module_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Удаляет установленный модуль через подтверждение."""
    module = registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
    if module.manifest.is_core or module.source != "installed":
        raise AppError(
            "MODULE_BUILTIN_PROTECTED",
            "Встроенный модуль нельзя удалить через интерфейс",
            409,
        )

    row = await confirmation_service.create_confirmation(
        session,
        auth=auth,
        module_id="core",
        action="module.uninstall",
        payload={"module_id": module_id},
        request=request,
        title=f"Удалить модуль {module.manifest.name}",
        description=(
            "Каталог модуля будет перемещён в data/modules/.trash, "
            "API модуля сразу закроется. Для полной выгрузки кода "
            "требуется перезапуск backend."
        ),
    )
    return await confirmation_service.serialize(session, row)


async def _create_toggle(
    *,
    module_id: str,
    enabled: bool,
    auth: AuthContext,
    request: Request,
    session: AsyncSession,
) -> dict:
    module = registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
    if module.manifest.is_core and not enabled:
        raise AppError("CORE_PROTECTED", "Ядро нельзя отключить", 409)
    if enabled and module.enabled:
        raise conflict("Модуль уже включён")
    if not enabled and not module.enabled:
        raise conflict("Модуль уже отключён")
    if enabled and module.state == "error":
        raise AppError(
            "MODULE_LOAD_ERROR",
            "Модуль загрузился с ошибкой. Исправьте её и перезапустите приложение.",
            409,
        )
    if enabled:
        missing = registry.missing_dependencies(module_id)
        if missing:
            raise AppError(
                "DEPENDENCIES_DISABLED",
                "Сначала включите зависимости: " + ", ".join(missing),
                409,
                details={"dependencies": missing},
            )

    action = "module.enable" if enabled else "module.disable"
    row = await confirmation_service.create_confirmation(
        session,
        auth=auth,
        module_id="core",
        action=action,
        payload={"module_id": module_id},
        request=request,
        title=("Включить модуль " if enabled else "Отключить модуль ") + module.manifest.name,
        description=module.manifest.description,
    )
    return await confirmation_service.serialize(session, row)


@router.post("/{module_id}/enable", status_code=202)
async def enable_module(
    module_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _create_toggle(
        module_id=module_id,
        enabled=True,
        auth=auth,
        request=request,
        session=session,
    )


@router.post("/{module_id}/disable", status_code=202)
async def disable_module(
    module_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _create_toggle(
        module_id=module_id,
        enabled=False,
        auth=auth,
        request=request,
        session=session,
    )


@router.get("/{module_id}/settings")
async def get_module_settings(
    module_id: str,
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    module = registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
    if not (
        _is_admin(auth)
        or auth.has_permission("modules.manage")
        or auth.has_permission(f"{module_id}.read")
    ):
        raise forbidden("Недостаточно прав для просмотра настроек")
    return {
        "module_id": module_id,
        "settings": await settings_view(session, module),
    }


@router.put("/{module_id}/settings")
async def put_module_settings(
    module_id: str,
    body: ModuleSettingsRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Прямое изменение настроек администратором.

    Секреты нельзя помещать в payload подтверждения (они бы попали в
    историю), поэтому настройки меняются отдельным admin-only путём.
    """
    module = registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)

    changed = await update_settings(
        session,
        module=module,
        values=body.values,
        updated_by=auth.user.id,
    )
    await audit.record(
        session,
        module_id=module_id,
        action="module.settings.update",
        result="success",
        request=request,
        target=module_id,
        details={"changed_keys": changed},
    )
    await session.commit()
    return {
        "module_id": module_id,
        "settings": await settings_view(session, module),
    }


@router.post("/{module_id}/refresh-frontend")
async def refresh_frontend(
    module_id: str,
    auth: AuthContext = Depends(require_permission("modules.manage", module_id="core")),
) -> dict:
    """Перечитывает frontend-манифест после пересборки бандла (dev)."""
    module_loader.refresh_frontend(module_id)
    module = registry.get(module_id)
    return {
        "module_id": module_id,
        "tab": module.tab if module else None,
    }


__all__ = ["router"]
