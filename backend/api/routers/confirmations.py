"""API подтверждений.

Создание запроса доступно любому пользователю с нужным разрешением
на конкретное действие. Подтверждение и отклонение — только роли с
confirmations.approve (обычно администратор).
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import confirmations as service
from ...core.db import get_session
from ...core.errors import forbidden
from ...core.module_registry import registry
from ...core.security import AuthContext, get_auth, require_permission
from ..schemas import ConfirmationCreateRequest, DecisionRequest

router = APIRouter(prefix="/api/confirmations", tags=["confirmations"])

ConfirmationStatus = Literal[
    "pending",
    "approved",
    "rejected",
    "executing",
    "executed",
    "failed",
    "expired",
    "cancelled",
]


@router.get("/actions")
async def available_actions(auth: AuthContext = Depends(get_auth)) -> dict:
    items = []
    for spec in service.list_actions():
        if not registry.is_available(spec.module_id):
            continue
        if not spec.allow_generic_request:
            continue
        if not auth.has_permission(spec.permission):
            continue
        items.append(
            {
                "module_id": spec.module_id,
                "action": spec.action,
                "permission": spec.permission,
                "title": spec.title,
                "description": spec.description,
                "access_level": spec.access_level,
            }
        )
    return {"actions": items}


@router.post("", status_code=201)
async def create_confirmation(
    body: ConfirmationCreateRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    spec = service.get_action(body.module_id, body.action)
    if spec is not None and not spec.allow_generic_request:
        raise forbidden(
            "Это действие создаётся только через API соответствующего модуля"
        )
    row = await service.create_confirmation(
        session,
        auth=auth,
        module_id=body.module_id,
        action=body.action,
        payload=body.payload,
        request=request,
        title=body.title,
        description=body.description,
        ttl_seconds=body.ttl_seconds,
    )
    return await service.serialize(session, row)


@router.get("")
async def list_confirmations(
    status: ConfirmationStatus | None = None,
    module_id: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_permission("confirmations.read")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = await service.list_confirmations(
        session,
        auth=auth,
        status=status,
        module_id=module_id,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [await service.serialize(session, row) for row in rows],
        "limit": limit,
        "offset": offset,
    }


@router.get("/{confirmation_id}")
async def get_confirmation(
    confirmation_id: str,
    auth: AuthContext = Depends(require_permission("confirmations.read")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await service.get_confirmation(session, confirmation_id)
    if not service.can_view(auth, row):
        raise forbidden("Нет доступа к этому подтверждению")
    return await service.serialize(session, row)


@router.post("/{confirmation_id}/approve")
async def approve_confirmation(
    confirmation_id: str,
    body: DecisionRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("confirmations.approve")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await service.decide(
        session,
        confirmation_id=confirmation_id,
        auth=auth,
        approve=True,
        comment=body.comment,
        request=request,
    )
    return await service.serialize(session, row)


@router.post("/{confirmation_id}/reject")
async def reject_confirmation(
    confirmation_id: str,
    body: DecisionRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("confirmations.approve")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await service.decide(
        session,
        confirmation_id=confirmation_id,
        auth=auth,
        approve=False,
        comment=body.comment,
        request=request,
    )
    return await service.serialize(session, row)


@router.post("/{confirmation_id}/cancel")
async def cancel_confirmation(
    confirmation_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await service.cancel(
        session,
        confirmation_id=confirmation_id,
        auth=auth,
        request=request,
    )
    return await service.serialize(session, row)


__all__ = ["router"]
