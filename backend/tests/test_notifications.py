"""Тесты локальных уведомлений панели."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core import db
from backend.core.config import settings
from backend.core.models import NotificationRead
from backend.main import app


def _db_path() -> str:
    return str(make_url(settings.database_url).database)


def _insert(title: str) -> int:
    with sqlite3.connect(_db_path()) as connection:
        cursor = connection.execute(
            """
            INSERT INTO notifications (created_at, level, module_id, title, body)
            VALUES (?, 'warning', 'uptime', ?, 'проверка')
            """,
            (datetime.now(UTC).isoformat(), title),
        )
        connection.commit()
        return int(cursor.lastrowid)


def test_notifications_api_flow(admin_client) -> None:
    client, headers = admin_client
    first = _insert("Тестовое уведомление 1")
    second = _insert("Тестовое уведомление 2")

    listed = client.get("/api/notifications?limit=200")
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    assert payload["unread"] >= 2
    ids = {item["id"] for item in payload["items"]}
    assert {first, second} <= ids

    marked = client.post(f"/api/notifications/{first}/read", headers=headers)
    assert marked.status_code == 200, marked.text
    assert marked.json()["read"] is True

    after = client.get("/api/notifications?limit=200").json()
    item = next(row for row in after["items"] if row["id"] == first)
    assert item["read_at"] is not None

    read_all = client.post("/api/notifications/read-all", headers=headers)
    assert read_all.status_code == 200, read_all.text
    assert read_all.json()["read"] >= 1

    cleared = client.post("/api/notifications/clear-read", headers=headers)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["cleared"] >= 2

    remaining = client.get("/api/notifications?limit=200").json()
    remaining_ids = {row["id"] for row in remaining["items"]}
    assert first not in remaining_ids
    assert second not in remaining_ids
    assert all(row["read_at"] is None for row in remaining["items"])


def test_notification_read_and_clear_are_user_scoped(admin_client) -> None:
    admin, admin_headers = admin_client
    first = _insert("Общее событие 1")
    second = _insert("Общее событие 2")
    username = f"viewer_{uuid.uuid4().hex[:8]}"
    created = admin.post(
        "/api/users",
        json={
            "username": username,
            "password": "SafeViewerPassword-123!",
            "display_name": "Наблюдатель уведомлений",
            "role": "viewer",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text

    with TestClient(app) as viewer:
        login = viewer.post(
            "/api/auth/login",
            json={"username": username, "password": "SafeViewerPassword-123!"},
        )
        assert login.status_code == 200, login.text
        viewer_headers = {"X-CSRF-Token": login.json()["csrf_token"]}

        marked = viewer.post(
            f"/api/notifications/{first}/read", headers=viewer_headers
        )
        assert marked.status_code == 200, marked.text
        read_all = viewer.post(
            "/api/notifications/read-all", headers=viewer_headers
        )
        assert read_all.status_code == 200, read_all.text
        assert read_all.json()["read"] >= 1

        viewer_items = viewer.get("/api/notifications?limit=200").json()["items"]
        viewer_states = {item["id"]: item["read_at"] for item in viewer_items}
        assert viewer_states[first] is not None
        assert viewer_states[second] is not None

        admin_items = admin.get("/api/notifications?limit=200").json()["items"]
        admin_states = {item["id"]: item["read_at"] for item in admin_items}
        assert admin_states[first] is None
        assert admin_states[second] is None

        cleared = viewer.post(
            "/api/notifications/clear-read", headers=viewer_headers
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["cleared"] >= 2
        viewer_remaining = viewer.get("/api/notifications?limit=200").json()["items"]
        assert {item["id"] for item in viewer_remaining}.isdisjoint({first, second})

        admin_remaining = admin.get("/api/notifications?limit=200").json()["items"]
        admin_remaining_by_id = {item["id"]: item for item in admin_remaining}
        assert admin_remaining_by_id[first]["read_at"] is None
        assert admin_remaining_by_id[second]["read_at"] is None


def test_notification_not_found(admin_client) -> None:
    client, headers = admin_client
    response = client.post("/api/notifications/9999999/read", headers=headers)
    assert response.status_code == 404, response.text


async def test_legacy_global_read_state_is_migrated(tmp_path, monkeypatch) -> None:
    database = tmp_path / "legacy.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database}")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", sessions)

    stamp = datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" ")
    async with engine.begin() as connection:
        await connection.exec_driver_sql(
            """
            CREATE TABLE users (
                id VARCHAR(36) PRIMARY KEY,
                username VARCHAR(64) NOT NULL,
                display_name VARCHAR(128) NOT NULL,
                password_hash VARCHAR(255) NOT NULL,
                role VARCHAR(32) NOT NULL,
                is_active BOOLEAN NOT NULL,
                must_change_password BOOLEAN NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                last_login_at DATETIME
            )
            """
        )
        await connection.exec_driver_sql(
            """
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at DATETIME NOT NULL,
                level VARCHAR(16) NOT NULL,
                module_id VARCHAR(32),
                title VARCHAR(255) NOT NULL,
                body TEXT NOT NULL DEFAULT '',
                read_at DATETIME
            )
            """
        )
        await connection.exec_driver_sql(
            """
            INSERT INTO users (
                id, username, display_name, password_hash, role, is_active,
                must_change_password, created_at, updated_at
            ) VALUES (
                'legacy-user', 'legacy', 'Legacy User', 'unused', 'viewer',
                1, 0, ?, ?
            )
            """,
            (stamp, stamp),
        )
        await connection.exec_driver_sql(
            """
            INSERT INTO notifications (created_at, level, title, body, read_at)
            VALUES (?, 'warning', 'Старое событие', '', ?)
            """,
            (stamp, stamp),
        )

    await db.init_db()
    async with sessions() as session:
        state = (
            await session.execute(
                select(NotificationRead).where(
                    NotificationRead.user_id == "legacy-user"
                )
            )
        ).scalar_one()
        assert state.read_at is not None
        assert state.dismissed_at is None

    await engine.dispose()
