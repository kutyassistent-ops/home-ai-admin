"""Поиск по базе знаний.

Выделен из роутера, чтобы им могли пользоваться и HTTP-API, и
инструмент чата. Поиск только читает данные, но обращается к Ollama за
эмбеддингом запроса.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.module_settings import get_setting
from backend.core.runtime_settings import get_str as get_runtime_str

from .ollama import cosine_similarity, embed_text


async def search_chunks(
    session: AsyncSession,
    *,
    query: str,
    top_k: int | None = None,
) -> dict[str, Any]:
    """Ищет ближайшие фрагменты документов и возвращает top_k."""
    total = int(
        (await session.execute(text("SELECT COUNT(*) FROM rag_chunks"))).scalar_one()
    )
    if total == 0:
        return {"results": [], "query": query}

    model = await get_setting(session, "rag", "embedding_model") or "nomic-embed-text"
    default_top_k = await get_setting(session, "rag", "top_k") or 5
    limit = top_k or max(1, min(int(default_top_k), 20))
    base_url = await get_runtime_str(session, "ollama.base_url")
    query_vector = await embed_text(query, str(model), base_url=base_url)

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
    return {"results": scored[:limit], "query": query}


__all__ = ["search_chunks"]
