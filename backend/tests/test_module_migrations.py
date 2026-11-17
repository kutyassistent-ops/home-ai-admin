"""Регрессия: повторная загрузка модуля не падает на применённых миграциях."""

from __future__ import annotations

import pytest

from backend.core.db import init_db
from backend.core.module_loader import ModuleLoader
from backend.core.module_registry import ModuleRegistry


@pytest.mark.asyncio
async def test_migrations_are_idempotent_on_restart(module_factory) -> None:
    await init_db()

    module_dir = module_factory(
        "migtest",
        backend={"migrations": "migrations"},
        default_enabled=True,
    )
    migrations = module_dir / "backend" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "0001_init.sql").write_text(
        "CREATE TABLE migtest_items (id INTEGER PRIMARY KEY);",
        encoding="utf-8",
    )

    first_registry = ModuleRegistry()
    first = ModuleLoader(module_factory.root, registry=first_registry)
    loaded = await first.load_all()
    module = next(item for item in loaded if item.id == "migtest")
    assert module.state == "active", module.error

    # Имитируем рестарт: новый loader видит уже применённую миграцию
    # и обязан пропустить её, а не обращаться со строкой как с ORM-объектом.
    restarted_registry = ModuleRegistry()
    restarted = ModuleLoader(module_factory.root, registry=restarted_registry)
    loaded = await restarted.load_all()
    module = next(item for item in loaded if item.id == "migtest")
    assert module.state == "active", module.error
