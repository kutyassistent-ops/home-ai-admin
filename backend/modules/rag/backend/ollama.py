"""Клиент эмбеддингов Ollama.

Используем /api/embeddings (совместим с большинством версий Ollama).
Никаких внешних запросов: адрес берётся из общей конфигурации.
"""

from __future__ import annotations

import math
from typing import Any

import httpx

from backend.core.config import settings
from backend.core.errors import AppError

MAX_EMBEDDING_DIM = 8192


async def embed_text(
    text: str,
    model: str,
    *,
    base_url: str | None = None,
) -> list[float]:
    if not text.strip():
        raise AppError("RAG_EMPTY_TEXT", "Нельзя получить эмбеддинг пустого текста", 422)
    try:
        async with httpx.AsyncClient(
            base_url=(base_url or settings.ollama_base_url).rstrip("/"),
            timeout=httpx.Timeout(60.0, connect=5.0),
            follow_redirects=False,
        ) as client:
            response = await client.post(
                "/api/embeddings",
                json={"model": model, "prompt": text},
            )
    except httpx.TimeoutException as exc:
        raise AppError(
            "RAG_OLLAMA_TIMEOUT",
            "Ollama не успела вычислить эмбеддинг. Проверьте модель и нагрузку.",
            504,
        ) from exc
    except httpx.HTTPError as exc:
        raise AppError(
            "RAG_OLLAMA_UNAVAILABLE",
            f"Нет связи с Ollama: {exc}",
            502,
        ) from exc

    if response.status_code == 404:
        raise AppError(
            "RAG_MODEL_NOT_FOUND",
            f"Модель эмбеддингов не найдена в Ollama. Выполните: ollama pull {model}",
            409,
        )
    if response.status_code >= 400:
        raise AppError(
            "RAG_OLLAMA_ERROR",
            f"Ollama вернула HTTP {response.status_code}",
            502,
        )

    try:
        payload: dict[str, Any] = response.json()
    except ValueError as exc:
        raise AppError("RAG_INVALID_RESPONSE", "Ollama вернула не JSON", 502) from exc

    vector = payload.get("embedding")
    if (
        not isinstance(vector, list)
        or not vector
        or len(vector) > MAX_EMBEDDING_DIM
        or not all(isinstance(item, (int, float)) for item in vector)
    ):
        raise AppError(
            "RAG_INVALID_EMBEDDING", "Ollama вернула некорректный вектор", 502
        )
    return [float(item) for item in vector]


def chunk_text(text: str, *, size: int = 1000, overlap: int = 150) -> list[str]:
    """Разбивает текст на перекрывающиеся фрагменты.

    Размер и перекрытие ограничиваются, чтобы администратор не мог
    случайно создать миллионы фрагментов одной настройкой.
    """
    text = text.replace("\r\n", "\n").strip()
    if not text:
        return []
    size = max(100, min(int(size), 4000))
    overlap = max(0, min(int(overlap), size // 2))
    step = size - overlap
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start += step
        if len(chunks) > 500:
            raise AppError(
                "RAG_TOO_LARGE",
                "Документ слишком большой: получено более 500 фрагментов",
                413,
            )
    return chunks


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


__all__ = ["chunk_text", "cosine_similarity", "embed_text"]
