"""Тесты модуля мониторинга доступности."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from backend.main import app
from backend.modules.uptime.backend import checks, scheduler
from backend.modules.uptime.backend import store as uptime_store
from backend.modules.uptime.backend.schemas import (
    TargetCreate,
    TargetUpdate,
    normalize_expected_status,
    validate_host,
    validate_http_url,
)


def test_target_validation_rejects_unsafe_values() -> None:
    assert TargetCreate(
        name="  Сайт  ",
        kind="http",
        target="https://example.com/health",
    ).name == "Сайт"

    for target in (
        "ftp://example.com",
        "https://user:pass@example.com",
        "https://example.com/#fragment",
        "https://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(ValidationError):
            TargetCreate(name="bad", kind="http", target=target)

    for target in (
        "example.com/path",
        "http://example.com",
        "host name",
        "a" * 254,
    ):
        with pytest.raises(ValueError):
            validate_host(target)

    assert validate_http_url("http://127.0.0.1:8080/health") == (
        "http://127.0.0.1:8080/health"
    )


def test_target_validation_kind_rules() -> None:
    with pytest.raises(ValidationError):
        TargetCreate(name="tcp", kind="tcp", target="example.com")
    with pytest.raises(ValidationError):
        TargetCreate(name="ping", kind="ping", target="8.8.8.8", port=53)
    with pytest.raises(ValidationError):
        TargetCreate(name="http", kind="http", target="https://example.com", port=443)
    with pytest.raises(ValidationError):
        TargetCreate(
            name="timeout",
            kind="ping",
            target="8.8.8.8",
            interval_seconds=15,
            timeout_seconds=15,
        )

    tcp = TargetCreate(name="ssh", kind="tcp", target="example.com", port=22)
    assert tcp.port == 22

    with pytest.raises(ValidationError):
        TargetUpdate(name=None)
    assert TargetUpdate(port=None).model_fields_set == {"port"}


def test_target_alert_and_maintenance_settings_validation() -> None:
    target = TargetCreate(
        name="Maintenance target",
        kind="tcp",
        target="example.com",
        port=443,
        tls_warning_days=14,
        latency_warning_ms=250,
        maintenance_start_at="2030-01-02T03:04:05+03:00",
        maintenance_end_at="2030-01-02T04:04:05+03:00",
        notification_cooldown_seconds=120,
    )
    assert target.tls_warning_days == 14
    assert target.latency_warning_ms == 250
    assert target.maintenance_start_at == datetime(
        2030, 1, 2, 0, 4, 5, tzinfo=UTC
    )
    assert target.notification_cooldown_seconds == 120

    with pytest.raises(ValidationError):
        TargetCreate(
            name="Partial maintenance",
            kind="ping",
            target="127.0.0.1",
            maintenance_start_at="2030-01-02T03:04:05+03:00",
        )
    with pytest.raises(ValidationError):
        TargetCreate(
            name="Reversed maintenance",
            kind="ping",
            target="127.0.0.1",
            maintenance_start_at="2030-01-02T04:00:00+00:00",
            maintenance_end_at="2030-01-02T03:00:00+00:00",
        )
    with pytest.raises(ValidationError):
        TargetCreate(
            name="Naive maintenance",
            kind="ping",
            target="127.0.0.1",
            maintenance_start_at="2030-01-02T03:00:00",
            maintenance_end_at="2030-01-02T04:00:00+00:00",
        )
    with pytest.raises(ValidationError):
        TargetCreate(
            name="Bad cooldown",
            kind="ping",
            target="127.0.0.1",
            notification_cooldown_seconds=86401,
        )


def test_expected_status_normalization() -> None:
    assert normalize_expected_status(" 204 ") == "204"
    assert normalize_expected_status("200-399") == "200-399"
    with pytest.raises(ValueError):
        normalize_expected_status("399-200")
    with pytest.raises(ValueError):
        normalize_expected_status("2xx")


@pytest.mark.asyncio
async def test_tcp_check_up_and_down() -> None:
    async def handle(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    assert server.sockets
    port = server.sockets[0].getsockname()[1]
    try:
        up = await checks.check_tcp(
            {"target": "127.0.0.1", "port": port}, timeout=2
        )
        assert up.status == "up"
        assert up.latency_ms is not None
    finally:
        server.close()
        await server.wait_closed()

    down = await checks.check_tcp(
        {"target": "127.0.0.1", "port": port}, timeout=1
    )
    assert down.status == "down"
    assert down.error


@pytest.mark.asyncio
async def test_http_check_status_mismatch() -> None:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    assert server.sockets
    port = server.sockets[0].getsockname()[1]
    target = {
        "target": f"http://127.0.0.1:{port}/health",
        "method": "GET",
        "expected_status": "200-299",
        "verify_tls": True,
    }
    try:
        up = await checks.check_http(target, timeout=2)
        assert up.status == "up"
        assert up.status_code == 200

        mismatch = await checks.check_http(
            {**target, "expected_status": "300-399"}, timeout=2
        )
        assert mismatch.status == "down"
        assert mismatch.status_code == 200
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_https_check_warns_about_expiring_certificate(tmp_path: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]
    )
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before((now - timedelta(days=1)).replace(tzinfo=None))
        .not_valid_after((now + timedelta(days=5)).replace(tzinfo=None))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert_path, key_path)

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(
        handle, "127.0.0.1", 0, ssl=server_context
    )
    assert server.sockets
    port = server.sockets[0].getsockname()[1]
    try:
        result = await checks.run_check(
            {
                "kind": "http",
                "target": f"https://127.0.0.1:{port}/health",
                "method": "GET",
                "expected_status": "200-299",
                "timeout_seconds": 2,
                "verify_tls": False,
                "tls_warning_days": 30,
            }
        )
    finally:
        server.close()
        await server.wait_closed()

    assert result.status == "up"
    assert "tls_expiring" in result.warning_codes
    assert result.tls_expires_at is not None
    assert result.tls_days_remaining is not None
    assert result.tls_days_remaining <= 30


@pytest.mark.asyncio
async def test_latency_threshold_adds_warning_without_marking_target_down(
    monkeypatch,
) -> None:
    async def slow_tcp(*_args, **_kwargs) -> checks.CheckResult:
        return checks.CheckResult("up", latency_ms=180)

    monkeypatch.setattr(checks, "check_tcp", slow_tcp)
    result = await checks.run_check(
        {
            "kind": "tcp",
            "target": "127.0.0.1",
            "port": 22,
            "latency_warning_ms": 100,
        }
    )
    assert result.status == "up"
    assert result.warning_codes == ("latency_high",)
    assert "180 мс" in result.warnings[0]


@pytest.mark.asyncio
async def test_ping_disabled_and_unknown_kind() -> None:
    result = await checks.run_check(
        {"kind": "ping", "target": "127.0.0.1", "timeout_seconds": 1},
        allow_ping=False,
    )
    assert result.status == "down"
    assert result.error and "отключены" in result.error

    unknown = await checks.run_check({"kind": "smtp", "target": "127.0.0.1"})
    assert unknown.status == "down"
    assert unknown.error and "Неизвестный тип" in unknown.error


@pytest.mark.asyncio
async def test_scheduler_start_stop_is_idempotent(monkeypatch) -> None:
    from backend.core.module_registry import registry

    monkeypatch.setattr(registry, "is_available", lambda *_args, **_kwargs: False)

    await scheduler.start()
    await scheduler.start()
    assert scheduler.status()["running"] is True

    await scheduler.stop()
    await scheduler.stop()
    assert scheduler.status()["running"] is False


def test_maintenance_and_cooldown_suppress_flapping_notifications(
    admin_client, monkeypatch
) -> None:
    from backend.core import notifications
    from backend.core.db import SessionLocal

    sent: list[dict[str, str]] = []

    async def fake_push(_session, **kwargs) -> None:
        sent.append(kwargs)

    monkeypatch.setattr(notifications, "push", fake_push)
    now = datetime.now(UTC)
    data = TargetCreate(
        name=f"Notification test {uuid.uuid4().hex[:8]}",
        kind="ping",
        target="127.0.0.1",
        timeout_seconds=5,
        enabled=False,
        maintenance_start_at=now - timedelta(minutes=1),
        maintenance_end_at=now + timedelta(minutes=10),
        notification_cooldown_seconds=600,
    )

    async def exercise_notifications() -> None:
        async with SessionLocal() as session:
            target_id = await uptime_store.insert_target(
                session, data, created_by=None
            )
            await session.commit()

        down = checks.CheckResult("down", error="timeout")
        async with SessionLocal() as session:
            target = await uptime_store.get_target(session, target_id)
            assert target is not None
            await scheduler._notify_status(session, target, down)
            await session.commit()
        assert sent == []  # Активное обслуживание подавляет оповещения.

        async with SessionLocal() as session:
            await session.execute(
                text(
                    "UPDATE uptime_targets SET maintenance_start_at = NULL, "
                    "maintenance_end_at = NULL WHERE id = :id"
                ),
                {"id": target_id},
            )
            await session.commit()

        async with SessionLocal() as session:
            target = await uptime_store.get_target(session, target_id)
            assert target is not None
            await scheduler._notify_status(session, target, down)
            await session.commit()
        assert len(sent) == 1
        assert "недоступна" in sent[0]["title"]

        recovered = checks.CheckResult("up", latency_ms=4)
        async with SessionLocal() as session:
            target = await uptime_store.get_target(session, target_id)
            assert target is not None
            await scheduler._notify_status(session, target, recovered)
            await session.commit()
        assert len(sent) == 1  # Быстрый recovery укладывается в cooldown.

        async with SessionLocal() as session:
            await session.execute(
                text(
                    "UPDATE uptime_targets SET last_notification_at = :old "
                    "WHERE id = :id"
                ),
                {
                    "id": target_id,
                    "old": uptime_store.utc_iso(now - timedelta(seconds=601)),
                },
            )
            await session.commit()

        async with SessionLocal() as session:
            target = await uptime_store.get_target(session, target_id)
            assert target is not None
            await scheduler._notify_status(session, target, recovered)
            await session.commit()
        assert len(sent) == 2
        assert "снова доступна" in sent[-1]["title"]

    asyncio.run(exercise_notifications())


def test_uptime_api_crud_and_manual_check(admin_client) -> None:
    client, headers = admin_client
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    try:
        created = client.post(
            "/api/uptime/targets",
            json={
                "name": "API target",
                "kind": "tcp",
                "target": "127.0.0.1",
                "port": port,
                "interval_seconds": 60,
                "timeout_seconds": 5,
                "tls_warning_days": 14,
                "latency_warning_ms": 250,
                "maintenance_start_at": "2030-01-02T03:04:05+03:00",
                "maintenance_end_at": "2030-01-02T04:04:05+03:00",
                "notification_cooldown_seconds": 120,
                "enabled": False,
            },
            headers=headers,
        )
        assert created.status_code == 202, created.text
        confirmation = created.json()
        approved = client.post(
            f"/api/confirmations/{confirmation['id']}/approve",
            json={},
            headers=headers,
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "executed", approved.text
        target_id = approved.json()["result"]["target_id"]

        listed = client.get("/api/uptime/targets").json()["targets"]
        target = next(item for item in listed if item["id"] == target_id)
        assert target["name"] == "API target"
        assert target["effective_status"] == "paused"
        assert target["tls_warning_days"] == 14
        assert target["latency_warning_ms"] == 250
        assert target["maintenance_start_at"].startswith(
            "2030-01-02T00:04:05"
        )
        assert target["notification_cooldown_seconds"] == 120

        partial_maintenance = client.patch(
            f"/api/uptime/targets/{target_id}",
            json={"maintenance_start_at": None},
            headers=headers,
        )
        assert partial_maintenance.status_code == 422, partial_maintenance.text

        info = client.get("/api/uptime/info")
        assert info.status_code == 200
        assert info.json()["can_check"] is True

        checked = client.post(
            f"/api/uptime/targets/{target_id}/check", headers=headers
        )
        assert checked.status_code == 200, checked.text
        assert checked.json()["check"]["status"] == "up"

        history = client.get(
            f"/api/uptime/targets/{target_id}/checks"
        ).json()["checks"]
        assert history
        assert history[0]["status"] == "up"

        refreshed = client.get("/api/uptime/targets").json()["targets"]
        refreshed_target = next(
            item for item in refreshed if item["id"] == target_id
        )
        assert refreshed_target["recent_checks"]
        assert refreshed_target["recent_checks"][-1]["status"] == "up"
        assert refreshed_target["recent_checks"][-1]["latency_ms"] is not None

        duplicate = client.post(
            "/api/uptime/targets",
            json={
                "name": "API target",
                "kind": "ping",
                "target": "127.0.0.1",
            },
            headers=headers,
        )
        assert duplicate.status_code == 409, duplicate.text

        renamed = client.patch(
            f"/api/uptime/targets/{target_id}",
            json={"name": "API target 2"},
            headers=headers,
        )
        assert renamed.status_code == 202, renamed.text
        approved = client.post(
            f"/api/confirmations/{renamed.json()['id']}/approve",
            json={},
            headers=headers,
        )
        assert approved.json()["status"] == "executed", approved.text
        updated = client.get(f"/api/uptime/targets/{target_id}").json()["target"]
        assert updated["name"] == "API target 2"

        removed = client.delete(
            f"/api/uptime/targets/{target_id}", headers=headers
        )
        assert removed.status_code == 202, removed.text
        approved = client.post(
            f"/api/confirmations/{removed.json()['id']}/approve",
            json={},
            headers=headers,
        )
        assert approved.json()["status"] == "executed", approved.text
        assert client.get(f"/api/uptime/targets/{target_id}").status_code == 404
    finally:
        listener.close()


def test_uptime_api_rejects_invalid_url(admin_client) -> None:
    client, headers = admin_client
    response = client.post(
        "/api/uptime/targets",
        json={
            "name": "Unsafe",
            "kind": "http",
            "target": "http://user:pass@example.com/",
        },
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_operator_can_check_but_cannot_manage_uptime_targets(admin_client) -> None:
    admin, admin_headers = admin_client
    username = f"operator_{uuid.uuid4().hex[:8]}"
    created = admin.post(
        "/api/users",
        json={
            "username": username,
            "password": "TemporaryOperator-456!",
            "display_name": "Оператор uptime",
            "role": "operator",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text

    with TestClient(app) as operator:
        login = operator.post(
            "/api/auth/login",
            json={"username": username, "password": "TemporaryOperator-456!"},
        )
        assert login.status_code == 200, login.text
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}

        info = operator.get("/api/uptime/info")
        assert info.status_code == 200, info.text
        assert info.json()["can_check"] is True
        assert info.json()["can_create"] is False
        assert info.json()["can_update"] is False
        assert info.json()["can_delete"] is False

        created_target = operator.post(
            "/api/uptime/targets",
            json={"name": "Не разрешено", "kind": "tcp", "target": "127.0.0.1", "port": 22},
            headers=headers,
        )
        assert created_target.status_code == 403, created_target.text

        missing_target = operator.post(
            "/api/uptime/targets/not-a-real-target/check", headers=headers
        )
        assert missing_target.status_code == 404, missing_target.text

    viewer_name = f"viewer_{uuid.uuid4().hex[:8]}"
    viewer_created = admin.post(
        "/api/users",
        json={
            "username": viewer_name,
            "password": "TemporaryViewer-789!",
            "display_name": "Наблюдатель uptime",
            "role": "viewer",
        },
        headers=admin_headers,
    )
    assert viewer_created.status_code == 201, viewer_created.text

    with TestClient(app) as viewer:
        login = viewer.post(
            "/api/auth/login",
            json={"username": viewer_name, "password": "TemporaryViewer-789!"},
        )
        assert login.status_code == 200, login.text
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        info = viewer.get("/api/uptime/info")
        assert info.status_code == 200, info.text
        assert info.json()["can_check"] is False

        denied = viewer.post(
            "/api/uptime/targets/not-a-real-target/check", headers=headers
        )
        assert denied.status_code == 403, denied.text
