"""Доступ к таблицам модуля tasks.

Модели описаны SQL-миграцией, поэтому используется SQLAlchemy Core
через text(). Позиции задач пересчитываются внутри колонки: канбан
не должен зависеть от глобального порядка всех задач папки.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.models import utcnow

from .schemas import FolderCreate, TaskCreate

FOLDER_FIELDS = ("name", "name_key", "description", "color", "position")
TASK_FIELDS = (
    "folder_id",
    "title",
    "description",
    "status",
    "priority",
    "scheduled_at",
    "due_at",
)

_FOLDER_SELECT = """
SELECT f.id,
       f.name,
       f.description,
       f.color,
       f.position,
       COUNT(t.id) AS task_count,
       COALESCE(SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END), 0)
           AS done_count,
       COALESCE(
           SUM(
               CASE
                   WHEN t.status <> 'done'
                        AND t.due_at IS NOT NULL
                        AND t.due_at < :now
                   THEN 1 ELSE 0
               END
           ),
           0
       ) AS overdue_count,
       f.created_at,
       f.updated_at
FROM task_folders AS f
LEFT JOIN tasks AS t ON t.folder_id = f.id
"""

_FOLDER_GROUP = """
GROUP BY f.id, f.name, f.description, f.color, f.position,
         f.created_at, f.updated_at
"""

_TASK_SELECT = """
SELECT t.id,
       t.folder_id,
       f.name AS folder_name,
       t.title,
       t.description,
       t.status,
       t.priority,
       t.position,
       t.scheduled_at,
       t.due_at,
       t.completed_at,
       t.created_at,
       t.updated_at
FROM tasks AS t
JOIN task_folders AS f ON f.id = t.folder_id
"""


def utc_iso(moment: datetime | None = None) -> str:
    value = moment or utcnow()
    return value.astimezone(UTC).isoformat(timespec="milliseconds")


def _optional_utc_iso(moment: datetime | None) -> str | None:
    return utc_iso(moment) if moment is not None else None


def _folder_view(row: Any) -> dict[str, Any]:
    data = dict(row)
    for key in ("task_count", "done_count", "overdue_count", "position"):
        data[key] = int(data.get(key) or 0)
    return data


def _task_view(row: Any, now: str | None = None) -> dict[str, Any]:
    data = dict(row)
    current = now or utc_iso()
    due_at = data.get("due_at")
    data["is_overdue"] = bool(
        due_at and data.get("status") != "done" and due_at < current
    )
    return data


async def folder_name_exists(
    session: AsyncSession,
    name: str,
    *,
    exclude_id: str | None = None,
) -> bool:
    sql = "SELECT 1 FROM task_folders WHERE name_key = :name_key"
    params: dict[str, Any] = {"name_key": name.casefold()}
    if exclude_id is not None:
        sql += " AND id <> :exclude_id"
        params["exclude_id"] = exclude_id
    row = (await session.execute(text(sql), params)).first()
    return row is not None


async def list_folders(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                _FOLDER_SELECT
                + _FOLDER_GROUP
                + " ORDER BY f.position ASC, f.name COLLATE NOCASE ASC"
            ),
            {"now": utc_iso()},
        )
    ).mappings().all()
    return [_folder_view(row) for row in rows]


async def get_folder(
    session: AsyncSession, folder_id: str
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                _FOLDER_SELECT
                + " WHERE f.id = :folder_id "
                + _FOLDER_GROUP
            ),
            {"folder_id": folder_id, "now": utc_iso()},
        )
    ).mappings().first()
    return _folder_view(row) if row is not None else None


async def _next_folder_position(session: AsyncSession) -> int:
    row = (
        await session.execute(
            text("SELECT COALESCE(MAX(position), -1) + 1 FROM task_folders")
        )
    ).scalar_one()
    return int(row)


async def create_folder(
    session: AsyncSession,
    data: FolderCreate,
    *,
    created_by: str | None,
) -> dict[str, Any]:
    folder_id = str(uuid4())
    now = utc_iso()
    await session.execute(
        text(
            """
            INSERT INTO task_folders
                (id, name, name_key, description, color, position,
                 created_by, created_at, updated_at)
            VALUES
                (:id, :name, :name_key, :description, :color, :position,
                 :created_by, :created_at, :updated_at)
            """
        ),
        {
            "id": folder_id,
            "name": data.name,
            "name_key": data.name.casefold(),
            "description": data.description,
            "color": data.color,
            "position": await _next_folder_position(session),
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
        },
    )
    folder = await get_folder(session, folder_id)
    assert folder is not None
    return folder


async def update_folder(
    session: AsyncSession,
    folder_id: str,
    changes: dict[str, Any],
) -> dict[str, Any] | None:
    if not changes:
        return await get_folder(session, folder_id)

    if "name" in changes:
        changes["name_key"] = str(changes["name"]).casefold()

    assignments: list[str] = []
    params: dict[str, Any] = {"folder_id": folder_id, "updated_at": utc_iso()}
    for field, value in changes.items():
        if field not in FOLDER_FIELDS:
            continue
        assignments.append(f"{field} = :{field}")
        params[field] = value
    if not assignments:
        return await get_folder(session, folder_id)

    assignments.append("updated_at = :updated_at")
    result = await session.execute(
        text(
            f"UPDATE task_folders SET {', '.join(assignments)} "
            "WHERE id = :folder_id"
        ),
        params,
    )
    if result.rowcount == 0:
        return None
    return await get_folder(session, folder_id)


async def delete_folder(session: AsyncSession, folder_id: str) -> int | None:
    folder = await get_folder(session, folder_id)
    if folder is None:
        return None
    tasks_count = int(folder["task_count"])
    # Удаляем задачи явно: не полагаемся на включённость PRAGMA foreign_keys.
    await session.execute(
        text("DELETE FROM tasks WHERE folder_id = :folder_id"),
        {"folder_id": folder_id},
    )
    await session.execute(
        text("DELETE FROM task_folders WHERE id = :folder_id"),
        {"folder_id": folder_id},
    )
    return tasks_count


async def list_tasks(
    session: AsyncSession, folder_id: str
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                _TASK_SELECT
                + " WHERE t.folder_id = :folder_id "
                + " ORDER BY t.status ASC, t.position ASC, t.created_at ASC"
            ),
            {"folder_id": folder_id},
        )
    ).mappings().all()
    now = utc_iso()
    return [_task_view(row, now) for row in rows]


async def get_task(
    session: AsyncSession, task_id: str
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(_TASK_SELECT + " WHERE t.id = :task_id"),
            {"task_id": task_id},
        )
    ).mappings().first()
    return _task_view(row) if row is not None else None


async def _next_task_position(
    session: AsyncSession, folder_id: str, status: str
) -> int:
    row = (
        await session.execute(
            text(
                """
                SELECT COALESCE(MAX(position), -1) + 1
                FROM tasks
                WHERE folder_id = :folder_id AND status = :status
                """
            ),
            {"folder_id": folder_id, "status": status},
        )
    ).scalar_one()
    return int(row)


async def _column_ids(
    session: AsyncSession,
    folder_id: str,
    status: str,
    *,
    exclude_id: str | None = None,
) -> list[str]:
    sql = (
        "SELECT id FROM tasks "
        "WHERE folder_id = :folder_id AND status = :status"
    )
    params: dict[str, Any] = {"folder_id": folder_id, "status": status}
    if exclude_id is not None:
        sql += " AND id <> :exclude_id"
        params["exclude_id"] = exclude_id
    sql += " ORDER BY position ASC, created_at ASC"
    rows = (await session.execute(text(sql), params)).scalars().all()
    return [str(row) for row in rows]


async def _renumber(session: AsyncSession, ids: list[str]) -> None:
    for position, task_id in enumerate(ids):
        await session.execute(
            text("UPDATE tasks SET position = :position WHERE id = :task_id"),
            {"position": position, "task_id": task_id},
        )


async def create_task(
    session: AsyncSession,
    data: TaskCreate,
    *,
    created_by: str | None,
) -> dict[str, Any]:
    task_id = str(uuid4())
    now = utc_iso()
    position = await _next_task_position(
        session, data.folder_id, data.status
    )
    await session.execute(
        text(
            """
            INSERT INTO tasks
                (id, folder_id, title, description, status, priority,
                 position, scheduled_at, due_at, completed_at,
                 created_by, created_at, updated_at)
            VALUES
                (:id, :folder_id, :title, :description, :status, :priority,
                 :position, :scheduled_at, :due_at, :completed_at,
                 :created_by, :created_at, :updated_at)
            """
        ),
        {
            "id": task_id,
            "folder_id": data.folder_id,
            "title": data.title,
            "description": data.description,
            "status": data.status,
            "priority": data.priority,
            "position": position,
            "scheduled_at": _optional_utc_iso(data.scheduled_at),
            "due_at": _optional_utc_iso(data.due_at),
            "completed_at": now if data.status == "done" else None,
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
        },
    )
    task = await get_task(session, task_id)
    assert task is not None
    return task


async def update_task(
    session: AsyncSession,
    task_id: str,
    data: TaskCreate,
) -> dict[str, Any] | None:
    existing = await get_task(session, task_id)
    if existing is None:
        return None

    now = utc_iso()
    moved = (
        existing["folder_id"] != data.folder_id
        or existing["status"] != data.status
    )
    position = int(existing["position"])
    if moved:
        old_ids = await _column_ids(
            session,
            str(existing["folder_id"]),
            str(existing["status"]),
            exclude_id=task_id,
        )
        await _renumber(session, old_ids)
        position = await _next_task_position(
            session, data.folder_id, data.status
        )

    completed_at = (existing["completed_at"] or now) if data.status == "done" else None

    await session.execute(
        text(
            """
            UPDATE tasks
            SET folder_id = :folder_id,
                title = :title,
                description = :description,
                status = :status,
                priority = :priority,
                position = :position,
                scheduled_at = :scheduled_at,
                due_at = :due_at,
                completed_at = :completed_at,
                updated_at = :updated_at
            WHERE id = :task_id
            """
        ),
        {
            "task_id": task_id,
            "folder_id": data.folder_id,
            "title": data.title,
            "description": data.description,
            "status": data.status,
            "priority": data.priority,
            "position": position,
            "scheduled_at": _optional_utc_iso(data.scheduled_at),
            "due_at": _optional_utc_iso(data.due_at),
            "completed_at": completed_at,
            "updated_at": now,
        },
    )
    return await get_task(session, task_id)


async def move_task(
    session: AsyncSession,
    task_id: str,
    status: str,
    position: int,
) -> dict[str, Any] | None:
    existing = await get_task(session, task_id)
    if existing is None:
        return None

    folder_id = str(existing["folder_id"])
    now = utc_iso()
    target_ids = await _column_ids(
        session, folder_id, status, exclude_id=task_id
    )
    target_index = min(max(position, 0), len(target_ids))
    target_ids.insert(target_index, task_id)
    await _renumber(session, target_ids)

    if existing["status"] != status:
        old_ids = await _column_ids(
            session,
            folder_id,
            str(existing["status"]),
            exclude_id=task_id,
        )
        await _renumber(session, old_ids)

    completed_at = (existing["completed_at"] or now) if status == "done" else None

    await session.execute(
        text(
            """
            UPDATE tasks
            SET status = :status,
                position = :position,
                completed_at = :completed_at,
                updated_at = :updated_at
            WHERE id = :task_id
            """
        ),
        {
            "task_id": task_id,
            "status": status,
            "position": target_index,
            "completed_at": completed_at,
            "updated_at": now,
        },
    )
    return await get_task(session, task_id)


async def delete_task(session: AsyncSession, task_id: str) -> str | None:
    task = await get_task(session, task_id)
    if task is None:
        return None
    await session.execute(
        text("DELETE FROM tasks WHERE id = :task_id"),
        {"task_id": task_id},
    )
    old_ids = await _column_ids(
        session,
        str(task["folder_id"]),
        str(task["status"]),
        exclude_id=task_id,
    )
    await _renumber(session, old_ids)
    return str(task["title"])


async def info_counts(session: AsyncSession) -> dict[str, Any]:
    now = utc_iso()
    folders = (
        await session.execute(text("SELECT COUNT(*) FROM task_folders"))
    ).scalar_one()
    rows = (
        await session.execute(
            text("SELECT status, COUNT(*) AS count FROM tasks GROUP BY status")
        )
    ).all()
    by_status = {"planned": 0, "in_progress": 0, "testing": 0, "done": 0}
    for status, count in rows:
        if status in by_status:
            by_status[str(status)] = int(count)
    overdue = (
        await session.execute(
            text(
                """
                SELECT COUNT(*)
                FROM tasks
                WHERE status <> 'done'
                  AND due_at IS NOT NULL
                  AND due_at < :now
                """
            ),
            {"now": now},
        )
    ).scalar_one()
    return {
        "folders": int(folders),
        "tasks": sum(by_status.values()),
        "by_status": by_status,
        "overdue": int(overdue),
    }


__all__ = [
    "FOLDER_FIELDS",
    "TASK_FIELDS",
    "create_folder",
    "create_task",
    "delete_folder",
    "delete_task",
    "folder_name_exists",
    "get_folder",
    "get_task",
    "info_counts",
    "list_folders",
    "list_tasks",
    "move_task",
    "update_folder",
    "update_task",
    "utc_iso",
]
