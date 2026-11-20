"""Тесты чата: SSE-поток, сохранение сообщений и удаление через подтверждение."""

from __future__ import annotations

import json
from typing import Any

from backend.modules.chat.backend import router as chat_router


class _FakeOllamaResponse:
    status_code = 200

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class _FakeStreamContext:
    def __init__(self, response: _FakeOllamaResponse) -> None:
        self.response = response

    async def __aenter__(self) -> _FakeOllamaResponse:
        return self.response

    async def __aexit__(self, *args: Any) -> bool:
        return False


class _FakeHttpClient:
    """Подменяет httpx.AsyncClient: сеть в тестах не используется."""

    last_json: Any = None
    lines = [
        json.dumps(
            {
                "message": {"role": "assistant", "thinking": "думаю"},
                "done": False,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "message": {"role": "assistant", "content": "Привет"},
                "done": False,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "message": {"role": "assistant", "content": ", мир"},
                "done": False,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "prompt_eval_count": 5,
                "eval_count": 2,
            }
        ),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    def stream(self, method: str, url: str, json: Any = None) -> _FakeStreamContext:
        type(self).last_json = json
        return _FakeStreamContext(_FakeOllamaResponse(self.lines))


def test_chat_stream_and_history(
    admin_client, monkeypatch
) -> None:
    client, headers = admin_client
    monkeypatch.setattr(chat_router.httpx, "AsyncClient", _FakeHttpClient)

    created = client.post(
        "/api/chat/chats", json={"title": "Новый чат"}, headers=headers
    )
    assert created.status_code == 201, created.text
    chat_id = created.json()["id"]

    with client.stream(
        "POST",
        f"/api/chat/chats/{chat_id}/messages",
        json={"content": "Как дела?"},
        headers=headers,
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert "event: token" in body
    assert "Привет" in body
    assert "event: done" in body
    # По умолчанию размышления выключены и не попадают в поток.
    assert _FakeHttpClient.last_json["think"] is False
    assert "event: thinking" not in body

    history = client.get(f"/api/chat/chats/{chat_id}/messages")
    assert history.status_code == 200, history.text
    messages = history.json()["messages"]
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Как дела?"
    assert messages[1]["content"] == "Привет, мир"
    assert history.json()["chat"]["title"] == "Как дела?"

    deleted = client.delete(f"/api/chat/chats/{chat_id}", headers=headers)
    assert deleted.status_code == 202, deleted.text
    approved = client.post(
        f"/api/confirmations/{deleted.json()['id']}/approve",
        json={},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "executed"
    assert client.get("/api/chat/chats").json()["chats"] == []


def test_chat_thinking_mode(admin_client, monkeypatch) -> None:
    """Включённые размышления передаются в Ollama и стримятся отдельно."""
    client, headers = admin_client
    monkeypatch.setattr(chat_router.httpx, "AsyncClient", _FakeHttpClient)

    updated = client.put(
        "/api/modules/chat/settings",
        json={"values": {"thinking": True}},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text

    info = client.get("/api/chat/info")
    assert info.status_code == 200, info.text
    assert info.json()["thinking"] is True

    created = client.post(
        "/api/chat/chats", json={"title": "Новый чат"}, headers=headers
    )
    chat_id = created.json()["id"]

    with client.stream(
        "POST",
        f"/api/chat/chats/{chat_id}/messages",
        json={"content": "Подумай"},
        headers=headers,
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())

    assert _FakeHttpClient.last_json["think"] is True
    assert "event: thinking" in body
    assert "думаю" in body

    # Сбрасываем настройку: БД общая для всего тестового процесса.
    client.put(
        "/api/modules/chat/settings",
        json={"values": {"thinking": False}},
        headers=headers,
    )
