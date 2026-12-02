"""Проверки безопасного отчёта самодиагностики."""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient

from backend.api.routers import health as health_router
from backend.core.diagnostics import redact_secrets
from backend.main import app


def test_redact_secrets_masks_common_secret_formats() -> None:
    value = (
        'SETUP_TOKEN="setup secret" API_KEY=key-value '
        "Bearer eyJhbGci https://admin:password@example.local/api"
    )

    redacted = redact_secrets(value)

    assert "setup secret" not in redacted
    assert "key-value" not in redacted
    assert "eyJhbGci" not in redacted
    assert "admin:password" not in redacted
    assert redacted.count("[REDACTED]") == 4


def test_diagnostics_endpoint_reports_services_and_redacts_log_errors(
    admin_client, monkeypatch
) -> None:
    class _Response:
        status_code = 200
        is_success = True

    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str) -> _Response:
            assert url.endswith("/api/version")
            return _Response()

    monkeypatch.setattr(health_router.httpx, "AsyncClient", _Client)
    logging.getLogger("test.diagnostics").error(
        "temporary failure SETUP_TOKEN=diagnostic-secret"
    )
    client, _headers = admin_client

    response = client.get("/api/health/diagnostics")

    assert response.status_code == 200, response.text
    report = response.json()
    assert report["checks"]["sqlite"]["status"] == "ok"
    assert report["checks"]["ollama"]["status"] == "ok"
    assert report["checks"]["modules"]["total"] >= 1
    assert any(item["id"] == "uptime" for item in report["checks"]["modules"]["items"])
    log_entry = next(
        item for item in report["recent_errors"] if item["source"] == "test.diagnostics"
    )
    assert "[REDACTED]" in log_entry["message"]
    assert "diagnostic-secret" not in response.text
    assert "ollama_base_url" not in response.text


def test_diagnostics_does_not_expose_ollama_connection_error(
    admin_client, monkeypatch
) -> None:
    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, _url: str):
            raise health_router.httpx.ConnectError(
                "password=diagnostic-secret"
            )

    monkeypatch.setattr(health_router.httpx, "AsyncClient", _Client)
    client, _headers = admin_client

    response = client.get("/api/health/diagnostics")

    assert response.status_code == 200, response.text
    report = response.json()
    assert report["checks"]["ollama"]["status"] == "error"
    assert "diagnostic-secret" not in response.text
    assert "password=" not in response.text


def test_diagnostics_endpoint_requires_authentication() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health/diagnostics")

    assert response.status_code == 401
