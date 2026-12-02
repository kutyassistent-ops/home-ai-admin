"""API базы знаний (RAG).

Документы индексируются в SQLite, эмбеддинги считает локальная Ollama.
Запись и удаление выполняются только через подтверждение; поиск —
обычное чтение.
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.confirmations import ActionContext, create_confirmation, register_action
from backend.core.db import get_session
from backend.core.errors import AppError
from backend.core.models import new_id, utcnow
from backend.core.module_settings import get_setting
from backend.core.runtime_settings import get_str as get_runtime_str
from backend.core.security import AuthContext, require_permission

from .ollama import chunk_text, embed_text
from .search import search_chunks

router = APIRouter()

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_CONTENT_CHARS = 30_000
UPLOAD_SUFFIXES = {".txt", ".md", ".markdown", ".log", ".json", ".csv", ".pdf"}


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    source: str = Field(default="", max_length=500)
    content: str = Field(min_length=1, max_length=30_000)


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    top_k: int | None = Field(default=None, ge=1, le=20)


async def _embed_chunks(
    session: AsyncSession,
    *,
    document_id: str,
    content: str,
    model: str,
    base_url: str,
    now: str,
) -> int:
    """Разбивает текст на фрагменты и сохраняет эмбеддинги."""
    size = await get_setting(session, "rag", "chunk_size") or 1000
    overlap = await get_setting(session, "rag", "chunk_overlap") or 150
    chunks = chunk_text(content, size=int(size), overlap=int(overlap))
    if not chunks:
        raise AppError("RAG_EMPTY_DOCUMENT", "Документ не содержит текста", 422)
    for index, chunk in enumerate(chunks):
        vector = await embed_text(chunk, str(model), base_url=base_url)
        await session.execute(
            text(
                """
                INSERT INTO rag_chunks
                    (document_id, chunk_index, content, embedding_json, created_at)
                VALUES
                    (:document_id, :chunk_index, :content, :embedding, :created_at)
                """
            ),
            {
                "document_id": document_id,
                "chunk_index": index,
                "content": chunk,
                "embedding": json.dumps(vector, ensure_ascii=False),
                "created_at": now,
            },
        )
    return len(chunks)


async def _ingest(context: ActionContext) -> dict[str, Any]:
    body = IngestRequest.model_validate(context.payload)
    digest = hashlib.sha256(body.content.encode("utf-8")).hexdigest()

    existing = (
        await context.session.execute(
            text("SELECT id FROM rag_documents WHERE content_sha256 = :digest"),
            {"digest": digest},
        )
    ).scalar_one_or_none()
    if existing is not None:
        return {"document_id": existing, "duplicate": True}

    model = await get_setting(context.session, "rag", "embedding_model") or "nomic-embed-text"
    base_url = await get_runtime_str(context.session, "ollama.base_url")
    document_id = new_id()
    now = utcnow().isoformat()

    await context.session.execute(
        text(
            """
            INSERT INTO rag_documents
                (id, title, source, content, content_sha256, created_by, created_at)
            VALUES
                (:id, :title, :source, :content, :digest, :created_by, :created_at)
            """
        ),
        {
            "id": document_id,
            "title": body.title,
            "source": body.source,
            "content": body.content,
            "digest": digest,
            "created_by": context.confirmation.requested_by,
            "created_at": now,
        },
    )
    chunks_count = await _embed_chunks(
        context.session,
        document_id=document_id,
        content=body.content,
        model=str(model),
        base_url=base_url,
        now=now,
    )

    return {
        "document_id": document_id,
        "title": body.title,
        "chunks": chunks_count,
        "duplicate": False,
    }


async def _reindex(context: ActionContext) -> dict[str, Any]:
    """Пересчитывает фрагменты документа текущей моделью эмбеддингов."""
    document_id = str(context.payload.get("document_id", ""))
    row = (
        await context.session.execute(
            text("SELECT title, content FROM rag_documents WHERE id = :id"),
            {"id": document_id},
        )
    ).mappings().one_or_none()
    if row is None:
        return {"document_id": document_id, "reindexed": False, "chunks": 0}

    await context.session.execute(
        text("DELETE FROM rag_chunks WHERE document_id = :id"),
        {"id": document_id},
    )
    model = await get_setting(context.session, "rag", "embedding_model") or "nomic-embed-text"
    base_url = await get_runtime_str(context.session, "ollama.base_url")
    chunks_count = await _embed_chunks(
        context.session,
        document_id=document_id,
        content=str(row["content"]),
        model=str(model),
        base_url=base_url,
        now=utcnow().isoformat(),
    )
    return {
        "document_id": document_id,
        "title": row["title"],
        "reindexed": True,
        "chunks": chunks_count,
        "model": model,
    }


async def _delete(context: ActionContext) -> dict[str, Any]:
    document_id = str(context.payload.get("document_id", ""))
    result = await context.session.execute(
        text("DELETE FROM rag_documents WHERE id = :id"), {"id": document_id}
    )
    return {"document_id": document_id, "deleted": bool(result.rowcount)}


register_action(
    module_id="rag",
    action="rag.write",
    permission="rag.write",
    handler=_ingest,
    title="Добавить документ в базу знаний",
    description="Разбивает документ на фрагменты и считает эмбеддинги в Ollama.",
    access_level="confirm",
)

register_action(
    module_id="rag",
    action="rag.delete",
    permission="rag.delete",
    handler=_delete,
    title="Удалить документ",
    description="Удаляет документ и все его фрагменты из базы знаний.",
    access_level="danger",
)

register_action(
    module_id="rag",
    action="rag.reindex",
    permission="rag.write",
    handler=_reindex,
    title="Переиндексировать документ",
    description="Удаляет старые фрагменты и заново считает эмбеддинги.",
    access_level="confirm",
)


@router.get("/info")
async def rag_info(
    auth: AuthContext = Depends(require_permission("rag.read", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    documents = int(
        (await session.execute(text("SELECT COUNT(*) FROM rag_documents"))).scalar_one()
    )
    chunks = int(
        (await session.execute(text("SELECT COUNT(*) FROM rag_chunks"))).scalar_one()
    )
    return {
        "module": "rag",
        "user": auth.user.username,
        "documents": documents,
        "chunks": chunks,
        "embedding_model": await get_setting(session, "rag", "embedding_model"),
        "ollama_url": await get_runtime_str(session, "ollama.base_url"),
    }


@router.get("/documents")
async def list_documents(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_permission("rag.read", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (
        await session.execute(
            text(
                """
                SELECT d.id, d.title, d.source, d.created_at,
                       COUNT(c.id) AS chunks
                FROM rag_documents d
                LEFT JOIN rag_chunks c ON c.document_id = d.id
                GROUP BY d.id
                ORDER BY d.created_at DESC
                LIMIT :limit
                """
            ),
            {"limit": limit},
        )
    ).mappings()
    return {"documents": [dict(row) for row in rows]}


@router.get("/documents/{document_id}")
async def get_document(
    document_id: str,
    auth: AuthContext = Depends(require_permission("rag.read", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = (
        await session.execute(
            text(
                """
                SELECT d.id, d.title, d.source, d.content, d.created_at,
                       COUNT(c.id) AS chunks
                FROM rag_documents d
                LEFT JOIN rag_chunks c ON c.document_id = d.id
                WHERE d.id = :id
                GROUP BY d.id
                """
            ),
            {"id": document_id},
        )
    ).mappings().one_or_none()
    if row is None:
        raise AppError("RAG_DOCUMENT_NOT_FOUND", "Документ не найден", 404)
    return dict(row)


def _extract_text(filename: str, data: bytes) -> str:
    """Извлекает текст из загруженного файла."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - зависит от окружения
            raise AppError(
                "RAG_PDF_UNSUPPORTED",
                "Для PDF установите зависимость pypdf",
                501,
            ) from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [page.extract_text() or "" for page in reader.pages[:200]]
        except Exception as exc:
            raise AppError(
                "RAG_PDF_INVALID", "Не удалось прочитать PDF-файл", 422
            ) from exc
        return "\n\n".join(pages)

    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


async def _new_ingest_confirmation(
    *,
    session: AsyncSession,
    auth: AuthContext,
    request: Request,
    body: IngestRequest,
) -> dict[str, Any]:
    from backend.core import confirmations as service

    row = await create_confirmation(
        session,
        auth=auth,
        module_id="rag",
        action="rag.write",
        payload=body.model_dump(mode="json"),
        request=request,
        title=f"Добавить в базу знаний: {body.title}",
        description=f"Источник: {body.source or 'не указан'}. Будет создан эмбеддинг.",
    )
    return await service.serialize(session, row)


@router.post("/documents/upload", status_code=202)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(default=""),
    source: str = Form(default=""),
    auth: AuthContext = Depends(require_permission("rag.write", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Загружает текстовый файл или PDF и создаёт подтверждение индексации."""
    filename = (file.filename or "document.txt").strip()
    suffix = Path(filename).suffix.lower()
    if suffix not in UPLOAD_SUFFIXES:
        raise AppError(
            "RAG_UNSUPPORTED_FILE",
            "Поддерживаются текстовые файлы и PDF: "
            + ", ".join(sorted(UPLOAD_SUFFIXES)),
            422,
        )
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError(
            "RAG_FILE_TOO_LARGE",
            "Файл больше 2 МБ. Разбейте его на части.",
            413,
        )
    if not data:
        raise AppError("RAG_EMPTY_FILE", "Файл пуст", 422)

    content = _extract_text(filename, data).strip()
    if not content:
        raise AppError("RAG_EMPTY_DOCUMENT", "В файле не найден текст", 422)
    if len(content) > MAX_CONTENT_CHARS:
        raise AppError(
            "RAG_DOCUMENT_TOO_LARGE",
            f"Текста больше {MAX_CONTENT_CHARS} символов. Разбейте документ.",
            422,
        )

    body = IngestRequest(
        title=(title.strip() or Path(filename).stem)[:200],
        source=(source.strip() or filename)[:500],
        content=content,
    )
    return await _new_ingest_confirmation(
        session=session, auth=auth, request=request, body=body
    )


@router.get("/documents/{document_id}/chunks")
async def list_document_chunks(
    document_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_permission("rag.read", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    exists = (
        await session.execute(
            text("SELECT 1 FROM rag_documents WHERE id = :id"), {"id": document_id}
        )
    ).scalar_one_or_none()
    if exists is None:
        raise AppError("RAG_DOCUMENT_NOT_FOUND", "Документ не найден", 404)
    total = int(
        (
            await session.execute(
                text("SELECT COUNT(*) FROM rag_chunks WHERE document_id = :id"),
                {"id": document_id},
            )
        ).scalar_one()
    )
    rows = (
        await session.execute(
            text(
                """
                SELECT chunk_index, content
                FROM rag_chunks
                WHERE document_id = :id
                ORDER BY chunk_index
                LIMIT :limit OFFSET :offset
                """
            ),
            {"id": document_id, "limit": limit, "offset": offset},
        )
    ).mappings()
    return {
        "document_id": document_id,
        "chunks": [dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/documents", status_code=202)
async def ingest_document(
    body: IngestRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("rag.write", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await _new_ingest_confirmation(
        session=session, auth=auth, request=request, body=body
    )


@router.delete("/documents/{document_id}", status_code=202)
async def delete_document(
    document_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("rag.delete", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    row = await session.execute(
        text("SELECT title FROM rag_documents WHERE id = :id"), {"id": document_id}
    )
    title = row.scalar_one_or_none()
    if title is None:
        raise AppError("RAG_DOCUMENT_NOT_FOUND", "Документ не найден", 404)
    confirmation = await create_confirmation(
        session,
        auth=auth,
        module_id="rag",
        action="rag.delete",
        payload={"document_id": document_id},
        request=request,
        title=f"Удалить из базы знаний: {title}",
    )
    return await service.serialize(session, confirmation)


@router.post("/documents/{document_id}/reindex", status_code=202)
async def reindex_document(
    document_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("rag.write", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    row = await session.execute(
        text("SELECT title FROM rag_documents WHERE id = :id"), {"id": document_id}
    )
    title = row.scalar_one_or_none()
    if title is None:
        raise AppError("RAG_DOCUMENT_NOT_FOUND", "Документ не найден", 404)
    confirmation = await create_confirmation(
        session,
        auth=auth,
        module_id="rag",
        action="rag.reindex",
        payload={"document_id": document_id},
        request=request,
        title=f"Переиндексировать документ: {title}",
        description="Фрагменты будут созданы заново текущей моделью эмбеддингов.",
    )
    return await service.serialize(session, confirmation)


@router.post("/search")
async def search(
    body: SearchRequest,
    auth: AuthContext = Depends(require_permission("rag.read", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await search_chunks(session, query=body.query, top_k=body.top_k)


__all__ = ["router"]
