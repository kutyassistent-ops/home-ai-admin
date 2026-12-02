"""Pydantic-схемы запросов API.

Схемы закрыты для лишних полей: опечатка в имени поля должна давать
422, а не молча игнорироваться.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RoleName = Literal["admin", "operator", "viewer"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetupRequest(StrictModel):
    setup_token: str = Field(min_length=1, max_length=256)
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    display_name: str | None = Field(default=None, max_length=128)


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(StrictModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class ConfirmationCreateRequest(StrictModel):
    module_id: str
    action: str
    payload: dict[str, Any] = Field(default_factory=dict)
    title: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    ttl_seconds: int | None = Field(default=None, ge=30, le=3600)


class DecisionRequest(StrictModel):
    comment: str | None = Field(default=None, max_length=4000)


class ModuleSettingsRequest(StrictModel):
    values: dict[str, Any]


class ModuleScaffoldRequest(StrictModel):
    """Создание нового модуля из встроенного шаблона."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,31}$")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=4000)
    author: str = Field(default="", max_length=128)
    icon: str = Field(default="box", max_length=64)


class SettingUpdateRequest(StrictModel):
    value: Any = None


class UserCreateRequest(StrictModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    display_name: str | None = Field(default=None, max_length=128)
    role: RoleName = "viewer"
    must_change_password: bool = True


class UserUpdateRequest(StrictModel):
    display_name: str | None = Field(default=None, max_length=128)
    role: RoleName | None = None
    is_active: bool | None = None


class PasswordResetRequest(StrictModel):
    new_password: str = Field(min_length=1, max_length=256)
    must_change_password: bool = True


__all__ = [
    "ChangePasswordRequest",
    "ConfirmationCreateRequest",
    "DecisionRequest",
    "LoginRequest",
    "ModuleScaffoldRequest",
    "ModuleSettingsRequest",
    "PasswordResetRequest",
    "SettingUpdateRequest",
    "SetupRequest",
    "UserCreateRequest",
    "UserUpdateRequest",
]
