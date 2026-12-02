"""Модели базы данных.

Схема рассчитана на SQLite (MVP), но использует переносимые типы
SQLAlchemy. Все временные метки хранятся в UTC.

Важно:
- audit_log защищён триггерами от UPDATE/DELETE (см. core/db.py);
- payload подтверждения неизменяем после создания;
- секреты не хранятся в module_settings: только ссылка на secrets.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Единая конвенция имён упростит будущий переход на Alembic.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    """Текущее время в UTC.

    SQLite не хранит timezone, поэтому все значения приводятся к UTC
    на уровне приложения.
    """
    return datetime.now(UTC)


def new_id() -> str:
    """UUID в строковом виде — используется как первичный ключ."""
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    def to_dict(self) -> dict[str, Any]:
        """Простое представление для API (без ленивых связей)."""
        result: dict[str, Any] = {}
        for column in self.__table__.columns:
            value = getattr(self, column.name)
            if isinstance(value, datetime):
                value = value.isoformat()
            result[column.name] = value
        return result


# ---------------------------------------------------------------------------
# Пользователи и сессии
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'operator', 'viewer')",
            name="role_valid",
        ),
        # Имена пользователей нормализуются к нижнему регистру в сервисе.
        Index("ix_users_username", "username", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    sessions: Mapped[list[SessionModel]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    chats: Mapped[list[Chat]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class SessionModel(Base):
    """Серверная сессия.

    В cookie попадает случайный токен, в БД — только его SHA-256.
    Утечка базы не позволяет восстановить действующие токены.
    """

    __tablename__ = "sessions"
    __table_args__ = (
        Index("ix_sessions_token_hash", "token_hash", unique=True),
        Index("ix_sessions_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    csrf_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class RolePermission(Base):
    """Разрешения роли.

    permission == "*" означает полный доступ.
    Проверка выполняется в core/security.py.
    """

    __tablename__ = "role_permissions"

    role: Mapped[str] = mapped_column(String(32), primary_key=True)
    permission: Mapped[str] = mapped_column(String(128), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


# ---------------------------------------------------------------------------
# Модули
# ---------------------------------------------------------------------------


class Module(Base):
    """Установленный модуль.

    enabled — источник истины для горячего включения/выключения.
    state отражает результат последней загрузки кода.
    """

    __tablename__ = "modules"
    __table_args__ = (
        CheckConstraint(
            "state IN ('discovered', 'active', 'disabled', 'error')",
            name="state_valid",
        ),
        Index("ix_modules_enabled_sort", "enabled", "sort_order"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    icon: Mapped[str] = mapped_column(String(64), nullable=False, default="box")
    is_core: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="discovered"
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    manifest_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    # Устаревшее поле для совместимости; новые настройки — в module_settings.
    settings_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    installed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    settings: Mapped[list[ModuleSetting]] = relationship(
        back_populates="module", cascade="all, delete-orphan"
    )
    migrations: Mapped[list[ModuleMigration]] = relationship(
        back_populates="module", cascade="all, delete-orphan"
    )


class ModuleSetting(Base):
    """Настройка модуля.

    Хранится либо обычное JSON-значение, либо ссылка на зашифрованный
    секрет. Параметр secret_id не возвращается клиенту в открытом виде.
    """

    __tablename__ = "module_settings"
    __table_args__ = (
        UniqueConstraint("module_id", "key", name="uq_module_settings_module_key"),
        CheckConstraint(
            "value_json IS NOT NULL OR secret_id IS NOT NULL",
            name="value_or_secret",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    module_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("modules.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    value_json: Mapped[Any | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    secret_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("secrets.id", ondelete="RESTRICT"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    updated_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    module: Mapped[Module] = relationship(back_populates="settings")
    secret: Mapped[Secret | None] = relationship(foreign_keys=[secret_id])


class ModuleMigration(Base):
    """Применённая миграция модуля (идемпотентность при рестарте)."""

    __tablename__ = "module_migrations"

    module_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("modules.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    module: Mapped[Module] = relationship(back_populates="migrations")


class Secret(Base):
    """Зашифрованный секрет (Fernet).

    Расшифровывается только в момент использования модулем.
    """

    __tablename__ = "secrets"
    __table_args__ = (
        UniqueConstraint("module_id", "name", name="uq_secrets_module_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    module_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("modules.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


# ---------------------------------------------------------------------------
# Хосты и whitelist команд
# ---------------------------------------------------------------------------


class Host(Base):
    """Управляемый хост (RouterOS, SSH, WinRM, AdGuard и т.п.)."""

    __tablename__ = "hosts"
    __table_args__ = (
        CheckConstraint(
            "access_level IN ('read_only', 'confirm', 'danger')",
            name="access_level_valid",
        ),
        Index("ix_hosts_enabled", "enabled"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    address: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="ssh")
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    secret_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("secrets.id", ondelete="RESTRICT"), nullable=True
    )
    access_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="read_only"
    )
    verify_tls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    options_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CommandWhitelist(Base):
    """Разрешённые команды/шаблоны.

    pattern — регулярное выражение, проверяемое до выполнения.
    host_id = NULL означает «любой хост».
    module_id = NULL означает «любой модуль».
    """

    __tablename__ = "command_whitelist"
    __table_args__ = (
        CheckConstraint(
            "access_level IN ('read_only', 'confirm', 'danger')",
            name="access_level_valid",
        ),
        Index("ix_command_whitelist_lookup", "module_id", "host_id", "enabled"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    module_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("modules.id", ondelete="CASCADE"), nullable=True
    )
    host_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hosts.id", ondelete="CASCADE"), nullable=True
    )
    pattern: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    access_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="confirm"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


# ---------------------------------------------------------------------------
# Чат
# ---------------------------------------------------------------------------


class Chat(Base):
    __tablename__ = "chats"
    __table_args__ = (Index("ix_chats_user_updated", "user_id", "updated_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Новый чат")
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    user: Mapped[User] = relationship(back_populates="chats")
    messages: Mapped[list[Message]] = relationship(
        back_populates="chat", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('system', 'user', 'assistant', 'tool')",
            name="role_valid",
        ),
        Index("ix_messages_chat_created", "chat_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    chat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_calls_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON, nullable=True
    )
    tool_call_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    module_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    chat: Mapped[Chat] = relationship(back_populates="messages")


# ---------------------------------------------------------------------------
# Подтверждения
# ---------------------------------------------------------------------------


class Confirmation(Base):
    """Запрос на опасное действие.

    Жизненный цикл:
    pending → approved/rejected → executing → executed/failed
    Возможны также expired и cancelled.
    Поля module_id/action/payload_json/payload_hash неизменяемы (триггер).
    """

    __tablename__ = "confirmations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'executing', "
            "'executed', 'failed', 'expired', 'cancelled')",
            name="status_valid",
        ),
        Index("ix_confirmations_status_expires", "status", "expires_at"),
        Index("ix_confirmations_module_created", "module_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    module_id: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    access_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="confirm"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending"
    )
    requested_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ---------------------------------------------------------------------------
# Глобальные настройки и аудит
# ---------------------------------------------------------------------------


class Setting(Base):
    """Глобальные настройки приложения (key/value)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    updated_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class Notification(Base):
    """Локальное уведомление для панели.

    Хранится в SQLite, чтобы события не терялись при перезапуске.
    Индивидуальные отметки пользователей хранятся в NotificationRead.
    """

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "level IN ('info', 'success', 'warning', 'error')",
            name="level_valid",
        ),
        Index("ix_notifications_created", "created_at"),
        Index("ix_notifications_read", "read_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    module_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Legacy-поле сохраняется для миграции старого общего read-state.
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class NotificationRead(Base):
    """Личное состояние уведомления для одного пользователя."""

    __tablename__ = "notification_reads"
    __table_args__ = (
        Index("ix_notification_reads_user_read", "user_id", "read_at"),
        Index("ix_notification_reads_user_dismissed", "user_id", "dismissed_at"),
    )

    notification_id: Mapped[int] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dismissed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuditLog(Base):
    """Неизменяемый журнал действий.

    Таблица append-only: триггеры запрещают UPDATE и DELETE.
    module_id и username храним как снимки, чтобы запись оставалась
    читаемой после удаления модуля или пользователя.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(
            "result IN ('success', 'denied', 'error')",
            name="result_valid",
        ),
        Index("ix_audit_created_at", "created_at"),
        Index("ix_audit_module_action", "module_id", "action"),
        Index("ix_audit_user_created", "user_id", "created_at"),
        Index("ix_audit_correlation", "correlation_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    correlation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    module_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    access_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confirmation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)


__all__ = [
    "AuditLog",
    "Base",
    "Chat",
    "CommandWhitelist",
    "Confirmation",
    "Host",
    "Message",
    "Module",
    "ModuleMigration",
    "ModuleSetting",
    "Notification",
    "RolePermission",
    "Secret",
    "SessionModel",
    "Setting",
    "User",
    "new_id",
    "utcnow",
]
