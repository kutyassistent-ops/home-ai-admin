"""Подключение к SQLite и инициализация схемы.

Для MVP используем create_all. Когда схема начнёт меняться, заменим
это на Alembic, не меняя интерфейс SessionLocal/get_session.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event, inspect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from .config import settings
from .models import Base, Module, RolePermission

logger = logging.getLogger(__name__)

engine = create_async_engine(
    settings.database_url,
    echo=False,
    future=True,
    poolclass=NullPool,
)

SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


if engine.url.get_backend_name() == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


AUDIT_TRIGGERS = (
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
    BEFORE UPDATE ON audit_log
    BEGIN
      SELECT RAISE(ABORT, 'audit_log is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
    BEFORE DELETE ON audit_log
    BEGIN
      SELECT RAISE(ABORT, 'audit_log is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_confirmation_immutable
    BEFORE UPDATE OF module_id, action, payload_json, payload_hash ON confirmations
    BEGIN
      SELECT RAISE(ABORT, 'confirmation payload is immutable');
    END
    """,
)

DEFAULT_ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "admin": ("*",),
    "operator": (
        "chat.use",
        "chat.read",
        "chat.clear",
        "chat.delete",
        "rag.read",
        "rag.write",
        "hosts.read",
        "hosts.execute",
        "uptime.read",
        "uptime.check",
        "mikrotik.read",
        "adguard.read",
        "confirmations.request",
        "confirmations.read",
    ),
    "viewer": (
        "chat.use",
        "chat.read",
        "rag.read",
        "hosts.read",
        "uptime.read",
        "mikrotik.read",
        "adguard.read",
    ),
}


def _ensure_sqlite_parent_dir() -> None:
    if engine.url.get_backend_name() != "sqlite":
        return
    database = make_url(settings.database_url).database
    if not database or database == ":memory:":
        return
    path = Path(database)
    if not path.is_absolute():
        path = Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)


async def init_db() -> None:
    """Создаёт таблицы, триггеры и базовые записи."""
    _ensure_sqlite_parent_dir()
    async with engine.begin() as conn:
        notification_reads_existed = await conn.run_sync(
            lambda sync_conn: inspect(sync_conn).has_table("notification_reads")
        )
        await conn.run_sync(Base.metadata.create_all)
        if not notification_reads_existed:
            # Переносим прежнюю общую отметку прочтения в личные состояния
            # уже существующих пользователей. Новые события сразу пишутся
            # только в notification_reads.
            await conn.exec_driver_sql(
                """
                INSERT INTO notification_reads
                    (notification_id, user_id, read_at, dismissed_at)
                SELECT n.id, u.id, n.read_at, NULL
                FROM notifications AS n
                CROSS JOIN users AS u
                WHERE n.read_at IS NOT NULL
                """
            )
        for statement in AUDIT_TRIGGERS:
            await conn.exec_driver_sql(statement)

    async with SessionLocal() as session:
        core = await session.get(Module, "core")
        if core is None:
            session.add(
                Module(
                    id="core",
                    name="Core",
                    version=settings.app_version,
                    description="Ядро приложения: модули, подтверждения, аудит.",
                    author="system",
                    icon="cpu",
                    is_core=True,
                    enabled=True,
                    state="active",
                    manifest_json={
                        "id": "core",
                        "name": "Core",
                        "version": settings.app_version,
                        "is_core": True,
                    },
                    settings_json={},
                )
            )

        for role, permissions in DEFAULT_ROLE_PERMISSIONS.items():
            for permission in permissions:
                existing = await session.get(RolePermission, (role, permission))
                if existing is None:
                    session.add(RolePermission(role=role, permission=permission))

        await session.commit()

    logger.info("База данных инициализирована")


async def close_db() -> None:
    await engine.dispose()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
