"""Тесты клиента Docker Engine API на mock-транспорте."""

from __future__ import annotations

import httpx
import pytest

from backend.core.errors import AppError
from backend.modules.docker.backend.client import DockerClient, DockerConfig


def _config(**overrides) -> DockerConfig:
    values = {
        "transport": "http",
        "base_url": "http://127.0.0.1:2375",
        "socket_path": "",
        "api_token": None,
        "api_token_header": "Authorization",
        "api_token_prefix": "Bearer ",
        "verify_tls": True,
        "allow_insecure_http": False,
        "ca_cert": None,
        "client_cert": None,
        "client_key": None,
        "ssh_host": "",
        "ssh_port": 22,
        "ssh_username": "",
        "ssh_password": None,
        "ssh_key": None,
        "ssh_key_passphrase": None,
        "ssh_known_hosts": None,
        "timeout": 5.0,
        "log_lines": 100,
        "allow_restart": True,
    }
    values.update(overrides)
    return DockerConfig(**values)


def _frame(stream: int, text: str) -> bytes:
    data = text.encode("utf-8")
    return bytes([stream, 0, 0, 0]) + len(data).to_bytes(4, "big") + data


@pytest.mark.asyncio
async def test_client_lists_containers_and_sorts_running_first() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/containers/json"
        assert request.url.params.get("all") == "1"
        return httpx.Response(
            200,
            json=[
                {
                    "Id": "b" * 64,
                    "Names": ["/z stopped"],
                    "Image": "busybox",
                    "State": "exited",
                    "Status": "Exited (0)",
                    "Ports": [],
                },
                {
                    "Id": "a" * 64,
                    "Names": ["/web"],
                    "Image": "nginx",
                    "State": "running",
                    "Status": "Up",
                    "Ports": [],
                },
            ],
        )

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    containers = await client.containers()

    assert [item["name"] for item in containers] == ["web", "z stopped"]


@pytest.mark.asyncio
async def test_client_decodes_logs_and_passes_tail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/containers/web/logs"
        assert request.url.params.get("tail") == "50"
        assert request.url.params.get("stdout") == "1"
        assert request.url.params.get("stderr") == "1"
        return httpx.Response(
            200,
            content=_frame(1, "line 1\n") + _frame(2, "line 2\n"),
        )

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    logs, truncated = await client.logs("web", 50)

    assert logs == "line 1\nline 2\n"
    assert truncated is False


@pytest.mark.asyncio
async def test_client_restart_posts_to_restart_endpoint() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.url.params.get("t") == "10"
        return httpx.Response(204)

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    await client.restart("web")

    assert calls == [("POST", "/containers/web/restart")]


@pytest.mark.asyncio
async def test_client_sends_proxy_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer secret-token"
        return httpx.Response(200, json={"Name": "docker-host", "ServerVersion": "27.0"})

    client = DockerClient(
        _config(api_token="secret-token"),
        http_transport=httpx.MockTransport(handler),
    )
    info = await client.info()

    assert info["name"] == "docker-host"
    assert info["server_version"] == "27.0"


@pytest.mark.asyncio
async def test_client_hides_env_in_container_details() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/containers/{'a' * 64}/json"
        return httpx.Response(
            200,
            json={
                "Id": "a" * 64,
                "Name": "/web",
                "Config": {
                    "Image": "nginx",
                    "Env": ["TOKEN=super-secret"],
                    "Cmd": ["nginx"],
                },
                "State": {"Status": "running", "Running": True},
                "HostConfig": {"RestartPolicy": {"Name": "always"}},
                "NetworkSettings": {"Ports": {}, "Networks": {}},
                "Mounts": [],
            },
        )

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    details = await client.container("a" * 64)

    assert details["name"] == "web"
    assert "super-secret" not in str(details)


@pytest.mark.asyncio
async def test_client_maps_404_to_not_found() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "No such container"})

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    with pytest.raises(AppError) as caught:
        await client.container("missing")

    assert caught.value.code == "DOCKER_NOT_FOUND"
    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_client_maps_docker_error_message() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "daemon is unhappy"})

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    with pytest.raises(AppError) as caught:
        await client.info()

    assert caught.value.code == "DOCKER_API_ERROR"
    assert "daemon is unhappy" in caught.value.message


@pytest.mark.asyncio
async def test_client_rejects_invalid_container_ref_before_request() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("Запрос не должен выполняться")

    client = DockerClient(_config(), http_transport=httpx.MockTransport(handler))
    with pytest.raises(AppError) as caught:
        await client.logs("../secret", 50)

    assert caught.value.code == "DOCKER_INVALID_CONTAINER"
