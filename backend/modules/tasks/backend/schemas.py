"""Схемы папок и задач канбан-доски.

Все даты приходят с часовым поясом и приводятся к UTC. Срок не может
быть раньше запланированного времени выполнения: иначе просроченная
задача выглядела бы нормальной ещё до начала работы.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TaskStatus = Literal["planned", "in_progress", "testing", "done"]
TaskPriority = Literal["low", "normal", "high"]
FolderColor = Literal["sky", "emerald", "violet", "amber", "rose", "slate"]

TASK_STATUSES: tuple[str, ...] = ("planned", "in_progress", "testing", "done")
TASK_PRIORITIES: tuple[str, ...] = ("low", "normal", "high")
FOLDER_COLORS: tuple[str, ...] = (
    "sky",
    "emerald",
    "violet",
    "amber",
    "rose",
    "slate",
)

MAX_TITLE = 200
MAX_FOLDER_NAME = 80
MAX_DESCRIPTION = 5000
MAX_FOLDER_DESCRIPTION = 1000


def _strip_required(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Значение не может быть пустым")
    return value


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip()


def _to_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Дата и время должны содержать часовой пояс")
    return value.astimezone(UTC)


def _check_time_order(
    scheduled_at: datetime | None, due_at: datetime | None
) -> None:
    if scheduled_at is not None and due_at is not None and due_at < scheduled_at:
        raise ValueError("Срок не может быть раньше даты выполнения")


class FolderCreate(BaseModel):
    """Новая папка с отдельной канбан-доской."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_FOLDER_NAME)
    description: str = Field(default="", max_length=MAX_FOLDER_DESCRIPTION)
    color: FolderColor = "sky"

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return value.strip()


class FolderUpdate(BaseModel):
    """Частичное изменение папки."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_FOLDER_NAME)
    description: str | None = Field(
        default=None, max_length=MAX_FOLDER_DESCRIPTION
    )
    color: FolderColor | None = None
    position: int | None = Field(default=None, ge=0, le=100000)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_required(value)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @model_validator(mode="after")
    def _reject_nulls(self) -> FolderUpdate:
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть null")
        return self


class TaskCreate(BaseModel):
    """Новая задача."""

    model_config = ConfigDict(extra="forbid")

    folder_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    description: str = Field(default="", max_length=MAX_DESCRIPTION)
    status: TaskStatus = "planned"
    priority: TaskPriority = "normal"
    scheduled_at: datetime | None = None
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return value.strip()

    @field_validator("scheduled_at", "due_at")
    @classmethod
    def _dates(cls, value: datetime | None) -> datetime | None:
        return _to_utc(value)

    @model_validator(mode="after")
    def _time_order(self) -> TaskCreate:
        _check_time_order(self.scheduled_at, self.due_at)
        return self


class TaskUpdate(BaseModel):
    """Частичное изменение задачи; итоговые значения проверяет TaskCreate."""

    model_config = ConfigDict(extra="forbid")

    folder_id: str | None = Field(default=None, min_length=1, max_length=64)
    title: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    scheduled_at: datetime | None = None
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_required(value)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("scheduled_at", "due_at")
    @classmethod
    def _dates(cls, value: datetime | None) -> datetime | None:
        return _to_utc(value)

    @model_validator(mode="after")
    def _reject_nulls(self) -> TaskUpdate:
        # Явный null допустим только для дат: его снимают в форме.
        nullable = {"scheduled_at", "due_at"}
        for field in self.model_fields_set - nullable:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть null")
        return self


class TaskMove(BaseModel):
    """Перенос задачи в колонку на конкретную позицию."""

    model_config = ConfigDict(extra="forbid")

    status: TaskStatus
    position: int = Field(default=0, ge=0, le=100000)


__all__ = [
    "FOLDER_COLORS",
    "MAX_DESCRIPTION",
    "MAX_FOLDER_DESCRIPTION",
    "MAX_FOLDER_NAME",
    "MAX_TITLE",
    "TASK_PRIORITIES",
    "TASK_STATUSES",
    "FolderColor",
    "FolderCreate",
    "FolderUpdate",
    "TaskCreate",
    "TaskMove",
    "TaskPriority",
    "TaskStatus",
    "TaskUpdate",
]
