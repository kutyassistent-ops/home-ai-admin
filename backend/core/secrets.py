"""Шифрование секретов.

Секреты модулей и хостов не хранятся в открытом виде. Используется
Fernet (AES-128-CBC + HMAC-SHA256). Ключ берётся из
SECRETS_ENCRYPTION_KEY; в development допускается детерминированный
вывод из SECRET_KEY, но в production это запрещено.
"""

from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .errors import AppError
from .models import Secret, utcnow

logger = logging.getLogger(__name__)


class SecretsError(AppError):
    def __init__(self, message: str = "Ошибка шифрования секрета") -> None:
        super().__init__("SECRETS_ERROR", message, 500)


def _build_fernet() -> Fernet:
    configured = settings.secrets_encryption_key.strip()
    if configured:
        try:
            return Fernet(configured.encode("ascii"))
        except (ValueError, TypeError) as exc:
            raise RuntimeError(
                "SECRETS_ENCRYPTION_KEY должен быть URL-safe base64 ключом Fernet"
            ) from exc

    if settings.app_env.lower() in ("production", "prod"):
        raise RuntimeError(
            "В production необходимо задать SECRETS_ENCRYPTION_KEY. "
            "Сгенерировать: python -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\""
        )

    logger.warning(
        "SECRETS_ENCRYPTION_KEY не задан: используется dev-ключ из SECRET_KEY. "
        "Смена SECRET_KEY сделает секреты нечитаемыми."
    )
    digest = hashlib.sha256(
        f"home-ai-admin:secrets:{settings.secret_key}".encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


_fernet: Fernet | None = None


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = _build_fernet()
    return _fernet


def encrypt(value: str) -> bytes:
    if not isinstance(value, str):
        raise SecretsError("Секрет должен быть строкой")
    return _get_fernet().encrypt(value.encode("utf-8"))


def decrypt(ciphertext: bytes) -> str:
    try:
        return _get_fernet().decrypt(ciphertext).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise SecretsError("Не удалось расшифровать секрет") from exc


async def set_secret(
    session: AsyncSession,
    *,
    module_id: str | None,
    name: str,
    value: str,
    created_by: str | None = None,
) -> Secret:
    """Создаёт или обновляет секрет по (module_id, name)."""
    secret = (
        await session.execute(
            select(Secret).where(
                Secret.module_id == module_id,
                Secret.name == name,
            )
        )
    ).scalar_one_or_none()

    ciphertext = encrypt(value)
    if secret is None:
        secret = Secret(
            module_id=module_id,
            name=name,
            ciphertext=ciphertext,
            created_by=created_by,
        )
        session.add(secret)
        await session.flush()
    else:
        secret.ciphertext = ciphertext
        secret.updated_at = utcnow()
    return secret


async def get_secret(session: AsyncSession, secret_id: str) -> Secret | None:
    return await session.get(Secret, secret_id)


async def get_secret_value(session: AsyncSession, secret_id: str) -> str | None:
    secret = await session.get(Secret, secret_id)
    if secret is None:
        return None
    return decrypt(secret.ciphertext)


async def delete_secret(session: AsyncSession, secret_id: str) -> None:
    secret = await session.get(Secret, secret_id)
    if secret is not None:
        await session.delete(secret)


__all__ = [
    "SecretsError",
    "decrypt",
    "delete_secret",
    "encrypt",
    "get_secret",
    "get_secret_value",
    "set_secret",
]
