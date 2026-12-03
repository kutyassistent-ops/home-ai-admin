"""API модуля задач.

Папки и задачи меняются напрямую: это локальные данные, а не сетевое
или опасное действие. Каждое изменение фиксируется в аудите. Сроки
проверяются повторно при слиянии PATCH-изменений, чтобы частичное
обновление не создало противоречивую задачу.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import audit
from backend.core.db import get_session
from backend.core.errors import AppError, conflict, validation_error
from backend.core.security import AuthContext, require_permission

from . import store
from .schemas import FolderCreate, FolderUpdate, TaskCreate, TaskMove, TaskUpdate

router = APIRouter()

MODULE_ID = "tasks"


def _folder_or_404(folder: dict[str, Any] | None) -> dict[str, Any]:
    if folder is None:
        raise AppError("TASKS_FOLDER_NOT_FOUND", "Папка задач не найдена", 404)
    return folder


def _task_or_404(task: dict[str, Any] | None) -> dict[str, Any]:
    if task is None:
        raise AppError("TASKS_TASK_NOT_FOUND", "Задача не найдена", 404)
    return task


def _merged_task(
    existing: dict[str, Any], changes: dict[str, Any]
) -> TaskCreate:
    merged = {field: existing.get(field) for field in store.TASK_FIELDS}
    merged.update(changes)
    try:
        return TaskCreate.model_validate(merged)
    except ValidationError as exc:
        details = [error["msg"] for error in exc.errors()]
        raise validation_error(
            "Параметры задачи не согласованы", {"errors": details}
        ) from exc


async def _record(
    session: AsyncSession,
    request: Request,
    *,
    action: str,
    target: str,
    details: dict[str, Any],
    access_level: str = "confirm",
) -> None:
    await audit.record(
        session,
        module_id=MODULE_ID,
        action=action,
        result="success",
        request=request,
        target=target,
        access_level=access_level,
        details=details,
    )


@router.get("/info")
async def tasks_info(
    auth: AuthContext = Depends(
        require_permission("tasks.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {
        "module": MODULE_ID,
        **await store.info_counts(session),
        "can_create": auth.has_permission("tasks.create"),
        "can_update": auth.has_permission("tasks.update"),
        "can_delete": auth.has_permission("tasks.delete"),
    }


@router.get("/folders")
async def list_folders(
    auth: AuthContext = Depends(
        require_permission("tasks.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {"folders": await store.list_folders(session)}


@router.post("/folders", status_code=201)
async def create_folder(
    body: FolderCreate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.create", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if await store.folder_name_exists(session, body.name):
        raise conflict("Папка с таким названием уже существует")
    folder = await store.create_folder(
        session, body, created_by=auth.user.id
    )
    await _record(
        session,
        request,
        action="tasks.folder.create",
        target=folder["id"],
        details={"folder_id": folder["id"], "name": folder["name"]},
    )
    await session.commit()
    return {"folder": folder}


@router.patch("/folders/{folder_id}")
async def update_folder(
    folder_id: str,
    body: FolderUpdate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.update", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    _folder_or_404(await store.get_folder(session, folder_id))
    name = changes.get("name")
    if (
        isinstance(name, str)
        and await store.folder_name_exists(
            session, name, exclude_id=folder_id
        )
    ):
        raise conflict("Папка с таким названием уже существует")

    folder = await store.update_folder(session, folder_id, changes)
    folder = _folder_or_404(folder)
    await _record(
        session,
        request,
        action="tasks.folder.update",
        target=folder_id,
        details={
            "folder_id": folder_id,
            "name": folder["name"],
            "fields": sorted(changes),
        },
    )
    await session.commit()
    return {"folder": folder}


@router.delete("/folders/{folder_id}")
async def delete_folder(
    folder_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.delete", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    folder = _folder_or_404(await store.get_folder(session, folder_id))
    tasks_deleted = await store.delete_folder(session, folder_id)
    await _record(
        session,
        request,
        action="tasks.folder.delete",
        target=folder_id,
        details={
            "folder_id": folder_id,
            "name": folder["name"],
            "tasks_deleted": tasks_deleted,
        },
        access_level="danger",
    )
    await session.commit()
    return {
        "deleted": True,
        "folder_id": folder_id,
        "tasks_deleted": tasks_deleted,
    }


@router.get("/folders/{folder_id}/tasks")
async def list_folder_tasks(
    folder_id: str,
    auth: AuthContext = Depends(
        require_permission("tasks.read", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    folder = _folder_or_404(await store.get_folder(session, folder_id))
    return {
        "folder": folder,
        "tasks": await store.list_tasks(session, folder_id),
    }


@router.post("/tasks", status_code=201)
async def create_task(
    body: TaskCreate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.create", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    _folder_or_404(await store.get_folder(session, body.folder_id))
    task = await store.create_task(
        session, body, created_by=auth.user.id
    )
    await _record(
        session,
        request,
        action="tasks.task.create",
        target=task["id"],
        details={
            "task_id": task["id"],
            "folder_id": task["folder_id"],
            "title": task["title"],
            "status": task["status"],
        },
    )
    await session.commit()
    return {"task": task}


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: str,
    body: TaskUpdate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.update", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    existing = _task_or_404(await store.get_task(session, task_id))
    target_folder = str(changes.get("folder_id") or existing["folder_id"])
    _folder_or_404(await store.get_folder(session, target_folder))

    data = _merged_task(existing, changes)
    task = await store.update_task(session, task_id, data)
    task = _task_or_404(task)
    await _record(
        session,
        request,
        action="tasks.task.update",
        target=task_id,
        details={
            "task_id": task_id,
            "folder_id": task["folder_id"],
            "title": task["title"],
            "status": task["status"],
            "fields": sorted(changes),
        },
    )
    await session.commit()
    return {"task": task}


@router.post("/tasks/{task_id}/move")
async def move_task(
    task_id: str,
    body: TaskMove,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.update", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    _task_or_404(await store.get_task(session, task_id))
    task = await store.move_task(
        session, task_id, body.status, body.position
    )
    task = _task_or_404(task)
    await _record(
        session,
        request,
        action="tasks.task.move",
        target=task_id,
        details={
            "task_id": task_id,
            "title": task["title"],
            "status": task["status"],
            "position": task["position"],
        },
    )
    await session.commit()
    return {"task": task}


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("tasks.delete", module_id=MODULE_ID)
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    title = await store.delete_task(session, task_id)
    if title is None:
        raise AppError("TASKS_TASK_NOT_FOUND", "Задача не найдена", 404)
    await _record(
        session,
        request,
        action="tasks.task.delete",
        target=task_id,
        details={"task_id": task_id, "title": title},
        access_level="danger",
    )
    await session.commit()
    return {"deleted": True, "task_id": task_id}


__all__ = ["router"]
