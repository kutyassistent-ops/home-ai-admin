"""Инструменты базы знаний для чата.

Поиск и список документов — только чтение. Добавление и удаление
документов остаются в API модуля и выполняются через подтверждение.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from backend.core.module_tools import ModuleTool, ToolContext

from .search import search_chunks


class SearchArgs(BaseModel):
    """Параметры поиска по базе знаний."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    top_k: int | None = Field(default=None, ge=1, le=20)


class DocumentsArgs(BaseModel):
    """Сколько документов показать."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=20, ge=1, le=50)


async def _search(context: ToolContext, args: SearchArgs) -> dict[str, Any]:
    result = await search_chunks(
        context.session,
        query=args.query,
        top_k=args.top_k,
    )
    # Фрагменты документов могут быть длинными; модели полезнее больше
    # источников, поэтому ограничиваем каждый фрагмент отдельно.
    for item in result.get("results", []):
        content = item.get("content")
        if isinstance(content, str) and len(content) > 1500:
            item["content"] = content[:1500] + "…"
    return result


async def _documents(context: ToolContext, args: DocumentsArgs) -> dict[str, Any]:
    rows = (
        await context.session.execute(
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
            {"limit": args.limit},
        )
    ).mappings()
    return {"documents": [dict(row) for row in rows]}


TOOLS = [
    ModuleTool(
        name="rag_search",
        title="Поиск в базе знаний",
        description=(
            "Ищет в локальной базе знаний фрагменты документов, ближайшие по "
            "смыслу к запросу. Используй, когда вопрос может быть описан в "
            "документации, заметках или инструкциях пользователя."
        ),
        permission="rag.read",
        handler=_search,
        args_model=SearchArgs,
        timeout_seconds=90.0,
    ),
    ModuleTool(
        name="rag_documents",
        title="Документы базы знаний",
        description=(
            "Показывает список документов в локальной базе знаний: название, "
            "источник, дату и число фрагментов. Используй, чтобы понять, какие "
            "документы вообще доступны."
        ),
        permission="rag.read",
        handler=_documents,
        args_model=DocumentsArgs,
    ),
]

__all__ = ["TOOLS"]
