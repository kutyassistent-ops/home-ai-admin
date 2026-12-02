"""Тесты нормализации ответов Docker API и проверок настроек."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from backend.core.errors import AppError
from backend.modules.docker.backend import client as docker_client
from backend.modules.docker.backend.client import (
    build_config,
    container_details,
    container_summary,
    decode_logs,
    describe_config,
    truncate_logs,
    validate_base_url,
    validate_container_ref,
)


def _frame(stream: int, text: str) -> bytes:
    data = text.encode("utf-8")
    return bytes([stream, 0, 0, 0]) + len(data).to_bytes(4, "big") + data


def test_container_summary_normalizes_http_list() -> None:
    summary = container_summary(
        {
            "Id": "a" * 64,
            "Names": ["/web"],
            "Image": "nginx:latest",
            "Command": "nginx -g 'daemon off;'",
            "Created": 1730000000,
            "State": "running",
            "Status": "Up 2 hours",
            "Ports": [
                {
                    "IP": "0.0.0.0",
                    "PrivatePort": 80,
                    "PublicPort": 8080,
                    "Type": "tcp",
                },
                {"PrivatePort": 443, "Type": "tcp"},
            ],
            "Labels": {
                "com.docker.compose.project": "home",
                "com.docker.compose.service": "web",
                "secret": "do-not-return",
            },
        }
    )

    assert summary["name"] == "web"
    assert summary["state"] == "running"
    assert summary["ports"] == ["0.0.0.0:8080->80/tcp", "443/tcp"]
    assert summary["compose_project"] == "home"
    assert summary["compose_service"] == "web"
    assert "secret" not in summary


def test_container_details_hides_env_labels_and_limits_mounts() -> None:
    details = container_details(
        {
            "Id": "b" * 64,
            "Name": "/redis",
            "Created": "2026-12-02T10:00:00Z",
            "State": {
                "Status": "running",
                "Running": True,
                "Paused": False,
                "Restarting": False,
                "Dead": False,
                "ExitCode": 0,
                "Health": {"Status": "healthy"},
            },
            "Config": {
                "Image": "redis:7",
                "Env": ["PASSWORD=super-secret"],
                "Labels": {"secret": "do-not-return"},
                "Cmd": ["redis-server"],
            },
            "HostConfig": {
                "RestartPolicy": {"Name": "unless-stopped"},
                "NetworkMode": "bridge",
            },
            "NetworkSettings": {
                "Ports": {
                    "6379/tcp": [{"HostIp": "0.0.0.0", "HostPort": "6379"}],
                },
                "Networks": {
                    "bridge": {
                        "IPAddress": "172.17.0.2",
                        "Gateway": "172.17.0.1",
                        "MacAddress": "02:42:ac:11:00:02",
                    }
                },
            },
            "Mounts": [
                {
                    "Type": "bind",
                    "Source": "/srv/redis",
                    "Destination": "/data",
                    "RW": False,
                }
            ],
        }
    )

    assert details["name"] == "redis"
    assert details["health"] == "healthy"
    assert details["restart_policy"] == "unless-stopped"
    assert details["ports"] == ["0.0.0.0:6379->6379/tcp"]
    assert details["networks"][0]["ip_address"] == "172.17.0.2"
    assert details["mounts"][0]["read_only"] is True
    assert "env" not in details
    assert "labels" not in details
    assert "super-secret" not in str(details)


def test_decode_logs_handles_demux_and_raw_streams() -> None:
    stream = _frame(1, "hello\n") + _frame(2, "error\n")
    assert decode_logs(stream) == "hello\nerror\n"
    assert decode_logs(b"plain text\n") == "plain text\n"


def test_truncate_logs_keeps_the_tail() -> None:
    text = "a" * (docker_client.MAX_LOG_BYTES + 10)
    result, truncated = truncate_logs(text)
    assert truncated is True
    assert len(result) == docker_client.MAX_LOG_BYTES
    assert result == "a" * docker_client.MAX_LOG_BYTES


def test_validate_base_url_rejects_remote_http_and_credentials() -> None:
    assert validate_base_url("http://127.0.0.1:2375/") == "http://127.0.0.1:2375"
    assert validate_base_url("https://docker.lan") == "https://docker.lan"

    for url, code in (
        ("http://docker.lan:2375", "DOCKER_INSECURE_URL"),
        ("https://user:secret@docker.lan", "DOCKER_INVALID_URL"),
        ("https://docker.lan/api?token=secret", "DOCKER_INVALID_URL"),
        ("https://docker.lan/#fragment", "DOCKER_INVALID_URL"),
        ("https://docker.lan/docker", "DOCKER_INVALID_URL"),
        ("https://[", "DOCKER_INVALID_URL"),
    ):
        try:
            validate_base_url(url)
        except AppError as error:
            assert error.code == code
        else:
            raise AssertionError(f"Expected invalid URL to be rejected: {url}")


def _raw(**overrides):
    values = {
        "transport": "http",
        "docker_url": "http://127.0.0.1:2375",
        "verify_tls": True,
        "timeout_seconds": 10,
        "log_lines": 100,
        "allow_restart": True,
    }
    values.update(overrides)
    return values


def test_build_config_enforces_remote_tls_and_auth() -> None:
    config = build_config(_raw())
    assert config.transport == "http"
    assert config.allow_restart is True

    try:
        build_config(
            _raw(
                docker_url="https://docker.lan",
                verify_tls=True,
            )
        )
    except AppError as error:
        assert error.code == "DOCKER_AUTH_REQUIRED"
    else:
        raise AssertionError("Remote HTTPS without auth must be rejected")

    config = build_config(
        _raw(
            docker_url="https://docker.lan",
            api_token="secret-token",
        )
    )
    assert config.api_token == "secret-token"

    try:
        build_config(
            _raw(
                docker_url="https://docker.lan",
                verify_tls=False,
                api_token="secret-token",
            )
        )
    except AppError as error:
        assert error.code == "DOCKER_TLS_REQUIRED"
    else:
        raise AssertionError("Remote HTTPS without verification must be rejected")


def test_build_config_requires_token_for_remote_http_exception() -> None:
    try:
        build_config(
            _raw(
                docker_url="http://docker.lan:2375",
                allow_insecure_http=True,
            )
        )
    except AppError as error:
        assert error.code == "DOCKER_AUTH_REQUIRED"
    else:
        raise AssertionError("Remote HTTP without token must be rejected")

    config = build_config(
        _raw(
            docker_url="http://docker.lan:2375",
            allow_insecure_http=True,
            api_token="secret-token",
        )
    )
    assert config.base_url == "http://docker.lan:2375"
    assert config.allow_insecure_http is True


def test_build_config_requires_ssh_known_hosts_and_auth() -> None:
    base = _raw(
        transport="ssh",
        ssh_host="192.168.1.10",
        ssh_username="docker",
    )
    try:
        build_config(base)
    except AppError as error:
        assert error.code == "DOCKER_NOT_CONFIGURED"
    else:
        raise AssertionError("SSH without password/key must be rejected")

    try:
        build_config({**base, "ssh_password": "secret"})
    except AppError as error:
        assert error.code == "DOCKER_SSH_KNOWN_HOSTS_REQUIRED"
    else:
        raise AssertionError("SSH without known_hosts must be rejected")

    config = build_config(
        {
            **base,
            "ssh_password": "secret",
            "ssh_known_hosts": "docker.lan ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest",
        }
    )
    assert config.transport == "ssh"
    assert config.ssh_port == 22


def test_build_config_rejects_unix_on_windows() -> None:
    if os.name == "posix":
        pytest.skip("Проверка актуальна только для Windows")
    try:
        build_config(_raw(transport="unix", socket_path="/var/run/docker.sock"))
    except AppError as error:
        assert error.code == "DOCKER_UNIX_UNSUPPORTED"
    else:
        raise AssertionError("Unix socket must be rejected on Windows")


def test_validate_container_ref_rejects_paths_and_shell_metacharacters() -> None:
    assert validate_container_ref("web") == "web"
    assert validate_container_ref("a" * 64) == "a" * 64
    for value in ("", "../etc/passwd", "web;rm -rf /", "web name", "-web"):
        try:
            validate_container_ref(value)
        except AppError as error:
            assert error.code == "DOCKER_INVALID_CONTAINER"
        else:
            raise AssertionError(f"Expected invalid ref to be rejected: {value}")


@pytest.mark.asyncio
async def test_describe_config_hides_secrets(monkeypatch) -> None:
    async def fake_get_setting(_session, _module_id, key):
        return {
            "transport": "http",
            "docker_url": "https://docker.lan",
            "api_token": "super-secret",
            "verify_tls": True,
            "allow_restart": True,
        }.get(key)

    monkeypatch.setattr(docker_client, "get_setting", fake_get_setting)
    result = await describe_config(None)  # type: ignore[arg-type]

    assert result["configured"] is True
    assert "super-secret" not in str(result)
    assert "api_token" not in result


@pytest.mark.asyncio
async def test_docker_info_does_not_echo_credentials_in_invalid_url(monkeypatch) -> None:
    from backend.modules.docker.backend import router as docker_router

    async def fake_get_setting(_session, _module_id, key):
        return {
            "transport": "http",
            "docker_url": "https://user:secret@docker.lan",
            "verify_tls": True,
        }.get(key)

    monkeypatch.setattr(docker_client, "get_setting", fake_get_setting)
    response = await docker_router.docker_info(
        auth=SimpleNamespace(
            user=SimpleNamespace(username="operator"),
            has_permission=lambda _permission: True,
        ),
        session=None,  # type: ignore[arg-type]
    )

    assert response["docker_url"] == ""
    assert response["configured"] is False
    assert "secret" not in str(response)
