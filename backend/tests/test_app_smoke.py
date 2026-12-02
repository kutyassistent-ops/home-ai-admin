"""Интеграционный тест приложения: загрузка модулей, миграции, права."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app


def test_app_smoke() -> None:
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["modules"]["errors"] == 0

        schema = app.openapi()
        assert "cookieAuth" in schema["components"]["securitySchemes"]
        assert schema["paths"]["/api/modules"]["get"]["security"] == [
            {"cookieAuth": []}
        ]
        assert "security" not in schema["paths"]["/api/health"]["get"]

        setup = client.post(
            "/api/auth/setup",
            json={
                "setup_token": "test-setup-token",
                "username": "admin",
                "password": "TestOnly-Password-9f3c2a!",
            },
        )
        assert setup.status_code == 201, setup.text
        csrf = setup.json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}

        modules = client.get("/api/modules").json()["modules"]
        by_id = {item["id"]: item for item in modules}
        for module_id in (
            "core",
            "chat",
            "rag",
            "hosts",
            "uptime",
            "mikrotik",
            "adguard",
            "docker",
        ):
            assert module_id in by_id, module_id
            assert by_id[module_id]["state"] == "active", by_id[module_id]

        # Миграции rag и uptime применились при старте.
        assert client.get("/api/rag/info").status_code == 200
        assert client.get("/api/uptime/info").status_code == 200
        assert client.get("/api/docker/info").status_code == 200
        search = client.post(
            "/api/rag/search", json={"query": "test"}, headers=headers
        )
        assert search.status_code == 200, search.text
        assert search.json()["results"] == []

        # Настройки модуля: секрет не возвращается, но помечается как заданный.
        settings = client.put(
            "/api/modules/mikrotik/settings",
            json={
                "values": {
                    "base_url": "https://192.168.88.1",
                    "username": "admin",
                    "password": "router-secret",
                    "verify_tls": False,
                    "timeout_seconds": 5,
                }
            },
            headers=headers,
        )
        assert settings.status_code == 200, settings.text
        password_setting = next(
            item
            for item in settings.json()["settings"]
            if item["key"] == "password"
        )
        assert password_setting["is_set"] is True
        assert password_setting["value"] is None

        # Создание хоста выполняется только после подтверждения.
        created = client.post(
            "/api/hosts",
            json={
                "name": "router",
                "address": "192.168.1.1",
                "kind": "routeros",
                "access_level": "read_only",
                "verify_tls": False,
                "enabled": True,
                "tags": ["lan"],
            },
            headers=headers,
        )
        assert created.status_code == 202, created.text
        assert client.get("/api/hosts").json()["hosts"] == []

        approved = client.post(
            f"/api/confirmations/{created.json()['id']}/approve",
            json={},
            headers=headers,
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "executed"
        hosts = client.get("/api/hosts").json()["hosts"]
        assert [item["name"] for item in hosts] == ["router"]

        # Горячее отключение закрывает API модуля, включение возвращает.
        disabled = client.post(
            "/api/modules/hosts/disable", json={}, headers=headers
        )
        assert disabled.status_code == 202, disabled.text
        client.post(
            f"/api/confirmations/{disabled.json()['id']}/approve",
            json={},
            headers=headers,
        )
        assert client.get("/api/hosts/info").status_code == 404

        enabled = client.post("/api/modules/hosts/enable", json={}, headers=headers)
        assert enabled.status_code == 202, enabled.text
        client.post(
            f"/api/confirmations/{enabled.json()['id']}/approve",
            json={},
            headers=headers,
        )
        assert client.get("/api/hosts/info").status_code == 200
