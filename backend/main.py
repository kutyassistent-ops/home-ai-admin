"""Точка входа FastAPI.

Один Uvicorn worker: SQLite + WAL, фоновые задачи в том же loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets as pysecrets
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api.routers import audit as audit_router
from .api.routers import auth as auth_router
from .api.routers import backups as backups_router
from .api.routers import confirmations as confirmations_router
from .api.routers import health as health_router
from .api.routers import module_assets as module_assets_router
from .api.routers import modules as modules_router
from .api.routers import notifications as notifications_router
from .api.routers import sessions as sessions_router
from .api.routers import settings as settings_router
from .api.routers import users as users_router
from .core import audit, module_installer
from .core.backups import apply_pending_restore, consume_restore_result
from .core.config import settings
from .core.confirmations import expiry_sweeper
from .core.db import SessionLocal, close_db, init_db
from .core.diagnostics import install_diagnostic_log_handler
from .core.errors import AppError
from .core.models import utcnow
from .core.module_actions import register_core_actions
from .core.module_loader import module_loader
from .core.module_registry import registry
from .core.security import count_users

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)
install_diagnostic_log_handler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Восстановление выполняется до открытия БД: файл можно безопасно
    # заменить, а страховочная копия создаётся автоматически.
    restore_result = await asyncio.to_thread(apply_pending_restore)
    await init_db()
    restore_result = await asyncio.to_thread(consume_restore_result) or restore_result

    async with SessionLocal() as session:
        if restore_result:
            status = restore_result.get("status")
            await audit.record(
                session,
                module_id="core",
                action="backup.restore",
                result="success" if status == "applied" else "error",
                username=restore_result.get("username"),
                target=restore_result.get("backup"),
                access_level="danger",
                details={
                    "status": status,
                    "backup": restore_result.get("backup"),
                    "safety_backup": restore_result.get("safety_backup"),
                    "requested_at": restore_result.get("requested_at"),
                    "error": restore_result.get("error"),
                },
                error=restore_result.get("error"),
            )
            await session.commit()
            logger.warning(
                "Результат восстановления базы: %s (%s)",
                status,
                restore_result.get("backup"),
            )
        users = await count_users(session)

    setup_token = ""
    if users == 0:
        if settings.setup_token:
            setup_token = settings.setup_token
            logger.warning("Первичная настройка: используется SETUP_TOKEN из окружения")
        else:
            setup_token = pysecrets.token_urlsafe(24)
            logger.warning("=" * 72)
            logger.warning("ПЕРВИЧНАЯ НАСТРОЙКА")
            logger.warning("Откройте /setup и введите токен:")
            logger.warning("    %s", setup_token)
            logger.warning("Токен действует до создания первого пользователя.")
            logger.warning("=" * 72)
    app.state.setup_token = setup_token

    register_core_actions()
    await asyncio.to_thread(module_installer.cleanup_staging)
    pending_restart = module_installer.pending_restart()
    await module_loader.load_all()
    if pending_restart:
        module_id = pending_restart.get("module_id")
        loaded = registry.get(module_id) if isinstance(module_id, str) else None
        if loaded is None or loaded.state == "error":
            logger.warning(
                "После перезапуска модуль %s не загрузился", module_id
            )
        module_installer.clear_pending_restart()
    module_loader.mount(app)
    await module_loader.start_services()

    sweeper = asyncio.create_task(expiry_sweeper(), name="confirmation-expiry")
    logger.info("Приложение запущено: %s v%s", settings.app_name, settings.app_version)
    try:
        yield
    finally:
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await module_loader.stop_services()
        await close_db()
        logger.info("Приложение остановлено")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/api/docs" if settings.debug else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.debug else None,
    )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-ID"],
            expose_headers=["X-Correlation-ID"],
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        correlation_id = uuid.uuid4().hex[:16]
        request.state.correlation_id = correlation_id
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )
        # Модульные бандлы загружаются с этого же origin.
        script_src = "'self'" + (" 'unsafe-eval'" if settings.debug else "")
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src {script_src}; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(auth_router.router)
    app.include_router(health_router.router)
    app.include_router(module_assets_router.router)
    app.include_router(modules_router.router)
    app.include_router(confirmations_router.router)
    app.include_router(audit_router.router)
    app.include_router(notifications_router.router)
    app.include_router(users_router.router)
    app.include_router(sessions_router.router)
    app.include_router(settings_router.router)
    app.include_router(backups_router.router)

    @app.get("/api", include_in_schema=False)
    async def api_root() -> dict:
        return {
            "name": settings.app_name,
            "version": settings.app_version,
            "time": utcnow().isoformat(),
        }

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_problem(getattr(request.state, "correlation_id", None)),
            headers=exc.headers,
            media_type="application/problem+json",
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        # Не включаем input: в нём могут быть пароли и секреты.
        errors = [
            {
                "loc": list(item.get("loc", ())),
                "msg": item.get("msg", "Ошибка валидации"),
                "type": item.get("type", "value_error"),
            }
            for item in exc.errors()
        ]
        problem = {
            "type": "https://home-ai-admin.local/problems/validation_error",
            "title": "Validation Error",
            "status": 422,
            "code": "VALIDATION_ERROR",
            "detail": "Некорректные данные запроса",
            "details": {"errors": errors},
            "correlation_id": getattr(request.state, "correlation_id", None),
        }
        return JSONResponse(
            status_code=422,
            content=problem,
            media_type="application/problem+json",
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        problem = {
            "type": "https://home-ai-admin.local/problems/http_error",
            "title": "HTTP Error",
            "status": exc.status_code,
            "code": "HTTP_ERROR",
            "detail": str(exc.detail),
            "correlation_id": getattr(request.state, "correlation_id", None),
        }
        return JSONResponse(
            status_code=exc.status_code,
            content=problem,
            headers=getattr(exc, "headers", None),
            media_type="application/problem+json",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception):
        correlation_id = getattr(request.state, "correlation_id", None)
        logger.exception("Необработанная ошибка [%s]", correlation_id)
        return JSONResponse(
            status_code=500,
            content={
                "type": "https://home-ai-admin.local/problems/internal_error",
                "title": "Internal Server Error",
                "status": 500,
                "code": "INTERNAL_ERROR",
                "detail": "Внутренняя ошибка сервера",
                "correlation_id": correlation_id,
            },
            media_type="application/problem+json",
        )

    def custom_openapi():
        # Не кешируем: набор доступных модулей меняется без рестарта.
        schema = get_openapi(
            title=settings.app_name,
            version=settings.app_version,
            description="Локальная админка домашней сети",
            routes=app.routes,
        )
        hidden_prefixes = [
            spec.prefix
            for module in registry.all()
            if not registry.is_available(module.id)
            for _, spec in module.routers
        ]
        paths = schema.get("paths", {})
        for path in list(paths):
            if any(
                path == prefix or path.startswith(prefix + "/")
                for prefix in hidden_prefixes
            ):
                del paths[path]

        # Cookie-сессия + CSRF-заголовок для небезопасных методов.
        components = schema.setdefault("components", {})
        components.setdefault("securitySchemes", {})["cookieAuth"] = {
            "type": "apiKey",
            "in": "cookie",
            "name": settings.session_cookie_name,
            "description": (
                "Сессионная cookie. Для POST/PUT/PATCH/DELETE обязателен "
                "заголовок X-CSRF-Token, полученный при входе."
            ),
        }
        public_paths = {
            "/api",
            "/api/health",
            "/api/auth/status",
            "/api/auth/setup",
            "/api/auth/login",
        }
        for path, operations in paths.items():
            if path in public_paths:
                continue
            for method, operation in operations.items():
                if method.lower() in (
                    "get",
                    "post",
                    "put",
                    "patch",
                    "delete",
                    "head",
                    "options",
                ):
                    operation.setdefault("security", [{"cookieAuth": []}])
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.debug,
        proxy_headers=settings.trusted_proxy,
        forwarded_allow_ips="*" if settings.trusted_proxy else None,
    )


if __name__ == "__main__":
    run()
