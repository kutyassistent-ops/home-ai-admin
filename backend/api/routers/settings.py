"""Глобальные настройки приложения (key/value).

Используются для параметров, которые администратор меняет без
перезапуска. Секреты здесь не хранятся — для них есть secrets.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit
from ...core.db import get_session
from ...core.errors import AppError
from ...core.models import Setting, utcnow
from ...core.security import AuthContext, require_permission

router = APIRouter(prefix="/api/settings", tags=["settings"])

KEY_RE = re.compile(r"^[a-z][a-z0-9_.]{0,127}$")
MAX_VALUE_BYTES = 32 * 1024


class SettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, Any] = Field(default_factory=dict)


@router.get("")
async def get_settings(
    auth: AuthContext = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (await session.execute(select(Setting))).scalars()
    return {
        "values": {row.key: row.value_json for row in rows},
    }


@router.put("")
async def put_settings(
    body: SettingsUpdateRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    import json

    for key, value in body.values.items():
        if not KEY_RE.fullmatch(key):
            raise AppError("INVALID_SETTING_KEY", f"Некорректный ключ: {key!r}", 422)
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise AppError(
                "INVALID_SETTING_VALUE", f"{key}: значение не сериализуется", 422
            ) from exc
        if len(encoded.encode("utf-8")) > MAX_VALUE_BYTES:
            raise AppError("INVALID_SETTING_VALUE", f"{key}: значение слишком большое", 422)

        row = await session.get(Setting, key)
        if row is None:
            session.add(
                Setting(
                    key=key,
                    value_json=value,
                    updated_by=auth.user.id,
                )
            )
        else:
            row.value_json = value
            row.updated_by = auth.user.id
            row.updated_at = utcnow()

    await audit.record(
        session,
        module_id="core",
        action="settings.update",
        result="success",
        request=request,
        details={"changed_keys": sorted(body.values)},
    )
    await session.commit()

    rows = (await session.execute(select(Setting))).scalars()
    return {"values": {row.key: row.value_json for row in rows}}


__all__ = ["router"]
