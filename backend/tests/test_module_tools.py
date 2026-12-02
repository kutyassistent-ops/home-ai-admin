"""Тесты инструментов модулей: манифест, загрузка, права и выполнение."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, select

from backend.core.db import SessionLocal, init_db
from backend.core.manifest import ModuleManifest
from backend.core.models import AuditLog, User
from backend.core.module_loader import ModuleLoader
from backend.core.module_registry import LoadedModule, ModuleRegistry
from backend.core.module_tools import (
    ModuleTool,
    ToolContext,
    ToolPrincipal,
    collect_tools,
    execute_tool,
)


class _EchoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


async def _echo(_context: ToolContext, args: _EchoArgs) -> dict[str, Any]:
    return {"text": args.text}


def _tool(name: str = "demo_echo", **overrides: Any) -> ModuleTool:
    data: dict[str, Any] = {
        "name": name,
        "title": "Эхо",
        "description": "Повторяет текст.",
        "permission": "demo.read",
        "handler": _echo,
        "args_model": _EchoArgs,
        "module_id": "demo",
    }
    data.update(overrides)
    return ModuleTool(**data)


class _FakeRegistry:
    def __init__(self, *, available: bool = True) -> None:
        self.available = available

    def is_available(self, _module_id: str) -> bool:
        return self.available


def _principal(*permissions: str) -> ToolPrincipal:
    # Пустой user_id не создаёт внешний ключ на users: в юнит-тестах
    # пользователь не нужен, а аудит должен записываться.
    return ToolPrincipal(
        user_id="",
        username="tester",
        permissions=frozenset(permissions),
    )


def test_manifest_accepts_backend_tools() -> None:
    manifest = ModuleManifest.model_validate(
        {
            "id": "demo",
            "name": "Demo",
            "version": "1.0.0",
            "permissions": ["demo.read"],
            "backend": {"tools": ["tools"]},
        }
    )
    assert manifest.backend.tools == ["tools"]


def test_manifest_rejects_bad_tool_submodule() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "backend": {"tools": ["../evil"]},
            }
        )


def test_collect_tools_filters_permissions_and_disabled_modules() -> None:
    registry = ModuleRegistry()
    module = LoadedModule(
        manifest=ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "permissions": ["demo.read"],
                "default_enabled": True,
            }
        ),
        path=".",
        enabled=True,
        state="active",
        tools=[_tool(module_id="demo")],
    )
    registry.register(module)

    assert [item.name for item in collect_tools(_principal("demo.read"), registry)] == [
        "demo_echo"
    ]
    assert collect_tools(_principal(), registry) == []

    registry.set_enabled("demo", False)
    assert collect_tools(_principal("demo.read"), registry) == []


@pytest.mark.asyncio
async def test_loader_imports_tools(module_factory) -> None:
    await init_db()
    module_dir = module_factory(
        "demo",
        default_enabled=True,
        backend={"tools": ["tools"]},
    )
    backend_dir = module_dir / "backend"
    backend_dir.mkdir(parents=True, exist_ok=True)
    (backend_dir / "__init__.py").write_text("", encoding="utf-8")
    (backend_dir / "tools.py").write_text(
        """
from pydantic import BaseModel, ConfigDict

from backend.core.module_tools import ModuleTool, ToolContext


class EchoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


async def echo(_context: ToolContext, args: EchoArgs) -> dict:
    return {"text": args.text}


TOOLS = [
    ModuleTool(
        name="demo_echo",
        title="Эхо",
        description="Повторяет текст.",
        permission="demo.read",
        handler=echo,
        args_model=EchoArgs,
    )
]
""",
        encoding="utf-8",
    )

    registry = ModuleRegistry()
    loader = ModuleLoader(module_factory.root, registry=registry)
    loaded = await loader.load_all()
    module = next(item for item in loaded if item.id == "demo")

    assert module.state == "active", module.error
    assert [item.name for item in module.tools] == ["demo_echo"]
    assert module.tools[0].module_id == "demo"
    assert [item.name for item in collect_tools(_principal("demo.read"), registry)] == [
        "demo_echo"
    ]


@pytest.mark.asyncio
async def test_loader_rejects_foreign_tool_permission(module_factory) -> None:
    await init_db()
    module_dir = module_factory(
        "demo",
        default_enabled=True,
        backend={"tools": ["tools"]},
    )
    backend_dir = module_dir / "backend"
    backend_dir.mkdir(parents=True, exist_ok=True)
    (backend_dir / "__init__.py").write_text("", encoding="utf-8")
    (backend_dir / "tools.py").write_text(
        """
from backend.core.module_tools import ModuleTool


async def echo(_context, _args):
    return {}


TOOLS = [
    ModuleTool(
        name="demo_echo",
        title="Эхо",
        description="Повторяет текст.",
        permission="demo.write",
        handler=echo,
    )
]
""",
        encoding="utf-8",
    )

    registry = ModuleRegistry()
    loader = ModuleLoader(module_factory.root, registry=registry)
    loaded = await loader.load_all()
    module = next(item for item in loaded if item.id == "demo")

    assert module.state == "error"
    assert "demo.write" in (module.error or "")


@pytest.mark.asyncio
async def test_execute_tool_validates_arguments_and_writes_audit() -> None:
    await init_db()
    tool = _tool(name="demo_audit_tool")
    registry = _FakeRegistry()

    async with SessionLocal() as session:
        before = int(
            (
                await session.execute(
                    select(func.count(AuditLog.id)).where(
                        AuditLog.action == "tool:demo_audit_tool"
                    )
                )
            ).scalar_one()
        )

    result = await execute_tool(
        tool,
        {"text": "привет"},
        _principal("demo.read"),
        registry=registry,
    )
    assert result.ok is True
    assert json.loads(result.content) == {"text": "привет"}

    invalid = await execute_tool(
        tool,
        {},
        _principal("demo.read"),
        registry=registry,
    )
    assert invalid.ok is False
    assert "Некорректные аргументы" in (invalid.error or "")

    async with SessionLocal() as session:
        after = int(
            (
                await session.execute(
                    select(func.count(AuditLog.id)).where(
                        AuditLog.action == "tool:demo_audit_tool"
                    )
                )
            ).scalar_one()
        )
        results = list(
            (
                await session.execute(
                    select(AuditLog.result).where(
                        AuditLog.action == "tool:demo_audit_tool"
                    )
                )
            ).scalars()
        )
    assert after == before + 2
    assert "success" in results
    assert "error" in results


@pytest.mark.asyncio
async def test_execute_tool_denies_without_permission() -> None:
    await init_db()
    tool = _tool(name="demo_denied_tool")

    result = await execute_tool(
        tool,
        {"text": "секрет"},
        _principal(),
        registry=_FakeRegistry(),
    )
    assert result.ok is False
    assert "Недостаточно прав" in (result.error or "")

    async with SessionLocal() as session:
        audit_result = (
            await session.execute(
                select(AuditLog.result)
                .where(AuditLog.action == "tool:demo_denied_tool")
                .order_by(AuditLog.created_at.desc())
                .limit(1)
            )
        ).scalar_one()
    assert audit_result == "denied"


@pytest.mark.asyncio
async def test_execute_tool_rechecks_current_role() -> None:
    await init_db()
    user = User(
        id=str(uuid4()),
        username=f"role-{uuid4().hex[:12]}",
        display_name="Тестовый пользователь",
        password_hash="x",
        role="operator",
        is_active=True,
    )
    async with SessionLocal() as session:
        session.add(user)
        await session.commit()

    tool = _tool(name="demo_role_tool", permission="hosts.execute")
    # Снимок прав на момент запроса разрешает вызов, но роль в БД
    # перечитывается перед выполнением.
    principal = ToolPrincipal(
        user_id=user.id,
        username=user.username,
        permissions=frozenset({"hosts.execute"}),
    )

    allowed = await execute_tool(
        tool,
        {"text": "ok"},
        principal,
        registry=_FakeRegistry(),
    )
    assert allowed.ok is True

    async with SessionLocal() as session:
        stored = await session.get(User, user.id)
        assert stored is not None
        stored.role = "viewer"
        await session.commit()

    denied = await execute_tool(
        tool,
        {"text": "ok"},
        principal,
        registry=_FakeRegistry(),
    )
    assert denied.ok is False
    assert "Недостаточно прав" in (denied.error or "")


@pytest.mark.asyncio
async def test_execute_tool_denies_inactive_user() -> None:
    await init_db()
    user = User(
        id=str(uuid4()),
        username=f"inactive-{uuid4().hex[:12]}",
        display_name="Отключённый пользователь",
        password_hash="x",
        role="operator",
        is_active=False,
    )
    async with SessionLocal() as session:
        session.add(user)
        await session.commit()

    tool = _tool(name="demo_inactive_tool", permission="hosts.execute")
    principal = ToolPrincipal(
        user_id=user.id,
        username=user.username,
        permissions=frozenset({"*"}),
    )

    result = await execute_tool(
        tool,
        {"text": "ok"},
        principal,
        registry=_FakeRegistry(),
    )
    assert result.ok is False
    assert "Недостаточно прав" in (result.error or "")


@pytest.mark.asyncio
async def test_execute_tool_denies_when_module_disabled() -> None:
    await init_db()
    tool = _tool(name="demo_disabled_tool")

    result = await execute_tool(
        tool,
        {"text": "данные"},
        _principal("demo.read"),
        registry=_FakeRegistry(available=False),
    )
    assert result.ok is False
    assert "отключён" in (result.error or "")


@pytest.mark.asyncio
async def test_execute_tool_truncates_large_result() -> None:
    await init_db()

    async def big(_context: ToolContext, _args: _EchoArgs) -> dict[str, str]:
        return {"text": "x" * 5000}

    tool = _tool(
        name="demo_big_tool",
        handler=big,
        max_result_bytes=1024,
    )
    result = await execute_tool(
        tool,
        {"text": "x"},
        _principal("demo.read"),
        registry=_FakeRegistry(),
    )

    assert result.ok is True
    assert result.truncated is True
    assert len(result.content.encode("utf-8")) <= 1024
    assert json.loads(result.content)["truncated"] is True


@pytest.mark.asyncio
async def test_adguard_top_blocked_tool_normalizes_stats(monkeypatch) -> None:
    from backend.modules.adguard.backend import tools as adguard_tools

    async def fake_stats(_self) -> dict[str, Any]:
        return {
            "top_blocked_domains": [
                {"ads.example": 5},
                {"tracker.example": 2},
            ]
        }

    async def fake_config(_session) -> object:
        return object()

    monkeypatch.setattr(adguard_tools.AdGuardClient, "stats", fake_stats)
    monkeypatch.setattr(adguard_tools, "load_config", fake_config)

    async with SessionLocal() as session:
        context = ToolContext(session=session, principal=_principal("adguard.read"))
        result = await adguard_tools._top_blocked(
            context, adguard_tools.TopArgs(limit=1)
        )

    assert result["domains"] == [{"name": "ads.example", "count": 5}]
