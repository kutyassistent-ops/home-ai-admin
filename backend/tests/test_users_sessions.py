"""Пользователи, роли и активные сессии."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from backend.core.config import settings
from backend.main import app

USER_PASSWORD = "TemporaryPassword-123!"
NEW_PASSWORD = "AnotherPassword-456!"


def _unique_user(prefix: str = "operator") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _create_user(
    client: TestClient,
    headers: dict[str, str],
    *,
    username: str,
    role: str = "operator",
) -> dict:
    response = client.post(
        "/api/users",
        json={
            "username": username,
            "password": USER_PASSWORD,
            "display_name": f"Тест {username}",
            "role": role,
            "must_change_password": True,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_user_lifecycle(admin_client) -> None:
    client, headers = admin_client
    username = _unique_user()
    item = _create_user(client, headers, username=username, role="operator")

    assert item["username"] == username
    assert item["role"] == "operator"
    assert item["is_active"] is True
    assert item["must_change_password"] is True
    assert "password_hash" not in item
    assert "password" not in item

    listed = client.get("/api/users", headers=headers)
    assert listed.status_code == 200
    assert username in {row["username"] for row in listed.json()["items"]}

    duplicate = client.post(
        "/api/users",
        json={"username": username, "password": USER_PASSWORD, "role": "viewer"},
        headers=headers,
    )
    assert duplicate.status_code == 409

    weak = client.post(
        "/api/users",
        json={"username": _unique_user(), "password": "short", "role": "viewer"},
        headers=headers,
    )
    assert weak.status_code == 422

    updated = client.patch(
        f"/api/users/{item['id']}",
        json={"display_name": "Новое имя", "role": "viewer"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["display_name"] == "Новое имя"
    assert updated.json()["role"] == "viewer"

    deactivated = client.patch(
        f"/api/users/{item['id']}", json={"is_active": False}, headers=headers
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["is_active"] is False

    roles = client.get("/api/users/roles", headers=headers)
    assert roles.status_code == 200
    role_names = {role["role"] for role in roles.json()["roles"]}
    assert role_names == {"admin", "operator", "viewer"}


def test_cannot_break_own_admin_account(admin_client) -> None:
    client, headers = admin_client
    users = client.get("/api/users", headers=headers).json()["items"]
    me = next(item for item in users if item["is_self"])

    demote = client.patch(
        f"/api/users/{me['id']}", json={"role": "viewer"}, headers=headers
    )
    assert demote.status_code == 409

    deactivate = client.patch(
        f"/api/users/{me['id']}", json={"is_active": False}, headers=headers
    )
    assert deactivate.status_code == 409

    reset = client.post(
        f"/api/users/{me['id']}/reset-password",
        json={"new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert reset.status_code == 409


def test_password_reset_and_session_revoke(admin_client) -> None:
    client, headers = admin_client
    username = _unique_user("session")
    item = _create_user(client, headers, username=username)

    with TestClient(app) as user_client:
        login = user_client.post(
            "/api/auth/login",
            json={"username": username, "password": USER_PASSWORD},
        )
        assert login.status_code == 200, login.text
        assert user_client.get("/api/auth/me").status_code == 200

        sessions = client.get("/api/sessions", headers=headers)
        assert sessions.status_code == 200
        active = [
            row for row in sessions.json()["items"] if row["username"] == username
        ]
        assert len(active) == 1
        session_id = active[0]["id"]

        revoked = client.post(
            f"/api/sessions/{session_id}/revoke", json={}, headers=headers
        )
        assert revoked.status_code == 200, revoked.text
        assert user_client.get("/api/auth/status").json()["authenticated"] is False

        login_again = user_client.post(
            "/api/auth/login",
            json={"username": username, "password": USER_PASSWORD},
        )
        assert login_again.status_code == 200, login_again.text

        reset = client.post(
            f"/api/users/{item['id']}/reset-password",
            json={"new_password": NEW_PASSWORD, "must_change_password": True},
            headers=headers,
        )
        assert reset.status_code == 200, reset.text
        assert reset.json()["revoked_sessions"] >= 1

        assert user_client.get("/api/auth/status").json()["authenticated"] is False

        old_login = user_client.post(
            "/api/auth/login",
            json={"username": username, "password": USER_PASSWORD},
        )
        assert old_login.status_code == 401

        new_login = user_client.post(
            "/api/auth/login",
            json={"username": username, "password": NEW_PASSWORD},
        )
        assert new_login.status_code == 200, new_login.text
        assert new_login.json()["user"]["must_change_password"] is True


def test_admin_session_list_and_audit(admin_client) -> None:
    client, headers = admin_client
    sessions = client.get("/api/sessions", headers=headers)
    assert sessions.status_code == 200
    current = [row for row in sessions.json()["items"] if row["is_current"]]
    assert len(current) == 1
    assert current[0]["user_agent"] is not None
    assert "token_hash" not in current[0]

    audit = client.get("/api/audit?action=session.revoke&limit=5", headers=headers)
    assert audit.status_code == 200
    assert isinstance(audit.json()["items"], list)


def _backdate_session(session_id: str, *, hours: int) -> None:
    database = make_url(settings.database_url).database
    assert database
    moment = (datetime.now(UTC) - timedelta(hours=hours)).replace(tzinfo=None)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "update sessions set last_seen_at = ? where id = ?",
            (moment.strftime("%Y-%m-%d %H:%M:%S.%f"), session_id),
        )


def test_idle_sessions_are_hidden_from_active_lists(admin_client) -> None:
    client, headers = admin_client
    username = _unique_user("idle")
    item = _create_user(client, headers, username=username)

    with TestClient(app) as user_client:
        login = user_client.post(
            "/api/auth/login",
            json={"username": username, "password": USER_PASSWORD},
        )
        assert login.status_code == 200, login.text

    active = client.get(
        f"/api/sessions?user_id={item['id']}", headers=headers
    )
    assert active.status_code == 200
    assert len(active.json()["items"]) == 1
    session_id = active.json()["items"][0]["id"]

    saved = client.put(
        "/api/settings",
        json={"values": {"sessions.idle_hours": 1}},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    try:
        _backdate_session(session_id, hours=2)

        sessions = client.get(
            f"/api/sessions?user_id={item['id']}", headers=headers
        )
        assert sessions.status_code == 200
        assert sessions.json()["items"] == []

        users = client.get("/api/users", headers=headers)
        assert users.status_code == 200
        row = next(entry for entry in users.json()["items"] if entry["id"] == item["id"])
        assert row["active_sessions"] == 0
    finally:
        reset = client.put(
            "/api/settings",
            json={"values": {"sessions.idle_hours": None}},
            headers=headers,
        )
        assert reset.status_code == 200, reset.text
