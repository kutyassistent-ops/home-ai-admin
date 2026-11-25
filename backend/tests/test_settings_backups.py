"""Настройки, TTL подтверждений и резервные копии."""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from backend.core import backups
from backend.core.backups import pending_restore_sync
from backend.core.config import settings as app_settings
from backend.main import app

USER_PASSWORD = "SessionPassword-123!"


def _setting(client, headers, key: str) -> dict:
    response = client.get("/api/settings", headers=headers)
    assert response.status_code == 200, response.text
    item = next(row for row in response.json()["items"] if row["key"] == key)
    return item


def _enabled_module(client, headers) -> str:
    modules = client.get("/api/modules", headers=headers)
    assert modules.status_code == 200
    for module in modules.json()["modules"]:
        if module["enabled"] and not module["is_core"] and module["state"] == "active":
            return module["id"]
    raise AssertionError("Нет включённого модуля для теста")


def _reject(client, headers, confirmation_id: str) -> None:
    response = client.post(
        f"/api/confirmations/{confirmation_id}/reject", json={}, headers=headers
    )
    assert response.status_code == 200, response.text


def test_settings_validation_and_confirmation_ttl(admin_client) -> None:
    client, headers = admin_client

    settings = client.get("/api/settings", headers=headers)
    assert settings.status_code == 200
    payload = settings.json()
    assert "values" in payload
    assert any(item["key"] == "confirmations.ttl_seconds" for item in payload["items"])

    unknown = client.put(
        "/api/settings", json={"values": {"unknown.key": 1}}, headers=headers
    )
    assert unknown.status_code == 422

    invalid = client.put(
        "/api/settings",
        json={"values": {"confirmations.ttl_seconds": 5}},
        headers=headers,
    )
    assert invalid.status_code == 422

    saved = client.put(
        "/api/settings",
        json={"values": {"confirmations.ttl_seconds": 60}},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["values"]["confirmations.ttl_seconds"] == 60

    module_id = _enabled_module(client, headers)
    first = client.post(
        f"/api/modules/{module_id}/disable", json={}, headers=headers
    )
    assert first.status_code == 202, first.text
    item = first.json()
    created = datetime.fromisoformat(item["created_at"])
    expires = datetime.fromisoformat(item["expires_at"])
    assert 55 <= (expires - created).total_seconds() <= 65
    _reject(client, headers, item["id"])

    # Запрет самоподтверждения читается из runtime-настроек.
    client.put(
        "/api/settings",
        json={"values": {"confirmations.allow_self_approval": False}},
        headers=headers,
    )
    second = client.post(
        f"/api/modules/{module_id}/disable", json={}, headers=headers
    )
    assert second.status_code == 202, second.text
    denied = client.post(
        f"/api/confirmations/{second.json()['id']}/approve",
        json={},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text

    client.put(
        "/api/settings",
        json={"values": {"confirmations.allow_self_approval": True}},
        headers=headers,
    )
    _reject(client, headers, second.json()["id"])

    # Возвращаем значения по умолчанию, чтобы не влиять на другие тесты.
    reset = client.put(
        "/api/settings",
        json={
            "values": {
                "confirmations.ttl_seconds": None,
                "confirmations.allow_self_approval": None,
            }
        },
        headers=headers,
    )
    assert reset.status_code == 200, reset.text
    assert _setting(client, headers, "confirmations.ttl_seconds")["is_set"] is False


def test_session_ttl_setting(admin_client) -> None:
    client, headers = admin_client
    client.put(
        "/api/settings",
        json={"values": {"sessions.ttl_hours": 1}},
        headers=headers,
    )
    try:
        username = f"ttl_{uuid.uuid4().hex[:8]}"
        created = client.post(
            "/api/users",
            json={
                "username": username,
                "password": USER_PASSWORD,
                "role": "viewer",
            },
            headers=headers,
        )
        assert created.status_code == 201, created.text

        with TestClient(app) as user_client:
            login = user_client.post(
                "/api/auth/login",
                json={"username": username, "password": USER_PASSWORD},
            )
            assert login.status_code == 200, login.text

            sessions = client.get("/api/sessions", headers=headers)
            assert sessions.status_code == 200
            session = next(
                row for row in sessions.json()["items"] if row["username"] == username
            )
            started = datetime.fromisoformat(session["created_at"])
            expires = datetime.fromisoformat(session["expires_at"])
            assert 3500 <= (expires - started).total_seconds() <= 3700
    finally:
        client.put(
            "/api/settings",
            json={"values": {"sessions.ttl_hours": None}},
            headers=headers,
        )


def test_backup_create_download_import_and_restore_request(admin_client) -> None:
    client, headers = admin_client

    created = client.post("/api/backups", headers=headers)
    assert created.status_code == 201, created.text
    backup = created.json()["backup"]
    name = backup["name"]
    assert name.endswith(".db")
    assert len(backup["sha256"]) == 64

    listed = client.get("/api/backups", headers=headers)
    assert listed.status_code == 200
    assert name in {item["name"] for item in listed.json()["items"]}

    downloaded = client.get(f"/api/backups/{name}/download")
    assert downloaded.status_code == 200
    assert downloaded.content[:16] == b"SQLite format 3\x00"

    imported = client.post(
        "/api/backups/import?filename=copy.db",
        content=downloaded.content,
        headers={**headers, "Content-Type": "application/octet-stream"},
    )
    assert imported.status_code == 201, imported.text
    imported_name = imported.json()["backup"]["name"]
    assert imported_name.startswith("import-")

    garbage = client.post(
        "/api/backups/import?filename=broken.db",
        content=b"this is not a sqlite database",
        headers={**headers, "Content-Type": "application/octet-stream"},
    )
    assert garbage.status_code == 422

    restore = client.post(
        f"/api/backups/{imported_name}/restore", json={}, headers=headers
    )
    assert restore.status_code == 202, restore.text
    request = restore.json()
    assert request["action"] == "backup.restore"
    assert request["payload"]["name"] == imported_name
    assert request["access_level"] == "danger"
    _reject(client, headers, request["id"])
    assert pending_restore_sync() is None

    deleted = client.delete(f"/api/backups/{imported_name}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/api/backups/{imported_name}/download").status_code == 404


def _make_sqlite(path: Path) -> None:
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
            CREATE TABLE marker (value TEXT);
            INSERT INTO marker(value) VALUES ('original');
            """
        )
        connection.commit()
    finally:
        connection.close()


def _marker(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return str(connection.execute("SELECT value FROM marker").fetchone()[0])
    finally:
        connection.close()


def test_restore_is_staged_and_applied(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "app.db"
    _make_sqlite(db_path)
    monkeypatch.setattr(
        app_settings,
        "database_url",
        f"sqlite+aiosqlite:///{db_path.as_posix()}",
    )

    backup = asyncio.run(backups.create_backup(reason="manual"))
    marker_db = sqlite3.connect(db_path)
    try:
        marker_db.execute("UPDATE marker SET value = 'changed'")
        marker_db.commit()
    finally:
        marker_db.close()
    assert _marker(db_path) == "changed"

    staged = asyncio.run(
        backups.stage_restore(
            backup["name"],
            expected_sha256=backup["sha256"],
            user_id=None,
            username="admin",
        )
    )
    assert staged["backup"] == backup["name"]
    assert pending_restore_sync()["backup"] == backup["name"]

    result = backups.apply_pending_restore()
    assert result is not None
    assert result["status"] == "applied"
    assert result["safety_backup"]
    assert pending_restore_sync() is None
    assert _marker(db_path) == "original"

    stored = backups.consume_restore_result()
    assert stored is not None
    assert stored["status"] == "applied"
    assert backups.consume_restore_result() is None
