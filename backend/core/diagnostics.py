"""Безопасное хранение последних ошибок и очистка секретов в отчётах."""

from __future__ import annotations

import logging
import re
from collections import deque
from datetime import UTC, datetime
from threading import RLock
from typing import Any

_SECRET_ASSIGNMENT = re.compile(
    r"(?ix)"
    r"(?P<prefix>(?<![\w-])[\w.-]*"
    r"(?:password|passwd|secret|token|api[_-]?key|authorization|cookie|credential)"
    r"[\w.-]*[\"']?\s*[:=]\s*)"
    r"(?P<value>\"[^\"]*\"|'[^']*'|[^,\s;}\]]+)"
)
_BEARER = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]+=*")
_URL_CREDENTIALS = re.compile(
    r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/@\s:]+(?::[^/@\s]*)?@"
)


def redact_secrets(value: Any) -> str:
    """Заменяет типовые секреты в ошибках, логах и диагностическом отчёте."""
    text = str(value or "")

    def replace_assignment(match: re.Match[str]) -> str:
        raw = match.group("value")
        if raw[:1] in ("\"", "'") and raw[-1:] == raw[:1]:
            safe_value = f"{raw[0]}[REDACTED]{raw[0]}"
        else:
            safe_value = "[REDACTED]"
        return f"{match.group('prefix')}{safe_value}"

    text = _SECRET_ASSIGNMENT.sub(replace_assignment, text)
    text = _BEARER.sub(r"\1[REDACTED]", text)
    text = _URL_CREDENTIALS.sub(r"\1[REDACTED]@", text)
    return text[:2000]


class DiagnosticLogHandler(logging.Handler):
    """Ограниченный буфер ошибок процесса; значения очищаются при записи."""

    def __init__(self, limit: int = 50) -> None:
        super().__init__(level=logging.ERROR)
        self._entries: deque[dict[str, str]] = deque(maxlen=limit)
        self._lock = RLock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                exception = record.exc_info[1]
                message = f"{message}: {type(exception).__name__}: {exception}"
            entry = {
                "occurred_at": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "source": str(record.name)[:120],
                "message": redact_secrets(message),
            }
            with self._lock:
                self._entries.append(entry)
        except Exception:
            self.handleError(record)

    def recent(self, limit: int = 20) -> list[dict[str, str]]:
        with self._lock:
            return [dict(item) for item in list(self._entries)[-limit:][::-1]]


_handler: DiagnosticLogHandler | None = None


def install_diagnostic_log_handler() -> DiagnosticLogHandler:
    """Подключает один буфер к root logger, даже при повторном create_app."""
    global _handler
    root = logging.getLogger()
    for existing in root.handlers:
        if isinstance(existing, DiagnosticLogHandler):
            _handler = existing
            return existing
    _handler = DiagnosticLogHandler()
    root.addHandler(_handler)
    return _handler


def recent_diagnostic_errors(limit: int = 20) -> list[dict[str, str]]:
    if _handler is None:
        return []
    return _handler.recent(limit)


__all__ = [
    "DiagnosticLogHandler",
    "install_diagnostic_log_handler",
    "recent_diagnostic_errors",
    "redact_secrets",
]
