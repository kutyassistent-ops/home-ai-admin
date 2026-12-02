"""Обнаружение, импорт и монтирование модулей.

Ключевые принципы:
- модуль — доверенный код, но загружается изолированно: ошибка одного
  модуля не роняет приложение;
- маршруты монтируются один раз при старте. Включение/выключение —
  это только переключение gate-флага, поэтому работает без рестарта;
- новый код модуля, добавленный в каталог, подхватывается при рестарте;
- миграции модуля применяются идемпотентно и сверяются по checksum.
"""

from __future__ import annotations

import hashlib
import heapq
import importlib
import inspect
import logging
import sqlite3
import sys
import types
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI
from sqlalchemy import select

from .config import settings
from .db import engine, session_scope
from .errors import AppError
from .manifest import (
    BackendSpec,
    FrontendRef,
    ManifestError,
    ModuleManifest,
    compare_semver,
    load_frontend_manifest,
    load_manifest,
)
from .models import Module, ModuleMigration, ModuleSetting, utcnow
from .module_registry import LoadedModule, ModuleRegistry
from .module_registry import registry as global_registry
from .module_tools import validate_module_tool
from .security import require_authenticated

logger = logging.getLogger(__name__)

MODULES_NAMESPACE = "home_modules"


@dataclass
class _Candidate:
    path: Path
    manifest: ModuleManifest
    frontend: Any | None = None
    state: str = "discovered"
    error: str | None = None
    source: str = "builtin"


def _ensure_namespace() -> None:
    """Создаёт synthetic-пакет home_modules для относительных импортов."""
    if MODULES_NAMESPACE in sys.modules:
        return
    package = types.ModuleType(MODULES_NAMESPACE)
    package.__path__ = []  # type: ignore[attr-defined]
    package.__package__ = MODULES_NAMESPACE
    sys.modules[MODULES_NAMESPACE] = package


def _module_package_name(module_id: str) -> str:
    return f"{MODULES_NAMESPACE}.{module_id}"


def _is_effectively_empty(sql: str) -> bool:
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("--"):
            return False
    return True


def split_sql_statements(script: str) -> list[str]:
    """Разбивает SQL-скрипт на отдельные операторы.

    sqlite3.complete_statement корректно понимает триггеры
    (BEGIN ... END;) и строковые литералы с точкой с запятой.
    """
    statements: list[str] = []
    buffer = ""
    for char in script:
        buffer += char
        if char == ";" and sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement and not _is_effectively_empty(statement):
                statements.append(statement)
            buffer = ""
    if buffer.strip() and not _is_effectively_empty(buffer):
        raise ManifestError("Незавершённый SQL-оператор в миграции (нет ';')")
    return statements


class ModuleLoader:
    def __init__(
        self,
        modules_dir: Path | None = None,
        *,
        registry: ModuleRegistry | None = None,
        installed_dir: Path | None = None,
    ) -> None:
        explicit_root = modules_dir is not None
        self.modules_dir = (modules_dir or settings.modules_dir).resolve()
        if installed_dir is not None:
            self.installed_dir: Path | None = installed_dir.resolve()
        elif explicit_root:
            # Тесты передают собственный корень: не подмешиваем реальные
            # установленные модули из data/modules.
            self.installed_dir = None
        else:
            self.installed_dir = settings.installed_modules_dir.resolve()
        self.registry = registry if registry is not None else global_registry
        self._loaded = False

    # -- публичный API ------------------------------------------------------

    async def load_all(self) -> list[LoadedModule]:
        """Полный цикл: обнаружение → импорт → БД → миграции."""
        if self._loaded:
            return self.registry.all()

        self._ensure_core()
        candidates = self._discover()

        # Сначала проверяем зависимости и порядок, но код импортируем
        # только после того, как известны все манифесты.
        ordered, blocked = self._resolve_order(candidates)
        for item in blocked:
            item.state = "error"
            item.error = item.error or "Циклическая зависимость"

        for candidate in ordered:
            module = LoadedModule(
                manifest=candidate.manifest,
                path=str(candidate.path),
                frontend=candidate.frontend,
                enabled=False,
                state=candidate.state,
                error=candidate.error,
                source=candidate.source,
            )

            if candidate.state == "active":
                try:
                    self._import_backend(module)
                except Exception as exc:
                    logger.exception("Ошибка загрузки модуля %s", module.id)
                    module.state = "error"
                    module.error = self._format_import_error(exc)

            self.registry.register(module)

        self._check_tool_conflicts()

        # Сохраняем в БД и применяем миграции. Ошибка БД здесь фатальна:
        # без реестра модулей приложение работать не должно.
        for module in self.registry.all():
            await self._sync_database(module)
            if module.state != "error":
                try:
                    await self._run_migrations(module)
                except Exception as exc:
                    logger.exception("Ошибка миграций модуля %s", module.id)
                    module.state = "error"
                    module.error = f"Миграции: {exc}"
                    await self._persist_state(module)

            # Настройки по умолчанию нужны и выключенному модулю:
            # при включении они уже должны быть на месте.
            await self._seed_setting_defaults(module)

        # Применяем сохранённое состояние enabled к коду в памяти.
        for module in self.registry.all():
            if module.manifest.is_core:
                module.enabled = True
                if module.state != "error":
                    module.state = "active"
                continue
            if not module.enabled and module.state == "active":
                module.state = "disabled"

        self._loaded = True
        logger.info(
            "Загружено модулей: %d (ошибок: %d)",
            len(self.registry),
            sum(1 for item in self.registry.all() if item.state == "error"),
        )
        return self.registry.all()

    def mount(self, app: FastAPI) -> None:
        """Монтирует роутеры всех загруженных модулей.

        Отключённые модули тоже монтируются: иначе горячее включение
        потребовало бы перезапуска. Доступ закрывает gate-зависимость.
        """
        mounted = 0
        for module in self.registry.all():
            for router, spec in module.routers:
                app.include_router(
                    router,
                    prefix=spec.prefix,
                    tags=spec.tags or [module.id],
                    dependencies=[
                        Depends(module_gate(module.id, self.registry)),
                        Depends(require_authenticated),
                    ],
                )
                mounted += 1
        logger.info("Смонтировано роутеров модулей: %d", mounted)

    async def start_services(self) -> None:
        """Запускает необязательные хуки start() у backend.services.

        Сервисы запускаются и для выключенных модулей: иначе включение
        через UI не заработало бы без рестарта. Каждый фоновый цикл сам
        проверяет registry.is_available(module_id). Хук должен быть
        идемпотентным: повторный start не создаёт вторую задачу.
        """
        for module in self.registry.all():
            if module.state == "error":
                continue
            for service in module.services:
                hook = getattr(service, "start", None)
                if hook is None:
                    continue
                try:
                    result = hook()
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    logger.exception("Ошибка запуска сервиса модуля %s", module.id)

    async def stop_services(self) -> None:
        """Останавливает сервисы в обратном порядке, не мешая shutdown."""
        for module in reversed(self.registry.all()):
            for service in reversed(module.services):
                hook = getattr(service, "stop", None)
                if hook is None:
                    continue
                try:
                    result = hook()
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    logger.exception("Ошибка остановки сервиса модуля %s", module.id)

    async def set_enabled(self, module_id: str, enabled: bool) -> LoadedModule:
        """Горячее включение/выключение с сохранением в БД."""
        module = self.registry.get(module_id)
        if module is None:
            raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
        if module.manifest.is_core and not enabled:
            raise AppError("CORE_PROTECTED", "Ядро нельзя отключить", 409)
        if module.state == "error" and enabled:
            raise AppError(
                "MODULE_LOAD_ERROR",
                "Модуль загрузился с ошибкой. Исправьте её и перезапустите приложение.",
                409,
            )
        if enabled:
            missing = self.registry.missing_dependencies(module_id)
            if missing:
                raise AppError(
                    "DEPENDENCIES_DISABLED",
                    "Сначала включите зависимости: " + ", ".join(missing),
                    409,
                    details={"dependencies": missing},
                )

        previous_enabled = module.enabled
        previous_state = module.state
        self.registry.set_enabled(module_id, enabled)
        try:
            await self._persist_state(module)
        except Exception:
            module.enabled = previous_enabled
            module.state = previous_state
            raise
        logger.info("Модуль %s: enabled=%s", module_id, enabled)
        return module

    def refresh_frontend(self, module_id: str) -> None:
        """Перечитывает frontend/manifest.json без рестарта бэкенда.

        Нужно после пересборки бандла в dev-режиме. Код backend
        по-прежнему требует рестарта.
        """
        module = self.registry.get(module_id)
        if module is None:
            raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
        frontend = load_frontend_manifest(Path(module.path), module.manifest)
        module.frontend = frontend

    # -- обнаружение --------------------------------------------------------

    def _ensure_core(self) -> None:
        if "core" in self.registry:
            return
        manifest = ModuleManifest(
            id="core",
            name="Ядро",
            version=settings.app_version,
            description="Модули, подтверждения, аудит и настройки.",
            author="system",
            icon="cpu",
            is_core=True,
            default_enabled=True,
            sort_order=0,
            backend=BackendSpec(),
            frontend=FrontendRef(enabled=False),
        )
        self.registry.register(
            LoadedModule(
                manifest=manifest,
                path=str(self.modules_dir.parent),
                enabled=True,
                state="active",
                loaded_at=utcnow(),
            )
        )

    def _module_roots(self) -> list[tuple[Path, str]]:
        """Каталоги модулей: встроенные и установленные через UI."""
        roots: list[tuple[Path, str]] = [(self.modules_dir, "builtin")]
        installed = self.installed_dir
        if installed is None or installed == self.modules_dir:
            return roots
        # Один корень не должен сканироваться дважды.
        if self.modules_dir in installed.parents or installed in self.modules_dir.parents:
            return roots
        roots.append((installed, "installed"))
        return roots

    def _discover(self) -> list[_Candidate]:
        candidates: list[_Candidate] = []
        seen: dict[str, Path] = {}

        for root, source in self._module_roots():
            if not root.is_dir():
                if source == "builtin":
                    logger.warning("Каталог модулей не найден: %s", root)
                continue

            for path in sorted(root.iterdir(), key=lambda item: item.name):
                if not path.is_dir() or path.name.startswith((".", "_")):
                    continue
                if path.name == "core":
                    # Ядро встроено; папка core не должна дублировать его.
                    logger.warning("Каталог modules/core игнорируется")
                    continue
                try:
                    manifest = load_manifest(path)
                    frontend = load_frontend_manifest(path, manifest)
                except ManifestError as exc:
                    logger.error("Модуль %s: %s", path.name, exc)
                    self.registry.add_error(path.name, str(exc))
                    continue
                except Exception as exc:  # непредвиденная ошибка чтения
                    logger.exception("Модуль %s: ошибка чтения манифеста", path.name)
                    self.registry.add_error(path.name, str(exc))
                    continue

                if manifest.id in seen:
                    message = (
                        f"Дубликат id {manifest.id!r}: {path} "
                        f"(уже загружен из {seen[manifest.id]})"
                    )
                    logger.error(message)
                    self.registry.add_error(manifest.id, message)
                    continue
                seen[manifest.id] = path

                if manifest.min_app_version and compare_semver(
                    settings.app_version, manifest.min_app_version
                ) < 0:
                    logger.error(
                        "Модуль %s требует приложение >= %s (сейчас %s)",
                        manifest.id,
                        manifest.min_app_version,
                        settings.app_version,
                    )
                    self.registry.add_error(
                        manifest.id,
                        f"Требуется версия приложения >= {manifest.min_app_version}",
                    )
                    continue

                candidates.append(
                    _Candidate(
                        path=path,
                        manifest=manifest,
                        frontend=frontend,
                        state="active",
                        source=source,
                    )
                )

        # Проверяем отсутствующие зависимости и конфликты префиксов.
        known = {item.manifest.id for item in candidates}
        prefix_owner: dict[str, str] = {}
        for item in candidates:
            missing = [
                dependency
                for dependency in item.manifest.dependencies
                if dependency not in known
            ]
            if missing:
                item.state = "error"
                item.error = "Не найдены зависимости: " + ", ".join(missing)
            for spec in item.manifest.backend.routers:
                owner = prefix_owner.get(spec.prefix)
                if owner and owner != item.manifest.id:
                    item.state = "error"
                    item.error = f"Префикс {spec.prefix} уже занят модулем {owner}"
                else:
                    prefix_owner[spec.prefix] = item.manifest.id

        return candidates

    def _resolve_order(
        self, candidates: list[_Candidate]
    ) -> tuple[list[_Candidate], list[_Candidate]]:
        """Топологическая сортировка по зависимостям.

        Возвращает (упорядоченные, заблокированные циклом).
        """
        by_id = {item.manifest.id: item for item in candidates}
        deps = {
            item.manifest.id: [
                dependency
                for dependency in item.manifest.dependencies
                if dependency in by_id
            ]
            for item in candidates
        }

        # Kahn's algorithm; при равной готовности — по sort_order и имени.
        indegree = {module_id: len(items) for module_id, items in deps.items()}
        reverse: dict[str, list[str]] = {module_id: [] for module_id in by_id}
        for module_id, items in deps.items():
            for dependency in items:
                reverse[dependency].append(module_id)

        heap: list[tuple[int, str, str]] = []
        for module_id, item in by_id.items():
            if indegree[module_id] == 0:
                heapq.heappush(
                    heap, (item.manifest.sort_order, item.manifest.name.lower(), module_id)
                )

        ordered_ids: list[str] = []
        while heap:
            _, _, module_id = heapq.heappop(heap)
            ordered_ids.append(module_id)
            for dependent in reverse[module_id]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    item = by_id[dependent]
                    heapq.heappush(
                        heap,
                        (
                            item.manifest.sort_order,
                            item.manifest.name.lower(),
                            dependent,
                        ),
                    )

        blocked_ids = [module_id for module_id in by_id if module_id not in ordered_ids]
        for module_id in blocked_ids:
            item = by_id[module_id]
            item.state = "error"
            item.error = "Циклическая зависимость модулей"

        ordered = [by_id[module_id] for module_id in ordered_ids]
        blocked = [by_id[module_id] for module_id in blocked_ids]
        return ordered, blocked

    # -- импорт кода --------------------------------------------------------

    def _import_backend(self, module: LoadedModule) -> None:
        backend_dir = Path(module.path) / "backend"
        if not backend_dir.is_dir():
            return

        _ensure_namespace()
        package_name = _module_package_name(module.id)
        if package_name in sys.modules:
            # Повторная загрузка в тестах или после reload.
            for name in list(sys.modules):
                if name == package_name or name.startswith(package_name + "."):
                    del sys.modules[name]

        package = types.ModuleType(package_name)
        package.__path__ = [str(backend_dir)]  # type: ignore[attr-defined]
        package.__package__ = package_name
        package.__file__ = str(backend_dir / "__init__.py")
        sys.modules[package_name] = package

        backend = module.manifest.backend
        # Модели и сервисы импортируются до роутеров: роутеры могут
        # рассчитывать на зарегистрированные обработчики и модели.
        for submodule in backend.models:
            importlib.import_module(f"{package_name}.{submodule}")

        for submodule in backend.services:
            imported = importlib.import_module(f"{package_name}.{submodule}")
            module.services.append(imported)

        for submodule in backend.tools:
            imported = importlib.import_module(f"{package_name}.{submodule}")
            declarations = getattr(imported, "TOOLS", None)
            if not isinstance(declarations, (list, tuple)):
                raise ManifestError(
                    f"В {submodule}.py нет списка TOOLS: list[ModuleTool]"
                )
            seen = {tool.name for tool in module.tools}
            for declaration in declarations:
                try:
                    validate_module_tool(
                        module_id=module.id,
                        permissions=module.manifest.permissions,
                        tool=declaration,
                        seen=seen,
                    )
                except ValueError as exc:
                    raise ManifestError(str(exc)) from exc
                seen.add(declaration.name)
                module.tools.append(replace(declaration, module_id=module.id))

        for spec in backend.routers:
            imported = importlib.import_module(f"{package_name}.{spec.module}")
            router = getattr(imported, spec.attribute, None)
            if router is None:
                raise ManifestError(
                    f"В {spec.module}.py нет атрибута {spec.attribute!r}"
                )
            from fastapi import APIRouter

            if not isinstance(router, APIRouter):
                raise ManifestError(
                    f"{spec.module}.{spec.attribute} должен быть APIRouter"
                )
            module.routers.append((router, spec))

    @staticmethod
    def _format_import_error(exc: Exception) -> str:
        if isinstance(exc, ManifestError):
            return str(exc)
        return f"{type(exc).__name__}: {exc}"

    def _check_tool_conflicts(self) -> None:
        """Не даёт двум модулям объявить инструмент с одним именем.

        Имена начинаются с id модуля, но id бывают вложенными
        (``foo`` и ``foo_bar``), поэтому проверка нужна после импорта.
        """
        owners: dict[str, str] = {}
        for module in self.registry.all():
            if module.state != "active":
                continue
            for tool in module.tools:
                owner = owners.get(tool.name)
                if owner is not None and owner != module.id:
                    module.state = "error"
                    module.error = (
                        f"Инструмент {tool.name!r} уже объявлен модулем {owner}"
                    )
                    logger.error(
                        "Модуль %s: инструмент %s уже объявлен модулем %s",
                        module.id,
                        tool.name,
                        owner,
                    )
                    break
                owners[tool.name] = module.id

    # -- база данных --------------------------------------------------------

    async def _sync_database(self, module: LoadedModule) -> None:
        manifest = module.manifest
        manifest_json: dict[str, Any] = manifest.model_dump(mode="json")
        if module.frontend is not None:
            manifest_json["resolved_frontend"] = module.frontend.model_dump(mode="json")

        async with session_scope() as session:
            row = await session.get(Module, module.id)
            if row is None:
                row = Module(
                    id=manifest.id,
                    name=manifest.name,
                    version=manifest.version,
                    description=manifest.description,
                    author=manifest.author,
                    icon=manifest.icon,
                    is_core=manifest.is_core,
                    enabled=manifest.is_core or manifest.default_enabled,
                    state="active" if module.state == "active" else module.state,
                    sort_order=manifest.sort_order,
                    manifest_json=manifest_json,
                    settings_json={},
                    error=module.error,
                )
                session.add(row)
                await session.flush()
                module.enabled = row.enabled
            else:
                row.name = manifest.name
                row.version = manifest.version
                row.description = manifest.description
                row.author = manifest.author
                row.icon = manifest.icon
                row.is_core = manifest.is_core
                row.sort_order = manifest.sort_order
                row.manifest_json = manifest_json
                row.error = module.error
                row.state = "active" if module.state == "active" else module.state
                if manifest.is_core:
                    row.enabled = True
                module.enabled = row.enabled
                row.updated_at = utcnow()

    async def _persist_state(self, module: LoadedModule) -> None:
        async with session_scope() as session:
            row = await session.get(Module, module.id)
            if row is None:
                raise AppError("MODULE_NOT_FOUND", "Модуль не найден в БД", 404)
            row.enabled = module.enabled
            row.state = module.state
            row.error = module.error
            row.updated_at = utcnow()

    async def _seed_setting_defaults(self, module: LoadedModule) -> None:
        if not module.manifest.settings:
            return
        async with session_scope() as session:
            existing = set(
                (
                    await session.execute(
                        select(ModuleSetting.key).where(
                            ModuleSetting.module_id == module.id
                        )
                    )
                ).scalars()
            )
            for setting in module.manifest.settings:
                if setting.key in existing:
                    continue
                if setting.type == "secret" or setting.default is None:
                    continue
                session.add(
                    ModuleSetting(
                        module_id=module.id,
                        key=setting.key,
                        value_json=setting.default,
                    )
                )

    async def _run_migrations(self, module: LoadedModule) -> None:
        backend = module.manifest.backend
        if not backend.migrations:
            return
        migrations_dir = Path(module.path) / "backend" / backend.migrations
        if not migrations_dir.is_dir():
            return

        files = sorted(migrations_dir.glob("*.sql"))
        if not files:
            return

        async with engine.begin() as conn:
            rows = (
                await conn.execute(
                    select(ModuleMigration.version, ModuleMigration.checksum).where(
                        ModuleMigration.module_id == module.id
                    )
                )
            ).all()
            applied = {row.version: row for row in rows}
            for path in files:
                version = path.stem
                script = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(script.encode("utf-8")).hexdigest()
                record = applied.get(version)
                if record is not None:
                    if record.checksum != checksum:
                        raise ManifestError(
                            f"Миграция {version} уже применена с другим содержимым"
                        )
                    continue

                for statement in split_sql_statements(script):
                    await conn.exec_driver_sql(statement)
                await conn.execute(
                    ModuleMigration.__table__.insert().values(
                        module_id=module.id,
                        version=version,
                        checksum=checksum,
                    )
                )
                logger.info("Модуль %s: применена миграция %s", module.id, version)

    async def setting_defaults(self, module_id: str) -> dict[str, Any]:
        """Возвращает сохранённые значения настроек модуля."""
        async with session_scope() as session:
            rows = (
                await session.execute(
                    select(ModuleSetting).where(ModuleSetting.module_id == module_id)
                )
            ).scalars()
            return {
                row.key: row.value_json
                for row in rows
                if row.value_json is not None
            }


def module_gate(module_id: str, module_registry: ModuleRegistry | None = None):
    """FastAPI-зависимость, закрывающая отключённый модуль.

    Отвечаем 404, а не 403: для внешнего наблюдателя отключённый
    модуль не должен отличаться от несуществующего.
    """

    target = module_registry or global_registry

    async def _gate() -> None:
        if not target.is_available(module_id):
            raise AppError("NOT_FOUND", "Не найдено", 404)

    return _gate


module_loader = ModuleLoader()


__all__ = [
    "ModuleLoader",
    "module_gate",
    "module_loader",
    "split_sql_statements",
]
