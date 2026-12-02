"""Схемы целей мониторинга и строгая проверка адресов.

Адреса проверяются до сохранения и повторно перед сетевым запросом:
цель не должна превращаться в аргумент командной строки, URL с
учётными данными или запрос к metadata-сервису облака.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Kinds = Literal["http", "tcp", "ping"]
Methods = Literal["GET", "HEAD"]

HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)"
    r"(?:\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$"
)
STATUS_RE = re.compile(r"^([1-5]\d{2})(?:-([1-5]\d{2}))?$")

# Link-local metadata-адреса облачных провайдеров. Локальные сервисы
# обычно живут на частных адресах, поэтому эти цели блокируем.
BLOCKED_HOSTS = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.azure.internal",
        "100.100.100.200",
        "fd00:ec2::254",
    }
)


def validate_host(value: str) -> str:
    """Проверяет IP-адрес или DNS-имя без схемы, пути и пробелов."""
    value = value.strip()
    if not value or len(value) > 253:
        raise ValueError("Адрес должен быть непустым и не длиннее 253 символов")
    if any(char.isspace() for char in value) or "/" in value or "://" in value:
        raise ValueError("Укажите только IP-адрес или DNS-имя без схемы и пути")
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        pass
    if not HOSTNAME_RE.fullmatch(value):
        raise ValueError("Некорректный IP-адрес или DNS-имя")
    return value


def validate_http_url(value: str) -> str:
    """Проверяет URL HTTP-проверки и отсекает опасные варианты."""
    value = value.strip()
    if not value or len(value) > 2048:
        raise ValueError("URL должен быть непустым и не длиннее 2048 символов")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Некорректный URL") from exc

    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL должен начинаться с http:// или https://")
    if not parsed.hostname:
        raise ValueError("В URL не указан хост")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Учётные данные в URL не допускаются")
    if parsed.fragment:
        raise ValueError("Fragment в URL не допускается")
    if port == 0:
        raise ValueError("Некорректный порт в URL")
    if parsed.hostname.rstrip(".").lower() in BLOCKED_HOSTS:
        raise ValueError("Этот адрес зарезервирован облачным metadata-сервисом")
    return value


def parse_expected_status(value: str) -> tuple[int, int]:
    """Разбирает «200-399» или одиночный код «204»."""
    value = value.strip()
    match = STATUS_RE.fullmatch(value)
    if match is None:
        raise ValueError("Ожидаемый статус: диапазон 200-399 или один код, например 204")
    low = int(match.group(1))
    high = int(match.group(2) or low)
    if low > high:
        raise ValueError("Начало диапазона статусов больше конца")
    return low, high


def normalize_expected_status(value: str) -> str:
    low, high = parse_expected_status(value)
    return str(low) if low == high else f"{low}-{high}"


class TargetCreate(BaseModel):
    """Новая цель мониторинга."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    kind: Kinds
    target: str = Field(min_length=1, max_length=2048)
    port: int | None = Field(default=None, ge=1, le=65535)
    method: Methods = "GET"
    expected_status: str = "200-399"
    interval_seconds: int = Field(default=60, ge=15, le=86400)
    timeout_seconds: int = Field(default=10, ge=1, le=60)
    verify_tls: bool = True
    tls_warning_days: int = Field(default=30, ge=0, le=365)
    latency_warning_ms: int | None = Field(default=None, ge=1, le=60000)
    maintenance_start_at: datetime | None = None
    maintenance_end_at: datetime | None = None
    notification_cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    enabled: bool = True

    @field_validator("maintenance_start_at", "maintenance_end_at")
    @classmethod
    def _maintenance_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Время обслуживания должно содержать часовой пояс")
        return value.astimezone(UTC)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Название не может быть пустым")
        return value

    @field_validator("target")
    @classmethod
    def _target(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Цель не может быть пустой")
        return value

    @field_validator("expected_status")
    @classmethod
    def _expected_status(cls, value: str) -> str:
        return normalize_expected_status(value)

    @model_validator(mode="after")
    def _kind_rules(self) -> TargetCreate:
        _validate_maintenance_window(
            self.maintenance_start_at, self.maintenance_end_at
        )
        if self.timeout_seconds >= self.interval_seconds:
            raise ValueError("Таймаут должен быть меньше интервала проверки")
        if self.kind == "http":
            if self.port is not None:
                raise ValueError("Для HTTP-проверки порт указывается в URL")
            self.target = validate_http_url(self.target)
        elif self.kind == "tcp":
            if self.port is None:
                raise ValueError("Для TCP-проверки обязателен порт")
            self.target = validate_host(self.target)
            self.method = "GET"
            self.expected_status = "200-399"
        else:
            if self.port is not None:
                raise ValueError("Для ICMP-проверки порт не указывается")
            self.target = validate_host(self.target)
            self.method = "GET"
            self.expected_status = "200-399"
        return self


class TargetUpdate(BaseModel):
    """Частичное изменение цели; итоговые значения проверяет TargetCreate."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    kind: Kinds | None = None
    target: str | None = Field(default=None, min_length=1, max_length=2048)
    port: int | None = Field(default=None, ge=1, le=65535)
    method: Methods | None = None
    expected_status: str | None = None
    interval_seconds: int | None = Field(default=None, ge=15, le=86400)
    timeout_seconds: int | None = Field(default=None, ge=1, le=60)
    verify_tls: bool | None = None
    tls_warning_days: int | None = Field(default=None, ge=0, le=365)
    latency_warning_ms: int | None = Field(default=None, ge=1, le=60000)
    maintenance_start_at: datetime | None = None
    maintenance_end_at: datetime | None = None
    notification_cooldown_seconds: int | None = Field(
        default=None, ge=0, le=86400
    )
    enabled: bool | None = None

    @field_validator("maintenance_start_at", "maintenance_end_at")
    @classmethod
    def _maintenance_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Время обслуживания должно содержать часовой пояс")
        return value.astimezone(UTC)

    @field_validator("name", "target")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Значение не может быть пустым")
        return value

    @field_validator("expected_status")
    @classmethod
    def _expected_status(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_expected_status(value)

    @model_validator(mode="after")
    def _reject_nulls(self) -> TargetUpdate:
        # Явный null допустим только для nullable-настроек и порта.
        nullable = {
            "port",
            "latency_warning_ms",
            "maintenance_start_at",
            "maintenance_end_at",
        }
        for field in self.model_fields_set - nullable:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть null")
        return self


def _validate_maintenance_window(
    start: datetime | None, end: datetime | None
) -> None:
    if (start is None) != (end is None):
        raise ValueError("Для окна обслуживания укажите и начало, и окончание")
    if start is not None and end is not None and start >= end:
        raise ValueError("Окончание обслуживания должно быть позже начала")


__all__ = [
    "BLOCKED_HOSTS",
    "Kinds",
    "Methods",
    "TargetCreate",
    "TargetUpdate",
    "normalize_expected_status",
    "parse_expected_status",
    "validate_host",
    "validate_http_url",
]
