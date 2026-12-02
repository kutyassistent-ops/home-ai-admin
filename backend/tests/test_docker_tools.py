"""Тесты read-only инструментов Docker для чата."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.modules.docker.backend import tools as docker_tools


def test_docker_tools_are_read_only() -> None:
    assert {tool.name for tool in docker_tools.TOOLS} == {
        "docker_status",
        "docker_containers",
        "docker_logs",
    }
    assert all(tool.permission == "docker.read" for tool in docker_tools.TOOLS)


def test_docker_logs_args_reject_injection() -> None:
    for value in ("../secret", "web;rm -rf /", "web name", "-web"):
        with pytest.raises(ValidationError):
            docker_tools.LogsArgs(container=value)


@pytest.mark.asyncio
async def test_docker_containers_tool_filters_running(monkeypatch) -> None:
    class FakeClient:
        def __init__(self, _config) -> None:
            pass

        async def containers(self) -> list[dict]:
            return [
                {"name": "web", "state": "running"},
                {"name": "db", "state": "exited"},
            ]

    async def fake_load_config(_session):
        return SimpleNamespace()

    monkeypatch.setattr(docker_tools, "load_config", fake_load_config)
    monkeypatch.setattr(docker_tools, "DockerClient", FakeClient)

    tool = next(item for item in docker_tools.TOOLS if item.name == "docker_containers")
    result = await tool.handler(
        SimpleNamespace(session=None),
        docker_tools.ContainersArgs(only_running=True),
    )

    assert result == {
        "containers": [{"name": "web", "state": "running"}],
        "total": 1,
    }


@pytest.mark.asyncio
async def test_docker_logs_tool_hides_env(monkeypatch) -> None:
    class FakeClient:
        def __init__(self, _config) -> None:
            pass

        async def container(self, _ref: str) -> dict:
            return {
                "id": "a" * 64,
                "name": "web",
                "image": "nginx",
                "state": "running",
                "health": "healthy",
                "env": ["SECRET=super-secret"],
            }

        async def logs(self, _ref: str, _tail: int) -> tuple[str, bool]:
            return "line\n", False

    async def fake_load_config(_session):
        return SimpleNamespace()

    monkeypatch.setattr(docker_tools, "load_config", fake_load_config)
    monkeypatch.setattr(docker_tools, "DockerClient", FakeClient)

    tool = next(item for item in docker_tools.TOOLS if item.name == "docker_logs")
    result = await tool.handler(
        SimpleNamespace(session=None),
        docker_tools.LogsArgs(container="web", tail=30),
    )

    assert result["container"]["name"] == "web"
    assert result["logs"] == "line\n"
    assert result["truncated"] is False
    assert "super-secret" not in str(result)
