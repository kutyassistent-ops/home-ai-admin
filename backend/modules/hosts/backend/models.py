"""Модели запросов модуля hosts.

Пароли и ключи здесь намеренно отсутствуют: учётные данные хранятся
отдельно в secrets и не попадают в payload подтверждений.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)"
    r"(?:\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$"
)
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")

Kinds = Literal["ssh", "winrm", "routeros", "adguard", "http"]
AccessLevels = Literal["read_only", "confirm", "danger"]


def validate_address(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 255:
        raise ValueError("Адрес должен быть непустой строкой до 255 символов")
    if "://" in value or "/" in value or any(char.isspace() for char in value):
        raise ValueError("Укажите только IP-адрес или имя хоста, без схемы и пути")
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        pass
    if not HOSTNAME_RE.fullmatch(value):
        raise ValueError("Некорректный IP-адрес или имя хоста")
    return value


def normalize_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Имя не может быть пустым")
    return value


def normalize_username(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def normalize_tags(value: list[str]) -> list[str]:
    normalized: list[str] = []
    for tag in value:
        tag = tag.strip().lower()
        if not TAG_RE.fullmatch(tag):
            raise ValueError(f"Недопустимый тег: {tag!r}")
        if tag not in normalized:
            normalized.append(tag)
    return normalized


class HostCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    address: str = Field(min_length=1, max_length=255)
    kind: Kinds = "ssh"
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=128)
    access_level: AccessLevels = "read_only"
    verify_tls: bool = True
    enabled: bool = True
    tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return normalize_name(value)

    @field_validator("address")
    @classmethod
    def _address(cls, value: str) -> str:
        return validate_address(value)

    @field_validator("username")
    @classmethod
    def _username(cls, value: str | None) -> str | None:
        return normalize_username(value)

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class HostUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    address: str | None = Field(default=None, min_length=1, max_length=255)
    kind: Kinds | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=128)
    access_level: AccessLevels | None = None
    verify_tls: bool | None = None
    enabled: bool | None = None
    tags: list[str] | None = Field(default=None, max_length=20)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        return normalize_name(value) if value is not None else None

    @field_validator("address")
    @classmethod
    def _validate_address(cls, value: str | None) -> str | None:
        return validate_address(value) if value is not None else None

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str | None) -> str | None:
        return normalize_username(value)

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str] | None) -> list[str] | None:
        return normalize_tags(value) if value is not None else None


def update_values(body: HostUpdate) -> dict[str, Any]:
    """Только явно переданные поля: PATCH не должен затирать данные."""
    return body.model_dump(exclude_unset=True, exclude_none=False)


__all__ = [
    "HostCreate",
    "HostUpdate",
    "normalize_tags",
    "update_values",
    "validate_address",
]
