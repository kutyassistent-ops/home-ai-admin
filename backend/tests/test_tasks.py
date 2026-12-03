"""Тесты модуля задач: валидация, API, порядок и права."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from backend.modules.tasks.backend.schemas import (
    FolderCreate,
    FolderUpdate,
    TaskCreate,
    TaskUpdate,
)


def test_task_schemas_validate_dates_and_nulls() -> None:
    folder = FolderCreate(name="  Сеть  ", description="  Локальная сеть  ")
    assert folder.name == "Сеть"
    assert folder.description == "Локальная сеть"

    task = TaskCreate(
        folder_id="folder-1",
        title="  Настроить VLAN  ",
        scheduled_at="2030-01-02T03:00:00+03:00",
        due_at="2030-01-02T05:00:00+03:00",
    )
    assert task.title == "Настроить VLAN"
    assert task.scheduled_at == datetime(2030, 1, 2, 0, 0, tzinfo=UTC)
    assert task.due_at == datetime(2030, 1, 2, 2, 0, tzinfo=UTC)

    with pytest.raises(ValidationError):
        TaskCreate(
            folder_id="folder-1",
            title="Срок раньше начала",
            scheduled_at="2030-01-02T05:00:00+00:00",
            due_at="2030-01-02T03:00:00+00:00",
        )
    with pytest.raises(ValidationError):
        TaskCreate(
            folder_id="folder-1",
            title="Без часового пояса",
            due_at="2030-01-02T03:00:00",
        )
    with pytest.raises(ValidationError):
        TaskCreate(folder_id="folder-1", title="   ")

    with pytest.raises(ValidationError):
        TaskUpdate(status=None)
    assert TaskUpdate(due_at=None).model_fields_set == {"due_at"}
    with pytest.raises(ValidationError):
        FolderUpdate(name=None)


def _folder_payload(name: str) -> dict:
    return {"name": name, "description": "Тестовая папка", "color": "emerald"}


def test_tasks_api_crud_and_moves(admin_client) -> None:
    client, headers = admin_client
    suffix = uuid.uuid4().hex[:8]
    folder_name = f"Сеть {suffix}"

    created_folder = client.post(
        "/api/tasks/folders", json=_folder_payload(folder_name), headers=headers
    )
    assert created_folder.status_code == 201, created_folder.text
    folder = created_folder.json()["folder"]
    folder_id = folder["id"]
    assert folder["task_count"] == 0

    duplicate = client.post(
        "/api/tasks/folders",
        json=_folder_payload(folder_name.upper()),
        headers=headers,
    )
    assert duplicate.status_code == 409, duplicate.text

    first = client.post(
        "/api/tasks/tasks",
        json={
            "folder_id": folder_id,
            "title": "Настроить VLAN",
            "description": "Отдельный VLAN для камер",
            "status": "planned",
            "priority": "high",
            "scheduled_at": "2030-01-02T09:00:00+03:00",
            "due_at": "2030-01-02T18:00:00+03:00",
        },
        headers=headers,
    )
    assert first.status_code == 201, first.text
    first_task = first.json()["task"]
    assert first_task["priority"] == "high"
    assert first_task["scheduled_at"].startswith("2030-01-02T06:00:00")
    assert first_task["is_overdue"] is False

    second = client.post(
        "/api/tasks/tasks",
        json={
            "folder_id": folder_id,
            "title": "Проверить коммутатор",
            "status": "testing",
        },
        headers=headers,
    )
    assert second.status_code == 201, second.text
    second_task = second.json()["task"]

    listed = client.get(f"/api/tasks/folders/{folder_id}/tasks")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["tasks"]) == 2
    assert listed.json()["folder"]["task_count"] == 2

    done = client.patch(
        f"/api/tasks/tasks/{first_task['id']}",
        json={"status": "done", "title": "Настроить VLAN и камеры"},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["task"]["status"] == "done"
    assert done.json()["task"]["completed_at"] is not None

    moved = client.post(
        f"/api/tasks/tasks/{first_task['id']}/move",
        json={"status": "testing", "position": 0},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["task"]["status"] == "testing"
    assert moved.json()["task"]["completed_at"] is None

    testing = [
        task
        for task in client.get(
            f"/api/tasks/folders/{folder_id}/tasks"
        ).json()["tasks"]
        if task["status"] == "testing"
    ]
    assert [task["id"] for task in testing] == [
        first_task["id"],
        second_task["id"],
    ]
    assert [task["position"] for task in testing] == [0, 1]

    other_folder = client.post(
        "/api/tasks/folders",
        json=_folder_payload(f"Оборудование {suffix}"),
        headers=headers,
    ).json()["folder"]
    transferred = client.patch(
        f"/api/tasks/tasks/{second_task['id']}",
        json={"folder_id": other_folder["id"], "status": "planned"},
        headers=headers,
    )
    assert transferred.status_code == 200, transferred.text
    assert transferred.json()["task"]["folder_id"] == other_folder["id"]
    assert transferred.json()["task"]["folder_name"] == other_folder["name"]

    old_folder = client.get("/api/tasks/folders").json()["folders"]
    old_view = next(item for item in old_folder if item["id"] == folder_id)
    assert old_view["task_count"] == 1
    new_view = next(
        item for item in old_folder if item["id"] == other_folder["id"]
    )
    assert new_view["task_count"] == 1

    info = client.get("/api/tasks/info").json()
    assert info["tasks"] >= 2
    assert info["folders"] >= 2
    assert info["can_create"] is True

    removed_task = client.delete(
        f"/api/tasks/tasks/{first_task['id']}", headers=headers
    )
    assert removed_task.status_code == 200, removed_task.text
    assert client.patch(
        f"/api/tasks/tasks/{first_task['id']}", json={"title": "Нет"}, headers=headers
    ).status_code == 404

    removed_folder = client.delete(
        f"/api/tasks/folders/{folder_id}", headers=headers
    )
    assert removed_folder.status_code == 200, removed_folder.text
    assert removed_folder.json()["tasks_deleted"] == 0

    cleanup = client.delete(
        f"/api/tasks/folders/{other_folder['id']}", headers=headers
    )
    assert cleanup.status_code == 200, cleanup.text
    assert cleanup.json()["tasks_deleted"] == 1

    created_audit = client.get(
        "/api/audit",
        params={
            "module_id": "tasks",
            "action": "tasks.task.create",
            "limit": 100,
        },
        headers=headers,
    )
    assert created_audit.status_code == 200, created_audit.text
    created_event = next(
        item
        for item in created_audit.json()["items"]
        if item["target"] == first_task["id"]
    )
    assert created_event["access_level"] == "confirm"

    moved_audit = client.get(
        "/api/audit",
        params={
            "module_id": "tasks",
            "action": "tasks.task.move",
            "limit": 100,
        },
        headers=headers,
    )
    assert moved_audit.status_code == 200, moved_audit.text
    assert any(
        item["target"] == first_task["id"]
        and item["access_level"] == "confirm"
        for item in moved_audit.json()["items"]
    )

    deleted_audit = client.get(
        "/api/audit",
        params={
            "module_id": "tasks",
            "action": "tasks.folder.delete",
            "limit": 100,
        },
        headers=headers,
    )
    assert deleted_audit.status_code == 200, deleted_audit.text
    deleted_event = next(
        item
        for item in deleted_audit.json()["items"]
        if item["target"] == folder_id
    )
    assert deleted_event["access_level"] == "danger"


def test_tasks_overdue_and_validation(admin_client) -> None:
    client, headers = admin_client
    suffix = uuid.uuid4().hex[:8]
    before = client.get("/api/tasks/info").json()["overdue"]

    folder = client.post(
        "/api/tasks/folders",
        json=_folder_payload(f"Дом {suffix}"),
        headers=headers,
    ).json()["folder"]

    overdue = client.post(
        "/api/tasks/tasks",
        json={
            "folder_id": folder["id"],
            "title": "Просроченная задача",
            "due_at": "2020-01-01T00:00:00+00:00",
        },
        headers=headers,
    )
    assert overdue.status_code == 201, overdue.text
    assert overdue.json()["task"]["is_overdue"] is True

    bad_order = client.post(
        "/api/tasks/tasks",
        json={
            "folder_id": folder["id"],
            "title": "Неверный срок",
            "scheduled_at": "2030-01-02T05:00:00+00:00",
            "due_at": "2030-01-02T03:00:00+00:00",
        },
        headers=headers,
    )
    assert bad_order.status_code == 422, bad_order.text

    assert client.get("/api/tasks/info").json()["overdue"] == before + 1

    done = client.patch(
        f"/api/tasks/tasks/{overdue.json()['task']['id']}",
        json={"status": "done"},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    assert client.get("/api/tasks/info").json()["overdue"] == before

    assert client.delete(
        f"/api/tasks/folders/{folder['id']}", headers=headers
    ).status_code == 200


def test_operator_cannot_access_tasks_by_default(admin_client) -> None:
    admin, admin_headers = admin_client
    username = f"tasks_operator_{uuid.uuid4().hex[:8]}"
    created = admin.post(
        "/api/users",
        json={
            "username": username,
            "password": "TemporaryOperator-456!",
            "display_name": "Оператор задач",
            "role": "operator",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text

    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app) as operator:
        login = operator.post(
            "/api/auth/login",
            json={"username": username, "password": "TemporaryOperator-456!"},
        )
        assert login.status_code == 200, login.text
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        assert operator.get("/api/tasks/info").status_code == 403
        assert operator.post(
            "/api/tasks/folders",
            json=_folder_payload("Нельзя"),
            headers=headers,
        ).status_code == 403
