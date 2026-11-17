"""Модели запросов модуля hosts.

Пароли и ключи здесь намеренно отсутствуют: учётные данные хранятся
отдельно в secrets и не попадают в payload подтверждений.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)"
    r"(?:\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$"
)
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
FINGERPRINT_RE = re.compile(r"^SHA256:[A-Za-z0-9+/=]{8,128}$")

Kinds = Literal["ssh", "winrm", "routeros", "adguard", "http"]
AccessLevels = Literal["read_only", "confirm", "danger"]
AuthMethods = Literal["password", "key"]
WinRMSchemes = Literal["http", "https"]

MAX_COMMAND_LENGTH = 4000
MAX_PATTERN_LENGTH = 512
MAX_CREDENTIAL_LENGTH = 16384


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


def validate_command(value: str) -> str:
    """Команда должна быть одной строкой: переводы строк обходят шаблоны."""
    value = value.strip()
    if not value:
        raise ValueError("Команда не может быть пустой")
    if len(value) > MAX_COMMAND_LENGTH:
        raise ValueError(f"Команда длиннее {MAX_COMMAND_LENGTH} символов")
    if any(char in value for char in ("\x00", "\r", "\n")):
        raise ValueError("Команда должна быть одной строкой без NUL-символов")
    return value


def validate_pattern(value: str) -> str:
    """Проверяет регулярное выражение до сохранения в whitelist."""
    value = value.strip()
    if not value:
        raise ValueError("Шаблон не может быть пустым")
    if len(value) > MAX_PATTERN_LENGTH:
        raise ValueError(f"Шаблон длиннее {MAX_PATTERN_LENGTH} символов")
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(f"Некорректное регулярное выражение: {exc}") from exc
    return value


def normalize_fingerprint(value: str) -> str:
    value = value.strip()
    if not FINGERPRINT_RE.fullmatch(value):
        raise ValueError("Отпечаток должен иметь вид SHA256:<base64>")
    return value


def validate_credential(value: str) -> str:
    if not value or not value.strip():
        raise ValueError("Секрет не может быть пустым")
    if len(value) > MAX_CREDENTIAL_LENGTH:
        raise ValueError(f"Секрет длиннее {MAX_CREDENTIAL_LENGTH} символов")
    if "\x00" in value:
        raise ValueError("Секрет не должен содержать NUL-символы")
    return value


class HostCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    address: str = Field(min_length=1, max_length=255)
    kind: Kinds = "ssh"
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=128)
    access_level: AccessLevels = "read_only"
    verify_tls: bool = True
    winrm_scheme: WinRMSchemes = "https"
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
    winrm_scheme: WinRMSchemes | None = None
    enabled: bool | None = None
    tags: list[str] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> HostUpdate:
        """null допустим только для очищаемых port и username."""
        for name in self.model_fields_set:
            if name in ("port", "username"):
                continue
            if getattr(self, name) is None:
                raise ValueError(f"Поле {name} не может быть null")
        return self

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


class ExecutionRequest(BaseModel):
    """Команда, которую нужно выполнить на SSH/WinRM-хосте."""

    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1, max_length=MAX_COMMAND_LENGTH)
    timeout_seconds: int = Field(default=30, ge=1, le=300)

    @field_validator("command")
    @classmethod
    def _command(cls, value: str) -> str:
        return validate_command(value)


class CredentialRequest(BaseModel):
    """Учётные данные хоста.

    Значение принимается только этим запросом и сразу шифруется.
    В подтверждения, ответы API и аудит оно не попадает.
    """

    model_config = ConfigDict(extra="forbid")

    auth_method: AuthMethods = "password"
    value: str = Field(min_length=1, max_length=MAX_CREDENTIAL_LENGTH)

    @field_validator("value")
    @classmethod
    def _value(cls, value: str) -> str:
        return validate_credential(value)


class TrustRequest(BaseModel):
    """Закрепление отпечатка SSH-ключа хоста."""

    model_config = ConfigDict(extra="forbid")

    fingerprint: str = Field(min_length=1, max_length=256)

    @field_validator("fingerprint")
    @classmethod
    def _fingerprint(cls, value: str) -> str:
        return normalize_fingerprint(value)


class WhitelistCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(min_length=1, max_length=MAX_PATTERN_LENGTH)
    description: str = Field(default="", max_length=255)
    access_level: AccessLevels = "confirm"
    enabled: bool = True
    host_id: str | None = Field(default=None, max_length=36)

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, value: str) -> str:
        return validate_pattern(value)


class WhitelistUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str | None = Field(default=None, min_length=1, max_length=MAX_PATTERN_LENGTH)
    description: str | None = Field(default=None, max_length=255)
    access_level: AccessLevels | None = None
    enabled: bool | None = None
    host_id: str | None = Field(default=None, max_length=36)

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> WhitelistUpdate:
        """null допустим только для очистки привязки к хосту."""
        for name in self.model_fields_set:
            if name == "host_id":
                continue
            if getattr(self, name) is None:
                raise ValueError(f"Поле {name} не может быть null")
        return self

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, value: str | None) -> str | None:
        return validate_pattern(value) if value is not None else None


__all__ = [
    "AuthMethods",
    "CredentialRequest",
    "ExecutionRequest",
    "HostCreate",
    "HostUpdate",
    "TrustRequest",
    "WhitelistCreate",
    "WhitelistUpdate",
    "WinRMSchemes",
    "normalize_fingerprint",
    "normalize_tags",
    "update_values",
    "validate_address",
    "validate_command",
    "validate_credential",
    "validate_pattern",
]
