"""Read-only behavior tests for the installable backup monitor package."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backend.core.errors import AppError

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "packages"
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from backup_monitor.backend import service  # noqa: E402


def _valid_sqlite(path: Path) -> None:
    import sqlite3

    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                username TEXT,
                password_hash TEXT,
                role TEXT,
                is_active INTEGER
            );
            CREATE TABLE sessions (id TEXT PRIMARY KEY);
            CREATE TABLE settings (key TEXT PRIMARY KEY, value_json TEXT);
            CREATE TABLE modules (id TEXT PRIMARY KEY);
            CREATE TABLE role_permissions (role TEXT, permission TEXT);
            CREATE TABLE audit_log (id INTEGER PRIMARY KEY, action TEXT, result TEXT);
            """
        )
        connection.commit()
    finally:
        connection.close()


def _add_sidecar(path: Path, *, created_at: datetime, digest: str | None = None) -> None:
    path.with_name(path.name + ".json").write_text(
        json.dumps(
            {
                "name": path.name,
                "created_at": created_at.isoformat(),
                "size": path.stat().st_size,
                "sha256": digest or hashlib.sha256(path.read_bytes()).hexdigest(),
                "reason": "manual",
                "source": "app.db",
            }
        ),
        encoding="utf-8",
    )


def test_status_reports_freshness_without_mutating_files(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    monkeypatch.setattr(service, "database_path", lambda: database)
    directory = tmp_path / "backups"
    directory.mkdir()
    now = datetime.now(UTC)
    latest = directory / "app-20261202-100000-aabbcc.db"
    latest.write_bytes(b"new-copy")
    _add_sidecar(latest, created_at=now - timedelta(hours=12))
    old = directory / "import-20261201-100000-ddeeff.db"
    old.write_bytes(b"old-copy")
    _add_sidecar(old, created_at=now - timedelta(days=14))
    before = {item.name: item.read_bytes() for item in directory.iterdir()}

    status = service.get_monitor_status(24)

    assert status["state"] == "fresh"
    assert status["count"] == 2
    assert status["latest"]["name"] == latest.name
    assert status["items"][1]["stale"] is True
    assert {item.name: item.read_bytes() for item in directory.iterdir()} == before
    assert service.get_monitor_status(1)["state"] == "stale"


def test_status_does_not_create_backup_directory(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    monkeypatch.setattr(service, "database_path", lambda: database)
    directory = tmp_path / "backups"

    status = service.get_monitor_status()

    assert status["state"] == "missing"
    assert status["count"] == 0
    assert directory.exists() is False


def test_verify_checks_checksum_and_sqlite_read_only(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    monkeypatch.setattr(service, "database_path", lambda: database)
    directory = tmp_path / "backups"
    directory.mkdir()
    valid = directory / "app-20261202-100000-aabbcc.db"
    _valid_sqlite(valid)
    original = valid.read_bytes()
    _add_sidecar(valid, created_at=datetime.now(UTC))

    result = service.verify_backup(valid.name)

    assert result["state"] == "ok"
    assert result["sqlite_valid"] is True
    assert result["checksum_status"] == "match"
    assert valid.read_bytes() == original


def test_verify_reports_checksum_mismatch_or_missing_sidecar(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    monkeypatch.setattr(service, "database_path", lambda: database)
    directory = tmp_path / "backups"
    directory.mkdir()
    mismatch = directory / "app-20261202-100000-aabbcc.db"
    _valid_sqlite(mismatch)
    _add_sidecar(
        mismatch,
        created_at=datetime.now(UTC),
        digest="0" * 64,
    )
    missing = directory / "import-20261202-100000-ddeeff.db"
    _valid_sqlite(missing)

    assert service.verify_backup(mismatch.name)["state"] == "checksum_mismatch"
    assert service.verify_backup(missing.name)["state"] == "checksum_missing"
    assert missing.with_name(missing.name + ".json").exists() is False


def test_verify_rejects_non_backup_path(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    monkeypatch.setattr(service, "database_path", lambda: database)

    with pytest.raises(AppError) as error:
        service.verify_backup("..\\app.db")

    assert error.value.code == "INVALID_BACKUP_NAME"


def test_status_and_verify_include_legacy_sqlite_backup(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    monkeypatch.setattr(service, "database_path", lambda: database)
    directory = tmp_path / "backups"
    directory.mkdir()
    legacy = directory / "pre-uptime-extensions-20261201-214235.sqlite3"
    _valid_sqlite(legacy)

    status = service.get_monitor_status()

    assert status["count"] == 1
    assert status["latest"]["name"] == legacy.name
    assert status["latest"]["reason"] == "legacy"
    assert status["latest"]["metadata_status"] == "missing"
    assert service.verify_backup(legacy.name)["state"] == "checksum_missing"


def test_release_zip_passes_module_installer_validation(tmp_path, monkeypatch) -> None:
    import sys

    from backend.core import module_installer
    from backend.core.manifest import load_frontend_manifest, load_manifest
    from backend.core.module_loader import ModuleLoader
    from backend.core.module_registry import LoadedModule, ModuleRegistry

    archive_path = PACKAGE_ROOT / "backup_monitor-0.1.0.zip"
    assert archive_path.is_file()
    monkeypatch.setattr(
        module_installer.settings,
        "installed_modules_dir",
        tmp_path / "installed-modules",
    )
    registry = ModuleRegistry()

    staged = module_installer.stage_archive(
        archive_path.read_bytes(),
        archive_path.name,
        module_registry=registry,
    )
    try:
        assert staged.module_id == "backup_monitor"
        assert staged.version == "0.1.0"
        assert staged.has_frontend is True
        assert (staged.path / "frontend" / "dist" / "index.js").is_file()

        manifest = load_manifest(staged.path)
        loaded = LoadedModule(
            manifest=manifest,
            path=str(staged.path),
            frontend=load_frontend_manifest(staged.path, manifest),
            enabled=True,
            state="active",
            source="installed",
        )
        loader = ModuleLoader(
            modules_dir=tmp_path / "builtins",
            installed_dir=tmp_path / "installed-modules",
            registry=registry,
        )
        loader._import_backend(loaded)
        assert len(loaded.routers) == 1
        assert loaded.routers[0][1].prefix == "/api/backup_monitor"
    finally:
        module_installer.discard_staged(staged.token)
        for module_name in list(sys.modules):
            if module_name == "home_modules.backup_monitor" or module_name.startswith(
                "home_modules.backup_monitor."
            ):
                del sys.modules[module_name]
