"""Тесты обнаружения, реестра и SQL-разбора модулей."""

from __future__ import annotations

import pytest

from backend.core.db import init_db
from backend.core.errors import AppError
from backend.core.manifest import ManifestError, ModuleManifest
from backend.core.module_loader import ModuleLoader, module_gate, split_sql_statements
from backend.core.module_registry import LoadedModule, ModuleRegistry


def _loaded(module_id: str, **overrides) -> LoadedModule:
    data = {
        "id": module_id,
        "name": module_id.title(),
        "version": "1.0.0",
    }
    data.update(overrides)
    return LoadedModule(
        manifest=ModuleManifest.model_validate(data),
        path=".",
        enabled=True,
        state="active",
    )


def test_split_sql_statements_simple() -> None:
    statements = split_sql_statements(
        """
        -- комментарий
        CREATE TABLE a (id INTEGER);
        INSERT INTO a (id) VALUES (1);
        """
    )
    assert len(statements) == 2
    assert statements[0].startswith("-- комментарий")
    assert "INSERT INTO a" in statements[1]


def test_split_sql_statements_handles_literal_semicolon() -> None:
    statements = split_sql_statements(
        "INSERT INTO a (value) VALUES ('a;b'); SELECT 1;"
    )
    assert statements == [
        "INSERT INTO a (value) VALUES ('a;b');",
        "SELECT 1;",
    ]


def test_split_sql_statements_handles_trigger() -> None:
    script = """
    CREATE TRIGGER trg BEFORE UPDATE ON a
    BEGIN
      SELECT RAISE(ABORT, 'no');
    END;
    CREATE INDEX idx_a ON a (id);
    """
    statements = split_sql_statements(script)
    assert len(statements) == 2
    assert statements[0].startswith("CREATE TRIGGER")
    assert statements[1].startswith("CREATE INDEX")


def test_split_sql_statements_rejects_unfinished() -> None:
    with pytest.raises(ManifestError):
        split_sql_statements("CREATE TABLE a (id INTEGER)")


def test_split_sql_statements_ignores_comments_only() -> None:
    assert split_sql_statements("-- only a comment\n") == []


def test_registry_availability_and_dependencies() -> None:
    registry = ModuleRegistry()
    registry.register(_loaded("alpha"))
    beta = _loaded("beta", dependencies=["alpha"])
    registry.register(beta)

    assert registry.is_available("beta") is True
    registry.set_enabled("alpha", False)
    assert registry.is_available("alpha") is False
    assert registry.is_available("beta") is False
    assert registry.missing_dependencies("beta") == ["alpha"]


def test_registry_error_state_is_unavailable() -> None:
    registry = ModuleRegistry()
    module = _loaded("broken")
    module.state = "error"
    registry.register(module)
    assert registry.is_available("broken") is False


def test_registry_core_cannot_be_disabled() -> None:
    registry = ModuleRegistry()
    registry.register(
        LoadedModule(
            manifest=ModuleManifest.model_validate(
                {
                    "id": "core",
                    "name": "Ядро",
                    "version": "1.0.0",
                    "is_core": True,
                }
            ),
            path=".",
            enabled=True,
            state="active",
        )
    )
    with pytest.raises(ValueError):
        registry.set_enabled("core", False)


@pytest.mark.asyncio
async def test_module_gate_returns_404_for_disabled() -> None:
    registry = ModuleRegistry()
    registry.register(_loaded("alpha", default_enabled=True))
    registry.set_enabled("alpha", False)

    with pytest.raises(AppError) as exc_info:
        await module_gate("alpha", registry)()
    assert exc_info.value.status_code == 404


def test_discovery_detects_missing_dependency(module_factory) -> None:
    module_factory("alpha", dependencies=["missing"])
    registry = ModuleRegistry()
    loader = ModuleLoader(module_factory.root, registry=registry)

    candidates = loader._discover()
    assert len(candidates) == 1
    assert candidates[0].state == "error"
    assert "missing" in (candidates[0].error or "")


def test_discovery_detects_prefix_conflict(module_factory) -> None:
    backend = {
        "routers": [
            {
                "module": "router",
                "prefix": "/api/shared",
            }
        ]
    }
    module_factory("alpha", backend=backend)
    module_factory("beta", backend=backend)

    registry = ModuleRegistry()
    loader = ModuleLoader(module_factory.root, registry=registry)
    candidates = loader._discover()

    assert len(candidates) == 2
    assert sum(item.state == "error" for item in candidates) == 1
    assert any("уже занят" in (item.error or "") for item in candidates)


@pytest.mark.asyncio
async def test_loader_starts_and_stops_services(module_factory) -> None:
    await init_db()

    module_dir = module_factory(
        "svc",
        backend={"services": ["service"]},
        default_enabled=True,
    )
    backend_dir = module_dir / "backend"
    backend_dir.mkdir(parents=True, exist_ok=True)
    (backend_dir / "__init__.py").write_text("", encoding="utf-8")
    (backend_dir / "service.py").write_text(
        "calls: list[str] = []\n\n"
        "async def start() -> None:\n"
        "    calls.append('start')\n\n"
        "async def stop() -> None:\n"
        "    calls.append('stop')\n",
        encoding="utf-8",
    )

    registry = ModuleRegistry()
    loader = ModuleLoader(module_factory.root, registry=registry)
    loaded = await loader.load_all()
    module = next(item for item in loaded if item.id == "svc")
    assert module.state == "active", module.error
    assert len(module.services) == 1

    await loader.start_services()
    await loader.stop_services()
    assert module.services[0].calls == ["start", "stop"]
