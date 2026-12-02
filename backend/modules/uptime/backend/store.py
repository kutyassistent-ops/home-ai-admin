"""Доступ к таблицам модуля uptime.

Модели модуля описаны SQL-миграцией, поэтому здесь используется
SQLAlchemy Core через text(): это не зависит от порядка импорта
SQLAlchemy-моделей и работает с уже созданными таблицами.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.models import utcnow
from backend.core.module_settings import get_setting

from .checks import CheckResult
from .schemas import TargetCreate

TARGET_FIELDS = (
    "name",
    "kind",
    "target",
    "port",
    "method",
    "expected_status",
    "interval_seconds",
    "timeout_seconds",
    "verify_tls",
    "tls_warning_days",
    "latency_warning_ms",
    "maintenance_start_at",
    "maintenance_end_at",
    "notification_cooldown_seconds",
    "enabled",
)


def utc_iso(moment: datetime | None = None) -> str:
    value = moment or utcnow()
    return value.astimezone(UTC).isoformat(timespec="milliseconds")


def _optional_utc_iso(moment: datetime | None) -> str | None:
    return utc_iso(moment) if moment is not None else None


def _int_setting(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    return min(maximum, max(minimum, result))


async def runtime_settings(session: AsyncSession) -> dict[str, Any]:
    retention = await get_setting(session, "uptime", "history_retention_days")
    concurrency = await get_setting(session, "uptime", "max_concurrency")
    ping = await get_setting(session, "uptime", "ping_enabled")
    return {
        "retention_days": _int_setting(retention, 7, 1, 90),
        "max_concurrency": _int_setting(concurrency, 5, 1, 20),
        "ping_enabled": True if ping is None else bool(ping),
    }


def _record(row: Mapping[str, Any]) -> dict[str, Any]:
    record = dict(row)
    record["verify_tls"] = bool(record.get("verify_tls"))
    record["enabled"] = bool(record.get("enabled"))
    return record


def _target_view(
    record: Mapping[str, Any],
    stats: Mapping[str, Any] | None = None,
    recent: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    total = int(stats["total"]) if stats else 0
    up = int(stats["up"]) if stats else 0
    percent = round(up / total * 100, 1) if total else None
    enabled = bool(record.get("enabled"))
    last_status = str(record.get("last_status") or "unknown")
    return {
        "id": record["id"],
        "name": record["name"],
        "kind": record["kind"],
        "target": record["target"],
        "port": record.get("port"),
        "method": record.get("method"),
        "expected_status": record.get("expected_status"),
        "interval_seconds": record.get("interval_seconds"),
        "timeout_seconds": record.get("timeout_seconds"),
        "verify_tls": bool(record.get("verify_tls")),
        "tls_warning_days": record.get("tls_warning_days", 30),
        "latency_warning_ms": record.get("latency_warning_ms"),
        "maintenance_start_at": record.get("maintenance_start_at"),
        "maintenance_end_at": record.get("maintenance_end_at"),
        "notification_cooldown_seconds": record.get(
            "notification_cooldown_seconds", 300
        ),
        "enabled": enabled,
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "next_check_at": record.get("next_check_at"),
        "last_checked_at": record.get("last_checked_at"),
        "last_status": last_status,
        "effective_status": (
            "paused"
            if not enabled
            else "warning"
            if last_status == "up" and record.get("last_warning")
            else last_status
        ),
        "last_latency_ms": record.get("last_latency_ms"),
        "last_status_code": record.get("last_status_code"),
        "last_error": record.get("last_error"),
        "last_warning": record.get("last_warning"),
        "last_tls_expires_at": record.get("last_tls_expires_at"),
        "last_tls_days_remaining": record.get("last_tls_days_remaining"),
        "consecutive_failures": record.get("consecutive_failures") or 0,
        "checks_24h": total,
        "up_24h": up,
        "uptime_percent": percent,
        "recent_checks": recent or [],
    }


async def list_targets(session: AsyncSession) -> list[dict[str, Any]]:
    since = utc_iso(utcnow() - timedelta(hours=24))
    stats_rows = (
        await session.execute(
            text(
                """
                SELECT target_id,
                       COUNT(*) AS total,
                       COALESCE(SUM(CASE WHEN status = 'up' THEN 1 ELSE 0 END), 0) AS up
                FROM uptime_checks
                WHERE checked_at >= :since
                GROUP BY target_id
                """
            ),
            {"since": since},
        )
    ).mappings()
    stats = {
        row["target_id"]: {"total": row["total"], "up": row["up"]}
        for row in stats_rows
    }
    # Последние проверки для компактной полосы доступности в интерфейсе.
    # Оконная функция ограничивает выборку 40 записями на цель, поэтому
    # запрос остаётся дешёвым даже при длинной истории.
    recent_rows = (
        await session.execute(
            text(
                """
                SELECT target_id, checked_at, status, latency_ms, warning,
                       tls_expires_at, tls_days_remaining
                FROM (
                    SELECT target_id, checked_at, status, latency_ms,
                           warning, tls_expires_at, tls_days_remaining,
                           ROW_NUMBER() OVER (
                               PARTITION BY target_id
                               ORDER BY checked_at DESC, id DESC
                           ) AS rn
                    FROM uptime_checks
                    WHERE checked_at >= :since
                )
                WHERE rn <= 40
                ORDER BY target_id, checked_at ASC
                """
            ),
            {"since": since},
        )
    ).mappings()
    recent: dict[str, list[dict[str, Any]]] = {}
    for row in recent_rows:
        recent.setdefault(row["target_id"], []).append(
            {
                "checked_at": row["checked_at"],
                "status": row["status"],
                "latency_ms": row["latency_ms"],
                "warning": row["warning"],
                "tls_expires_at": row["tls_expires_at"],
                "tls_days_remaining": row["tls_days_remaining"],
            }
        )
    rows = (
        await session.execute(
            text(
                "SELECT * FROM uptime_targets "
                "ORDER BY name COLLATE NOCASE, id"
            )
        )
    ).mappings()
    return [
        _target_view(_record(row), stats.get(row["id"]), recent.get(row["id"]))
        for row in rows
    ]


async def get_target(
    session: AsyncSession, target_id: str
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text("SELECT * FROM uptime_targets WHERE id = :id"),
            {"id": target_id},
        )
    ).mappings().one_or_none()
    return _record(row) if row is not None else None


async def get_target_view(
    session: AsyncSession, target_id: str
) -> dict[str, Any] | None:
    record = await get_target(session, target_id)
    if record is None:
        return None
    since = utc_iso(utcnow() - timedelta(hours=24))
    row = (
        await session.execute(
            text(
                """
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(CASE WHEN status = 'up' THEN 1 ELSE 0 END), 0) AS up
                FROM uptime_checks
                WHERE target_id = :id AND checked_at >= :since
                """
            ),
            {"id": target_id, "since": since},
        )
    ).mappings().one()
    return _target_view(record, row)


async def name_exists(
    session: AsyncSession, name: str, *, exclude_id: str | None = None
) -> bool:
    row = (
        await session.execute(
            text(
                """
                SELECT 1 FROM uptime_targets
                WHERE lower(name) = lower(:name)
                  AND (:exclude_id IS NULL OR id != :exclude_id)
                LIMIT 1
                """
            ),
            {"name": name, "exclude_id": exclude_id},
        )
    ).scalar_one_or_none()
    return row is not None


async def insert_target(
    session: AsyncSession, data: TargetCreate, *, created_by: str | None
) -> str:
    target_id = uuid4().hex
    now = utc_iso()
    await session.execute(
        text(
            """
            INSERT INTO uptime_targets (
                id, name, kind, target, port, method, expected_status,
                interval_seconds, timeout_seconds, verify_tls, enabled,
                tls_warning_days, latency_warning_ms,
                maintenance_start_at, maintenance_end_at,
                notification_cooldown_seconds,
                created_by, created_at, updated_at, next_check_at, last_status
            ) VALUES (
                :id, :name, :kind, :target, :port, :method, :expected_status,
                :interval_seconds, :timeout_seconds, :verify_tls, :enabled,
                :tls_warning_days, :latency_warning_ms,
                :maintenance_start_at, :maintenance_end_at,
                :notification_cooldown_seconds,
                :created_by, :created_at, :updated_at, :next_check_at, 'unknown'
            )
            """
        ),
        {
            "id": target_id,
            "name": data.name,
            "kind": data.kind,
            "target": data.target,
            "port": data.port,
            "method": data.method,
            "expected_status": data.expected_status,
            "interval_seconds": data.interval_seconds,
            "timeout_seconds": data.timeout_seconds,
            "verify_tls": int(data.verify_tls),
            "enabled": int(data.enabled),
            "tls_warning_days": data.tls_warning_days,
            "latency_warning_ms": data.latency_warning_ms,
            "maintenance_start_at": _optional_utc_iso(data.maintenance_start_at),
            "maintenance_end_at": _optional_utc_iso(data.maintenance_end_at),
            "notification_cooldown_seconds": data.notification_cooldown_seconds,
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
            "next_check_at": now,
        },
    )
    return target_id


async def update_target(
    session: AsyncSession, target_id: str, data: TargetCreate
) -> bool:
    now = utc_iso()
    result = await session.execute(
        text(
            """
            UPDATE uptime_targets SET
                name = :name,
                kind = :kind,
                target = :target,
                port = :port,
                method = :method,
                expected_status = :expected_status,
                interval_seconds = :interval_seconds,
                timeout_seconds = :timeout_seconds,
                verify_tls = :verify_tls,
                tls_warning_days = :tls_warning_days,
                latency_warning_ms = :latency_warning_ms,
                maintenance_start_at = :maintenance_start_at,
                maintenance_end_at = :maintenance_end_at,
                notification_cooldown_seconds = :notification_cooldown_seconds,
                enabled = :enabled,
                updated_at = :updated_at,
                next_check_at = :next_check_at,
                last_status = 'unknown',
                last_latency_ms = NULL,
                last_status_code = NULL,
                last_error = NULL,
                last_warning = NULL,
                last_tls_expires_at = NULL,
                last_tls_days_remaining = NULL,
                consecutive_failures = 0
            WHERE id = :id
            """
        ),
        {
            "id": target_id,
            "name": data.name,
            "kind": data.kind,
            "target": data.target,
            "port": data.port,
            "method": data.method,
            "expected_status": data.expected_status,
            "interval_seconds": data.interval_seconds,
            "timeout_seconds": data.timeout_seconds,
            "verify_tls": int(data.verify_tls),
            "enabled": int(data.enabled),
            "tls_warning_days": data.tls_warning_days,
            "latency_warning_ms": data.latency_warning_ms,
            "maintenance_start_at": _optional_utc_iso(data.maintenance_start_at),
            "maintenance_end_at": _optional_utc_iso(data.maintenance_end_at),
            "notification_cooldown_seconds": data.notification_cooldown_seconds,
            "updated_at": now,
            "next_check_at": now,
        },
    )
    return result.rowcount > 0


async def delete_target(session: AsyncSession, target_id: str) -> str | None:
    record = await get_target(session, target_id)
    if record is None:
        return None
    await session.execute(
        text("DELETE FROM uptime_targets WHERE id = :id"), {"id": target_id}
    )
    return str(record["name"])


async def apply_result(
    session: AsyncSession,
    target: Mapping[str, Any],
    result: CheckResult,
) -> bool:
    """Сохраняет результат, историю и время следующей проверки."""
    now_dt = utcnow()
    now = utc_iso(now_dt)
    try:
        interval = int(target.get("interval_seconds") or 60)
    except (TypeError, ValueError):
        interval = 60
    next_check = utc_iso(now_dt + timedelta(seconds=max(15, interval)))
    error = (result.error or "")[:1000] or None
    warning = "; ".join(result.warnings)[:1000] or None
    status = "up" if result.status == "up" else "down"

    updated = await session.execute(
        text(
            """
            UPDATE uptime_targets SET
                last_checked_at = :now,
                last_status = :status,
                last_latency_ms = :latency_ms,
                last_status_code = :status_code,
                last_error = :error,
                last_warning = :warning,
                last_tls_expires_at = :tls_expires_at,
                last_tls_days_remaining = :tls_days_remaining,
                consecutive_failures = CASE
                    WHEN :status = 'down' THEN consecutive_failures + 1
                    ELSE 0
                END,
                next_check_at = :next_check
            WHERE id = :id
            """
        ),
        {
            "id": target["id"],
            "now": now,
            "status": status,
            "latency_ms": result.latency_ms,
            "status_code": result.status_code,
            "error": error,
            "warning": warning,
            "tls_expires_at": result.tls_expires_at,
            "tls_days_remaining": result.tls_days_remaining,
            "next_check": next_check,
        },
    )
    if updated.rowcount == 0:
        return False

    await session.execute(
        text(
            """
            INSERT INTO uptime_checks (
                target_id, checked_at, status, latency_ms, status_code, error,
                warning, tls_expires_at, tls_days_remaining
            ) VALUES (
                :target_id, :checked_at, :status, :latency_ms, :status_code,
                :error, :warning, :tls_expires_at, :tls_days_remaining
            )
            """
        ),
        {
            "target_id": target["id"],
            "checked_at": now,
            "status": status,
            "latency_ms": result.latency_ms,
            "status_code": result.status_code,
            "error": error,
            "warning": warning,
            "tls_expires_at": result.tls_expires_at,
            "tls_days_remaining": result.tls_days_remaining,
        },
    )
    return True


async def mark_notification(
    session: AsyncSession,
    target_id: str,
    state: str,
    notified_at: str,
) -> None:
    await session.execute(
        text(
            """
            UPDATE uptime_targets
            SET last_notified_state = :state,
                last_notification_at = :notified_at
            WHERE id = :id
            """
        ),
        {"id": target_id, "state": state, "notified_at": notified_at},
    )


async def due_targets(
    session: AsyncSession, *, limit: int
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                """
                SELECT * FROM uptime_targets
                WHERE enabled = 1 AND next_check_at <= :now
                ORDER BY next_check_at, id
                LIMIT :limit
                """
            ),
            {"now": utc_iso(), "limit": limit},
        )
    ).mappings()
    return [_record(row) for row in rows]


async def recent_checks(
    session: AsyncSession, target_id: str, *, limit: int
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                """
                SELECT id, checked_at, status, latency_ms, status_code, error,
                       warning, tls_expires_at, tls_days_remaining
                FROM uptime_checks
                WHERE target_id = :target_id
                ORDER BY checked_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {"target_id": target_id, "limit": limit},
        )
    ).mappings()
    return [dict(row) for row in rows]


async def prune_history(session: AsyncSession, retention_days: int) -> int:
    cutoff = utc_iso(utcnow() - timedelta(days=max(1, retention_days)))
    result = await session.execute(
        text("DELETE FROM uptime_checks WHERE checked_at < :cutoff"),
        {"cutoff": cutoff},
    )
    return result.rowcount or 0


async def info_counts(session: AsyncSession) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END), 0) AS enabled,
                    COALESCE(SUM(CASE WHEN enabled = 1 AND last_status = 'up'
                        AND last_warning IS NULL
                        THEN 1 ELSE 0 END), 0) AS up,
                    COALESCE(SUM(CASE WHEN enabled = 1 AND last_status = 'up'
                        AND last_warning IS NOT NULL
                        THEN 1 ELSE 0 END), 0) AS warnings,
                    COALESCE(SUM(CASE WHEN enabled = 1 AND last_status = 'down'
                        THEN 1 ELSE 0 END), 0) AS down,
                    COALESCE(SUM(CASE WHEN enabled = 1 AND last_status = 'unknown'
                        THEN 1 ELSE 0 END), 0) AS unknown,
                    MAX(last_checked_at) AS last_checked_at,
                    MIN(CASE WHEN enabled = 1 THEN next_check_at END) AS next_check_at
                FROM uptime_targets
                """
            )
        )
    ).mappings().one()
    return {
        "total": int(row["total"]),
        "enabled": int(row["enabled"]),
        "up": int(row["up"]),
        "warnings": int(row["warnings"]),
        "down": int(row["down"]),
        "unknown": int(row["unknown"]),
        "last_checked_at": row["last_checked_at"],
        "next_check_at": row["next_check_at"],
    }


__all__ = [
    "TARGET_FIELDS",
    "apply_result",
    "delete_target",
    "due_targets",
    "get_target",
    "get_target_view",
    "info_counts",
    "insert_target",
    "list_targets",
    "mark_notification",
    "name_exists",
    "prune_history",
    "recent_checks",
    "runtime_settings",
    "update_target",
    "utc_iso",
]
