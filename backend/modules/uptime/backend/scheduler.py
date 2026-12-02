"""Фоновый планировщик проверок доступности.

Сервис запускается для всех модулей, включая выключенные: включение
через UI не должно требовать перезапуска backend. На каждом тике
планировщик проверяет registry.is_available("uptime") и молча спит,
пока модуль выключен.

Проверки выполняются параллельно с ограничением из настроек. Каждый
результат сохраняется отдельной транзакцией, поэтому долгий сетевой
таймаут не блокирует остальные цели и не держит транзакцию открытой.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime
from typing import Any

from backend.core.db import session_scope
from backend.core.module_registry import registry

from . import checks, store

logger = logging.getLogger(__name__)

IDLE_SECONDS = 3.0
PRUNE_INTERVAL_SECONDS = 3600.0

_task: asyncio.Task[None] | None = None
_stop_event: asyncio.Event | None = None
_last_prune_at: float = 0.0
_last_tick_at: str | None = None
_last_error: str | None = None
_last_checked: int = 0
# Цели, которые прямо сейчас проверяются планировщиком или вручную.
# Защищает от дублирующих проверок при медленном ответе.
_in_flight: set[str] = set()


def _now_iso() -> str:
    return store.utc_iso()


def reserve(target_id: str) -> bool:
    """Резервирует цель для проверки; False, если она уже проверяется."""
    if target_id in _in_flight:
        return False
    _in_flight.add(target_id)
    return True


def release(target_id: str) -> None:
    _in_flight.discard(target_id)


def status() -> dict[str, Any]:
    """Состояние планировщика для /api/uptime/info."""
    return {
        "running": bool(_task is not None and not _task.done()),
        "checking": len(_in_flight),
        "last_tick_at": _last_tick_at,
        "last_error": _last_error,
        "last_checked": _last_checked,
    }


async def _maybe_prune() -> None:
    """Удаляет старую историю не чаще раза в час."""
    global _last_prune_at
    now = time.monotonic()
    if _last_prune_at and now - _last_prune_at < PRUNE_INTERVAL_SECONDS:
        return
    _last_prune_at = now
    async with session_scope() as session:
        settings = await store.runtime_settings(session)
        removed = await store.prune_history(session, settings["retention_days"])
    if removed:
        logger.info("Uptime: удалено записей истории: %d", removed)


async def _run_one(target: dict[str, Any], settings: dict[str, Any]) -> None:
    target_id = str(target["id"])
    try:
        result = await checks.run_check(
            target, allow_ping=bool(settings["ping_enabled"])
        )
        async with session_scope() as session:
            updated = await store.apply_result(session, target, result)
            if updated:
                await _notify_status(session, target, result)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Uptime: ошибка проверки цели %s", target_id)
    finally:
        release(target_id)


async def _notify_status(
    session: Any,
    target: dict[str, Any],
    result: checks.CheckResult,
) -> None:
    """Учитывает окно обслуживания и ограничивает частоту уведомлений."""
    from backend.core import notifications

    current = await store.get_target(session, str(target["id"]))
    if current is None:
        return
    now = datetime.now(UTC)
    if _maintenance_active(current, now):
        return

    state = _notification_state(result)
    previous = current.get("last_notified_state")
    if state == previous:
        return
    if state == "up" and previous in (None, "unknown", "up"):
        return

    try:
        cooldown = max(0, int(current.get("notification_cooldown_seconds", 300)))
    except (TypeError, ValueError):
        cooldown = 300
    last_notification = _parse_datetime(current.get("last_notification_at"))
    if (
        cooldown > 0
        and last_notification is not None
        and (now - last_notification).total_seconds() < cooldown
    ):
        # Не фиксируем подавленное состояние. На следующем тике актуальный
        # статус снова сравнивается с последним отправленным уведомлением.
        return

    name = str(target.get("name") or target.get("target") or "Цель")
    address = str(target.get("target") or "")
    if result.status == "down":
        details = [address] if address else []
        if result.latency_ms is not None:
            details.append(f"{result.latency_ms} мс")
        if result.error:
            details.append(result.error)
        await notifications.push(
            session,
            module_id="uptime",
            level="warning",
            title=f"Цель «{name}» недоступна",
            body=" · ".join(details),
        )
    elif result.warning_codes:
        details = [address] if address else []
        details.extend(result.warnings)
        await notifications.push(
            session,
            module_id="uptime",
            level="warning",
            title=f"Требует внимания: цель «{name}»",
            body=" · ".join(details),
        )
    elif previous not in (None, "unknown", "up"):
        details = [address] if address else []
        if result.latency_ms is not None:
            details.append(f"{result.latency_ms} мс")
        await notifications.push(
            session,
            module_id="uptime",
            level="success",
            title=f"Цель «{name}» снова доступна",
            body=" · ".join(details),
        )
    else:
        return

    await store.mark_notification(
        session,
        str(target["id"]),
        state,
        store.utc_iso(now),
    )


def _notification_state(result: checks.CheckResult) -> str:
    if result.status != "up":
        return "down"
    warning_codes = sorted(set(result.warning_codes))
    if warning_codes:
        return "warning:" + ",".join(warning_codes)
    return "up"


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _maintenance_active(
    target: dict[str, Any], now: datetime | None = None
) -> bool:
    start = _parse_datetime(target.get("maintenance_start_at"))
    end = _parse_datetime(target.get("maintenance_end_at"))
    if start is None or end is None:
        return False
    current = (now or datetime.now(UTC)).astimezone(UTC)
    return start <= current < end


async def tick() -> int:
    """Одна итерация: выбирает созревшие цели и проверяет их."""
    global _last_checked, _last_error, _last_tick_at

    if not registry.is_available("uptime"):
        return 0

    try:
        await _maybe_prune()
        async with session_scope() as session:
            settings = await store.runtime_settings(session)
            targets = await store.due_targets(
                session, limit=int(settings["max_concurrency"])
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _last_error = f"{type(exc).__name__}: {exc}"
        logger.exception("Uptime: не удалось получить список целей")
        return 0

    runnable = [target for target in targets if reserve(str(target["id"]))]
    if not runnable:
        return 0

    await asyncio.gather(
        *(_run_one(target, settings) for target in runnable),
        return_exceptions=True,
    )

    _last_checked = len(runnable)
    _last_tick_at = _now_iso()
    _last_error = None
    return len(runnable)


async def _loop() -> None:
    global _last_error

    assert _stop_event is not None
    while not _stop_event.is_set():
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("Uptime: сбой планировщика")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(_stop_event.wait(), timeout=IDLE_SECONDS)


async def start() -> None:
    """Идемпотентный запуск фоновой задачи."""
    global _task, _stop_event

    if _task is not None and not _task.done():
        return
    _stop_event = asyncio.Event()
    _task = asyncio.create_task(_loop(), name="uptime-scheduler")
    logger.info("Uptime: планировщик запущен")


async def stop() -> None:
    """Останавливает задачу; повторный вызов безопасен."""
    global _task, _stop_event

    task = _task
    event = _stop_event
    _task = None
    _stop_event = None
    if event is not None:
        event.set()
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:
        logger.exception("Uptime: ошибка остановки планировщика")


__all__ = ["release", "reserve", "start", "status", "stop", "tick"]
