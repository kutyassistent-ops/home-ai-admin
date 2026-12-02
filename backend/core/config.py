"""Конфигурация приложения.

Все значения читаются из переменных окружения или .env.
Секреты в коде не храним: для локальной разработки есть безопасные
заглушки, но в production они должны быть переопределены.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    app_name: str = "Home AI Admin"
    app_version: str = "0.1.0"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"

    # Пути. В Docker переопределяются через env.
    # Встроенные модули поставляются вместе с приложением и лежат в git.
    modules_dir: Path = BACKEND_DIR / "modules"
    # Установленные через UI модули: отдельный каталог в data/, который
    # переживает обновление приложения и не попадает в git.
    installed_modules_dir: Path = PROJECT_DIR / "data" / "modules"
    knowledge_dir: Path = PROJECT_DIR / "project"

    # БД. Путь абсолютный, чтобы запуск из backend/ и из корня проекта
    # использовал один и тот же файл. В Docker переопределяется через env.
    database_url: str = f"sqlite+aiosqlite:///{(PROJECT_DIR / 'data' / 'app.db').as_posix()}"

    # Сессии и CSRF
    secret_key: str = "dev-only-change-me"
    secrets_encryption_key: str = ""
    setup_token: str = ""
    session_cookie_name: str = "sid"
    session_cookie_secure: bool = False
    session_ttl_hours: int = 24 * 7
    session_idle_hours: int = 12

    # Подтверждения
    confirmation_ttl_seconds: int = 300
    allow_self_approval: bool = True

    # Внешние сервисы
    ollama_base_url: str = "http://127.0.0.1:11434"
    mcp_filesystem_url: str = ""
    mcp_adguard_url: str = ""

    # Сеть
    trusted_proxy: bool = False
    cors_origins: list[str] = []

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # Пустой CORS_ORIGINS= в .env не является JSON. Отключаем
        # автоматическое JSON-декодирование сложных полей и разбираем
        # список сами в _split_origins.
        enable_decoding=False,
    )

    @field_validator(
        "modules_dir", "installed_modules_dir", "knowledge_dir", mode="before"
    )
    @classmethod
    def _expand_path(cls, value: str | Path) -> Path:
        return Path(value).expanduser().resolve()

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _production_requires_secrets(self) -> Settings:
        if self.app_env.lower() not in ("production", "prod"):
            return self
        if self.secret_key == "dev-only-change-me" or len(self.secret_key) < 32:
            raise ValueError(
                "В production задайте SECRET_KEY длиной не менее 32 символов"
            )
        if not self.secrets_encryption_key.strip():
            raise ValueError(
                "В production задайте SECRETS_ENCRYPTION_KEY "
                "(Fernet key, URL-safe base64)"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
