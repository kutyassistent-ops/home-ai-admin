"""Тесты загрузки файлов и фрагментов базы знаний."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime

from sqlalchemy.engine import make_url

from backend.core.config import settings


def _db_path() -> str:
    return str(make_url(settings.database_url).database)


def _insert_document(document_id: str, content: str) -> None:
    now = datetime.now(UTC).isoformat()
    digest = hashlib.sha256((document_id + content).encode("utf-8")).hexdigest()
    with sqlite3.connect(_db_path()) as connection:
        connection.execute(
            """
            INSERT INTO rag_documents
                (id, title, source, content, content_sha256, created_by, created_at)
            VALUES (?, 'Тестовый документ', 'pytest', ?, ?, NULL, ?)
            """,
            (document_id, content, digest, now),
        )
        for index, chunk in enumerate(("первый фрагмент", "второй фрагмент")):
            connection.execute(
                """
                INSERT INTO rag_chunks
                    (document_id, chunk_index, content, embedding_json, created_at)
                VALUES (?, ?, ?, '[]', ?)
                """,
                (document_id, index, chunk, now),
            )
        connection.commit()


def test_rag_upload_creates_confirmation(admin_client) -> None:
    client, headers = admin_client
    response = client.post(
        "/api/rag/documents/upload",
        files={"file": ("note.txt", "Текст заметки".encode(), "text/plain")},
        data={"title": "Заметка", "source": "note.txt"},
        headers=headers,
    )
    assert response.status_code == 202, response.text
    confirmation = response.json()
    assert confirmation["action"] == "rag.write"
    assert confirmation["status"] == "pending"


def test_rag_upload_rejects_unsupported_and_empty_files(admin_client) -> None:
    client, headers = admin_client
    unsupported = client.post(
        "/api/rag/documents/upload",
        files={"file": ("binary.exe", b"MZ", "application/octet-stream")},
        headers=headers,
    )
    assert unsupported.status_code == 422, unsupported.text

    empty = client.post(
        "/api/rag/documents/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
        headers=headers,
    )
    assert empty.status_code == 422, empty.text


def test_rag_chunks_and_reindex(admin_client) -> None:
    client, headers = admin_client
    document_id = "test-rag-document"
    _insert_document(document_id, "Исходный текст документа")

    chunks = client.get(f"/api/rag/documents/{document_id}/chunks")
    assert chunks.status_code == 200, chunks.text
    payload = chunks.json()
    assert payload["total"] == 2
    assert [row["chunk_index"] for row in payload["chunks"]] == [0, 1]
    assert payload["chunks"][0]["content"] == "первый фрагмент"

    page = client.get(
        f"/api/rag/documents/{document_id}/chunks?limit=1&offset=1"
    )
    assert page.status_code == 200, page.text
    assert page.json()["chunks"][0]["chunk_index"] == 1

    missing = client.get("/api/rag/documents/unknown-document/chunks")
    assert missing.status_code == 404, missing.text

    reindex = client.post(
        f"/api/rag/documents/{document_id}/reindex", headers=headers
    )
    assert reindex.status_code == 202, reindex.text
    assert reindex.json()["action"] == "rag.reindex"

    missing_reindex = client.post(
        "/api/rag/documents/unknown-document/reindex", headers=headers
    )
    assert missing_reindex.status_code == 404, missing_reindex.text
