"""Тесты преобразования ответов RouterOS REST."""

from __future__ import annotations

import pytest

from backend.core.errors import AppError
from backend.modules.mikrotik.backend.client import (
    _dhcp_view,
    _firewall_view,
    _interface_view,
    _wireguard_view,
    validate_base_url,
)


def test_routeros_views_normalize_fields() -> None:
    lease = _dhcp_view(
        {
            "address": "192.168.88.10",
            "mac-address": "AA:BB:CC:DD:EE:FF",
            "host-name": "laptop",
            "server": "dhcp-main",
            "status": "bound",
            "comment": "ноутбук",
            "disabled": "false",
            "dynamic": "true",
            "last-seen": "5m",
        }
    )
    assert lease["address"] == "192.168.88.10"
    assert lease["host_name"] == "laptop"
    assert lease["disabled"] is False
    assert lease["dynamic"] is True

    rule = _firewall_view(
        {
            "chain": "forward",
            "action": "drop",
            "protocol": "tcp",
            "dst-port": "23",
            "disabled": True,
            "bytes": "1024",
            "packets": "8",
        }
    )
    assert rule["chain"] == "forward"
    assert rule["dst_port"] == "23"
    assert rule["disabled"] is True
    assert rule["bytes"] == "1024"

    interface = _wireguard_view(
        {
            "name": "wg-home",
            "listen-port": "51820",
            "public-key": "abc=",
            "running": "true",
            "disabled": "false",
        }
    )
    assert interface["name"] == "wg-home"
    assert interface["listen_port"] == "51820"
    assert interface["running"] is True
    assert interface["disabled"] is False


def test_interface_counters_preserve_large_values_and_reject_invalid() -> None:
    interface = _interface_view(
        {
            "name": "ether1",
            "rx-byte": "18446744073709551615",
            "tx-byte": "bad",
        }
    )
    assert interface["rx_byte"] == "18446744073709551615"
    assert interface["tx_byte"] is None


def test_routeros_base_url_rejects_embedded_credentials_and_query() -> None:
    for url in (
        "https://admin:secret@192.168.88.1",
        "https://192.168.88.1?token=secret",
        "https://192.168.88.1/#fragment",
        "https://[",
    ):
        try:
            validate_base_url(url)
        except AppError as error:
            assert error.code == "MIKROTIK_INVALID_URL"
        else:
            raise AssertionError(f"Expected invalid URL to be rejected: {url}")


@pytest.mark.asyncio
async def test_info_does_not_echo_credentials_in_invalid_base_url(monkeypatch) -> None:
    from types import SimpleNamespace

    from backend.modules.mikrotik.backend import router as mikrotik_router

    async def fake_get_setting(_session, _module_id, key):
        return {
            "base_url": "https://admin:secret@192.168.88.1",
            "username": "admin",
            "password": "secret",
            "verify_tls": False,
        }.get(key)

    monkeypatch.setattr(mikrotik_router, "get_setting", fake_get_setting)
    response = await mikrotik_router.mikrotik_info(
        auth=SimpleNamespace(user=SimpleNamespace(username="operator")), session=None
    )

    assert response["base_url"] == ""
    assert response["configured"] is False
