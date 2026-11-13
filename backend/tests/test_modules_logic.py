"""Тесты чистой логики модулей: RAG, hosts, MikroTik и AdGuard."""

from __future__ import annotations

import math

import pytest

from backend.core.errors import AppError
from backend.modules.adguard.backend.client import (
    validate_base_url as validate_adguard_url,
)
from backend.modules.adguard.backend.router import normalize_top
from backend.modules.hosts.backend.models import (
    HostCreate,
    HostUpdate,
    normalize_tags,
    update_values,
    validate_address,
)
from backend.modules.mikrotik.backend.client import (
    validate_base_url as validate_routeros_url,
)
from backend.modules.rag.backend.ollama import chunk_text, cosine_similarity


def test_chunk_text_empty_and_normalization() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \r\n\t ") == []
    assert chunk_text("a\r\nb") == ["a\nb"]


def test_chunk_text_overlap_and_tail() -> None:
    chunks = chunk_text("abcdefghij" * 10, size=100, overlap=20)
    assert chunks
    assert chunks[0] == "abcdefghij" * 10
    assert all(len(item) <= 100 for item in chunks)

    # Перекрытие: следующий фрагмент начинается на 20 символов раньше конца.
    chunks = chunk_text("0123456789" * 20, size=100, overlap=20)
    assert len(chunks) == 3
    assert chunks[0][-20:] == chunks[1][:20]
    assert chunks[-1].endswith("0123456789")


def test_chunk_text_clamps_settings() -> None:
    # size меньше 100 поднимается до 100, overlap не больше половины.
    chunks = chunk_text("x" * 300, size=10, overlap=1000)
    assert len(chunks) == 5
    assert all(len(item) == 100 for item in chunks)

    # Слишком большой документ отклоняется, а не съедает память.
    with pytest.raises(AppError) as error:
        chunk_text("y" * 60_000, size=100, overlap=0)
    assert error.value.code == "RAG_TOO_LARGE"
    assert error.value.status_code == 413


def test_cosine_similarity() -> None:
    assert cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert cosine_similarity([1.0, 2.0], [1.0, 2.0, 3.0]) == 0.0
    assert cosine_similarity([], []) == 0.0
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert not math.isnan(cosine_similarity([0.0], [0.0]))


def test_validate_host_address() -> None:
    assert validate_address(" 192.168.1.1 ") == "192.168.1.1"
    assert validate_address("::1") == "::1"
    assert validate_address("router.local") == "router.local"
    assert validate_address("router.local.") == "router.local."

    for bad in (
        "",
        "http://192.168.1.1",
        "192.168.1.1/24",
        "bad host",
        "-router.local",
        "a" * 300,
    ):
        with pytest.raises(ValueError):
            validate_address(bad)


def test_normalize_tags() -> None:
    assert normalize_tags([" LAN ", "lan", "IoT-1"]) == ["lan", "iot-1"]
    assert normalize_tags([]) == []

    for bad in ("", "-bad", "bad tag", "tag!"):
        with pytest.raises(ValueError):
            normalize_tags([bad])


def test_host_models_validate_and_keep_unset_fields() -> None:
    host = HostCreate(
        name="  router  ",
        address="router.local",
        tags=["LAN"],
        username="  admin  ",
    )
    assert host.name == "router"
    assert host.username == "admin"
    assert host.tags == ["lan"]

    with pytest.raises(ValueError):
        HostCreate(name="router", address="https://router.local")

    update = HostUpdate.model_validate({"name": "new", "port": None})
    assert update_values(update) == {"name": "new", "port": None}


def test_routeros_base_url_validation() -> None:
    assert validate_routeros_url("https://192.168.88.1/") == "https://192.168.88.1"
    assert validate_routeros_url(" http://router.lan ") == "http://router.lan"

    for bad in ("", "router.lan", "ftp://router.lan", "https://"):
        with pytest.raises(AppError) as error:
            validate_routeros_url(bad)
        assert error.value.code == "MIKROTIK_INVALID_URL"


def test_adguard_top_lists_are_normalized() -> None:
    # Формат AdGuard Home: {"example.com": 42}.
    assert normalize_top([{"ads.example": 3}, {"tracker.example": 1}]) == [
        {"name": "ads.example", "count": 3},
        {"name": "tracker.example", "count": 1},
    ]
    # Альтернативный формат MCP/других версий.
    assert normalize_top([{"domain_or_ip": "clients.lan", "count": "7"}]) == [
        {"name": "clients.lan", "count": 7}
    ]
    assert normalize_top(None) == []
    assert normalize_top([{"bad": "not-a-number"}]) == [{"name": "bad", "count": 0}]
    assert normalize_top([{"a": 1}, {"b": 2}], limit=1) == [{"name": "a", "count": 1}]


def test_adguard_base_url_validation() -> None:
    assert validate_adguard_url("https://adguard.lan/") == "https://adguard.lan"

    with pytest.raises(AppError) as error:
        validate_adguard_url("")
    assert error.value.code == "ADGUARD_NOT_CONFIGURED"

    for bad in ("adguard.lan", "ftp://adguard.lan", "https://"):
        with pytest.raises(AppError) as error:
            validate_adguard_url(bad)
        assert error.value.code == "ADGUARD_INVALID_URL"
