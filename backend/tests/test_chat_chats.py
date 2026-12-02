"""Тесты управления чатами и готовности Ollama."""

from __future__ import annotations

from typing import Any

from backend.modules.chat.backend import router as chat_router


class _FakeResponse:
    def __init__(self, models: list[str]) -> None:
        self._models = models

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"models": [{"name": name} for name in self._models]}


class _FakeHttpClient:
    models: list[str] = []
    fail = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    async def get(self, url: str) -> _FakeResponse:
        if type(self).fail:
            raise RuntimeError("Ollama недоступна")
        return _FakeResponse(type(self).models)


def _new_chat(client, headers) -> str:
    created = client.post(
        "/api/chat/chats", json={"title": "Новый чат"}, headers=headers
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _delete_chat(client, headers, chat_id: str) -> None:
    deleted = client.delete(f"/api/chat/chats/{chat_id}", headers=headers)
    assert deleted.status_code == 202, deleted.text
    approved = client.post(
        f"/api/confirmations/{deleted.json()['id']}/approve",
        json={},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text


def test_chat_rename_and_archive(admin_client) -> None:
    client, headers = admin_client
    chat_id = _new_chat(client, headers)
    try:
        renamed = client.patch(
            f"/api/chat/chats/{chat_id}",
            json={"title": "  Домашняя сеть  "},
            headers=headers,
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == "Домашняя сеть"

        archived = client.patch(
            f"/api/chat/chats/{chat_id}",
            json={"archived": True},
            headers=headers,
        )
        assert archived.status_code == 200, archived.text
        assert archived.json()["archived"] is True

        active = client.get("/api/chat/chats").json()["chats"]
        assert chat_id not in {chat["id"] for chat in active}
        archived_list = client.get(
            "/api/chat/chats?archived=true"
        ).json()["chats"]
        assert chat_id in {chat["id"] for chat in archived_list}

        restored = client.patch(
            f"/api/chat/chats/{chat_id}",
            json={"archived": False},
            headers=headers,
        )
        assert restored.status_code == 200, restored.text
        active = client.get("/api/chat/chats").json()["chats"]
        assert chat_id in {chat["id"] for chat in active}

        empty = client.patch(
            f"/api/chat/chats/{chat_id}", json={}, headers=headers
        )
        assert empty.status_code == 422, empty.text

        blank = client.patch(
            f"/api/chat/chats/{chat_id}", json={"title": "   "}, headers=headers
        )
        assert blank.status_code == 422, blank.text
    finally:
        _delete_chat(client, headers, chat_id)


def test_chat_info_reports_ready(admin_client, monkeypatch) -> None:
    client, _headers = admin_client
    _FakeHttpClient.models = ["qwen3:8b", "llama3:8b"]
    _FakeHttpClient.fail = False
    monkeypatch.setattr(chat_router.httpx, "AsyncClient", _FakeHttpClient)

    info = client.get("/api/chat/info")
    assert info.status_code == 200, info.text
    payload = info.json()
    assert payload["status"] == "ready"
    assert "qwen3:8b" in payload["available_models"]


def test_chat_info_reports_missing_model(admin_client, monkeypatch) -> None:
    client, _headers = admin_client
    _FakeHttpClient.models = ["llama3:8b"]
    _FakeHttpClient.fail = False
    monkeypatch.setattr(chat_router.httpx, "AsyncClient", _FakeHttpClient)

    payload = client.get("/api/chat/info").json()
    assert payload["status"] == "model_missing"
    assert "llama3:8b" in payload["available_models"]


def test_chat_info_handles_ollama_outage(admin_client, monkeypatch) -> None:
    client, _headers = admin_client
    _FakeHttpClient.fail = True
    monkeypatch.setattr(chat_router.httpx, "AsyncClient", _FakeHttpClient)

    try:
        payload = client.get("/api/chat/info").json()
        assert payload["status"] == "ollama_unavailable"
        assert payload["available_models"] == []
    finally:
        _FakeHttpClient.fail = False
