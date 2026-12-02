"""Тесты нормализации ответов AdGuard Home."""

from __future__ import annotations

import pytest

from backend.core.errors import AppError
from backend.modules.adguard.backend.client import (
    AdGuardClient,
    AdGuardConfig,
    normalize_query_log,
    validate_base_url,
)


def test_query_log_normalizes_current_response_and_limits_results() -> None:
    rows = [
        {
            "question": {"host": f"host-{index}.example", "type": "A"},
            "client": "192.168.1.20",
            "status": "NOERROR",
            "reason": "FilteredBlackList" if index == 0 else "NotFilteredNotFound",
            "rule": "||ads.example^" if index == 0 else "",
            "time": "2026-12-02T10:00:00Z",
            "elapsedMs": "1.25",
            "answer": [{"value": "203.0.113.1"}],
        }
        for index in range(3)
    ]
    result = normalize_query_log({"oldest": "", "data": rows}, limit=2)

    assert len(result) == 2
    assert result[0] == {
        "domain": "host-0.example",
        "query_type": "A",
        "client": "192.168.1.20",
        "status": "NOERROR",
        "reason": "FilteredBlackList",
        "blocked": True,
        "rule": "||ads.example^",
        "time": "2026-12-02T10:00:00Z",
        "duration_ms": 1.25,
    }
    assert result[1]["blocked"] is False
    assert "answer" not in result[0]


def test_query_log_accepts_legacy_list_and_skips_malformed_items() -> None:
    result = normalize_query_log(
        [
            None,
            {"question": {"host": "valid.example", "type": "AAAA"}},
            {"question": {"type": "A"}},
        ]
    )
    assert len(result) == 1
    assert result[0]["domain"] == "valid.example"
    assert result[0]["duration_ms"] is None


def test_adguard_base_url_rejects_embedded_credentials_and_query() -> None:
    for url in (
        "https://user:secret@adguard.local",
        "http://adguard.local/?key=secret",
        "http://adguard.local/#fragment",
        "http://[",
    ):
        try:
            validate_base_url(url)
        except AppError as error:
            assert error.code == "ADGUARD_INVALID_URL"
        else:
            raise AssertionError(f"Expected invalid URL to be rejected: {url}")


@pytest.mark.asyncio
async def test_query_log_caps_limit_and_passes_search(monkeypatch) -> None:
    config = AdGuardConfig(
        base_url="http://adguard.local",
        username="",
        password="",
        verify_tls=True,
        timeout=10,
    )
    client = AdGuardClient(config)
    calls = []

    async def fake_request(method: str, path: str, **kwargs):
        calls.append((method, path, kwargs))
        return {"data": [{"question": {"host": "router.example", "type": "A"}}]}

    monkeypatch.setattr(client, "request", fake_request)
    rows = await client.query_log(limit=500, search="  router.example  ")

    assert calls == [
        (
            "GET",
            "/control/querylog",
            {"params": {"limit": 100, "search": "router.example"}},
        )
    ]
    assert rows[0]["domain"] == "router.example"


@pytest.mark.asyncio
async def test_info_does_not_echo_credentials_in_invalid_base_url(monkeypatch) -> None:
    from types import SimpleNamespace

    from backend.modules.adguard.backend import router as adguard_router

    async def fake_get_setting(_session, _module_id, key):
        return {
            "base_url": "https://user:secret@adguard.local",
            "password": "secret",
        }.get(key)

    monkeypatch.setattr(adguard_router, "get_setting", fake_get_setting)
    response = await adguard_router.adguard_info(
        auth=SimpleNamespace(user=SimpleNamespace(username="operator")), session=None
    )

    assert response["base_url"] == ""
    assert response["configured"] is False
