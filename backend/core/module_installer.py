"""Установка, создание и удаление модулей.

Модель доверия как в MikoPBX: модуль — это доверенный код. Поэтому
установщик не пытается «обезвредить» Python-код, а делает три вещи:

1. Проверяет архив до распаковки: zip-slip, симлинки, размеры, имена.
2. Проверяет манифест и конфликты с уже загруженными модулями.
3. Не запускает код сразу: модуль попадает в data/modules, а backend
   подхватывает его только при следующем старте.

Установка из ZIP проходит через общий шлюз подтверждений: архив
распаковывается в staging, пользователь подтверждает действие, и только
после этого каталог переносится в data/modules. Создание из шаблона
пишет только известные файлы и не требует подтверждения, но требует
прав modules.manage и записывается в аудит.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import stat
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import PROJECT_DIR, settings
from .errors import AppError, conflict
from .manifest import (
    FrontendManifest,
    ManifestError,
    ModuleManifest,
    compare_semver,
    load_frontend_manifest,
    load_manifest,
)
from .module_registry import ModuleRegistry
from .module_registry import registry as global_registry

logger = logging.getLogger(__name__)

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_EXTRACTED_BYTES = 25 * 1024 * 1024
MAX_FILES = 500
MAX_PATH_LENGTH = 512

STAGING_DIR_NAME = ".staging"
TRASH_DIR_NAME = ".trash"
PENDING_FILE_NAME = ".pending-restart.json"

TOKEN_RE = re.compile(r"^[a-f0-9]{32}$")
MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")
ICON_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

# Служебные каталоги, которым не место в архиве модуля.
BLOCKED_PARTS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
}
WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


@dataclass(frozen=True)
class StagedModule:
    """Распакованный и проверенный модуль, ожидающий подтверждения."""

    token: str
    module_id: str
    name: str
    version: str
    path: Path
    file_count: int
    extracted_bytes: int
    archive_sha256: str
    manifest_sha256: str
    has_frontend: bool = False
    tab_title: str | None = None

    def public_dict(self) -> dict[str, Any]:
        """Данные для UI: без staging-токена и абсолютных путей."""
        return {
            "module_id": self.module_id,
            "name": self.name,
            "version": self.version,
            "files": self.file_count,
            "size": self.extracted_bytes,
            "has_frontend": self.has_frontend,
            "tab_title": self.tab_title,
        }


def _installed_root() -> Path:
    return settings.installed_modules_dir.resolve()


def _ensure_layout() -> Path:
    root = _installed_root()
    root.mkdir(parents=True, exist_ok=True)
    (root / STAGING_DIR_NAME).mkdir(exist_ok=True)
    (root / TRASH_DIR_NAME).mkdir(exist_ok=True)
    return root


def _display_path(path: Path) -> str:
    """Путь относительно корня проекта; абсолютный путь не раскрываем."""
    try:
        return path.resolve().relative_to(PROJECT_DIR).as_posix()
    except ValueError:
        return path.name


def _archive_error(code: str, message: str) -> AppError:
    return AppError(code, message, 422)


def _validate_part(part: str) -> None:
    if not part or part in (".", ".."):
        raise _archive_error("MODULE_ARCHIVE_PATH", "Пустой элемент пути в архиве")
    if part.startswith("."):
        raise _archive_error(
            "MODULE_ARCHIVE_PATH",
            f"Скрытые файлы и каталоги запрещены: {part!r}",
        )
    if part.casefold() in BLOCKED_PARTS:
        raise _archive_error(
            "MODULE_ARCHIVE_PATH",
            f"Служебный каталог запрещён: {part!r}",
        )
    if part.casefold().endswith(".pyc"):
        raise _archive_error("MODULE_ARCHIVE_PATH", "Файлы .pyc запрещены")
    if len(part) > 255:
        raise _archive_error("MODULE_ARCHIVE_PATH", "Слишком длинное имя файла")
    if any(char in '<>:"|?*' for char in part) or any(
        ord(char) < 32 for char in part
    ):
        raise _archive_error(
            "MODULE_ARCHIVE_PATH",
            f"Недопустимые символы в имени: {part!r}",
        )
    if part.endswith((" ", ".")):
        raise _archive_error(
            "MODULE_ARCHIVE_PATH",
            f"Имя не должно заканчиваться пробелом или точкой: {part!r}",
        )
    if part.split(".", 1)[0].upper() in WINDOWS_RESERVED:
        raise _archive_error(
            "MODULE_ARCHIVE_PATH",
            f"Зарезервированное имя Windows: {part!r}",
        )


def _archive_entries(
    archive: zipfile.ZipFile,
) -> list[tuple[tuple[str, ...], zipfile.ZipInfo]]:
    """Проверяет записи архива и убирает общий корневой каталог."""
    infos = archive.infolist()
    if len(infos) > MAX_FILES * 4:
        raise _archive_error(
            "MODULE_ARCHIVE_TOO_MANY_FILES",
            f"В архиве слишком много записей (максимум {MAX_FILES} файлов)",
        )

    entries: list[tuple[tuple[str, ...], zipfile.ZipInfo]] = []
    for info in infos:
        mode = (info.external_attr >> 16) & 0xFFFF
        if info.is_dir() or stat.S_ISDIR(mode):
            continue
        if info.flag_bits & 0x1:
            raise _archive_error(
                "MODULE_ARCHIVE_ENCRYPTED",
                "Зашифрованные ZIP-архивы не поддерживаются",
            )
        if stat.S_ISLNK(mode):
            raise _archive_error(
                "MODULE_ARCHIVE_SYMLINK",
                "Символические ссылки в архиве запрещены",
            )

        raw = info.filename
        if not raw:
            continue
        # PowerShell Compress-Archive пишет обратные слэши. Приводим их
        # к прямым, но проверяем уже нормализованный путь.
        name = raw.replace("\\", "/")
        if name.startswith("/") or WINDOWS_DRIVE_RE.match(name):
            raise _archive_error(
                "MODULE_ARCHIVE_PATH",
                f"Абсолютный путь в архиве запрещён: {raw!r}",
            )
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if not parts:
            continue
        if any(part == ".." for part in parts):
            raise _archive_error(
                "MODULE_ARCHIVE_PATH",
                f"Выход за пределы каталога запрещён: {raw!r}",
            )
        if parts[0] == "__MACOSX":
            continue
        for part in parts:
            _validate_part(part)
        entries.append((tuple(parts), info))

    if not entries:
        raise _archive_error("MODULE_ARCHIVE_EMPTY", "Архив не содержит файлов")

    # Если всё лежит в одной папке (частый случай: zip папки модуля),
    # убираем её, чтобы manifest.json оказался в корне.
    roots = {parts[0] for parts, _ in entries}
    has_root_file = any(len(parts) == 1 for parts, _ in entries)
    if len(roots) == 1 and not has_root_file:
        entries = [
            (parts[1:], info) for parts, info in entries if len(parts) > 1
        ]

    seen: set[str] = set()
    for parts, _ in entries:
        key = "/".join(part.casefold() for part in parts)
        if key in seen:
            raise _archive_error(
                "MODULE_ARCHIVE_DUPLICATE",
                f"Дубликат пути в архиве: {'/'.join(parts)}",
            )
        seen.add(key)
        if len("/".join(parts)) > MAX_PATH_LENGTH:
            raise _archive_error("MODULE_ARCHIVE_PATH", "Слишком длинный путь")

    if len(entries) > MAX_FILES:
        raise _archive_error(
            "MODULE_ARCHIVE_TOO_MANY_FILES",
            f"В архиве больше {MAX_FILES} файлов",
        )
    if not any(parts == ("manifest.json",) for parts, _ in entries):
        raise _archive_error(
            "MODULE_MANIFEST_MISSING",
            "В корне архива нет manifest.json",
        )
    return entries


def _extract(
    archive: zipfile.ZipFile,
    entries: list[tuple[tuple[str, ...], zipfile.ZipInfo]],
    target: Path,
) -> tuple[int, int]:
    total = 0
    for parts, info in entries:
        destination = target.joinpath(*parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, destination.open("wb") as output:
            while True:
                chunk = source.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_EXTRACTED_BYTES:
                    raise _archive_error(
                        "MODULE_ARCHIVE_TOO_LARGE",
                        "Распакованный архив превышает допустимый размер",
                    )
                output.write(chunk)
    return len(entries), total


def _check_python_syntax(module_dir: Path) -> None:
    for path in module_dir.rglob("*.py"):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise _archive_error(
                "MODULE_PYTHON_INVALID",
                f"Не удалось прочитать {path.relative_to(module_dir)}: {exc}",
            ) from exc
        try:
            compile(source, str(path), "exec")
        except SyntaxError as exc:
            raise _archive_error(
                "MODULE_PYTHON_INVALID",
                f"Синтаксическая ошибка в {path.relative_to(module_dir)}: "
                f"строка {exc.lineno}: {exc.msg}",
            ) from exc


def _validate_manifest(
    manifest: ModuleManifest,
    module_dir: Path,
    target_registry: ModuleRegistry,
) -> FrontendManifest | None:
    if manifest.is_core or manifest.id == "core":
        raise _archive_error(
            "MODULE_CORE_PROTECTED",
            "Модуль core встроен и не устанавливается из архива",
        )
    if manifest.min_app_version and compare_semver(
        settings.app_version, manifest.min_app_version
    ) < 0:
        raise _archive_error(
            "MODULE_APP_VERSION",
            f"Требуется Home AI Admin >= {manifest.min_app_version} "
            f"(сейчас {settings.app_version})",
        )
    if manifest.id in target_registry:
        raise conflict(f"Модуль {manifest.id!r} уже загружен")
    for root in (settings.modules_dir.resolve(), _installed_root()):
        if (root / manifest.id).exists():
            raise conflict(f"Каталог модуля {manifest.id!r} уже существует")

    existing_prefixes: dict[str, str] = {}
    for module in target_registry.all():
        for spec in module.manifest.backend.routers:
            existing_prefixes[spec.prefix] = module.id
    own_prefixes: set[str] = set()
    for spec in manifest.backend.routers:
        owner = existing_prefixes.get(spec.prefix)
        if owner is not None:
            raise conflict(
                f"Префикс {spec.prefix} уже занят модулем {owner}"
            )
        if spec.prefix in own_prefixes:
            raise _archive_error(
                "MODULE_PREFIX_DUPLICATE",
                f"Префикс {spec.prefix} указан дважды",
            )
        own_prefixes.add(spec.prefix)

    for dependency in manifest.dependencies:
        if dependency not in target_registry:
            raise _archive_error(
                "MODULE_DEPENDENCY_MISSING",
                f"Не найдена зависимость: {dependency}",
            )

    frontend = load_frontend_manifest(module_dir, manifest)
    if frontend is not None and frontend.tab is not None:
        entry = (
            module_dir
            / manifest.frontend.dir
            / "dist"
            / frontend.entry
        )
        if not entry.is_file() or entry.stat().st_size == 0:
            raise _archive_error(
                "MODULE_FRONTEND_MISSING",
                "Модуль объявляет вкладку, но в архиве нет "
                f"{manifest.frontend.dir}/dist/{frontend.entry}. "
                "Соберите фронтенд перед упаковкой.",
            )
    _check_python_syntax(module_dir)
    return frontend


def stage_archive(
    data: bytes,
    filename: str,
    *,
    module_registry: ModuleRegistry | None = None,
) -> StagedModule:
    """Распаковывает ZIP в staging и проверяет его без запуска кода."""
    target_registry = module_registry or global_registry
    if not data:
        raise _archive_error("MODULE_ARCHIVE_EMPTY", "Пустой файл")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise _archive_error(
            "MODULE_ARCHIVE_TOO_LARGE",
            f"Архив больше {MAX_ARCHIVE_BYTES // (1024 * 1024)} МБ",
        )

    _ensure_layout()
    cleanup_staging()

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise _archive_error(
            "MODULE_ARCHIVE_INVALID",
            "Файл не является корректным ZIP-архивом",
        ) from exc

    token = secrets.token_hex(16)
    container = _installed_root() / STAGING_DIR_NAME / token
    payload_dir = container / ".payload"
    try:
        with archive:
            entries = _archive_entries(archive)
            payload_dir.mkdir(parents=True)
            file_count, extracted_bytes = _extract(
                archive, entries, payload_dir
            )

        try:
            raw_manifest = (payload_dir / "manifest.json").read_text(
                encoding="utf-8"
            )
            manifest = ModuleManifest.model_validate(json.loads(raw_manifest))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise _archive_error(
                "MODULE_MANIFEST_INVALID",
                f"Ошибка manifest.json: {exc}",
            ) from exc

        module_dir = container / manifest.id
        payload_dir.rename(module_dir)
        try:
            # load_manifest дополнительно сверяет id с именем каталога.
            manifest = load_manifest(module_dir)
            frontend = _validate_manifest(
                manifest, module_dir, target_registry
            )
        except ManifestError as exc:
            raise _archive_error(
                "MODULE_MANIFEST_INVALID", str(exc)
            ) from exc

        manifest_sha256 = hashlib.sha256(
            (module_dir / "manifest.json").read_bytes()
        ).hexdigest()
        return StagedModule(
            token=token,
            module_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            path=module_dir,
            file_count=file_count,
            extracted_bytes=extracted_bytes,
            archive_sha256=hashlib.sha256(data).hexdigest(),
            manifest_sha256=manifest_sha256,
            has_frontend=frontend is not None,
            tab_title=frontend.tab.title if frontend and frontend.tab else None,
        )
    except Exception:
        shutil.rmtree(container, ignore_errors=True)
        raise


def discard_staged(token: str) -> None:
    """Удаляет staging-каталог; используется при отмене установки."""
    if not TOKEN_RE.fullmatch(token):
        return
    shutil.rmtree(
        _installed_root() / STAGING_DIR_NAME / token,
        ignore_errors=True,
    )


def commit_staged(
    token: str,
    *,
    expected_module_id: str,
    expected_manifest_sha256: str,
    username: str | None = None,
) -> dict[str, Any]:
    """Переносит подтверждённый staging-модуль в data/modules."""
    if not TOKEN_RE.fullmatch(token):
        raise AppError(
            "MODULE_STAGING_INVALID",
            "Некорректный идентификатор установки",
            422,
        )
    container = _installed_root() / STAGING_DIR_NAME / token
    if not container.is_dir():
        raise AppError(
            "MODULE_STAGING_EXPIRED",
            "Сессия установки истекла. Загрузите архив заново.",
            409,
        )

    directories = [item for item in container.iterdir() if item.is_dir()]
    if len(directories) != 1:
        raise AppError(
            "MODULE_STAGING_INVALID",
            "Повреждённый staging-каталог",
            409,
        )
    module_dir = directories[0]
    try:
        manifest = load_manifest(module_dir)
    except ManifestError as exc:
        raise AppError("MODULE_MANIFEST_INVALID", str(exc), 422) from exc

    if manifest.id != expected_module_id:
        raise AppError(
            "MODULE_STAGING_MISMATCH",
            "Манифест в staging не совпадает с подтверждённым",
            409,
        )
    actual_sha256 = hashlib.sha256(
        (module_dir / "manifest.json").read_bytes()
    ).hexdigest()
    if actual_sha256 != expected_manifest_sha256:
        raise AppError(
            "MODULE_STAGING_MISMATCH",
            "Манифест изменился после подтверждения",
            409,
        )

    target = _installed_root() / manifest.id
    if target.exists():
        raise conflict(f"Каталог модуля {manifest.id!r} уже существует")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        module_dir.rename(target)
    except OSError as exc:
        raise AppError(
            "MODULE_INSTALL_FAILED",
            f"Не удалось переместить модуль: {exc}",
            500,
        ) from exc

    shutil.rmtree(container, ignore_errors=True)
    marker = mark_pending_restart(
        action="install",
        module_id=manifest.id,
        username=username,
    )
    logger.info("Модуль %s установлен в %s", manifest.id, target)
    return {
        "module_id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "restart_required": True,
        "pending": marker,
    }


def uninstall(
    module_id: str,
    *,
    module_registry: ModuleRegistry | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    """Убирает установленный модуль в .trash; встроенные не трогает."""
    target_registry = module_registry or global_registry
    module = target_registry.get(module_id)
    if module is None:
        raise AppError("MODULE_NOT_FOUND", "Модуль не найден", 404)
    if module.source != "installed":
        raise AppError(
            "MODULE_BUILTIN_PROTECTED",
            "Встроенный модуль нельзя удалить через интерфейс",
            409,
        )

    root = _installed_root()
    module_dir = Path(module.path).resolve()
    if module_dir.parent != root:
        raise AppError(
            "MODULE_PATH_INVALID",
            "Каталог модуля находится вне data/modules",
            409,
        )

    if not module_dir.exists():
        marker = mark_pending_restart(
            action="uninstall",
            module_id=module_id,
            username=username,
        )
        return {
            "module_id": module_id,
            "already_removed": True,
            "restart_required": True,
            "pending": marker,
        }

    trash = root / TRASH_DIR_NAME
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    destination = trash / f"{module_id}-{stamp}"
    counter = 1
    while destination.exists():
        destination = trash / f"{module_id}-{stamp}-{counter}"
        counter += 1
    try:
        module_dir.rename(destination)
    except OSError as exc:
        raise AppError(
            "MODULE_UNINSTALL_FAILED",
            f"Не удалось удалить модуль: {exc}",
            500,
        ) from exc

    marker = mark_pending_restart(
        action="uninstall",
        module_id=module_id,
        username=username,
    )
    logger.info("Модуль %s перемещён в %s", module_id, destination)
    return {
        "module_id": module_id,
        "trash": _display_path(destination),
        "restart_required": True,
        "pending": marker,
    }


def cleanup_staging(*, max_age_hours: int = 24) -> int:
    """Удаляет старые staging-каталоги (неподтверждённые установки)."""
    root = _installed_root() / STAGING_DIR_NAME
    if not root.is_dir():
        return 0
    cutoff = datetime.now(UTC) - timedelta(hours=max_age_hours)
    removed = 0
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        try:
            modified = datetime.fromtimestamp(entry.stat().st_mtime, UTC)
        except OSError:
            continue
        if modified < cutoff:
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def _pending_path() -> Path:
    return _installed_root() / PENDING_FILE_NAME


def mark_pending_restart(
    *,
    action: str,
    module_id: str | None,
    username: str | None = None,
) -> dict[str, Any]:
    """Фиксирует, что изменения вступят в силу только после рестарта."""
    root = _ensure_layout()
    payload: dict[str, Any] = {
        "action": action,
        "module_id": module_id,
        "username": username,
        "at": datetime.now(UTC).isoformat(),
    }
    temporary = root / f"{PENDING_FILE_NAME}.tmp"
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, root / PENDING_FILE_NAME)
    return payload


def pending_restart() -> dict[str, Any] | None:
    path = _pending_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Не удалось прочитать маркер перезапуска: %s", path)
        return None
    return data if isinstance(data, dict) else None


def clear_pending_restart() -> None:
    _pending_path().unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Шаблон нового модуля
# ---------------------------------------------------------------------------

_ROUTER_TEMPLATE = '''"""API модуля __MODULE_ID__."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db import get_session
from backend.core.module_settings import get_setting
from backend.core.security import AuthContext, require_permission

router = APIRouter()


@router.get("/hello")
async def hello(
    auth: AuthContext = Depends(
        require_permission("__MODULE_ID__.read", module_id="__MODULE_ID__")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {
        "module": "__MODULE_ID__",
        "user": auth.user.username,
        "greeting": await get_setting(session, "__MODULE_ID__", "greeting"),
    }
'''

_FRONTEND_SOURCE_TEMPLATE = '''"use client";

/**
 * Интерфейс модуля __MODULE_ID__.
 *
 * Соберите бандл перед установкой или пересборкой приложения:
 *   cd frontend
 *   npm run build:modules -- --only=__MODULE_ID__
 */

import { useEffect, useState } from "react";

interface Hello {
  module: string;
  user: string;
  greeting: string | null;
}

export default function ModuleHome({
  module,
}: {
  module: { name: string };
}) {
  const [data, setData] = useState<Hello | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    window
      .__HOME_AI__!.request<Hello>("/api/__MODULE_ID__/hello")
      .then((value) => {
        if (!cancelled) setData(value);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : "Не удалось загрузить данные",
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">{module.name}</h1>
        <p className="mt-1 text-sm text-slate-500">
          Модуль создан из шаблона. Измените backend/router.py и
          frontend/src/index.tsx, затем пересоберите бандл.
        </p>
      </div>

      {error ? (
        <div
          className={
            "rounded-lg border border-red-300 bg-red-50 p-3 text-sm " +
            "text-red-800 dark:border-red-900 dark:bg-red-950 " +
            "dark:text-red-200"
          }
        >
          {error}
        </div>
      ) : null}

      {data ? (
        <div className="grid gap-3 md:grid-cols-2">
          <div
            className={
              "rounded-xl border border-slate-200 bg-white p-4 " +
              "dark:border-slate-800 dark:bg-slate-900"
            }
          >
            <div className="text-xs uppercase tracking-wide text-slate-400">
              Приветствие
            </div>
            <div className="mt-1 text-sm">{data.greeting || "—"}</div>
          </div>
          <div
            className={
              "rounded-xl border border-slate-200 bg-white p-4 " +
              "dark:border-slate-800 dark:bg-slate-900"
            }
          >
            <div className="text-xs uppercase tracking-wide text-slate-400">
              Пользователь
            </div>
            <div className="mt-1 text-sm">{data.user || "—"}</div>
          </div>
        </div>
      ) : (
        <div className="text-sm text-slate-500">Загрузка…</div>
      )}
    </div>
  );
}
'''

_FRONTEND_BUNDLE_TEMPLATE = '''const React = window.__APP_REACT__;
const { useEffect, useState } = React;

export default function ModuleHome({ module }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    window.__HOME_AI__
      .request("/api/__MODULE_ID__/hello")
      .then((value) => {
        if (!cancelled) setData(value);
      })
      .catch((cause) => {
        if (!cancelled) {
          setError(
            cause && cause.message
              ? cause.message
              : "Не удалось загрузить данные",
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const card = (title, value) =>
    React.createElement(
      "div",
      {
        className:
          "rounded-xl border border-slate-200 bg-white p-4 " +
          "dark:border-slate-800 dark:bg-slate-900",
      },
      React.createElement(
        "div",
        {
          className:
            "text-xs uppercase tracking-wide text-slate-400",
        },
        title,
      ),
      React.createElement("div", { className: "mt-1 text-sm" }, value),
    );

  return React.createElement(
    "div",
    { className: "space-y-4" },
    React.createElement(
      "div",
      null,
      React.createElement(
        "h1",
        { className: "text-xl font-semibold" },
        module.name,
      ),
      React.createElement(
        "p",
        { className: "mt-1 text-sm text-slate-500" },
        "Модуль создан из шаблона. Измените backend/router.py и " +
          "frontend/src/index.tsx, затем пересоберите бандл.",
      ),
    ),
    error
      ? React.createElement(
          "div",
          {
            className:
              "rounded-lg border border-red-300 bg-red-50 p-3 text-sm " +
              "text-red-800 dark:border-red-900 dark:bg-red-950 " +
              "dark:text-red-200",
          },
          error,
        )
      : null,
    data
      ? React.createElement(
          "div",
          { className: "grid gap-3 md:grid-cols-2" },
          card("Приветствие", data.greeting || "—"),
          card("Пользователь", data.user || "—"),
        )
      : React.createElement(
          "div",
          { className: "text-sm text-slate-500" },
          "Загрузка…",
        ),
  );
}
'''

_README_TEMPLATE = """# __NAME__

Модуль создан из шаблона Home AI Admin.

## Что дальше

1. Backend: `backend/router.py`, префикс API — `/api/__MODULE_ID__`.
2. Frontend: `frontend/src/index.tsx`. После изменений соберите бандл:

   ```powershell
   cd frontend
   npm run build:modules -- --only=__MODULE_ID__
   ```

3. Перезапустите backend, чтобы применить новый backend-код.
4. Настройки модуля описаны в `manifest.json` и меняются на странице
   «Модули» без перезапуска.

## Проверка

- `GET /api/__MODULE_ID__/hello` — пример эндпоинта.
- Вкладка модуля появляется в интерфейсе после перезапуска backend.

Подробнее: `docs/modules.md` в корне проекта.
"""


def _write_text(path: Path, content: str) -> None:
    """Пишет UTF-8 с LF независимо от платформы."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))


def _ensure_new_module_id(
    module_id: str,
    target_registry: ModuleRegistry,
) -> None:
    if not MODULE_ID_RE.fullmatch(module_id):
        raise AppError(
            "MODULE_ID_INVALID",
            "id модуля: ^[a-z][a-z0-9_]{2,31}$",
            422,
        )
    if module_id == "core":
        raise AppError("MODULE_CORE_PROTECTED", "id core зарезервирован", 409)
    if module_id in target_registry:
        raise conflict(f"Модуль {module_id!r} уже загружен")
    for root in (settings.modules_dir.resolve(), _installed_root()):
        if (root / module_id).exists():
            raise conflict(f"Каталог модуля {module_id!r} уже существует")


def create_scaffold(
    *,
    module_id: str,
    name: str,
    description: str = "",
    author: str = "",
    icon: str = "box",
    username: str | None = None,
    module_registry: ModuleRegistry | None = None,
) -> dict[str, Any]:
    """Создаёт backend-only каркас с готовым фронтенд-бандлом."""
    target_registry = module_registry or global_registry
    _ensure_new_module_id(module_id, target_registry)

    clean_name = name.strip() or module_id
    if len(clean_name) > 128:
        raise AppError("MODULE_NAME_INVALID", "Слишком длинное имя", 422)
    clean_description = description.strip()[:4000]
    clean_author = author.strip()[:128] or "local"
    clean_icon = icon if ICON_RE.fullmatch(icon) else "box"

    manifest = {
        "id": module_id,
        "name": clean_name,
        "version": "0.1.0",
        "description": clean_description,
        "author": clean_author,
        "icon": clean_icon,
        "default_enabled": True,
        "sort_order": 900,
        "permissions": [f"{module_id}.read"],
        "dangerous_actions": [],
        "dependencies": [],
        "settings": [
            {
                "key": "greeting",
                "type": "string",
                "default": f"Привет из модуля {clean_name}",
                "label": "Приветствие",
                "description": "Пример настройки, которую можно менять без рестарта.",
            }
        ],
        "backend": {
            "routers": [
                {
                    "module": "router",
                    "attribute": "router",
                    "prefix": f"/api/{module_id}",
                    "tags": [module_id],
                }
            ],
            "models": [],
            "services": [],
            "migrations": "migrations",
        },
        "frontend": {
            "enabled": True,
            "dir": "frontend",
            "manifest": "manifest.json",
        },
    }
    try:
        ModuleManifest.model_validate(manifest)
    except ValueError as exc:
        raise AppError("MODULE_MANIFEST_INVALID", str(exc), 422) from exc

    frontend_manifest = {
        "id": module_id,
        "tab": {
            "id": module_id,
            "title": clean_name[:64],
            "icon": clean_icon,
            "order": 900,
        },
        "entry": "index.js",
    }

    root = _ensure_layout()
    target = root / module_id
    if target.exists():
        raise conflict(f"Каталог модуля {module_id!r} уже существует")

    try:
        target.mkdir(parents=False)
        _write_text(
            target / "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        )
        _write_text(
            target / "backend" / "__init__.py",
            f'"""Backend модуля {module_id}."""\n',
        )
        _write_text(
            target / "backend" / "router.py",
            _ROUTER_TEMPLATE.replace("__MODULE_ID__", module_id),
        )
        _write_text(
            target / "frontend" / "manifest.json",
            json.dumps(frontend_manifest, ensure_ascii=False, indent=2) + "\n",
        )
        _write_text(
            target / "frontend" / "src" / "index.tsx",
            _FRONTEND_SOURCE_TEMPLATE.replace("__MODULE_ID__", module_id),
        )
        _write_text(
            target / "frontend" / "dist" / "index.js",
            _FRONTEND_BUNDLE_TEMPLATE.replace("__MODULE_ID__", module_id),
        )
        _write_text(
            target / "README.md",
            _README_TEMPLATE.replace("__MODULE_ID__", module_id).replace(
                "__NAME__", clean_name
            ),
        )
        # Проверяем результат теми же правилами, что и ZIP-установку.
        created = load_manifest(target)
        load_frontend_manifest(target, created)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise

    marker = mark_pending_restart(
        action="scaffold",
        module_id=module_id,
        username=username,
    )
    logger.info("Создан шаблон модуля %s в %s", module_id, target)
    return {
        "module_id": module_id,
        "name": clean_name,
        "path": _display_path(target),
        "restart_required": True,
        "pending": marker,
    }


__all__ = [
    "MAX_ARCHIVE_BYTES",
    "MAX_EXTRACTED_BYTES",
    "MAX_FILES",
    "StagedModule",
    "cleanup_staging",
    "clear_pending_restart",
    "commit_staged",
    "create_scaffold",
    "discard_staged",
    "mark_pending_restart",
    "pending_restart",
    "stage_archive",
    "uninstall",
]
