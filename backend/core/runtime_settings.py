"""Глобальные настройки, которые применяются без перезапуска.

Значения хранятся в таблице settings (key/value). Здесь описан
закрытый список допустимых ключей: опечатка или попытка записать
произвольные данные возвращает 422. Если строки в БД нет, используется
значение по умолчанию из окружения.

Секреты в этих настройках не хранятся: для них есть отдельное
шифрованное хранилище модулей.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .errors import AppError
from .models import Setting, utcnow

SettingType = Literal["integer", "boolean", "string"]


@dataclass(frozen=True)
class RuntimeSettingSpec:
    key: str
    label: str
    description: str
    category: str
    type: SettingType
    default: Any
    minimum: int | None = None
    maximum: int | None = None
    max_length: int | None = None
    requires_restart: bool = False


SPECS: tuple[RuntimeSettingSpec, ...] = (
    RuntimeSettingSpec(
        key="confirmations.ttl_seconds",
        label="Срок жизни подтверждения",
        description=(
            "Сколько секунд опасное действие ждёт решения. "
            "После этого запрос автоматически истекает."
        ),
        category="Подтверждения",
        type="integer",
        default=settings.confirmation_ttl_seconds,
        minimum=30,
        maximum=3600,
    ),
    RuntimeSettingSpec(
        key="confirmations.allow_self_approval",
        label="Разрешать подтверждать свои запросы",
        description=(
            "Если выключено, администратор не сможет одобрить действие, "
            "которое запросил сам. Нужен второй администратор."
        ),
        category="Подтверждения",
        type="boolean",
        default=settings.allow_self_approval,
        requires_restart=False,
    ),
    RuntimeSettingSpec(
        key="sessions.ttl_hours",
        label="Максимальный срок сессии",
        description=(
            "Через сколько часов сессия истекает независимо от активности. "
            "Применяется к новым сессиям; существующие сохраняют прежний срок."
        ),
        category="Сессии",
        type="integer",
        default=settings.session_ttl_hours,
        minimum=1,
        maximum=720,
        requires_restart=False,
    ),
    RuntimeSettingSpec(
        key="sessions.idle_hours",
        label="Таймаут бездействия",
        description=(
            "Сессия завершается, если с последнего запроса прошло больше "
            "указанного числа часов. Применяется сразу ко всем сессиям."
        ),
        category="Сессии",
        type="integer",
        default=settings.session_idle_hours,
        minimum=1,
        maximum=168,
        requires_restart=False,
    ),
    RuntimeSettingSpec(
        key="ollama.base_url",
        label="Адрес Ollama",
        description=(
            "Базовый URL локального сервера Ollama, например "
            "http://127.0.0.1:11434. Модуль чата использует его без рестарта."
        ),
        category="Ollama",
        type="string",
        default=settings.ollama_base_url,
        max_length=255,
        requires_restart=False,
    ),
    RuntimeSettingSpec(
        key="backups.retention",
        label="Сколько копий хранить",
        description=(
            "После создания новой копии более старые удаляются, чтобы "
            "каталог data/backups не рос бесконечно."
        ),
        category="Резервные копии",
        type="integer",
        default=14,
        minimum=1,
        maximum=100,
        requires_restart=False,
    ),
)

SPECS_BY_KEY = {spec.key: spec for spec in SPECS}


def _invalid(spec: RuntimeSettingSpec, message: str) -> AppError:
    return AppError("INVALID_SETTING_VALUE", f"{spec.label}: {message}", 422)


def validate_value(spec: RuntimeSettingSpec, value: Any) -> Any:
    """Проверяет и нормализует значение настройки."""
    if spec.type == "boolean":
        if not isinstance(value, bool):
            raise _invalid(spec, "ожидается boolean")
        return value

    if spec.type == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise _invalid(spec, "ожидается целое число")
        if spec.minimum is not None and value < spec.minimum:
            raise _invalid(spec, f"минимальное значение — {spec.minimum}")
        if spec.maximum is not None and value > spec.maximum:
            raise _invalid(spec, f"максимальное значение — {spec.maximum}")
        return value

    if spec.type == "string":
        if not isinstance(value, str):
            raise _invalid(spec, "ожидается строка")
        value = value.strip()
        if not value:
            raise _invalid(spec, "значение не может быть пустым")
        if spec.max_length is not None and len(value) > spec.max_length:
            raise _invalid(spec, f"не длиннее {spec.max_length} символов")
        if spec.key == "ollama.base_url":
            parsed = urlparse(value)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise _invalid(spec, "нужен URL вида http://127.0.0.1:11434")
            if parsed.username or parsed.password:
                raise _invalid(spec, "учётные данные в URL не допускаются")
            if parsed.query or parsed.fragment:
                raise _invalid(spec, "query и fragment в URL не допускаются")
        return value

    raise AppError("INVALID_SETTING_VALUE", "Неизвестный тип настройки", 500)


async def get_value(session: AsyncSession, key: str) -> Any:
    spec = SPECS_BY_KEY.get(key)
    if spec is None:
        raise AppError("UNKNOWN_SETTING", f"Неизвестная настройка: {key}", 422)
    row = await session.get(Setting, key)
    raw = row.value_json if row is not None else spec.default
    try:
        return validate_value(spec, raw)
    except AppError:
        # Повреждённое значение не должно ронять запросы: используем default.
        return spec.default


async def get_int(session: AsyncSession, key: str) -> int:
    value = await get_value(session, key)
    return int(value)


async def get_bool(session: AsyncSession, key: str) -> bool:
    value = await get_value(session, key)
    return bool(value)


async def get_str(session: AsyncSession, key: str) -> str:
    value = await get_value(session, key)
    return str(value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


async def items_view(session: AsyncSession) -> list[dict[str, Any]]:
    """Возвращает описание настроек и их действующие значения."""
    rows = {
        row.key: row
        for row in (
            await session.execute(
                select(Setting).where(Setting.key.in_(SPECS_BY_KEY))
            )
        ).scalars()
    }
    result: list[dict[str, Any]] = []
    for spec in SPECS:
        row = rows.get(spec.key)
        raw = row.value_json if row is not None else spec.default
        try:
            value = validate_value(spec, raw)
        except AppError:
            value = spec.default
        result.append(
            {
                "key": spec.key,
                "label": spec.label,
                "description": spec.description,
                "category": spec.category,
                "type": spec.type,
                "default": spec.default,
                "value": value,
                "is_set": row is not None,
                "minimum": spec.minimum,
                "maximum": spec.maximum,
                "max_length": spec.max_length,
                "requires_restart": spec.requires_restart,
                "updated_at": _iso(row.updated_at) if row is not None else None,
            }
        )
    return result


async def update_values(
    session: AsyncSession,
    values: dict[str, Any],
    *,
    updated_by: str | None,
) -> list[str]:
    """Записывает значения. None удаляет строку и возвращает default."""
    unknown = sorted(set(values) - set(SPECS_BY_KEY))
    if unknown:
        raise AppError(
            "UNKNOWN_SETTING",
            "Неизвестные настройки: " + ", ".join(unknown),
            422,
        )

    changed: list[str] = []
    for key, raw_value in values.items():
        spec = SPECS_BY_KEY[key]
        row = await session.get(Setting, key)

        if raw_value is None:
            if row is not None:
                await session.delete(row)
                changed.append(key)
            continue

        value = validate_value(spec, raw_value)
        if row is None:
            session.add(
                Setting(
                    key=key,
                    value_json=value,
                    updated_by=updated_by,
                )
            )
        else:
            row.value_json = value
            row.updated_by = updated_by
            row.updated_at = utcnow()
        changed.append(key)

    await session.flush()
    return changed


__all__ = [
    "SPECS",
    "SPECS_BY_KEY",
    "RuntimeSettingSpec",
    "get_bool",
    "get_int",
    "get_str",
    "get_value",
    "items_view",
    "update_values",
    "validate_value",
]
