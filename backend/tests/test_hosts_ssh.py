"""Проверка SSH-адаптера на локальном asyncssh-сервере."""

from __future__ import annotations

import asyncssh
import pytest

from backend.core.errors import AppError
from backend.core.models import Host
from backend.modules.hosts.backend.executor import (
    _connect_ssh,
    _run_ssh,
    probe_ssh_host_key,
)


class _TestSSHServer(asyncssh.SSHServer):
    def __init__(self) -> None:
        self.password_attempts = 0

    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        self.password_attempts += 1
        return username == "tester" and password == "secret"


async def _handle_process(process: asyncssh.SSHServerProcess) -> None:
    process.stdout.write(f"ran: {process.command}\n")
    process.exit(0)


def _host(port: int) -> Host:
    return Host(
        name="local-ssh",
        address="127.0.0.1",
        kind="ssh",
        port=port,
        username="tester",
        access_level="read_only",
        verify_tls=True,
        enabled=True,
        tags=[],
        options_json={},
    )


@pytest.mark.asyncio
async def test_ssh_probe_and_pinned_execution() -> None:
    server_key = asyncssh.generate_private_key("ssh-ed25519")
    server = _TestSSHServer()
    listener = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_host_keys=[server_key],
        server_factory=lambda: server,
        process_factory=_handle_process,
    )
    try:
        host = _host(listener.get_port())
        fingerprint = await probe_ssh_host_key(host, timeout=5)
        assert fingerprint == server_key.get_fingerprint()
        # Проверка ключа не должна пытаться аутентифицироваться.
        assert server.password_attempts == 0

        stdout, stderr, status, truncated = await _run_ssh(
            host,
            username="tester",
            credential="secret",
            auth_method="password",
            fingerprint=fingerprint,
            command="uptime",
            timeout=5,
        )
        assert stdout == "ran: uptime\n"
        assert stderr == ""
        assert status == 0
        assert truncated is False

        # Ключ проверяется до аутентификации: при подмене отпечатка
        # сервер не должен получить пароль.
        server.password_attempts = 0
        with pytest.raises(AppError) as error:
            await _run_ssh(
                host,
                username="tester",
                credential="secret",
                auth_method="password",
                fingerprint="SHA256:AAAAAAAAAAAAAAAA",
                command="uptime",
                timeout=5,
            )
        assert error.value.code == "SSH_HOST_KEY_MISMATCH"
        assert server.password_attempts == 0
    finally:
        listener.close()
        await listener.wait_closed()


@pytest.mark.asyncio
async def test_ssh_auth_does_not_use_agent_or_default_keys(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_connect(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(asyncssh, "connect", fake_connect)
    host = _host(22)

    await _connect_ssh(
        host,
        username="tester",
        credential="secret",
        auth_method="password",
        timeout=5,
        pinned_fingerprint="SHA256:abcdefghijklmnop",
    )
    assert captured["client_keys"] is None
    assert captured["agent_path"] is None
    assert captured["config"] is None
    assert captured["preferred_auth"] == ["password"]
    assert captured["password_auth"] is True
    assert captured["public_key_auth"] is False

    key = asyncssh.generate_private_key("ssh-ed25519").export_private_key()
    await _connect_ssh(
        host,
        username="tester",
        credential=key.decode("utf-8"),
        auth_method="key",
        timeout=5,
        pinned_fingerprint="SHA256:abcdefghijklmnop",
    )
    assert isinstance(captured["client_keys"], list)
    assert captured["agent_path"] is None
    assert captured["config"] is None
    assert captured["preferred_auth"] == ["publickey"]
    assert captured["password_auth"] is False
    assert captured["public_key_auth"] is True
