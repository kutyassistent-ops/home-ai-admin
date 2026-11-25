"""Просмотр журнала аудита. Только чтение: изменить запись нельзя."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit
from ...core.db import get_session
from ...core.errors import AppError
from ...core.models import AuditLog
from ...core.security import AuthContext, require_permission

router = APIRouter(prefix="/api/audit", tags=["audit"])

AuditResult = Literal["success", "denied", "error"]


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def serialize(row: AuditLog) -> dict:
    return {
        "id": row.id,
        "created_at": _iso(row.created_at),
        "correlation_id": row.correlation_id,
        "user_id": row.user_id,
        "username": row.username,
        "module_id": row.module_id,
        "action": row.action,
        "target": row.target,
        "access_level": row.access_level,
        "result": row.result,
        "status_code": row.status_code,
        "request": row.request_json,
        "details": row.details_json,
        "error": row.error,
        "duration_ms": row.duration_ms,
        "confirmation_id": row.confirmation_id,
        "ip_address": row.ip_address,
        "user_agent": row.user_agent,
    }


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AppError(
            "INVALID_DATE", "Дата должна быть в формате ISO 8601", 422
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _conditions(
    *,
    module_id: str | None,
    action: str | None,
    result: str | None,
    username: str | None,
    date_from: str | None,
    date_to: str | None,
) -> list[Any]:
    conditions: list[Any] = []
    if module_id:
        conditions.append(AuditLog.module_id == module_id)
    if action:
        conditions.append(AuditLog.action == action)
    if result:
        conditions.append(AuditLog.result == result)
    if username:
        conditions.append(AuditLog.username == username.lower())
    start = _parse_dt(date_from)
    end = _parse_dt(date_to)
    if start:
        conditions.append(AuditLog.created_at >= start)
    if end:
        conditions.append(AuditLog.created_at <= end)
    return conditions


@router.get("")
async def list_audit(
    module_id: str | None = Query(default=None, max_length=32),
    action: str | None = Query(default=None, max_length=128),
    result: AuditResult | None = None,
    username: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_permission("audit.read")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    conditions = _conditions(
        module_id=module_id,
        action=action,
        result=result,
        username=username,
        date_from=date_from,
        date_to=date_to,
    )

    count_stmt = select(func.count(AuditLog.id))
    items_stmt = select(AuditLog).order_by(AuditLog.id.desc())
    for condition in conditions:
        count_stmt = count_stmt.where(condition)
        items_stmt = items_stmt.where(condition)

    total = int((await session.execute(count_stmt)).scalar_one())
    rows = (
        await session.execute(items_stmt.limit(limit).offset(offset))
    ).scalars()
    return {
        "items": [serialize(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/export")
async def export_audit(
    request: Request,
    export_format: Literal["json", "csv"] = Query(default="json", alias="format"),
    module_id: str | None = Query(default=None, max_length=32),
    action: str | None = Query(default=None, max_length=128),
    result: AuditResult | None = None,
    username: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    limit: int = Query(default=10000, ge=1, le=50000),
    auth: AuthContext = Depends(require_permission("audit.read")),
    session: AsyncSession = Depends(get_session),
) -> Response:
    conditions = _conditions(
        module_id=module_id,
        action=action,
        result=result,
        username=username,
        date_from=date_from,
        date_to=date_to,
    )
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    for condition in conditions:
        stmt = stmt.where(condition)
    entries = [serialize(row) for row in (await session.execute(stmt)).scalars()]

    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    if export_format == "json":
        body = json.dumps(
            {
                "exported_at": datetime.now(UTC).isoformat(),
                "count": len(entries),
                "items": entries,
            },
            ensure_ascii=False,
            indent=2,
        )
        media_type = "application/json; charset=utf-8"
        filename = f"audit-{stamp}.json"
    else:
        buffer = io.StringIO()
        fieldnames = [
            "id",
            "created_at",
            "username",
            "user_id",
            "module_id",
            "action",
            "target",
            "access_level",
            "result",
            "status_code",
            "ip_address",
            "correlation_id",
            "confirmation_id",
            "error",
            "details",
            "request",
        ]
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        for entry in entries:
            row = {key: entry.get(key) for key in fieldnames}
            for key in ("details", "request"):
                value = entry.get(key)
                row[key] = (
                    json.dumps(value, ensure_ascii=False) if value is not None else ""
                )
            writer.writerow(row)
        body = "\ufeff" + buffer.getvalue()
        media_type = "text/csv; charset=utf-8"
        filename = f"audit-{stamp}.csv"

    await audit.record(
        session,
        module_id="core",
        action="audit.export",
        result="success",
        request=request,
        details={"format": export_format, "count": len(entries)},
    )
    await session.commit()
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{entry_id}")
async def get_audit_entry(
    entry_id: int,
    auth: AuthContext = Depends(require_permission("audit.read")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await session.get(AuditLog, entry_id)
    if row is None:
        raise AppError("AUDIT_NOT_FOUND", "Запись аудита не найдена", 404)
    return serialize(row)


__all__ = ["router", "serialize"]
