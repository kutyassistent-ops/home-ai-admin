"""Реестр загруженных модулей.

Реестр — единственный источник истины для проверки «доступен ли модуль»
на каждом запросе. Отключение модуля не размонтирует маршруты (это
невозможно в FastAPI без перезапуска), а мгновенно закрывает их
gate-зависимостью: отключённый модуль отвечает 404.

Реестр не работает с БД напрямую: сохранение состояния выполняет
ModuleLoader. Это упрощает тестирование.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter

from .manifest import FrontendManifest, ModuleManifest, RouterSpec
from .module_tools import ModuleTool


@dataclass
class LoadedModule:
    """Результат загрузки одного модуля."""

    manifest: ModuleManifest
    path: str
    frontend: FrontendManifest | None = None
    routers: list[tuple[APIRouter, RouterSpec]] = field(default_factory=list)
    # Импортированные backend.services: у них могут быть хуки start/stop.
    services: list[Any] = field(default_factory=list)
    # Инструменты только для чтения, объявленные в backend.tools.
    tools: list[ModuleTool] = field(default_factory=list)
    enabled: bool = False
    state: str = "discovered"
    error: str | None = None
    # builtin — поставляется с приложением, installed — добавлен через UI.
    source: str = "builtin"
    loaded_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def id(self) -> str:
        return self.manifest.id

    @property
    def tab(self) -> dict[str, Any] | None:
        if self.frontend is None or self.frontend.tab is None:
            return None
        tab = self.frontend.tab
        return {
            "module_id": self.id,
            "id": tab.id,
            "title": tab.title,
            "icon": tab.icon,
            "order": tab.order,
            "route": tab.route or f"/m/{self.id}",
            "asset_url": f"/module-assets/{self.id}/{self.frontend.entry}",
        }

    def public_dict(self, *, available: bool) -> dict[str, Any]:
        manifest = self.manifest
        return {
            "id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "author": manifest.author,
            "icon": manifest.icon,
            "is_core": manifest.is_core,
            "enabled": self.enabled,
            "available": available,
            "state": self.state,
            "error": self.error,
            "source": self.source,
            "sort_order": manifest.sort_order,
            "permissions": list(manifest.permissions),
            "dangerous_actions": list(manifest.dangerous_actions),
            "dependencies": list(manifest.dependencies),
            "settings": [
                {
                    "key": item.key,
                    "type": item.type,
                    "default": item.default if item.type != "secret" else None,
                    "label": item.label,
                    "description": item.description,
                    "required": item.required,
                }
                for item in manifest.settings
            ],
            "tab": self.tab if available else None,
            "api_prefixes": [spec.prefix for _, spec in self.routers],
        }


class ModuleRegistry:
    """Потокобезопасность не нужна: один event loop и один worker."""

    def __init__(self) -> None:
        self._modules: dict[str, LoadedModule] = {}
        self.discovery_errors: list[dict[str, str]] = []

    # -- наполнение ---------------------------------------------------------

    def clear(self) -> None:
        self._modules.clear()
        self.discovery_errors.clear()

    def add_error(self, module_id: str, message: str) -> None:
        self.discovery_errors.append({"id": module_id, "error": message})

    def register(self, module: LoadedModule) -> None:
        if module.id in self._modules:
            raise ValueError(f"Модуль {module.id!r} уже зарегистрирован")
        self._modules[module.id] = module

    def replace(self, module: LoadedModule) -> None:
        self._modules[module.id] = module

    # -- чтение -------------------------------------------------------------

    def get(self, module_id: str) -> LoadedModule | None:
        return self._modules.get(module_id)

    def require(self, module_id: str) -> LoadedModule:
        module = self.get(module_id)
        if module is None:
            raise KeyError(module_id)
        return module

    def all(self) -> list[LoadedModule]:
        return sorted(
            self._modules.values(),
            key=lambda item: (item.manifest.sort_order, item.manifest.name.lower()),
        )

    def ids(self) -> Iterable[str]:
        return self._modules.keys()

    def __contains__(self, module_id: str) -> bool:
        return module_id in self._modules

    def __len__(self) -> int:
        return len(self._modules)

    # -- доступность --------------------------------------------------------

    def is_enabled(self, module_id: str) -> bool:
        """Включён ли модуль (без учёта состояния загрузки)."""
        module = self.get(module_id)
        return bool(module and module.enabled)

    def is_available(self, module_id: str, *, _seen: set[str] | None = None) -> bool:
        """Можно ли обслуживать запросы модуля.

        Учитывает:
        - флаг enabled;
        - успешность загрузки (state == active);
        - доступность зависимостей.
        """
        module = self.get(module_id)
        if module is None or not module.enabled or module.state != "active":
            return False
        if module.manifest.is_core:
            return True

        seen = _seen or set()
        if module_id in seen:  # защита от циклов, если они просочились
            return False
        seen.add(module_id)
        for dependency in module.manifest.dependencies:
            if not self.is_available(dependency, _seen=seen):
                return False
        return True

    def missing_dependencies(self, module_id: str) -> list[str]:
        """Зависимости, которые сейчас недоступны."""
        module = self.get(module_id)
        if module is None:
            return []
        return [
            dependency
            for dependency in module.manifest.dependencies
            if not self.is_available(dependency)
        ]

    # -- изменение состояния ------------------------------------------------

    def set_enabled(self, module_id: str, enabled: bool) -> LoadedModule:
        module = self.require(module_id)
        if module.manifest.is_core and not enabled:
            raise ValueError("Ядро нельзя отключить")
        module.enabled = enabled
        if not enabled:
            module.state = "disabled"
        elif module.error:
            module.state = "error"
        else:
            module.state = "active"
        return module

    def public_list(self, *, include_disabled: bool = True) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for module in self.all():
            if not include_disabled and not self.is_available(module.id):
                continue
            result.append(
                module.public_dict(available=self.is_available(module.id))
            )
        return result


# Глобальный реестр приложения. В тестах можно создать свой экземпляр.
registry = ModuleRegistry()


__all__ = ["LoadedModule", "ModuleRegistry", "registry"]
