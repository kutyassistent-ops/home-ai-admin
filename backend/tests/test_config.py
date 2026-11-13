"""Тесты конфигурации и production-ограничений."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.core.config import Settings


def test_development_allows_defaults() -> None:
    config = Settings(_env_file=None, app_env="development")
    assert config.secret_key == "dev-only-change-me"


def test_production_rejects_default_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="dev-only-change-me",
            secrets_encryption_key="x",
        )


def test_production_rejects_short_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="too-short",
            secrets_encryption_key="x",
        )


def test_production_requires_encryption_key() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="x" * 48,
            secrets_encryption_key="",
        )


def test_cors_origins_parsing() -> None:
    config = Settings(
        _env_file=None,
        cors_origins="http://a.local, http://b.local",
    )
    assert config.cors_origins == ["http://a.local", "http://b.local"]
