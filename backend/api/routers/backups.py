"""API резервных копий SQLite.

Создание, скачивание и импорт выполняются администратором напрямую и
попадают в аудит. Восстановление — опасное действие: создаётся
подтверждение, а применение происходит при следующем запуске backend.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit, backups
from ...core import confirmations as confirmation_service
from ...core.db import get_session
from ...core.errors import AppError
from ...core.runtime_settings import get_int
from ...core.security import AuthContext, require_permission

router = APIRouter(prefix="/api/backups", tags=["backups"])


@router.get("")
async def list_backups(
    auth: AuthContext = Depends(require_permission("backups.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    items = await backups.list_backups()
    return {
        "items": items,
        "restore_pending": await backups.pending_restore(),
        "max_import_bytes": backups.MAX_IMPORT_BYTES,
        "retention": await get_int(session, "backups.retention"),
    }


@router.post("", status_code=201)
async def create_backup(
    request: Request,
    auth: AuthContext = Depends(require_permission("backups.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    info = await backups.create_backup(reason="manual", prefix="app")
    retention = await get_int(session, "backups.retention")
    pruned = await backups.prune_backups(retention)
    await audit.record(
        session,
        module_id="core",
        action="backup.create",
        result="success",
        request=request,
        target=str(info.get("name")),
        details={
            "name": info.get("name"),
            "size": info.get("size"),
            "sha256": info.get("sha256"),
            "pruned": pruned,
        },
    )
    await session.commit()
    return {"backup": info, "pruned": pruned}


@router.post("/import", status_code=201)
async def import_backup(
    request: Request,
    filename: str | None = Query(default=None, max_length=255),
    auth: AuthContext = Depends(require_permission("backups.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared = int(content_length)
        except ValueError:
            declared = 0
        if declared > backups.MAX_IMPORT_BYTES:
            raise AppError("BACKUP_TOO_LARGE", "Файл копии слишком большой", 413)

    data = await request.body()
    if not data:
        raise AppError("EMPTY_BACKUP", "Файл копии пуст", 422)
    if len(data) > backups.MAX_IMPORT_BYTES:
        raise AppError("BACKUP_TOO_LARGE", "Файл копии слишком большой", 413)

    info = await backups.import_backup(data, original_name=filename)
    await audit.record(
        session,
        module_id="core",
        action="backup.import",
        result="success",
        request=request,
        target=str(info.get("name")),
        details={
            "name": info.get("name"),
            "original_name": filename,
            "size": info.get("size"),
            "sha256": info.get("sha256"),
        },
    )
    await session.commit()
    return {"backup": info}


@router.get("/{name}/download")
async def download_backup(
    name: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("backups.manage")),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    path, info = await asyncio.to_thread(backups.get_backup, name, verify=True)
    await audit.record(
        session,
        module_id="core",
        action="backup.download",
        result="success",
        request=request,
        target=str(info.get("name")),
        details={"name": info.get("name"), "size": info.get("size")},
    )
    await session.commit()
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=str(info.get("name") or path.name),
    )


@router.post("/{name}/restore", status_code=202)
async def restore_backup(
    name: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("backups.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    pending = await backups.pending_restore()
    if pending:
        raise AppError(
            "RESTORE_PENDING",
            "Восстановление уже запланировано. Перезапустите backend.",
            409,
        )
    _, info = await asyncio.to_thread(backups.get_backup, name, verify=True)
    row = await confirmation_service.create_confirmation(
        session,
        auth=auth,
        module_id="core",
        action="backup.restore",
        payload={"name": name, "sha256": info.get("sha256")},
        request=request,
        title=f"Восстановить базу из копии {name}",
        description=(
            "Текущая база будет заменена выбранной копией при следующем "
            "запуске backend. Перед заменой автоматически создаётся "
            "страховочная копия. Текущие сессии и последние записи аудита "
            "могут быть потеряны."
        ),
    )
    return await confirmation_service.serialize(session, row)


@router.delete("/{name}")
async def delete_backup(
    name: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("backups.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    info = await backups.delete_backup(name)
    await audit.record(
        session,
        module_id="core",
        action="backup.delete",
        result="success",
        request=request,
        target=str(info.get("name")),
        details={"name": info.get("name")},
    )
    await session.commit()
    return {"ok": True}


__all__ = ["router"]
