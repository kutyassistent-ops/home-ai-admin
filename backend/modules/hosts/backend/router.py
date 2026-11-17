"""API модуля hosts.

Инвентарь, учётные данные, белый список команд и выполнение по SSH/WinRM.
Изменения инвентаря и whitelist проходят через подтверждение. Секреты
принимаются отдельным admin-only запросом, сразу шифруются и никогда не
возвращаются клиенту.
"""

from __future__ import annotations

from time import monotonic
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import audit
from backend.core import confirmations as service
from backend.core import secrets as secrets_service
from backend.core.confirmations import ActionContext, create_confirmation, register_action
from backend.core.db import get_session
from backend.core.errors import AppError, conflict
from backend.core.models import CommandWhitelist, Host
from backend.core.security import AuthContext, require_permission

from . import executor
from .models import (
    CredentialRequest,
    ExecutionRequest,
    HostCreate,
    HostUpdate,
    TrustRequest,
    WhitelistCreate,
    WhitelistUpdate,
    update_values,
)

router = APIRouter()

PROBE_FINGERPRINT_TTL_SECONDS = 300
# host_id -> (отпечаток, адрес, порт, момент истечения).
# Кэш намеренно в памяти процесса: после перезапуска или смены узла
# администратор обязан проверить ключ заново. MVP работает в одном
# процессе Uvicorn, поэтому общего хранилища не требуется.
_probe_cache: dict[str, tuple[str, str, int, float]] = {}


def _remember_probe(host: Host, fingerprint: str) -> None:
    now = monotonic()
    _probe_cache[host.id] = (
        fingerprint,
        host.address,
        host.port or 22,
        now + PROBE_FINGERPRINT_TTL_SECONDS,
    )
    for key, (_, _, _, expires_at) in list(_probe_cache.items()):
        if expires_at <= now:
            _probe_cache.pop(key, None)


def _consume_probe(host: Host, fingerprint: str) -> bool:
    """Принимает только свежий отпечаток, полученный при проверке этого узла."""
    record = _probe_cache.get(host.id)
    if record is None:
        return False
    cached_fingerprint, address, port, expires_at = record
    if expires_at <= monotonic():
        _probe_cache.pop(host.id, None)
        return False
    if (
        cached_fingerprint != fingerprint
        or address != host.address
        or port != (host.port or 22)
    ):
        return False
    _probe_cache.pop(host.id, None)
    return True


def _forget_probe(host_id: str) -> None:
    _probe_cache.pop(host_id, None)



def _options(host: Host) -> dict[str, Any]:
    return dict(host.options_json or {})


def _host_view(host: Host) -> dict[str, Any]:
    options = _options(host)
    return {
        "id": host.id,
        "name": host.name,
        "address": host.address,
        "kind": host.kind,
        "port": host.port,
        "username": host.username,
        "access_level": host.access_level,
        "verify_tls": host.verify_tls,
        "enabled": host.enabled,
        "tags": list(host.tags or []),
        "has_secret": bool(host.secret_id),
        "has_credential": bool(host.secret_id),
        "auth_method": options.get("auth_method", "password"),
        "ssh_fingerprint": options.get("ssh_fingerprint"),
        "winrm_scheme": (
            options.get("winrm_scheme") or "https"
            if host.kind == "winrm"
            else None
        ),
        "last_seen_at": host.last_seen_at.isoformat() if host.last_seen_at else None,
    }


def _host_snapshot(host: Host) -> dict[str, Any]:
    """Фиксирует параметры подключения для подтверждения.

    Подтверждение выполняется только на том же хосте с теми же
    сетевыми параметрами, ключом и способом аутентификации.
    """
    options = _options(host)
    return {
        "address": host.address,
        "port": host.port,
        "kind": host.kind,
        "username": host.username,
        "verify_tls": host.verify_tls,
        "enabled": host.enabled,
        "access_level": host.access_level,
        "credential_id": host.secret_id,
        "auth_method": options.get("auth_method", "password"),
        "ssh_fingerprint": options.get("ssh_fingerprint"),
        "winrm_scheme": options.get("winrm_scheme"),
    }


def _whitelist_snapshot(plan: executor.ExecutionPlan) -> dict[str, Any]:
    return {
        "id": plan.whitelist_id,
        "pattern": plan.whitelist_pattern,
        "access_level": plan.whitelist_access_level,
    }


def _credential_view(host: Host) -> dict[str, Any]:
    return {
        "host_id": host.id,
        "has_credential": bool(host.secret_id),
        "auth_method": _options(host).get("auth_method", "password"),
    }


def _whitelist_view(entry: CommandWhitelist) -> dict[str, Any]:
    return {
        "id": entry.id,
        "module_id": entry.module_id,
        "host_id": entry.host_id,
        "pattern": entry.pattern,
        "description": entry.description,
        "access_level": entry.access_level,
        "enabled": entry.enabled,
        "created_by": entry.created_by,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
    }


def _is_hosts_whitelist(entry: CommandWhitelist) -> bool:
    """Не даём модулю hosts менять шаблоны других модулей."""
    return entry.module_id in (None, "hosts")


async def _get_hosts_whitelist(
    session: AsyncSession, entry_id: int
) -> CommandWhitelist:
    entry = await session.get(CommandWhitelist, entry_id)
    if entry is None or not _is_hosts_whitelist(entry):
        raise AppError("WHITELIST_NOT_FOUND", "Шаблон не найден", 404)
    return entry


def _output_view(output: executor.CommandOutput) -> dict[str, Any]:
    return {
        "stdout": output.stdout,
        "stderr": output.stderr,
        "exit_status": output.exit_status,
        "truncated": output.truncated,
        "duration_ms": output.duration_ms,
    }


async def _ensure_name_free(
    session: AsyncSession, name: str, *, except_id: str | None = None
) -> None:
    stmt = select(Host.id).where(Host.name == name)
    if except_id:
        stmt = stmt.where(Host.id != except_id)
    if (await session.execute(stmt)).scalar_one_or_none() is not None:
        raise conflict("Хост с таким именем уже существует")


async def _clear_credential(session: AsyncSession, host: Host) -> bool:
    secret_id = host.secret_id
    if not secret_id:
        return False
    host.secret_id = None
    await session.flush()
    await secrets_service.delete_secret(session, secret_id)
    await session.flush()
    return True


async def _create_host(context: ActionContext) -> dict[str, Any]:
    data = HostCreate.model_validate(context.payload)
    await _ensure_name_free(context.session, data.name)
    host = Host(
        name=data.name,
        address=data.address,
        kind=data.kind,
        port=data.port,
        username=data.username,
        access_level=data.access_level,
        verify_tls=data.verify_tls,
        enabled=data.enabled,
        tags=data.tags,
        options_json=(
            {"winrm_scheme": data.winrm_scheme} if data.kind == "winrm" else {}
        ),
    )
    context.session.add(host)
    await context.session.flush()
    return {"host_id": host.id, "name": host.name}


async def _update_host(context: ActionContext) -> dict[str, Any]:
    payload = dict(context.payload)
    host_id = str(payload.pop("host_id", ""))
    if not host_id:
        raise AppError("INVALID_PAYLOAD", "Не указан host_id", 422)
    body = HostUpdate.model_validate(payload)
    values = update_values(body)
    if not values:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    host = await context.session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    if "name" in values and values["name"] != host.name:
        await _ensure_name_free(context.session, values["name"], except_id=host.id)

    winrm_scheme = values.pop("winrm_scheme", None)
    target_fields = ("address", "port", "kind", "username")
    target_changed = any(
        key in values and values[key] != getattr(host, key) for key in target_fields
    )
    if target_changed:
        # Смена адреса, порта, типа или пользователя может перенаправить
        # сохранённый секрет другому узлу. Требуем ввести его заново.
        await _clear_credential(context.session, host)
        options = _options(host)
        options.pop("ssh_fingerprint", None)
        options.pop("auth_method", None)
        host.options_json = options
        _forget_probe(host.id)

    for key, value in values.items():
        setattr(host, key, value)

    options = _options(host)
    if winrm_scheme is not None:
        options["winrm_scheme"] = winrm_scheme
    if host.kind != "winrm":
        options.pop("winrm_scheme", None)
    host.options_json = options

    await context.session.flush()
    return {
        "host_id": host.id,
        "name": host.name,
        "credentials_cleared": target_changed,
        "trust_cleared": target_changed,
    }


async def _delete_host(context: ActionContext) -> dict[str, Any]:
    host_id = str(context.payload.get("host_id", ""))
    host = await context.session.get(Host, host_id)
    if host is None:
        # Идемпотентность: повторное удаление считается успехом.
        return {"host_id": host_id, "deleted": False}
    name = host.name
    await _clear_credential(context.session, host)
    _forget_probe(host.id)
    await context.session.delete(host)
    await context.session.flush()
    return {"host_id": host_id, "name": name, "deleted": True}


async def _create_whitelist(context: ActionContext) -> dict[str, Any]:
    data = WhitelistCreate.model_validate(context.payload)
    if data.host_id and await context.session.get(Host, data.host_id) is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    entry = CommandWhitelist(
        module_id="hosts",
        host_id=data.host_id,
        pattern=data.pattern,
        description=data.description,
        access_level=data.access_level,
        enabled=data.enabled,
        created_by=context.confirmation.requested_by,
    )
    context.session.add(entry)
    await context.session.flush()
    return {
        "whitelist_id": entry.id,
        "pattern": entry.pattern,
        "access_level": entry.access_level,
    }


async def _update_whitelist(context: ActionContext) -> dict[str, Any]:
    payload = dict(context.payload)
    entry_id = payload.pop("entry_id", None)
    if not isinstance(entry_id, int):
        raise AppError("INVALID_PAYLOAD", "Не указан entry_id", 422)
    body = WhitelistUpdate.model_validate(payload)
    values = body.model_dump(exclude_unset=True)
    if not values:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)

    entry = await _get_hosts_whitelist(context.session, entry_id)
    if values.get("host_id") and await context.session.get(
        Host, values["host_id"]
    ) is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    for key, value in values.items():
        setattr(entry, key, value)
    await context.session.flush()
    return {"whitelist_id": entry.id, "pattern": entry.pattern}


async def _delete_whitelist(context: ActionContext) -> dict[str, Any]:
    entry_id = context.payload.get("entry_id")
    if not isinstance(entry_id, int):
        raise AppError("INVALID_PAYLOAD", "Не указан entry_id", 422)
    entry = await context.session.get(CommandWhitelist, entry_id)
    if entry is None:
        return {"whitelist_id": entry_id, "deleted": False}
    if not _is_hosts_whitelist(entry):
        raise AppError("WHITELIST_NOT_FOUND", "Шаблон не найден", 404)
    pattern = entry.pattern
    await context.session.delete(entry)
    await context.session.flush()
    return {"whitelist_id": entry_id, "pattern": pattern, "deleted": True}


async def _execute_action(context: ActionContext) -> dict[str, Any]:
    payload = dict(context.payload)
    host_id = str(payload.pop("host_id", ""))
    host_snapshot = payload.pop("host_snapshot", None)
    whitelist_snapshot = payload.pop("whitelist_snapshot", None)
    body = ExecutionRequest.model_validate(payload)
    host = await context.session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)

    # Повторная проверка: подтверждение должно относиться к тому же
    # хосту, сетевому узлу, ключу и шаблону whitelist, что и при запросе.
    plan = await executor.plan_execution(context.session, host, body.command)
    if host_snapshot != _host_snapshot(host):
        raise AppError(
            "CONFIRMATION_STALE",
            "Параметры хоста изменились после создания подтверждения; "
            "запросите действие заново",
            409,
        )
    if whitelist_snapshot != _whitelist_snapshot(plan):
        raise AppError(
            "CONFIRMATION_STALE",
            "Шаблон whitelist изменился после создания подтверждения; "
            "запросите действие заново",
            409,
        )
    if executor.access_rank(plan.access_level) > executor.access_rank(
        context.confirmation.access_level
    ):
        raise AppError(
            "CONFIRMATION_LEVEL_CHANGED",
            "Уровень опасности действия вырос после подтверждения; "
            "запросите действие заново",
            409,
        )

    output = await executor.execute_host_command(
        context.session,
        host,
        plan.command,
        body.timeout_seconds,
    )
    await audit.record(
        context.session,
        module_id="hosts",
        action="hosts.execute",
        result="success",
        request=context.request,
        user_id=context.approver_id,
        target=host.id,
        access_level=plan.access_level,
        details={
            "host_id": host.id,
            "command": plan.command,
            "whitelist_id": plan.whitelist_id,
            "exit_status": output.exit_status,
            "duration_ms": output.duration_ms,
            "stdout_bytes": len(output.stdout.encode("utf-8")),
            "stderr_bytes": len(output.stderr.encode("utf-8")),
        },
        confirmation_id=context.confirmation.id,
    )
    return {
        "host_id": host.id,
        "host_name": host.name,
        "command": plan.command,
        "access_level": plan.access_level,
        "whitelist_id": plan.whitelist_id,
        **_output_view(output),
    }


register_action(
    module_id="hosts",
    action="hosts.create",
    permission="hosts.create",
    handler=_create_host,
    title="Добавить хост",
    description="Создаёт запись в инвентаре хостов.",
    access_level="confirm",
)

register_action(
    module_id="hosts",
    action="hosts.update",
    permission="hosts.update",
    handler=_update_host,
    title="Изменить хост",
    description="Обновляет параметры подключения хоста.",
    access_level="confirm",
)

register_action(
    module_id="hosts",
    action="hosts.delete",
    permission="hosts.delete",
    handler=_delete_host,
    title="Удалить хост",
    description="Удаляет хост, его секрет и связанные шаблоны whitelist.",
    access_level="danger",
)

register_action(
    module_id="hosts",
    action="hosts.whitelist_create",
    permission="hosts.whitelist_create",
    handler=_create_whitelist,
    title="Добавить команду в whitelist",
    description="Разрешает команды, полностью совпадающие с регулярным выражением.",
    access_level="danger",
)

register_action(
    module_id="hosts",
    action="hosts.whitelist_update",
    permission="hosts.whitelist_update",
    handler=_update_whitelist,
    title="Изменить команду в whitelist",
    description="Меняет шаблон, область действия или уровень доступа.",
    access_level="danger",
)

register_action(
    module_id="hosts",
    action="hosts.whitelist_delete",
    permission="hosts.whitelist_delete",
    handler=_delete_whitelist,
    title="Удалить команду из whitelist",
    description="Запрещает выполнение команд по этому шаблону.",
    access_level="danger",
)

register_action(
    module_id="hosts",
    action="hosts.execute",
    permission="hosts.execute",
    handler=_execute_action,
    title="Выполнить команду на хосте",
    description="Запускает команду по SSH или WinRM после проверки whitelist.",
    access_level="confirm",
    allow_generic_request=False,
)


@router.get("/info")
async def hosts_info(
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    total = int((await session.execute(select(func.count(Host.id)))).scalar_one())
    enabled = int(
        (
            await session.execute(
                select(func.count(Host.id)).where(Host.enabled.is_(True))
            )
        ).scalar_one()
    )
    return {
        "module": "hosts",
        "user": auth.user.username,
        "total": total,
        "enabled": enabled,
        "kinds": ["ssh", "winrm", "routeros", "adguard", "http"],
        "permissions": sorted(auth.permissions),
        "can_create": auth.has_permission("hosts.create"),
        "can_update": auth.has_permission("hosts.update"),
        "can_delete": auth.has_permission("hosts.delete"),
        "can_execute": auth.has_permission("hosts.execute"),
        "can_manage_credentials": auth.has_permission("hosts.credentials"),
        "can_manage_whitelist": all(
            auth.has_permission(permission)
            for permission in (
                "hosts.whitelist_create",
                "hosts.whitelist_update",
                "hosts.whitelist_delete",
            )
        ),
    }


@router.get("/whitelist")
async def list_whitelist(
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (
        await session.execute(
            select(CommandWhitelist)
            .where(
                or_(
                    CommandWhitelist.module_id.is_(None),
                    CommandWhitelist.module_id == "hosts",
                )
            )
            .order_by(
                CommandWhitelist.host_id,
                CommandWhitelist.id,
            )
        )
    ).scalars()
    return {"entries": [_whitelist_view(entry) for entry in rows]}


@router.post("/whitelist", status_code=202)
async def create_whitelist(
    body: WhitelistCreate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.whitelist_create", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if body.host_id and await session.get(Host, body.host_id) is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.whitelist_create",
        payload=body.model_dump(mode="json"),
        request=request,
        title="Добавить шаблон whitelist",
        description=body.pattern,
    )
    return await service.serialize(session, row)


@router.patch("/whitelist/{entry_id}", status_code=202)
async def update_whitelist(
    entry_id: int,
    body: WhitelistUpdate,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.whitelist_update", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    payload = body.model_dump(exclude_unset=True)
    if not payload:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)
    entry = await _get_hosts_whitelist(session, entry_id)
    if payload.get("host_id") and await session.get(Host, payload["host_id"]) is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.whitelist_update",
        payload={"entry_id": entry_id, **payload},
        request=request,
        title="Изменить шаблон whitelist",
        description=entry.pattern,
    )
    return await service.serialize(session, row)


@router.delete("/whitelist/{entry_id}", status_code=202)
async def delete_whitelist(
    entry_id: int,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.whitelist_delete", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    entry = await _get_hosts_whitelist(session, entry_id)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.whitelist_delete",
        payload={"entry_id": entry_id},
        request=request,
        title="Удалить шаблон whitelist",
        description=entry.pattern,
    )
    return await service.serialize(session, row)


@router.get("")
async def list_hosts(
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (await session.execute(select(Host).order_by(Host.name))).scalars()
    return {"hosts": [_host_view(host) for host in rows]}


@router.get("/{host_id}")
async def get_host(
    host_id: str,
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    return _host_view(host)


@router.post("", status_code=202)
async def create_host(
    body: HostCreate,
    request: Request,
    auth: AuthContext = Depends(require_permission("hosts.create", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.create",
        payload=body.model_dump(mode="json"),
        request=request,
        title=f"Добавить хост {body.name}",
        description=f"{body.kind} {body.address}",
    )
    return await service.serialize(session, row)


@router.patch("/{host_id}", status_code=202)
async def update_host(
    host_id: str,
    body: HostUpdate,
    request: Request,
    auth: AuthContext = Depends(require_permission("hosts.update", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    values = update_values(body)
    if not values:
        raise AppError("INVALID_PAYLOAD", "Нет полей для изменения", 422)
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.update",
        payload={"host_id": host_id, **values},
        request=request,
        title=f"Изменить хост {host.name}",
    )
    return await service.serialize(session, row)


@router.delete("/{host_id}", status_code=202)
async def delete_host(
    host_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("hosts.delete", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="hosts",
        action="hosts.delete",
        payload={"host_id": host_id},
        request=request,
        title=f"Удалить хост {host.name}",
        description=f"{host.kind} {host.address}",
    )
    return await service.serialize(session, row)


@router.get("/{host_id}/credential")
async def get_credential(
    host_id: str,
    auth: AuthContext = Depends(require_permission("hosts.read", module_id="hosts")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    return _credential_view(host)


@router.put("/{host_id}/credential")
async def set_credential(
    host_id: str,
    body: CredentialRequest,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.credentials", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Прямая запись секрета администратором.

    Секрет нельзя помещать в payload подтверждения: он попал бы в
    историю. Поэтому запись выполняется admin-only и фиксируется в аудите.
    """
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    if host.kind not in ("ssh", "winrm"):
        raise AppError(
            "HOST_KIND_UNSUPPORTED",
            "Учётные данные поддерживаются только для SSH и WinRM",
            422,
        )
    if body.auth_method == "key" and host.kind != "ssh":
        raise AppError(
            "HOST_AUTH_INVALID",
            "Ключ SSH допустим только для SSH-хоста",
            422,
        )
    if body.auth_method == "key":
        executor.validate_ssh_private_key(body.value)

    previous_secret_id = host.secret_id
    secret = await secrets_service.set_secret(
        session,
        module_id="hosts",
        name=f"host:{host.id}",
        value=body.value,
        created_by=auth.user.id,
    )
    host.secret_id = secret.id
    await session.flush()
    if previous_secret_id and previous_secret_id != secret.id:
        await secrets_service.delete_secret(session, previous_secret_id)
    options = _options(host)
    options["auth_method"] = body.auth_method
    host.options_json = options

    await audit.record(
        session,
        module_id="hosts",
        action="hosts.credential.set",
        result="success",
        request=request,
        target=host.id,
        access_level="danger",
        details={"host_id": host.id, "auth_method": body.auth_method},
    )
    await session.commit()
    return _credential_view(host)


@router.delete("/{host_id}/credential")
async def delete_credential(
    host_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.credentials", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    deleted = await _clear_credential(session, host)
    await audit.record(
        session,
        module_id="hosts",
        action="hosts.credential.delete",
        result="success",
        request=request,
        target=host.id,
        access_level="danger",
        details={"host_id": host.id, "deleted": deleted},
    )
    await session.commit()
    return {"host_id": host.id, "deleted": deleted, "has_credential": False}


@router.post("/{host_id}/probe")
async def probe_host_key(
    host_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.credentials", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    if host.kind != "ssh":
        raise AppError("HOST_KIND_UNSUPPORTED", "Проверка ключа доступна только для SSH", 422)

    options = _options(host)
    try:
        fingerprint = await executor.probe_ssh_host_key(host)
    except Exception as exc:
        await audit.record(
            session,
            module_id="hosts",
            action="hosts.probe",
            result="error",
            request=request,
            target=host.id,
            access_level="danger",
            error=str(exc),
            details={"host_id": host.id},
        )
        await session.commit()
        raise
    await audit.record(
        session,
        module_id="hosts",
        action="hosts.probe",
        result="success",
        request=request,
        target=host.id,
        access_level="danger",
        details={"host_id": host.id, "fingerprint": fingerprint},
    )
    await session.commit()
    _remember_probe(host, fingerprint)
    return {
        "host_id": host.id,
        "fingerprint": fingerprint,
        "trusted": options.get("ssh_fingerprint") == fingerprint,
    }


@router.put("/{host_id}/trust")
async def trust_host_key(
    host_id: str,
    body: TrustRequest,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.credentials", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    if host.kind != "ssh":
        raise AppError("HOST_KIND_UNSUPPORTED", "Доверие ключу доступно только для SSH", 422)

    if not _consume_probe(host, body.fingerprint):
        raise AppError(
            "TRUST_PROBE_REQUIRED",
            "Сначала проверьте ключ сервера: доверие принимается только для "
            "отпечатка, полученного при проверке этого узла за последние "
            f"{PROBE_FINGERPRINT_TTL_SECONDS // 60} минут",
            409,
        )

    options = _options(host)
    options["ssh_fingerprint"] = body.fingerprint
    host.options_json = options
    await audit.record(
        session,
        module_id="hosts",
        action="hosts.trust_key",
        result="success",
        request=request,
        target=host.id,
        access_level="danger",
        details={"host_id": host.id, "fingerprint": body.fingerprint},
    )
    await session.commit()
    return {"host_id": host.id, "fingerprint": body.fingerprint, "trusted": True}


@router.delete("/{host_id}/trust")
async def untrust_host_key(
    host_id: str,
    request: Request,
    auth: AuthContext = Depends(
        require_permission("hosts.credentials", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)
    options = _options(host)
    removed = options.pop("ssh_fingerprint", None)
    host.options_json = options
    await audit.record(
        session,
        module_id="hosts",
        action="hosts.untrust_key",
        result="success",
        request=request,
        target=host.id,
        access_level="danger",
        details={"host_id": host.id, "removed": bool(removed)},
    )
    await session.commit()
    return {"host_id": host.id, "trusted": False, "removed": bool(removed)}


@router.post("/{host_id}/execute")
async def execute_command(
    host_id: str,
    body: ExecutionRequest,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(
        require_permission("hosts.execute", module_id="hosts")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    host = await session.get(Host, host_id)
    if host is None:
        raise AppError("HOST_NOT_FOUND", "Хост не найден", 404)

    try:
        plan = await executor.plan_execution(session, host, body.command)
    except AppError as exc:
        await audit.record(
            session,
            module_id="hosts",
            action="hosts.execute",
            result="denied" if exc.status_code == 403 else "error",
            request=request,
            target=host.id,
            access_level=host.access_level,
            status_code=exc.status_code,
            details={"host_id": host.id, "command": body.command},
            error=exc.message,
        )
        await session.commit()
        raise

    if plan.requires_confirmation:
        row = await create_confirmation(
            session,
            auth=auth,
            module_id="hosts",
            action="hosts.execute",
            payload={
                "host_id": host.id,
                "command": plan.command,
                "timeout_seconds": body.timeout_seconds,
                "host_snapshot": _host_snapshot(host),
                "whitelist_snapshot": _whitelist_snapshot(plan),
            },
            request=request,
            title=f"Выполнить команду на {host.name}",
            description=f"{plan.command}\nШаблон whitelist #{plan.whitelist_id}",
            access_level=plan.access_level,
        )
        response.status_code = 202
        return {
            "executed": False,
            "confirmation": await service.serialize(session, row),
        }

    try:
        output = await executor.execute_host_command(
            session, host, plan.command, body.timeout_seconds
        )
    except Exception as exc:
        await audit.record(
            session,
            module_id="hosts",
            action="hosts.execute",
            result="error",
            request=request,
            target=host.id,
            access_level=plan.access_level,
            details={"host_id": host.id, "command": plan.command},
            error=str(exc),
        )
        await session.commit()
        raise

    await audit.record(
        session,
        module_id="hosts",
        action="hosts.execute",
        result="success",
        request=request,
        target=host.id,
        access_level=plan.access_level,
        details={
            "host_id": host.id,
            "command": plan.command,
            "whitelist_id": plan.whitelist_id,
            "exit_status": output.exit_status,
            "duration_ms": output.duration_ms,
            "stdout_bytes": len(output.stdout.encode("utf-8")),
            "stderr_bytes": len(output.stderr.encode("utf-8")),
        },
    )
    await session.commit()
    return {
        "executed": True,
        "access_level": plan.access_level,
        "whitelist_id": plan.whitelist_id,
        "result": _output_view(output),
    }


__all__ = ["router"]
