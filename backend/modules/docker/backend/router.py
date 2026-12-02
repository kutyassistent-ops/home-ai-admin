"""API модуля Docker.

Чтение списка контейнеров, состояния и логов доступно роли с
``docker.read``. Перезапуск — отдельная операция: она создаёт
подтверждение ``docker.restart`` и выполняется только после решения
администратора.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.confirmations import (
    ActionContext,
    create_confirmation,
    register_action,
)
from backend.core.db import get_session
from backend.core.errors import AppError
from backend.core.security import AuthContext, require_permission

from .client import DockerClient, describe_config, load_config

router = APIRouter()


async def _restart(context: ActionContext) -> dict[str, Any]:
    container_id = context.payload.get("container_id")
    if not isinstance(container_id, str) or not container_id:
        raise AppError(
            "INVALID_PAYLOAD",
            "В подтверждении отсутствует container_id",
            422,
        )
    config = await load_config(context.session)
    if not config.allow_restart:
        raise AppError(
            "DOCKER_RESTART_DISABLED",
            "Перезапуск контейнеров запрещён в настройках модуля",
            409,
        )
    await DockerClient(config).restart(container_id)
    return {
        "restarted": True,
        "container_id": container_id,
        "name": context.payload.get("name"),
    }


register_action(
    module_id="docker",
    action="docker.restart",
    permission="docker.restart",
    handler=_restart,
    title="Перезапустить контейнер Docker",
    description=(
        "Отправляет Docker команду restart. Контейнер будет остановлен "
        "и запущен снова; кратковременный простой сервиса неизбежен."
    ),
    access_level="danger",
)


@router.get("/info")
async def docker_info(
    auth: AuthContext = Depends(require_permission("docker.read", module_id="docker")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = await describe_config(session)
    return {
        "module": "docker",
        "user": auth.user.username,
        "can_restart": auth.has_permission("docker.restart"),
        **config,
    }


@router.get("/status")
async def docker_status(
    auth: AuthContext = Depends(require_permission("docker.read", module_id="docker")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    client = DockerClient(await load_config(session))
    return {"daemon": await client.info()}


@router.get("/containers")
async def docker_containers(
    auth: AuthContext = Depends(require_permission("docker.read", module_id="docker")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    client = DockerClient(await load_config(session))
    containers = await client.containers()
    return {"containers": containers, "total": len(containers)}


@router.get("/containers/{ref}")
async def docker_container(
    ref: str,
    tail: int = Query(default=100, ge=10, le=1000),
    auth: AuthContext = Depends(require_permission("docker.read", module_id="docker")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    client = DockerClient(await load_config(session))
    container = await client.container(ref)
    container_id = container.get("id") or ref
    logs, truncated = await client.logs(str(container_id), tail)
    return {
        "container": container,
        "logs": logs,
        "log_truncated": truncated,
    }


@router.get("/containers/{ref}/logs")
async def docker_container_logs(
    ref: str,
    tail: int = Query(default=100, ge=10, le=1000),
    auth: AuthContext = Depends(require_permission("docker.read", module_id="docker")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    client = DockerClient(await load_config(session))
    logs, truncated = await client.logs(ref, tail)
    return {"logs": logs, "truncated": truncated}


@router.post("/containers/{ref}/restart", status_code=202)
async def docker_restart(
    ref: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("docker.restart", module_id="docker")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    config = await load_config(session)
    if not config.allow_restart:
        raise AppError(
            "DOCKER_RESTART_DISABLED",
            "Перезапуск контейнеров запрещён в настройках модуля",
            409,
        )

    container = await DockerClient(config).container(ref)
    container_id = container.get("id")
    if not isinstance(container_id, str) or not container_id:
        raise AppError(
            "DOCKER_INVALID_RESPONSE",
            "Docker не вернул идентификатор контейнера",
            502,
        )
    name = str(container.get("name") or ref)

    row = await create_confirmation(
        session,
        auth=auth,
        module_id="docker",
        action="docker.restart",
        payload={"container_id": container_id, "name": name},
        request=request,
        title=f"Перезапустить контейнер {name}",
        description=(
            f"Контейнер {name} будет остановлен и запущен снова. "
            "Сервис внутри контейнера кратковременно станет недоступен."
        ),
    )
    return await service.serialize(session, row)


__all__ = ["router"]
