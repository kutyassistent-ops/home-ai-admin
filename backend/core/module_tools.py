"""Инструменты модулей для ИИ-чата.

Модуль объявляет в манифесте ``backend.tools`` список подмодулей. Каждый
подмодуль экспортирует ``TOOLS`` — список :class:`ModuleTool`. Ядро не
выполняет произвольный код по имени: модель может вызвать только
объявленный инструмент, который прошёл проверку прав и доступности
модуля.

Инструменты предназначены только для чтения. Опасные действия остаются
в API модулей и выполняются через общий шлюз подтверждений: у модели нет
способа обойти подтверждение.

Каждый вызов попадает в аудит. Результат ограничен по размеру, аргументы
проверяются Pydantic-моделью, а выполнение — таймаутом.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from . import audit
from .db import SessionLocal, session_scope
from .errors import AppError

logger = logging.getLogger(__name__)

TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_RESULT_BYTES = 8 * 1024
MIN_RESULT_BYTES = 1024
MAX_RESULT_BYTES = 64 * 1024
MAX_ARGUMENT_BYTES = 16 * 1024


class EmptyToolArgs(BaseModel):
    """Аргументы инструмента, которому они не нужны."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class ToolPrincipal:
    """Снимок пользователя на момент запроса.

    Сессия SQLAlchemy и ORM-пользователь могут быть закрыты раньше, чем
    закончится потоковый ответ, поэтому для проверки прав храним только
    неизменяемый снимок. Перед выполнением инструмента права всё равно
    перечитываются из БД: роль могли изменить во время ответа.
    """

    user_id: str
    username: str
    permissions: frozenset[str]

    def has_permission(self, permission: str) -> bool:
        return _permissions_allow(self.permissions, permission)


def _permissions_allow(permissions: frozenset[str], permission: str) -> bool:
    if "*" in permissions or permission in permissions:
        return True
    return any(
        item.endswith(".*") and permission.startswith(item[:-1])
        for item in permissions
    )


@dataclass(frozen=True)
class ToolContext:
    """То, что получает обработчик инструмента."""

    session: AsyncSession
    principal: ToolPrincipal


ToolHandler = Callable[[ToolContext, Any], Awaitable[Any]]


@dataclass(frozen=True)
class ModuleTool:
    """Объявление одного инструмента модуля.

    ``name`` обязан начинаться с ``<module_id>_``: это не даёт двум
    модулям незаметно занять одно имя и упрощает аудит.
    """

    name: str
    title: str
    description: str
    permission: str
    handler: ToolHandler
    args_model: type[BaseModel] = EmptyToolArgs
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_result_bytes: int = DEFAULT_MAX_RESULT_BYTES
    module_id: str = ""


@dataclass(frozen=True)
class ToolExecution:
    """Результат выполнения инструмента для сообщения модели."""

    ok: bool
    content: str
    error: str | None = None
    truncated: bool = False
    duration_ms: int = 0


def principal_from_auth(auth: Any) -> ToolPrincipal:
    """Создаёт снимок прав из AuthContext, не удерживая ORM-объекты."""
    user = getattr(auth, "user", None)
    return ToolPrincipal(
        user_id=str(getattr(user, "id", "") or ""),
        username=str(getattr(user, "username", "") or ""),
        permissions=frozenset(getattr(auth, "permissions", frozenset()) or ()),
    )


def collect_tools(principal: ToolPrincipal, registry: Any) -> list[ModuleTool]:
    """Возвращает инструменты, доступные пользователю прямо сейчас.

    Учитываются и состояние модуля (включён, загрузился без ошибок,
    зависимости доступны), и разрешение пользователя. Отключение модуля
    через UI мгновенно убирает его инструменты из чата.
    """
    result: list[ModuleTool] = []
    for module in registry.all():
        if not registry.is_available(module.id):
            continue
        for tool in sorted(module.tools, key=lambda item: item.name):
            if principal.has_permission(tool.permission):
                result.append(tool)
    return result


def validate_module_tool(
    *,
    module_id: str,
    permissions: list[str],
    tool: ModuleTool,
    seen: set[str],
) -> None:
    """Проверяет объявление инструмента до его регистрации.

    Ошибка здесь переводит модуль в состояние error: лучше не запустить
    модуль, чем показать модели инструмент с неверными правами.
    """
    if not isinstance(tool, ModuleTool):
        raise ValueError("TOOLS должен содержать только ModuleTool")
    if not TOOL_NAME_RE.fullmatch(tool.name):
        raise ValueError(f"Недопустимое имя инструмента: {tool.name!r}")
    if not tool.name.startswith(f"{module_id}_"):
        raise ValueError(
            f"Инструмент {tool.name!r} должен начинаться с '{module_id}_'"
        )
    if tool.name in seen:
        raise ValueError(f"Дубликат инструмента: {tool.name}")
    if tool.permission not in permissions:
        raise ValueError(
            f"Инструмент {tool.name!r} использует необъявленное право "
            f"{tool.permission!r}"
        )
    if not tool.title.strip():
        raise ValueError(f"Инструмент {tool.name!r}: пустой title")
    if not tool.description.strip():
        raise ValueError(f"Инструмент {tool.name!r}: пустое описание")
    if not callable(tool.handler):
        raise ValueError(f"Инструмент {tool.name!r}: handler не вызывается")
    if not (isinstance(tool.args_model, type) and issubclass(tool.args_model, BaseModel)):
        raise ValueError(f"Инструмент {tool.name!r}: args_model должен быть BaseModel")
    if not 1.0 <= float(tool.timeout_seconds) <= MAX_TIMEOUT_SECONDS:
        raise ValueError(
            f"Инструмент {tool.name!r}: таймаут должен быть в диапазоне "
            f"1–{MAX_TIMEOUT_SECONDS:g} секунд"
        )
    if not MIN_RESULT_BYTES <= int(tool.max_result_bytes) <= MAX_RESULT_BYTES:
        raise ValueError(
            f"Инструмент {tool.name!r}: max_result_bytes должен быть в диапазоне "
            f"{MIN_RESULT_BYTES}–{MAX_RESULT_BYTES}"
        )


def ollama_tool_specs(tools: list[ModuleTool]) -> list[dict[str, Any]]:
    """Преобразует объявления в формат Ollama/OpenAI tools."""
    specs: list[dict[str, Any]] = []
    for tool in tools:
        schema = tool.args_model.model_json_schema()
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": _clean_schema(schema),
                },
            }
        )
    return specs


def _clean_schema(value: Any) -> Any:
    """Убирает служебные title из JSON-схемы, чтобы не тратить токены."""
    if isinstance(value, dict):
        return {
            key: _clean_schema(item)
            for key, item in value.items()
            if key != "title"
        }
    if isinstance(value, list):
        return [_clean_schema(item) for item in value]
    return value


def _normalize_arguments(value: Any) -> tuple[dict[str, Any], str | None]:
    """Приводит аргументы модели к словарю и ограничивает их размер."""
    if value is None:
        return {}, None
    if isinstance(value, str):
        if len(value.encode("utf-8")) > MAX_ARGUMENT_BYTES:
            return {}, "Аргументы инструмента слишком большие"
        try:
            value = json.loads(value)
        except ValueError:
            return {}, "Аргументы инструмента должны быть JSON-объектом"
    if not isinstance(value, dict):
        return {}, "Аргументы инструмента должны быть JSON-объектом"
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {}, "Аргументы инструмента не сериализуются в JSON"
    if len(encoded.encode("utf-8")) > MAX_ARGUMENT_BYTES:
        return {}, "Аргументы инструмента слишком большие"
    return value, None


def _encode_result(result: Any, max_bytes: int) -> tuple[str, bool]:
    """Сериализует результат и при необходимости сокращает его."""
    try:
        serialized = json.dumps(
            result,
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        serialized = json.dumps(
            {"error": "Результат инструмента не сериализуется в JSON"},
            ensure_ascii=False,
        )

    if len(serialized.encode("utf-8")) <= max_bytes:
        return serialized, False

    preview = serialized
    while preview:
        preview = preview[: max(0, len(preview) // 2)]
        candidate = json.dumps(
            {
                "truncated": True,
                "note": "Результат сокращён из-за ограничения размера",
                "preview": preview,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if len(candidate.encode("utf-8")) <= max_bytes:
            return candidate, True
    return (
        json.dumps(
            {"truncated": True, "note": "Результат сокращён из-за ограничения размера"},
            ensure_ascii=False,
        ),
        True,
    )


async def _record_audit(
    *,
    tool: ModuleTool,
    principal: ToolPrincipal,
    arguments: dict[str, Any],
    result: str,
    duration_ms: int,
    error: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Пишет вызов инструмента в аудит отдельной транзакцией."""
    try:
        async with session_scope() as session:
            await audit.record(
                session,
                module_id=tool.module_id,
                action=f"tool:{tool.name}",
                result=result,
                user_id=principal.user_id or None,
                username=principal.username or None,
                target=tool.name,
                access_level="read",
                request_data=arguments,
                details=details,
                error=error,
                duration_ms=duration_ms,
            )
    except Exception:
        # Аудит не должен превращать чтение в недоступную операцию, но
        # сбой обязательно виден в логах.
        logger.exception("Не удалось записать в аудит вызов инструмента %s", tool.name)


async def _failure(
    *,
    tool: ModuleTool,
    principal: ToolPrincipal,
    arguments: dict[str, Any],
    started: float,
    message: str,
    result: str,
    details: dict[str, Any] | None = None,
) -> ToolExecution:
    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    await _record_audit(
        tool=tool,
        principal=principal,
        arguments=arguments,
        result=result,
        duration_ms=duration_ms,
        error=message,
        details=details,
    )
    return ToolExecution(
        ok=False,
        content=json.dumps({"error": message}, ensure_ascii=False),
        error=message,
        duration_ms=duration_ms,
    )


async def _fresh_permissions(principal: ToolPrincipal) -> frozenset[str] | None:
    """Перечитывает права пользователя перед вызовом инструмента.

    Возвращает ``None``, если пользователь удалён или отключён. Для
    внутренних вызовов без пользователя (тесты, фоновые задачи) остаётся
    снимок прав.
    """
    if not principal.user_id:
        return principal.permissions

    # Локальный импорт не создаёт цикла: security не знает о tools.
    from .models import User
    from .security import _load_permissions

    async with SessionLocal() as session:
        user = await session.get(User, principal.user_id)
        if user is None or not user.is_active:
            return None
        return await _load_permissions(session, user.role)


async def execute_tool(
    tool: ModuleTool,
    arguments: Any,
    principal: ToolPrincipal,
    *,
    registry: Any,
) -> ToolExecution:
    """Выполняет инструмент с повторной проверкой прав и доступности.

    Проверки повторяются, потому что модуль могли выключить или права
    пользователя — изменить, пока модель формировала вызов.
    """
    started = time.monotonic()
    normalized, argument_error = _normalize_arguments(arguments)
    if argument_error:
        return await _failure(
            tool=tool,
            principal=principal,
            arguments={},
            started=started,
            message=argument_error,
            result="error",
        )

    if not registry.is_available(tool.module_id):
        return await _failure(
            tool=tool,
            principal=principal,
            arguments=normalized,
            started=started,
            message="Модуль инструмента сейчас отключён",
            result="denied",
        )
    fresh_permissions = await _fresh_permissions(principal)
    if fresh_permissions is None or not _permissions_allow(
        fresh_permissions, tool.permission
    ):
        return await _failure(
            tool=tool,
            principal=principal,
            arguments=normalized,
            started=started,
            message=f"Недостаточно прав: {tool.permission}",
            result="denied",
        )

    try:
        validated = tool.args_model.model_validate(normalized)
    except ValidationError as exc:
        return await _failure(
            tool=tool,
            principal=principal,
            arguments=normalized,
            started=started,
            message="Некорректные аргументы инструмента",
            result="error",
            details={
                "errors": [
                    {"loc": list(item.get("loc", ())), "msg": item.get("msg")}
                    for item in exc.errors(include_url=False)
                ]
            },
        )

    timeout = min(max(float(tool.timeout_seconds), 1.0), MAX_TIMEOUT_SECONDS)
    try:
        async with asyncio.timeout(timeout):
            # Отдельная сессия и обязательный rollback: инструменты
            # объявлены read-only, и даже ошибка в модуле не должна
            # оставить изменения в БД.
            async with SessionLocal() as session:
                try:
                    result = await tool.handler(
                        ToolContext(session=session, principal=principal),
                        validated,
                    )
                finally:
                    await session.rollback()
        content, truncated = _encode_result(result, int(tool.max_result_bytes))
    except TimeoutError:
        return await _failure(
            tool=tool,
            principal=principal,
            arguments=normalized,
            started=started,
            message=f"Инструмент не ответил за {timeout:g} секунд",
            result="error",
        )
    except AppError as exc:
        return await _failure(
            tool=tool,
            principal=principal,
            arguments=normalized,
            started=started,
            message=str(exc),
            result="error",
            details={"code": exc.code, "status": exc.status_code},
        )
    except Exception:
        logger.exception("Ошибка инструмента %s", tool.name)
        return await _failure(
            tool=tool,
            principal=principal,
            arguments=normalized,
            started=started,
            message="Инструмент завершился с внутренней ошибкой",
            result="error",
        )

    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    await _record_audit(
        tool=tool,
        principal=principal,
        arguments=normalized,
        result="success",
        duration_ms=duration_ms,
        details={
            "bytes": len(content.encode("utf-8")),
            "truncated": truncated,
        },
    )
    return ToolExecution(
        ok=True,
        content=content,
        truncated=truncated,
        duration_ms=duration_ms,
    )


__all__ = [
    "DEFAULT_MAX_RESULT_BYTES",
    "MAX_TIMEOUT_SECONDS",
    "EmptyToolArgs",
    "ModuleTool",
    "ToolContext",
    "ToolExecution",
    "ToolPrincipal",
    "collect_tools",
    "execute_tool",
    "ollama_tool_specs",
    "principal_from_auth",
    "validate_module_tool",
]
