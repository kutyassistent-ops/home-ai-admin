"""Чтение и валидация настроек модулей.

Секретные значения никогда не возвращаются клиенту: API отдаёт только
флаг is_set. Запись секрета сразу шифрует его и сохраняет ссылку
secrets.id в module_settings.secret_id.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .errors import AppError
from .manifest import SettingSpec
from .models import ModuleSetting, utcnow
from .module_registry import LoadedModule
from .secrets import get_secret_value, set_secret

MAX_VALUE_BYTES = 32 * 1024


def _validate_value(spec: SettingSpec, value: Any) -> Any:
    if value is None:
        if spec.required:
            raise AppError(
                "SETTING_REQUIRED", f"Настройка {spec.key!r} обязательна", 422
            )
        return None

    if spec.type == "string":
        if not isinstance(value, str):
            raise AppError("INVALID_SETTING", f"{spec.key}: ожидается строка", 422)
        if len(value) > 8192:
            raise AppError("INVALID_SETTING", f"{spec.key}: слишком длинное значение", 422)
        return value
    if spec.type == "secret":
        if not isinstance(value, str) or not value:
            raise AppError("INVALID_SETTING", f"{spec.key}: ожидается непустая строка", 422)
        if len(value) > 8192:
            raise AppError("INVALID_SETTING", f"{spec.key}: слишком длинный секрет", 422)
        return value
    if spec.type == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise AppError("INVALID_SETTING", f"{spec.key}: ожидается целое число", 422)
        return value
    if spec.type == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise AppError("INVALID_SETTING", f"{spec.key}: ожидается число", 422)
        return value
    if spec.type == "boolean":
        if not isinstance(value, bool):
            raise AppError("INVALID_SETTING", f"{spec.key}: ожидается boolean", 422)
        return value
    if spec.type == "json":
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise AppError(
                "INVALID_SETTING", f"{spec.key}: значение не сериализуется в JSON", 422
            ) from exc
        if len(encoded.encode("utf-8")) > MAX_VALUE_BYTES:
            raise AppError("INVALID_SETTING", f"{spec.key}: слишком большое значение", 422)
        return value
    raise AppError("INVALID_SETTING", f"Неизвестный тип настройки: {spec.type}", 500)


async def settings_view(
    session: AsyncSession, module: LoadedModule
) -> list[dict[str, Any]]:
    rows = {
        row.key: row
        for row in (
            await session.execute(
                select(ModuleSetting).where(ModuleSetting.module_id == module.id)
            )
        ).scalars()
    }
    result: list[dict[str, Any]] = []
    for spec in module.manifest.settings:
        row = rows.get(spec.key)
        result.append(
            {
                "key": spec.key,
                "type": spec.type,
                "label": spec.label,
                "description": spec.description,
                "required": spec.required,
                "is_set": bool(row and (row.value_json is not None or row.secret_id)),
                "value": None if spec.type == "secret" else (row.value_json if row else None),
            }
        )
    return result


async def update_settings(
    session: AsyncSession,
    *,
    module: LoadedModule,
    values: dict[str, Any],
    updated_by: str | None,
) -> list[str]:
    specs = {spec.key: spec for spec in module.manifest.settings}
    unknown = sorted(set(values) - set(specs))
    if unknown:
        raise AppError(
            "UNKNOWN_SETTING",
            "Неизвестные настройки: " + ", ".join(unknown),
            422,
        )

    changed: list[str] = []
    for key, raw_value in values.items():
        spec = specs[key]
        value = _validate_value(spec, raw_value)

        row = (
            await session.execute(
                select(ModuleSetting).where(
                    ModuleSetting.module_id == module.id,
                    ModuleSetting.key == key,
                )
            )
        ).scalar_one_or_none()

        if value is None:
            if row is not None:
                await session.delete(row)
                changed.append(key)
            continue

        if spec.type == "secret":
            secret = await set_secret(
                session,
                module_id=module.id,
                name=f"setting:{key}",
                value=value,
                created_by=updated_by,
            )
            if row is None:
                row = ModuleSetting(
                    module_id=module.id,
                    key=key,
                    value_json=None,
                    secret_id=secret.id,
                    updated_by=updated_by,
                )
                session.add(row)
            else:
                row.value_json = None
                row.secret_id = secret.id
                row.updated_by = updated_by
                row.updated_at = utcnow()
        else:
            if row is None:
                row = ModuleSetting(
                    module_id=module.id,
                    key=key,
                    value_json=value,
                    secret_id=None,
                    updated_by=updated_by,
                )
                session.add(row)
            else:
                row.value_json = value
                row.secret_id = None
                row.updated_by = updated_by
                row.updated_at = utcnow()
        changed.append(key)

    await session.flush()
    return changed


async def get_setting(session: AsyncSession, module_id: str, key: str) -> Any:
    row = (
        await session.execute(
            select(ModuleSetting).where(
                ModuleSetting.module_id == module_id,
                ModuleSetting.key == key,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    if row.secret_id:
        return await get_secret_value(session, row.secret_id)
    return row.value_json


__all__ = ["get_setting", "settings_view", "update_settings"]
