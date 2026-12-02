"""Интеграционные тесты подтверждения перезапуска Docker-контейнера."""

from __future__ import annotations

from types import SimpleNamespace


def test_docker_restart_creates_confirmation_and_executes(
    admin_client, monkeypatch
) -> None:
    from home_modules.docker import router as docker_router

    client, headers = admin_client
    restarted: list[str] = []

    async def fake_load_config(_session):
        return SimpleNamespace(allow_restart=True)

    class FakeClient:
        def __init__(self, _config) -> None:
            pass

        async def container(self, _ref: str) -> dict:
            return {"id": "c" * 64, "name": "web", "state": "running"}

        async def restart(self, ref: str) -> None:
            restarted.append(ref)

    monkeypatch.setattr(docker_router, "load_config", fake_load_config)
    monkeypatch.setattr(docker_router, "DockerClient", FakeClient)

    response = client.post(
        "/api/docker/containers/web/restart",
        headers=headers,
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["action"] == "docker.restart"
    assert body["payload"]["container_id"] == "c" * 64
    assert body["payload"]["name"] == "web"
    assert restarted == []

    approved = client.post(
        f"/api/confirmations/{body['id']}/approve",
        json={},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "executed"
    assert restarted == ["c" * 64]


def test_docker_restart_is_rejected_when_disabled(admin_client, monkeypatch) -> None:
    from home_modules.docker import router as docker_router

    client, headers = admin_client

    async def fake_load_config(_session):
        return SimpleNamespace(allow_restart=False)

    monkeypatch.setattr(docker_router, "load_config", fake_load_config)

    response = client.post(
        "/api/docker/containers/web/restart",
        headers=headers,
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "DOCKER_RESTART_DISABLED"
