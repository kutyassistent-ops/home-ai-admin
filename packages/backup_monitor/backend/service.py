"""Read-only inventory and verification for application SQLite backups."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.core import backups
from backend.core.backups import BACKUP_NAME_RE, database_path
from backend.core.errors import AppError

MAX_LISTED_BACKUPS = 200
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
LEGACY_BACKUP_NAME_RE = re.compile(
    r"^pre-uptime-extensions-\d{8}-\d{6}\.sqlite3$"
)
DEFAULT_STALE_AFTER_HOURS = 168
MAX_STALE_AFTER_HOURS = 8760


def _is_backup_name(name: str) -> bool:
    return bool(
        BACKUP_NAME_RE.fullmatch(name) or LEGACY_BACKUP_NAME_RE.fullmatch(name)
    )


def stale_after_hours(value: Any) -> int:
    try:
        hours = int(value)
    except (TypeError, ValueError, OverflowError):
        hours = DEFAULT_STALE_AFTER_HOURS
    return max(1, min(hours, MAX_STALE_AFTER_HOURS))


def _backup_directory() -> Path:
    # Do not call backups.backup_dir(): that helper creates the directory.
    return database_path().parent / "backups"


def _read_sidecar(path: Path) -> tuple[dict[str, Any] | None, str]:
    sidecar_path = path.with_name(path.name + ".json")
    if sidecar_path.is_symlink():
        return None, "invalid"
    if not sidecar_path.is_file():
        return None, "missing"
    try:
        value = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None, "invalid"
    if not isinstance(value, dict):
        return None, "invalid"
    return value, "present"


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _metadata_status(
    path: Path,
    sidecar: dict[str, Any] | None,
    sidecar_state: str,
    size: int,
) -> str:
    if sidecar_state == "missing":
        return "missing"
    if sidecar_state != "present" or sidecar is None:
        return "invalid"
    if sidecar.get("name") != path.name:
        return "invalid"
    if not isinstance(sidecar.get("sha256"), str) or not SHA256_RE.fullmatch(
        sidecar["sha256"]
    ):
        return "invalid"
    if _parse_time(sidecar.get("created_at")) is None:
        return "invalid"
    if not isinstance(sidecar.get("size"), int) or isinstance(
        sidecar.get("size"), bool
    ):
        return "invalid"
    if sidecar["size"] != size:
        return "size_mismatch"
    return "ok"


def _backup_item(path: Path, now: datetime, threshold: int) -> dict[str, Any] | None:
    try:
        if path.is_symlink() or not path.is_file() or not _is_backup_name(path.name):
            return None
        stat = path.stat()
        sidecar, sidecar_state = _read_sidecar(path)
    except OSError:
        return None

    created = _parse_time(sidecar.get("created_at")) if sidecar else None
    created_at_source = "sidecar"
    if created is None:
        created = datetime.fromtimestamp(stat.st_mtime, UTC)
        created_at_source = "file"
    age_hours = max(0.0, (now - created).total_seconds() / 3600)
    reason = sidecar.get("reason") if sidecar else "unknown"
    if LEGACY_BACKUP_NAME_RE.fullmatch(path.name):
        reason = "legacy"
    if not isinstance(reason, str):
        reason = "unknown"

    return {
        "name": path.name,
        "created_at": created.isoformat(),
        "created_at_source": created_at_source,
        "age_hours": round(age_hours, 2),
        "stale": age_hours > threshold,
        "size": stat.st_size,
        "reason": reason[:64],
        "metadata_status": _metadata_status(path, sidecar, sidecar_state, stat.st_size),
    }


def get_monitor_status(threshold: Any = DEFAULT_STALE_AFTER_HOURS) -> dict[str, Any]:
    """List backup files without creating directories or repairing sidecars."""
    threshold = stale_after_hours(threshold)
    directory = _backup_directory()
    now = datetime.now(UTC)
    items: list[dict[str, Any]] = []
    total_count = 0
    total_bytes = 0

    if directory.is_dir() and not directory.is_symlink():
        try:
            paths = list(directory.iterdir())
        except OSError:
            paths = []
        for path in paths:
            item = _backup_item(path, now, threshold)
            if item is None:
                continue
            total_count += 1
            total_bytes += item["size"]
            items.append(item)

    items.sort(key=lambda item: item["created_at"], reverse=True)
    latest = items[0] if items else None
    if latest is None:
        state = "missing"
    elif latest["stale"]:
        state = "stale"
    else:
        state = "fresh"

    return {
        "state": state,
        "threshold_hours": threshold,
        "count": total_count,
        "listed_count": min(total_count, MAX_LISTED_BACKUPS),
        "total_bytes": total_bytes,
        "latest": latest,
        "items": items[:MAX_LISTED_BACKUPS],
    }


def verify_backup(name: str) -> dict[str, Any]:
    """Verify a selected backup using read-only file and SQLite operations."""
    if not isinstance(name, str) or not _is_backup_name(name):
        raise AppError("INVALID_BACKUP_NAME", "Некорректное имя резервной копии", 422)

    directory = _backup_directory()
    path = directory / name
    if path.is_symlink() or not path.is_file() or path.resolve().parent != directory.resolve():
        raise AppError("BACKUP_NOT_FOUND", "Резервная копия не найдена", 404)

    sidecar, sidecar_state = _read_sidecar(path)
    expected_hash = sidecar.get("sha256") if sidecar else None
    if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(expected_hash):
        expected_hash = None

    try:
        actual_hash = backups._hash_file(path)
        checksum_status = (
            "missing" if expected_hash is None else
            "match" if actual_hash == expected_hash else
            "mismatch"
        )
    except OSError:
        checksum_status = "error"

    sqlite_valid = False
    try:
        backups._validate_sqlite(path)
        sqlite_valid = True
    except AppError:
        pass
    except OSError:
        pass

    result_state = (
        "ok"
        if sqlite_valid and checksum_status == "match"
        else "checksum_missing"
        if sqlite_valid and checksum_status == "missing"
        else "checksum_mismatch"
        if checksum_status == "mismatch"
        else "sqlite_failed"
    )
    return {
        "name": name,
        "checked_at": datetime.now(UTC).isoformat(),
        "state": result_state,
        "ok": result_state == "ok",
        "sqlite_valid": sqlite_valid,
        "checksum_status": checksum_status,
        "metadata_status": _metadata_status(
            path,
            sidecar,
            sidecar_state,
            path.stat().st_size,
        ),
    }


__all__ = ["get_monitor_status", "stale_after_hours", "verify_backup"]
