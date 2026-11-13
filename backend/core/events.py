"""Простая внутренняя шина событий.

События нужны для слабой связи между ядром и модулями: включение
модуля, изменение настроек, результат подтверждения. Подписчики —
обычные async-функции. Ошибка подписчика логируется и не ломает
источник события.
"""

from __future__ import annotations

import contextlib
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

Handler = Callable[[str, dict[str, Any]], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, event: str, handler: Handler) -> Callable[[], None]:
        self._subscribers[event].append(handler)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._subscribers[event].remove(handler)

        return unsubscribe

    async def publish(self, event: str, payload: dict[str, Any] | None = None) -> None:
        data = payload or {}
        for handler in list(self._subscribers.get(event, ())):
            try:
                await handler(event, data)
            except Exception:
                logger.exception("Ошибка обработчика события %s", event)
        # Подписчики на всё.
        for handler in list(self._subscribers.get("*", ())):
            try:
                await handler(event, data)
            except Exception:
                logger.exception("Ошибка универсального обработчика события %s", event)


events = EventBus()


__all__ = ["EventBus", "events"]
