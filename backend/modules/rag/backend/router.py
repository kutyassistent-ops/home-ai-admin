"""API базы знаний (RAG).

Документы индексируются в SQLite, эмбеддинги считает локальная Ollama.
Запись и удаление выполняются только через подтверждение; поиск —
обычное чтение.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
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

from .ollama import chunk_text, cosine_similarity, embed_text

router = APIRouter()


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    source: str = Field(default="", max_length=500)
    content: str = Field(min_length=1, max_length=30_000)


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    top_k: int | None = Field(default=None, ge=1, le=20)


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

    size = await get_setting(context.session, "rag", "chunk_size") or 1000
    overlap = await get_setting(context.session, "rag", "chunk_overlap") or 150
    model = await get_setting(context.session, "rag", "embedding_model") or "nomic-embed-text"
    chunks = chunk_text(str(body.content), size=int(size), overlap=int(overlap))
    if not chunks:
        raise AppError("RAG_EMPTY_DOCUMENT", "Документ не содержит текста", 422)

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

    base_url = await get_runtime_str(context.session, "ollama.base_url")
    for index, chunk in enumerate(chunks):
        vector = await embed_text(chunk, str(model), base_url=base_url)
        await context.session.execute(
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

    return {
        "document_id": document_id,
        "title": body.title,
        "chunks": len(chunks),
        "duplicate": False,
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


@router.post("/documents", status_code=202)
async def ingest_document(
    body: IngestRequest,
    request: Request,
    auth: AuthContext = Depends(require_permission("rag.write", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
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


@router.post("/search")
async def search(
    body: SearchRequest,
    auth: AuthContext = Depends(require_permission("rag.read", module_id="rag")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    total = int(
        (await session.execute(text("SELECT COUNT(*) FROM rag_chunks"))).scalar_one()
    )
    if total == 0:
        return {"results": [], "query": body.query}

    model = await get_setting(session, "rag", "embedding_model") or "nomic-embed-text"
    default_top_k = await get_setting(session, "rag", "top_k") or 5
    top_k = body.top_k or max(1, min(int(default_top_k), 20))
    base_url = await get_runtime_str(session, "ollama.base_url")
    query_vector = await embed_text(body.query, str(model), base_url=base_url)

    rows = (
        await session.execute(
            text(
                """
                SELECT c.content, c.embedding_json, c.document_id,
                       d.title, d.source
                FROM rag_chunks c
                JOIN rag_documents d ON d.id = c.document_id
                LIMIT 10000
                """
            )
        )
    ).mappings()

    scored: list[dict[str, Any]] = []
    for row in rows:
        try:
            vector = json.loads(row["embedding_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(vector, list):
            continue
        score = cosine_similarity(query_vector, [float(item) for item in vector])
        scored.append(
            {
                "document_id": row["document_id"],
                "title": row["title"],
                "source": row["source"],
                "content": row["content"],
                "score": round(score, 4),
            }
        )

    scored.sort(key=lambda item: item["score"], reverse=True)
    return {"results": scored[:top_k], "query": body.query}


__all__ = ["router"]
