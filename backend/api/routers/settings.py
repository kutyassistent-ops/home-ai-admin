"""Глобальные настройки приложения (key/value).

Используются для параметров, которые администратор меняет без
перезапуска. Список допустимых ключей и проверка типов находятся в
core/runtime_settings.py. Секреты здесь не хранятся.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import audit
from ...core.db import get_session
from ...core.runtime_settings import items_view, update_values
from ...core.security import AuthContext, require_permission

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, object] = Field(default_factory=dict)


def _payload(items: list[dict]) -> dict:
    return {
        "items": items,
        "values": {item["key"]: item["value"] for item in items},
    }


@router.get("")
async def get_settings(
    auth: AuthContext = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return _payload(await items_view(session))


@router.put("")
async def put_settings(
    body: SettingsUpdateRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("settings.manage")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    changed = await update_values(
        session,
        body.values,
        updated_by=auth.user.id,
    )
    await audit.record(
        session,
        module_id="core",
        action="settings.update",
        result="success",
        request=request,
        details={"changed_keys": sorted(changed)},
    )
    await session.commit()
    return _payload(await items_view(session))


__all__ = ["router"]
