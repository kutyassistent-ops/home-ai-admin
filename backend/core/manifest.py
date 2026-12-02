"""Разбор и строгая валидация манифестов модулей.

Манифест — это декларация возможностей модуля. Всё, что не описано
явно, считается запрещённым. Лишние поля приводят к ошибке, чтобы
опечатка не превратилась в скрытую дыру в безопасности.

Структура каталога модуля:

    modules/<id>/
        manifest.json          # этот манифест
        backend/
            __init__.py
            router.py
            service.py
            models.py
            migrations/
                0001_initial.sql
        frontend/
            manifest.json      # вкладка и точка входа
            index.js           # собранный ESM-бандл

Манифест фронтенда лежит отдельно, потому что он обновляется
сборщиком, а backend-манифест — разработчиком.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_.-]{0,127}$")
TAB_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
SETTING_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
ASSET_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+\.js$")
SUBMODULE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
ATTRIBUTE_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Префиксы, которые принадлежат ядру. Модуль не может их занять.
RESERVED_PREFIXES = (
    "/api/auth",
    "/api/modules",
    "/api/confirmations",
    "/api/audit",
    "/api/health",
    "/api/settings",
    "/api/setup",
)


class ManifestError(ValueError):
    """Манифест не прошёл валидацию."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


class RouterSpec(BaseModel):
    """Описание подключаемого FastAPI-роутера."""

    model_config = ConfigDict(extra="forbid")

    module: str = "router"
    attribute: str = "router"
    prefix: str
    tags: list[str] = Field(default_factory=list)

    @field_validator("module")
    @classmethod
    def _module_name(cls, value: str) -> str:
        value = value.strip()
        if not SUBMODULE_RE.fullmatch(value):
            raise ValueError("module должен быть именем подмодуля, например 'router'")
        return value

    @field_validator("attribute")
    @classmethod
    def _attribute_name(cls, value: str) -> str:
        if not ATTRIBUTE_RE.fullmatch(value):
            raise ValueError("attribute должен быть простым именем переменной")
        return value

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/api/"):
            raise ValueError("prefix должен начинаться с /api/")
        if value.endswith("/") or "//" in value or ".." in value:
            raise ValueError("prefix должен быть нормализованным путём")
        for reserved in RESERVED_PREFIXES:
            if value == reserved or value.startswith(reserved + "/"):
                raise ValueError(f"prefix {value} зарезервирован ядром")
        return value


class BackendSpec(BaseModel):
    """Что загружать из backend-части модуля."""

    model_config = ConfigDict(extra="forbid")

    routers: list[RouterSpec] = Field(default_factory=list)
    # Короткая форма для одного роутера.
    router: str | None = None
    prefix: str | None = None
    services: list[str] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)
    # Подмодули с TOOLS: инструменты только для чтения, доступные чату.
    tools: list[str] = Field(default_factory=list)
    migrations: str = "migrations"

    @field_validator("router")
    @classmethod
    def _router_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not SUBMODULE_RE.fullmatch(value):
            raise ValueError("router должен быть именем подмодуля")
        return value

    @field_validator("services", "models", "tools")
    @classmethod
    def _submodules(cls, value: list[str]) -> list[str]:
        for item in value:
            if not SUBMODULE_RE.fullmatch(item):
                raise ValueError(f"Недопустимое имя подмодуля: {item!r}")
        return value

    @field_validator("migrations")
    @classmethod
    def _migrations_dir(cls, value: str) -> str:
        if value in ("", "."):
            return value
        if not SUBMODULE_RE.fullmatch(value):
            raise ValueError("migrations должен быть именем каталога")
        return value

    @model_validator(mode="after")
    def _normalize_router(self) -> BackendSpec:
        if self.router is not None:
            if not self.prefix:
                raise ValueError("Для короткой формы router обязателен prefix")
            self.routers.append(
                RouterSpec(module=self.router, attribute="router", prefix=self.prefix)
            )
        return self


class SettingSpec(BaseModel):
    """Схема настройки модуля.

    type=secret означает, что значение хранится в secrets и никогда
    не возвращается через API в открытом виде.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    type: Literal["string", "integer", "number", "boolean", "json", "secret"] = "string"
    default: Any = None
    label: str = ""
    description: str = ""
    required: bool = False

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        if not SETTING_KEY_RE.fullmatch(value):
            raise ValueError("key настройки: ^[a-z][a-z0-9_]{0,63}$")
        return value

    @model_validator(mode="after")
    def _secret_default(self) -> SettingSpec:
        if self.type == "secret" and self.default is not None:
            raise ValueError("Секретная настройка не может иметь default")
        if (
            self.type in ("integer", "number")
            and self.default is not None
            and (not isinstance(self.default, (int, float)) or isinstance(self.default, bool))
        ):
            raise ValueError("default должен быть числом")
        if (
            self.type == "boolean"
            and self.default is not None
            and not isinstance(self.default, bool)
        ):
            raise ValueError("default должен быть boolean")
        return self


class FrontendRef(BaseModel):
    """Ссылка на фронтенд-часть внутри каталога модуля."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    dir: str = "frontend"
    manifest: str = "manifest.json"

    @field_validator("dir", "manifest")
    @classmethod
    def _safe_name(cls, value: str) -> str:
        if not SUBMODULE_RE.fullmatch(value):
            raise ValueError(f"Недопустимое имя: {value!r}")
        return value


class ModuleManifest(BaseModel):
    """Корневой manifest.json модуля."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(min_length=1, max_length=128)
    version: str
    description: str = Field(default="", max_length=4000)
    author: str = Field(default="", max_length=128)
    icon: str = Field(default="box", max_length=64)
    is_core: bool = False
    default_enabled: bool = False
    sort_order: int = Field(default=100, ge=0, le=100000)
    min_app_version: str | None = None

    permissions: list[str] = Field(default_factory=list)
    dangerous_actions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    settings: list[SettingSpec] = Field(default_factory=list)

    backend: BackendSpec = Field(default_factory=BackendSpec)
    frontend: FrontendRef = Field(default_factory=FrontendRef)

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not MODULE_ID_RE.fullmatch(value):
            raise ValueError("id модуля: ^[a-z][a-z0-9_]{2,31}$")
        return value

    @field_validator("version", "min_app_version")
    @classmethod
    def _version(cls, value: str | None) -> str | None:
        if value is not None and not SEMVER_RE.fullmatch(value):
            raise ValueError("версия должна быть в формате semver, например 1.2.3")
        return value

    @field_validator("permissions", "dangerous_actions", "dependencies")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("список содержит дубликаты")
        return value

    @model_validator(mode="after")
    def _security_invariants(self) -> ModuleManifest:
        if self.is_core and self.id != "core":
            raise ValueError("is_core разрешён только модулю core")
        if self.id == "core" and not self.is_core:
            raise ValueError("модуль core обязан иметь is_core=true")
        if self.id in self.dependencies:
            raise ValueError("модуль не может зависеть от самого себя")

        seen_settings: set[str] = set()
        for setting in self.settings:
            if setting.key in seen_settings:
                raise ValueError(f"Дубликат настройки: {setting.key}")
            seen_settings.add(setting.key)

        for permission in self.permissions:
            if not PERMISSION_RE.fullmatch(permission):
                raise ValueError(f"Недопустимое разрешение: {permission!r}")
            if not permission.startswith(f"{self.id}."):
                raise ValueError(
                    f"Разрешение {permission!r} должно начинаться с '{self.id}.'"
                )

        for action in self.dangerous_actions:
            if action not in self.permissions:
                raise ValueError(
                    f"Опасное действие {action!r} должно быть объявлено в permissions"
                )

        allowed_modules = {item for item in self.dependencies if MODULE_ID_RE.fullmatch(item)}
        if len(allowed_modules) != len(self.dependencies):
            raise ValueError("dependencies содержит недопустимый id модуля")
        return self


class TabSpec(BaseModel):
    """Вкладка модуля в интерфейсе."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str = Field(min_length=1, max_length=64)
    icon: str = Field(default="box", max_length=64)
    order: int = Field(default=100, ge=0, le=100000)
    route: str | None = None

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not TAB_ID_RE.fullmatch(value):
            raise ValueError("id вкладки: ^[a-z][a-z0-9_-]{1,31}$")
        return value

    @field_validator("route")
    @classmethod
    def _route(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith("/") or ".." in value or "//" in value:
            raise ValueError("route должен быть нормализованным путём")
        return value


class FrontendManifest(BaseModel):
    """frontend/manifest.json — всё, что нужно оболочке для вкладки."""

    model_config = ConfigDict(extra="forbid")

    id: str
    tab: TabSpec | None = None
    entry: str = "index.js"

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not MODULE_ID_RE.fullmatch(value):
            raise ValueError("id модуля: ^[a-z][a-z0-9_]{2,31}$")
        return value

    @field_validator("entry")
    @classmethod
    def _entry(cls, value: str) -> str:
        if not ASSET_NAME_RE.fullmatch(value):
            raise ValueError("entry должен быть именем .js-файла без каталогов")
        return value

    @model_validator(mode="after")
    def _tab_matches_module(self) -> FrontendManifest:
        if self.tab is not None and self.tab.id != self.id:
            raise ValueError("id вкладки должен совпадать с id модуля")
        return self


def _read_json(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"Не удалось прочитать {path.name}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ManifestError(
            f"Некорректный JSON в {path.name}: строка {exc.lineno}, колонка {exc.colno}"
        ) from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{path.name} должен содержать JSON-объект")
    return data


def load_manifest(module_dir: Path) -> ModuleManifest:
    """Читает и валидирует корневой манифест модуля."""
    path = module_dir / "manifest.json"
    if not path.is_file():
        raise ManifestError(f"Отсутствует manifest.json в {module_dir}")

    data = _read_json(path)
    try:
        manifest = ModuleManifest.model_validate(data)
    except Exception as exc:  # pydantic ValidationError
        raise ManifestError(
            f"Ошибка манифеста {manifest_id(module_dir)}: {exc}"
        ) from exc

    if manifest.id != module_dir.name:
        raise ManifestError(
            f"id {manifest.id!r} не совпадает с именем каталога {module_dir.name!r}"
        )
    return manifest


def manifest_id(module_dir: Path) -> str:
    """Имя каталога — единственный id, доступный до разбора манифеста."""
    return module_dir.name


def load_frontend_manifest(
    module_dir: Path, manifest: ModuleManifest
) -> FrontendManifest | None:
    """Читает frontend/manifest.json, если фронтенд включён."""
    if not manifest.frontend.enabled:
        return None

    frontend_dir = module_dir / manifest.frontend.dir
    path = frontend_dir / manifest.frontend.manifest
    if not path.is_file():
        # Модуль может быть чисто backend-ным.
        return None

    data = _read_json(path)
    try:
        frontend = FrontendManifest.model_validate(data)
    except Exception as exc:
        raise ManifestError(
            f"Ошибка frontend-манифеста {manifest.id}: {exc}"
        ) from exc

    if frontend.id != manifest.id:
        raise ManifestError(
            f"frontend id {frontend.id!r} не совпадает с id модуля {manifest.id!r}"
        )
    if frontend.tab is not None and frontend.entry:
        entry_path = frontend_dir / "dist" / frontend.entry
        # Наличие файла проверяем при сборке, а не при старте backend:
        # в dev-режиме бандл может ещё не существовать.
        if entry_path.exists() and not entry_path.is_file():
            raise ManifestError(f"entry {frontend.entry!r} не является файлом")
    return frontend


def compare_semver(left: str, right: str) -> int:
    """Сравнивает две semver-версии без внешних зависимостей.

    Возвращает -1/0/1. Pre-release считается меньше релиза.
    Этого достаточно для проверки min_app_version.
    """

    def parse(value: str) -> tuple[tuple[int, int, int], tuple[str, ...] | None]:
        core = value.partition("+")[0]
        core, _, pre = core.partition("-")
        major, minor, patch = (int(part) for part in core.split("."))
        return (major, minor, patch), tuple(pre.split(".")) if pre else None

    left_core, left_pre = parse(left)
    right_core, right_pre = parse(right)
    if left_core != right_core:
        return -1 if left_core < right_core else 1
    if left_pre is None and right_pre is None:
        return 0
    if left_pre is None:
        return 1
    if right_pre is None:
        return -1
    for a, b in zip(left_pre, right_pre, strict=False):
        if a == b:
            continue
        a_num, b_num = a.isdigit(), b.isdigit()
        if a_num and b_num:
            return -1 if int(a) < int(b) else 1
        if a_num != b_num:
            return -1 if a_num else 1
        return -1 if a < b else 1
    if len(left_pre) == len(right_pre):
        return 0
    return -1 if len(left_pre) < len(right_pre) else 1


__all__ = [
    "BackendSpec",
    "FrontendManifest",
    "FrontendRef",
    "ManifestError",
    "ModuleManifest",
    "RouterSpec",
    "SettingSpec",
    "TabSpec",
    "compare_semver",
    "load_frontend_manifest",
    "load_manifest",
]
