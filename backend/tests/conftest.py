"""Общие фикстуры для тестов ядра."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

TEST_SETUP_TOKEN = "test-setup-token"
TEST_ADMIN_USERNAME = "admin"
TEST_ADMIN_PASSWORD = "TestOnly-Password-9f3c2a!"

# Изолированная БД на весь тестовый процесс. Переменные должны быть
# установлены до импорта backend.core.config / backend.core.db.
_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="home-ai-tests-"))
os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite+aiosqlite:///{(_TEST_DB_DIR / 'app.db').as_posix()}",
)
os.environ.setdefault("SETUP_TOKEN", "test-setup-token")
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("LOG_LEVEL", "WARNING")
# Не подмешиваем реальные установленные модули из data/modules.
os.environ.setdefault(
    "INSTALLED_MODULES_DIR", str(_TEST_DB_DIR / "installed-modules")
)


@pytest.fixture
def admin_client():
    """TestClient с авторизованным администратором и CSRF-заголовком.

    Работает и при пустой БД (выполняет setup), и при уже созданном
    администраторе (входит по паролю).
    """
    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app) as client:
        status = client.get("/api/auth/status").json()
        if status["setup_required"]:
            response = client.post(
                "/api/auth/setup",
                json={
                    "setup_token": TEST_SETUP_TOKEN,
                    "username": TEST_ADMIN_USERNAME,
                    "password": TEST_ADMIN_PASSWORD,
                },
            )
        else:
            response = client.post(
                "/api/auth/login",
                json={
                    "username": TEST_ADMIN_USERNAME,
                    "password": TEST_ADMIN_PASSWORD,
                },
            )
        assert response.status_code in (200, 201), response.text
        payload = response.json()
        yield client, {"X-CSRF-Token": payload["csrf_token"]}


@pytest.fixture
def module_factory(tmp_path: Path):
    """Создаёт каталог модуля с манифестом и возвращает путь."""

    def create(
        module_id: str,
        *,
        backend: dict[str, Any] | None = None,
        frontend: dict[str, Any] | None = None,
        **overrides: Any,
    ) -> Path:
        module_dir = tmp_path / module_id
        module_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, Any] = {
            "id": module_id,
            "name": module_id.title(),
            "version": "1.0.0",
            "description": "Тестовый модуль",
            "permissions": [f"{module_id}.read"],
            "backend": backend or {},
            "frontend": frontend or {"enabled": False},
        }
        manifest.update(overrides)
        (module_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
        return module_dir

    create.root = tmp_path  # type: ignore[attr-defined]
    return create
