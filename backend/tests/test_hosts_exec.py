"""Тесты выполнения команд и белого списка hosts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.core.errors import AppError
from backend.modules.hosts.backend import executor as hosts_executor
from backend.modules.hosts.backend.executor import (
    match_whitelist,
    resolve_access_level,
)
from backend.modules.hosts.backend.models import (
    CredentialRequest,
    ExecutionRequest,
    HostUpdate,
    TrustRequest,
    WhitelistCreate,
    WhitelistUpdate,
)


def _entry(
    pattern: str,
    access_level: str,
    *,
    entry_id: int = 1,
    enabled: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=entry_id,
        pattern=pattern,
        access_level=access_level,
        enabled=enabled,
    )


def test_match_whitelist_requires_full_match_and_picks_strictest() -> None:
    entries = [
        _entry(r"uptime", "read_only", entry_id=1),
        _entry(r"^uptime$", "confirm", entry_id=2),
        _entry(r"^rm .*", "danger", entry_id=4, enabled=False),
    ]
    # При пересечении шаблонов побеждает самый строгий.
    assert match_whitelist(entries, "uptime").id == 2
    # Полное совпадение: шаблон uptime не должен разрешать "uptime; rm".
    assert match_whitelist(entries, "uptime; reboot") is None
    assert match_whitelist(entries, "rm -rf /") is None


def test_match_whitelist_ignores_invalid_patterns() -> None:
    entries = [_entry(r"[", "read_only")]
    assert match_whitelist(entries, "uptime") is None


def test_resolve_access_level_matrix() -> None:
    assert resolve_access_level("read_only", "read_only") == "read_only"
    with pytest.raises(AppError) as error:
        resolve_access_level("read_only", "confirm")
    assert error.value.status_code == 403
    assert resolve_access_level("confirm", "read_only") == "read_only"
    assert resolve_access_level("confirm", "confirm") == "confirm"
    assert resolve_access_level("confirm", "danger") == "danger"
    assert resolve_access_level("danger", "read_only") == "danger"
    assert resolve_access_level("danger", "danger") == "danger"


def test_execution_models_reject_dangerous_input() -> None:
    assert ExecutionRequest(command="  uptime  ").command == "uptime"
    for value in ("", "   ", "uptime\nreboot", "a\x00b", "x" * 4001):
        with pytest.raises(ValidationError):
            ExecutionRequest(command=value)

    assert WhitelistCreate(pattern=r"^uptime$").pattern == r"^uptime$"
    for pattern in ("", "   ", "[", "x" * 513):
        with pytest.raises(ValidationError):
            WhitelistCreate(pattern=pattern)

    assert TrustRequest(fingerprint="SHA256:abcdefghijklmnop").fingerprint
    for value in ("md5:abc", "SHA256:", "SHA256:abc def"):
        with pytest.raises(ValidationError):
            TrustRequest(fingerprint=value)

    assert CredentialRequest(value=" secret ").value == " secret "
    with pytest.raises(ValidationError):
        CredentialRequest(value="   ")

    # PATCH не должен записывать null в NOT NULL-поля.
    with pytest.raises(ValidationError):
        HostUpdate(address=None)
    with pytest.raises(ValidationError):
        WhitelistUpdate(pattern=None)
    assert HostUpdate(port=None).model_dump(exclude_unset=True) == {"port": None}


def test_winrm_adapter_builds_url_and_decodes_output(monkeypatch) -> None:
    from backend.core.models import Host

    captured: dict[str, object] = {}

    class FakeSession:
        def __init__(self, url: str, **kwargs) -> None:
            captured["url"] = url
            captured["kwargs"] = kwargs

        def run_ps(self, command: str):
            captured["command"] = command
            return SimpleNamespace(std_out=b"ok\r\n", std_err=b"", status_code=0)

    class FakeWinrm:
        Session = FakeSession

    real_import = hosts_executor.importlib.import_module

    def fake_import(name: str):
        if name == "winrm":
            return FakeWinrm
        return real_import(name)

    monkeypatch.setattr(hosts_executor.importlib, "import_module", fake_import)

    host = Host(
        name="winrm-host",
        address="192.0.2.60",
        kind="winrm",
        port=None,
        username="tester",
        access_level="confirm",
        verify_tls=False,
        enabled=True,
        tags=[],
        options_json={},
    )
    stdout, stderr, status, truncated = hosts_executor._run_winrm_sync(
        host,
        username="tester",
        credential="secret",
        command="Get-Process",
        timeout=10,
    )
    assert stdout == "ok\r\n"
    assert stderr == ""
    assert status == 0
    assert truncated is False
    # Без явной настройки WinRM использует только HTTPS.
    assert captured["url"] == "https://192.0.2.60:5986/wsman"
    assert captured["command"] == "Get-Process"
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["transport"] == "ntlm"
    assert kwargs["server_cert_validation"] == "ignore"

    http_host = Host(
        name="winrm-http",
        address="192.0.2.60",
        kind="winrm",
        port=None,
        username="tester",
        access_level="confirm",
        verify_tls=False,
        enabled=True,
        tags=[],
        options_json={"winrm_scheme": "http"},
    )
    hosts_executor._run_winrm_sync(
        http_host,
        username="tester",
        credential="secret",
        command="Get-Process",
        timeout=10,
    )
    assert captured["url"] == "http://192.0.2.60:5985/wsman"


def _approve(client, headers: dict[str, str], confirmation_id: str) -> dict:
    response = client.post(
        f"/api/confirmations/{confirmation_id}/approve",
        json={},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _host_by_name(client, name: str) -> dict:
    response = client.get("/api/hosts")
    assert response.status_code == 200, response.text
    return next(item for item in response.json()["hosts"] if item["name"] == name)


def _probe_and_trust(
    client,
    headers: dict[str, str],
    monkeypatch,
    host_id: str,
    fingerprint: str = "SHA256:abcdefghijklmnop",
) -> dict:
    """Повторяет поток UI: сначала проверка ключа, затем доверие."""
    import home_modules.hosts.router as hosts_router

    async def fake_probe(_host, **_kwargs):
        return fingerprint

    monkeypatch.setattr(hosts_router.executor, "probe_ssh_host_key", fake_probe)
    probe = client.post(f"/api/hosts/{host_id}/probe", headers=headers)
    assert probe.status_code == 200, probe.text
    assert probe.json()["fingerprint"] == fingerprint

    trust = client.put(
        f"/api/hosts/{host_id}/trust",
        json={"fingerprint": fingerprint},
        headers=headers,
    )
    assert trust.status_code == 200, trust.text
    return trust.json()


def test_host_execution_flow(admin_client, monkeypatch) -> None:
    client, headers = admin_client

    created = client.post(
        "/api/hosts",
        json={
            "name": "exec-host",
            "address": "192.0.2.50",
            "kind": "ssh",
            "username": "tester",
            "access_level": "read_only",
            "enabled": True,
            "tags": ["test"],
        },
        headers=headers,
    )
    assert created.status_code == 202, created.text
    _approve(client, headers, created.json()["id"])
    host = _host_by_name(client, "exec-host")
    host_id = host["id"]
    assert host["has_credential"] is False

    credential = client.put(
        f"/api/hosts/{host_id}/credential",
        json={"auth_method": "password", "value": "super-secret"},
        headers=headers,
    )
    assert credential.status_code == 200, credential.text
    assert credential.json()["has_credential"] is True
    assert "super-secret" not in credential.text

    host = _host_by_name(client, "exec-host")
    assert host["has_credential"] is True
    assert "super-secret" not in str(host)

    trust = _probe_and_trust(client, headers, monkeypatch, host_id)
    assert trust["trusted"] is True

    whitelist = client.post(
        "/api/hosts/whitelist",
        json={
            "pattern": r"^uptime$",
            "description": "Только чтение",
            "access_level": "read_only",
            "enabled": True,
            "host_id": host_id,
        },
        headers=headers,
    )
    assert whitelist.status_code == 202, whitelist.text
    _approve(client, headers, whitelist.json()["id"])
    entries = client.get("/api/hosts/whitelist").json()["entries"]
    entry = next(item for item in entries if item["pattern"] == r"^uptime$")

    # Подменяем сетевой адаптер: проверяем маршрутизацию, а не реальный SSH.
    import home_modules.hosts.router as hosts_router

    async def fake_execute(_session, host, command, timeout_seconds):
        assert timeout_seconds == 5
        if not host.secret_id:
            raise AppError(
                "HOST_CREDENTIAL_MISSING",
                "Для хоста не заданы учётные данные",
                409,
            )
        return SimpleNamespace(
            stdout=f"ran: {command}",
            stderr="",
            exit_status=0,
            truncated=False,
            duration_ms=12,
        )

    monkeypatch.setattr(hosts_router.executor, "execute_host_command", fake_execute)

    direct = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "uptime", "timeout_seconds": 5},
        headers=headers,
    )
    assert direct.status_code == 200, direct.text
    assert direct.json()["executed"] is True
    assert direct.json()["result"]["stdout"] == "ran: uptime"

    confirm_pattern = client.post(
        "/api/hosts/whitelist",
        json={
            "pattern": r"^systemctl restart nginx$",
            "description": "Перезапуск nginx",
            "access_level": "confirm",
            "enabled": True,
            "host_id": host_id,
        },
        headers=headers,
    )
    assert confirm_pattern.status_code == 202, confirm_pattern.text
    _approve(client, headers, confirm_pattern.json()["id"])

    # read_only-хост не пропускает изменяющую команду.
    denied = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "systemctl restart nginx", "timeout_seconds": 5},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text

    # Разрешаем изменения на хосте через подтверждение.
    updated = client.patch(
        f"/api/hosts/{host_id}",
        json={"access_level": "confirm"},
        headers=headers,
    )
    assert updated.status_code == 202, updated.text
    _approve(client, headers, updated.json()["id"])

    pending = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "systemctl restart nginx", "timeout_seconds": 5},
        headers=headers,
    )
    assert pending.status_code == 202, pending.text
    body = pending.json()
    assert body["executed"] is False
    assert body["confirmation"]["access_level"] == "confirm"
    executed = _approve(client, headers, body["confirmation"]["id"])
    assert executed["status"] == "executed", executed
    assert executed["result"]["exit_status"] == 0

    # Команда вне whitelist запрещена до любых сетевых операций.
    unknown = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "reboot", "timeout_seconds": 5},
        headers=headers,
    )
    assert unknown.status_code == 403, unknown.text

    # Отключение шаблона действует после подтверждения.
    disabled = client.patch(
        f"/api/hosts/whitelist/{entry['id']}",
        json={"enabled": False},
        headers=headers,
    )
    assert disabled.status_code == 202, disabled.text
    _approve(client, headers, disabled.json()["id"])
    blocked = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "uptime", "timeout_seconds": 5},
        headers=headers,
    )
    assert blocked.status_code == 403, blocked.text

    # Удаление секрета сразу делает выполнение невозможным.
    reenabled = client.patch(
        f"/api/hosts/whitelist/{entry['id']}",
        json={"enabled": True},
        headers=headers,
    )
    assert reenabled.status_code == 202, reenabled.text
    _approve(client, headers, reenabled.json()["id"])

    deleted = client.delete(
        f"/api/hosts/{host_id}/credential", headers=headers
    )
    assert deleted.status_code == 200, deleted.text
    missing_credential = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "uptime", "timeout_seconds": 5},
        headers=headers,
    )
    assert missing_credential.status_code == 409, missing_credential.text

    # Удаление хоста убирает и связанные шаблоны.
    remove = client.delete(f"/api/hosts/{host_id}", headers=headers)
    assert remove.status_code == 202, remove.text
    _approve(client, headers, remove.json()["id"])
    assert client.get(f"/api/hosts/{host_id}").status_code == 404
    remaining = client.get("/api/hosts/whitelist").json()["entries"]
    assert all(item["host_id"] != host_id for item in remaining)


def test_trust_requires_fresh_probe(admin_client, monkeypatch) -> None:
    """Доверие принимается только для только что проверенного ключа."""
    client, headers = admin_client

    created = client.post(
        "/api/hosts",
        json={
            "name": "trust-probe-host",
            "address": "192.0.2.80",
            "kind": "ssh",
            "username": "tester",
            "access_level": "read_only",
            "enabled": True,
            "tags": [],
        },
        headers=headers,
    )
    assert created.status_code == 202, created.text
    _approve(client, headers, created.json()["id"])
    host_id = _host_by_name(client, "trust-probe-host")["id"]

    direct = client.put(
        f"/api/hosts/{host_id}/trust",
        json={"fingerprint": "SHA256:abcdefghijklmnop"},
        headers=headers,
    )
    assert direct.status_code == 409, direct.text
    assert direct.json()["code"] == "TRUST_PROBE_REQUIRED"

    import home_modules.hosts.router as hosts_router

    async def fake_probe(_host, **_kwargs):
        return "SHA256:abcdefghijklmnop"

    monkeypatch.setattr(hosts_router.executor, "probe_ssh_host_key", fake_probe)
    probe = client.post(f"/api/hosts/{host_id}/probe", headers=headers)
    assert probe.status_code == 200, probe.text

    wrong = client.put(
        f"/api/hosts/{host_id}/trust",
        json={"fingerprint": "SHA256:zzzzzzzzzzzzzzzz"},
        headers=headers,
    )
    assert wrong.status_code == 409, wrong.text
    assert wrong.json()["code"] == "TRUST_PROBE_REQUIRED"

    trust = client.put(
        f"/api/hosts/{host_id}/trust",
        json={"fingerprint": "SHA256:abcdefghijklmnop"},
        headers=headers,
    )
    assert trust.status_code == 200, trust.text

    # Отпечаток одноразовый: повторно закрепить его без новой проверки нельзя.
    reused = client.put(
        f"/api/hosts/{host_id}/trust",
        json={"fingerprint": "SHA256:abcdefghijklmnop"},
        headers=headers,
    )
    assert reused.status_code == 409, reused.text

    # После смены адреса старый отпечаток недействителен.
    probe = client.post(f"/api/hosts/{host_id}/probe", headers=headers)
    assert probe.status_code == 200, probe.text
    updated = client.patch(
        f"/api/hosts/{host_id}",
        json={"address": "192.0.2.81"},
        headers=headers,
    )
    assert updated.status_code == 202, updated.text
    _approve(client, headers, updated.json()["id"])
    stale = client.put(
        f"/api/hosts/{host_id}/trust",
        json={"fingerprint": "SHA256:abcdefghijklmnop"},
        headers=headers,
    )
    assert stale.status_code == 409, stale.text


def test_execute_confirmation_rejects_changed_host(admin_client, monkeypatch) -> None:
    """Подтверждение нельзя перенаправить на другой адрес/секрет."""
    client, headers = admin_client

    created = client.post(
        "/api/hosts",
        json={
            "name": "rebind-host",
            "address": "192.0.2.70",
            "kind": "ssh",
            "username": "tester",
            "access_level": "confirm",
            "enabled": True,
            "tags": [],
        },
        headers=headers,
    )
    assert created.status_code == 202, created.text
    _approve(client, headers, created.json()["id"])
    host_id = _host_by_name(client, "rebind-host")["id"]

    response = client.put(
        f"/api/hosts/{host_id}/credential",
        json={"auth_method": "password", "value": "first-secret"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    _probe_and_trust(client, headers, monkeypatch, host_id)

    whitelist = client.post(
        "/api/hosts/whitelist",
        json={
            "pattern": r"^uptime$",
            "description": "Только чтение",
            "access_level": "confirm",
            "enabled": True,
            "host_id": host_id,
        },
        headers=headers,
    )
    assert whitelist.status_code == 202, whitelist.text
    _approve(client, headers, whitelist.json()["id"])

    pending = client.post(
        f"/api/hosts/{host_id}/execute",
        json={"command": "uptime", "timeout_seconds": 5},
        headers=headers,
    )
    assert pending.status_code == 202, pending.text
    confirmation_id = pending.json()["confirmation"]["id"]

    # Меняем сетевой узел и заново задаём секрет/ключ.
    updated = client.patch(
        f"/api/hosts/{host_id}",
        json={"address": "192.0.2.71"},
        headers=headers,
    )
    assert updated.status_code == 202, updated.text
    update_result = _approve(client, headers, updated.json()["id"])
    assert update_result["result"]["credentials_cleared"] is True

    response = client.put(
        f"/api/hosts/{host_id}/credential",
        json={"auth_method": "password", "value": "second-secret"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    _probe_and_trust(client, headers, monkeypatch, host_id)

    import home_modules.hosts.router as hosts_router

    async def should_not_execute(*_args, **_kwargs):
        raise AssertionError("Устаревшее подтверждение дошло до выполнения")

    monkeypatch.setattr(
        hosts_router.executor, "execute_host_command", should_not_execute
    )

    result = _approve(client, headers, confirmation_id)
    assert result["status"] == "failed", result
    assert "изменились" in (result["error"] or "")


def test_generic_confirmation_cannot_create_host_execute(admin_client) -> None:
    client, headers = admin_client
    response = client.post(
        "/api/confirmations",
        json={
            "module_id": "hosts",
            "action": "hosts.execute",
            "payload": {
                "host_id": "00000000-0000-0000-0000-000000000000",
                "command": "uptime",
                "timeout_seconds": 5,
            },
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
