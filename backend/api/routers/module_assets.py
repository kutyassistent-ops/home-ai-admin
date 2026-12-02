"""Раздача ESM-бандлов модулей.

Бандл всегда лежит внутри каталога модуля: `frontend/dist/<entry>`.
Это делает модуль самодостаточным: установленный ZIP работает без
пересборки frontend и без Node.js на сервере.

Маршрут намеренно не отдаёт произвольные файлы: имя проверяется
регулярным выражением, а итоговый путь обязан остаться внутри
каталога `dist` (защита от path traversal).
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from ...core.errors import AppError
from ...core.manifest import MODULE_ID_RE
from ...core.module_registry import registry

router = APIRouter(prefix="/module-assets", tags=["module-assets"])

FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


@router.get("/{module_id}/{filename}")
async def module_asset(module_id: str, filename: str) -> FileResponse:
    if not MODULE_ID_RE.fullmatch(module_id):
        raise AppError("NOT_FOUND", "Не найдено", 404)
    if (
        not FILENAME_RE.fullmatch(filename)
        or ".." in filename
        or filename.startswith(".")
    ):
        raise AppError("NOT_FOUND", "Не найдено", 404)

    module = registry.get(module_id)
    if module is None or module.frontend is None:
        raise AppError("NOT_FOUND", "Не найдено", 404)
    if not registry.is_available(module_id):
        raise AppError("NOT_FOUND", "Не найдено", 404)

    dist_dir = (
        Path(module.path) / module.manifest.frontend.dir / "dist"
    ).resolve()
    candidate = (dist_dir / filename).resolve()
    if candidate.parent != dist_dir or not candidate.is_file():
        raise AppError("NOT_FOUND", "Не найдено", 404)

    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return FileResponse(
        candidate,
        media_type=media_type,
        headers={"Cache-Control": "no-cache"},
    )


__all__ = ["router"]
