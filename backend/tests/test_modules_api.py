"""Интеграционные тесты API установки и создания модулей."""

from __future__ import annotations

import io
import json
import shutil
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core import module_installer
from backend.core.config import settings
from backend.main import app


def _archive(module_id: str) -> bytes:
    manifest = {
        "id": module_id,
        "name": module_id.title(),
        "version": "1.0.0",
        "description": "API test module",
        "permissions": [f"{module_id}.read"],
        "backend": {},
        "frontend": {"enabled": False},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "manifest.json", json.dumps(manifest, ensure_ascii=False)
        )
        archive.writestr("backend/__init__.py", "")
    return buffer.getvalue()


@pytest.fixture
def cleanup_installed() -> Iterator[list[str]]:
    created: list[str] = []
    try:
        yield created
    finally:
        root = settings.installed_modules_dir
        for module_id in created:
            shutil.rmtree(root / module_id, ignore_errors=True)
        module_installer.clear_pending_restart()


def test_install_endpoint_stages_and_commits(
    admin_client, cleanup_installed: list[str]
) -> None:
    client, headers = admin_client
    cleanup_installed.append("api_demo")

    response = client.post(
        "/api/modules/install",
        files={"file": ("api_demo.zip", _archive("api_demo"), "application/zip")},
        headers=headers,
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["staged"]["module_id"] == "api_demo"
    assert body["confirmation"]["status"] == "pending"

    approved = client.post(
        f"/api/confirmations/{body['confirmation']['id']}/approve",
        json={},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "executed", approved.text
    assert (settings.installed_modules_dir / "api_demo" / "manifest.json").is_file()

    listed = client.get("/api/modules").json()
    assert listed["restart_required"] is True
    assert listed["pending_restart"]["module_id"] == "api_demo"


def test_scaffold_endpoint_creates_files(
    admin_client, cleanup_installed: list[str]
) -> None:
    client, headers = admin_client
    cleanup_installed.append("scaffold_api")

    response = client.post(
        "/api/modules/scaffold",
        json={
            "id": "scaffold_api",
            "name": "Scaffold API",
            "description": "Создан в тесте",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    target: Path = settings.installed_modules_dir / "scaffold_api"
    assert (target / "manifest.json").is_file()
    assert (target / "backend" / "router.py").is_file()
    assert (target / "frontend" / "dist" / "index.js").is_file()


def test_operator_cannot_manage_modules_or_device_state(admin_client) -> None:
    admin, admin_headers = admin_client
    username = f"operator_{uuid.uuid4().hex[:8]}"
    created = admin.post(
        "/api/users",
        json={
            "username": username,
            "password": "TemporaryOperator-123!",
            "display_name": "Оператор",
            "role": "operator",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text

    with TestClient(app) as operator:
        login = operator.post(
            "/api/auth/login",
            json={"username": username, "password": "TemporaryOperator-123!"},
        )
        assert login.status_code == 200, login.text
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}

        scaffold = operator.post(
            "/api/modules/scaffold",
            json={"id": "operator_demo", "name": "Operator Demo"},
            headers=headers,
        )
        assert scaffold.status_code == 403, scaffold.text

        protection = operator.post(
            "/api/adguard/protection", json={"enabled": False}, headers=headers
        )
        assert protection.status_code == 403, protection.text

        reboot = operator.post("/api/mikrotik/reboot", headers=headers)
        assert reboot.status_code == 403, reboot.text

        docker = operator.get("/api/docker/info")
        assert docker.status_code == 403, docker.text
