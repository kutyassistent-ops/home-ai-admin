"""Резервное копирование и восстановление SQLite.

Копия создаётся онлайн-API SQLite: база остаётся доступной, а файл
получается согласованным даже при включённом WAL. Рядом с копией
хранится JSON с SHA-256 и размером.

Восстановление намеренно двухфазное:
1. подтверждённая копия проверяется и кладётся в restore-staged.db;
2. при следующем запуске backend (до открытия БД) создаётся страховочная
   копия текущей базы, после чего staged-файл атомарно заменяет app.db.

Так мы не пытаемся подменить файл под работающими соединениями и не
теряем возможность откатиться.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.engine import make_url

from .config import settings
from .errors import AppError, conflict

logger = logging.getLogger(__name__)

BACKUP_NAME_RE = re.compile(
    r"^(?:app|import|pre-restore)-\d{8}-\d{6}-[0-9a-f]{6}\.db$"
)
MAX_IMPORT_BYTES = 256 * 1024 * 1024
KNOWN_TRIGGERS = {
    "trg_audit_no_update",
    "trg_audit_no_delete",
    "trg_confirmation_immutable",
}
REQUIRED_TABLES = {
    "audit_log",
    "modules",
    "role_permissions",
    "sessions",
    "settings",
    "users",
}


def database_path() -> Path:
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite":
        raise AppError(
            "BACKUPS_UNSUPPORTED",
            "Резервные копии доступны только для SQLite",
            409,
        )
    if not url.database or url.database == ":memory:":
        raise AppError(
            "BACKUPS_UNSUPPORTED",
            "Для резервных копий нужен файл базы данных",
            409,
        )
    path = Path(url.database)
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def backup_dir() -> Path:
    path = database_path().parent / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _restore_marker_path() -> Path:
    return database_path().parent / "restore-pending.json"


def _restore_staged_path() -> Path:
    return database_path().parent / "restore-staged.db"


def _restore_result_path() -> Path:
    return database_path().parent / "restore-result.json"


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _new_name(prefix: str) -> str:
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:6]}.db"


def _safe_name(name: str) -> str:
    if not isinstance(name, str) or not BACKUP_NAME_RE.fullmatch(name):
        raise AppError("INVALID_BACKUP_NAME", "Некорректное имя резервной копии", 422)
    return name


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, data: dict[str, Any]) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temp, path)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _sidecar_path(name: str) -> Path:
    return backup_dir() / f"{name}.json"


def _backup_path(name: str) -> Path:
    return backup_dir() / _safe_name(name)


def _sidecar_for(path: Path, *, reason: str, original_name: str | None = None) -> dict:
    stat = path.stat()
    info: dict[str, Any] = {
        "name": path.name,
        "created_at": _iso(_now()),
        "size": int(stat.st_size),
        "sha256": _hash_file(path),
        "reason": reason,
        "source": database_path().name,
    }
    if original_name:
        info["original_name"] = original_name[:255]
    return info


def _validate_sqlite(path: Path) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise AppError("INVALID_BACKUP", "Файл копии пуст или не найден", 422)
    with path.open("rb") as handle:
        header = handle.read(16)
    if header != b"SQLite format 3\x00":
        raise AppError("INVALID_BACKUP", "Это не файл SQLite", 422)

    uri = f"{path.as_uri()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=10)
    except sqlite3.Error as exc:
        raise AppError("INVALID_BACKUP", f"Не удалось открыть копию: {exc}", 422) from exc

    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise AppError("INVALID_BACKUP", "Копия повреждена (integrity_check)", 422)

        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise AppError("INVALID_BACKUP", "Копия содержит нарушения внешних ключей", 422)

        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        missing = sorted(REQUIRED_TABLES - tables)
        if missing:
            raise AppError(
                "INVALID_BACKUP",
                "В копии нет обязательных таблиц: " + ", ".join(missing),
                422,
            )

        views = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view'"
        ).fetchall()
        if views:
            raise AppError("INVALID_BACKUP", "Копия содержит недопустимые view", 422)

        triggers = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        unknown = sorted(triggers - KNOWN_TRIGGERS)
        if unknown:
            raise AppError(
                "INVALID_BACKUP",
                "Копия содержит неизвестные триггеры: " + ", ".join(unknown),
                422,
            )

        user_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(users)")
        }
        required_user_columns = {
            "id",
            "username",
            "password_hash",
            "role",
            "is_active",
        }
        if not required_user_columns.issubset(user_columns):
            raise AppError("INVALID_BACKUP", "Некорректная схема users", 422)

        audit_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(audit_log)")
        }
        if not {"id", "action", "result"}.issubset(audit_columns):
            raise AppError("INVALID_BACKUP", "Некорректная схема audit_log", 422)
    except sqlite3.Error as exc:
        raise AppError("INVALID_BACKUP", f"Ошибка проверки копии: {exc}", 422) from exc
    finally:
        connection.close()


def _create_backup_sync(reason: str, prefix: str = "app") -> dict[str, Any]:
    source_path = database_path()
    if not source_path.is_file():
        raise AppError("DATABASE_NOT_FOUND", "Файл базы данных не найден", 404)

    name = _new_name(prefix)
    destination = backup_dir() / name
    source = sqlite3.connect(str(source_path), timeout=15)
    target = sqlite3.connect(str(destination), timeout=15)
    try:
        source.backup(target)
        target.commit()
        target.execute("PRAGMA journal_mode=DELETE")
        check = target.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise AppError("BACKUP_FAILED", "Созданная копия не прошла проверку", 500)
    except sqlite3.Error as exc:
        destination.unlink(missing_ok=True)
        raise AppError("BACKUP_FAILED", f"Не удалось создать копию: {exc}", 500) from exc
    finally:
        target.close()
        source.close()

    for suffix in ("-wal", "-shm"):
        Path(str(destination) + suffix).unlink(missing_ok=True)

    info = _sidecar_for(destination, reason=reason)
    _write_json(_sidecar_path(name), info)
    logger.info("Создана резервная копия %s (%s байт)", name, info["size"])
    return info


async def create_backup(reason: str = "manual", prefix: str = "app") -> dict[str, Any]:
    return await asyncio.to_thread(_create_backup_sync, reason, prefix)


def _read_info(path: Path) -> dict[str, Any]:
    name = path.name
    sidecar = _read_json(_sidecar_path(name))
    if sidecar is not None and sidecar.get("name") == name:
        return sidecar
    info = _sidecar_for(path, reason="unknown")
    _write_json(_sidecar_path(name), info)
    return info


def list_backups_sync() -> list[dict[str, Any]]:
    directory = backup_dir()
    items: list[dict[str, Any]] = []
    for path in directory.glob("*.db"):
        if not BACKUP_NAME_RE.fullmatch(path.name):
            continue
        try:
            info = _read_info(path)
        except OSError:
            continue
        info["download_url"] = f"/api/backups/{path.name}/download"
        items.append(info)
    items.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
    return items


async def list_backups() -> list[dict[str, Any]]:
    return await asyncio.to_thread(list_backups_sync)


def get_backup(name: str, *, verify: bool = False) -> tuple[Path, dict[str, Any]]:
    path = _backup_path(name)
    if not path.is_file():
        raise AppError("BACKUP_NOT_FOUND", "Резервная копия не найдена", 404)
    info = _read_info(path)
    if verify:
        actual = _hash_file(path)
        expected = str(info.get("sha256", ""))
        if not expected or actual != expected:
            raise AppError(
                "BACKUP_CORRUPTED",
                "Контрольная сумма копии не совпадает",
                409,
            )
    return path, info


async def delete_backup(name: str) -> dict[str, Any]:
    name = _safe_name(name)
    path, info = await asyncio.to_thread(get_backup, name)
    pending = pending_restore_sync()
    if pending and pending.get("backup") == name:
        raise conflict("Копия уже запланирована к восстановлению")
    await asyncio.to_thread(path.unlink, True)
    _sidecar_path(name).unlink(missing_ok=True)
    return info


async def prune_backups(retention: int) -> list[str]:
    def _prune() -> list[str]:
        keep = max(1, min(int(retention), 100))
        items = list_backups_sync()
        deleted: list[str] = []
        for item in items[keep:]:
            name = str(item.get("name", ""))
            if not BACKUP_NAME_RE.fullmatch(name):
                continue
            (backup_dir() / name).unlink(missing_ok=True)
            _sidecar_path(name).unlink(missing_ok=True)
            deleted.append(name)
        return deleted

    return await asyncio.to_thread(_prune)


def _import_backup_sync(data: bytes, original_name: str | None) -> dict[str, Any]:
    if len(data) > MAX_IMPORT_BYTES:
        raise AppError("BACKUP_TOO_LARGE", "Файл копии слишком большой", 413)
    name = _new_name("import")
    directory = backup_dir()
    temp = directory / f".{name}.tmp"
    temp.write_bytes(data)
    try:
        _validate_sqlite(temp)
        destination = directory / name
        os.replace(temp, destination)
        info = _sidecar_for(destination, reason="import", original_name=original_name)
        _write_json(_sidecar_path(name), info)
        return info
    except Exception:
        temp.unlink(missing_ok=True)
        raise


async def import_backup(data: bytes, original_name: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(_import_backup_sync, data, original_name)


def pending_restore_sync() -> dict[str, Any] | None:
    return _read_json(_restore_marker_path())


async def pending_restore() -> dict[str, Any] | None:
    return await asyncio.to_thread(pending_restore_sync)


def _stage_restore_sync(
    name: str,
    *,
    expected_sha256: str | None,
    user_id: str | None,
    username: str | None,
) -> dict[str, Any]:
    marker_path = _restore_marker_path()
    if marker_path.exists():
        raise conflict("Восстановление уже запланировано")

    path, info = get_backup(name, verify=True)
    actual_sha = str(info.get("sha256", ""))
    if expected_sha256 and expected_sha256 != actual_sha:
        raise AppError(
            "BACKUP_CHANGED",
            "Копия изменилась после создания запроса",
            409,
        )

    staged = _restore_staged_path()
    temp = staged.with_name(staged.name + ".tmp")
    shutil.copyfile(path, temp)
    if _hash_file(temp) != actual_sha:
        temp.unlink(missing_ok=True)
        raise AppError("BACKUP_CORRUPTED", "Копия повреждена при подготовке", 409)
    _validate_sqlite(temp)
    os.replace(temp, staged)

    marker = {
        "backup": name,
        "sha256": actual_sha,
        "size": info.get("size"),
        "requested_by": user_id,
        "username": username,
        "requested_at": _iso(_now()),
        "staged": staged.name,
    }
    _write_json(marker_path, marker)
    return marker


async def stage_restore(
    name: str,
    *,
    expected_sha256: str | None = None,
    user_id: str | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        _stage_restore_sync,
        name,
        expected_sha256=expected_sha256,
        user_id=user_id,
        username=username,
    )


def _write_restore_result(result: dict[str, Any]) -> None:
    try:
        _write_json(_restore_result_path(), result)
    except OSError:
        logger.exception("Не удалось сохранить результат восстановления")


def apply_pending_restore() -> dict[str, Any] | None:
    """Применяет отложенное восстановление. Вызывать до init_db()."""
    marker = pending_restore_sync()
    if marker is None:
        return None

    marker_path = _restore_marker_path()
    staged = _restore_staged_path()
    base = {
        "backup": marker.get("backup"),
        "username": marker.get("username"),
        "requested_at": marker.get("requested_at"),
        "applied_at": _iso(_now()),
    }

    try:
        if not staged.is_file():
            raise AppError("RESTORE_STAGED_MISSING", "Нет подготовленного файла", 409)
        actual = _hash_file(staged)
        if actual != marker.get("sha256"):
            raise AppError("BACKUP_CORRUPTED", "Контрольная сумма не совпадает", 409)
        _validate_sqlite(staged)

        safety: dict[str, Any] | None = None
        db_path = database_path()
        if db_path.is_file():
            safety = _create_backup_sync("pre-restore", prefix="pre-restore")

        for suffix in ("-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
        os.replace(staged, db_path)
        for suffix in ("-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)

        result = {
            **base,
            "status": "applied",
            "safety_backup": safety.get("name") if safety else None,
        }
        _write_restore_result(result)
        marker_path.unlink(missing_ok=True)
        logger.warning(
            "База восстановлена из %s; страховочная копия: %s",
            marker.get("backup"),
            safety.get("name") if safety else "нет",
        )
        return result
    except Exception as exc:
        logger.exception("Не удалось применить восстановление")
        result = {
            **base,
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}"[:4000],
        }
        _write_restore_result(result)
        marker_path.unlink(missing_ok=True)
        staged.unlink(missing_ok=True)
        return result


def consume_restore_result() -> dict[str, Any] | None:
    path = _restore_result_path()
    result = _read_json(path)
    path.unlink(missing_ok=True)
    return result


__all__ = [
    "MAX_IMPORT_BYTES",
    "apply_pending_restore",
    "backup_dir",
    "consume_restore_result",
    "create_backup",
    "database_path",
    "delete_backup",
    "get_backup",
    "import_backup",
    "list_backups",
    "list_backups_sync",
    "pending_restore",
    "pending_restore_sync",
    "prune_backups",
    "stage_restore",
]
