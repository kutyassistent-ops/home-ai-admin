"""Тесты доступа чата к инструментам модулей."""

from __future__ import annotations

import copy
import json
from typing import Any

from backend.modules.chat.backend import router as chat_router


class _FakeOllamaResponse:
    def __init__(
        self,
        lines: list[str] | None = None,
        *,
        status_code: int = 200,
        body: bytes = b"",
    ) -> None:
        self.lines = lines or []
        self.status_code = status_code
        self.body = body

    async def aiter_lines(self):
        for line in self.lines:
            yield line

    async def aread(self) -> bytes:
        return self.body


class _FakeStreamContext:
    def __init__(self, response: _FakeOllamaResponse) -> None:
        self.response = response

    async def __aenter__(self) -> _FakeOllamaResponse:
        return self.response

    async def __aexit__(self, *args: Any) -> bool:
        return False


class _FakeHttpClient:
    """Последовательность ответов Ollama и записанные payload'ы."""

    calls: list[dict[str, Any]] = []
    responses: list[_FakeOllamaResponse] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    def stream(self, method: str, url: str, json: Any = None) -> _FakeStreamContext:
        # Запоминаем снимок: рабочий payload меняется между раундами
        # (добавляются сообщения, убираются tools при fallback).
        type(self).calls.append(copy.deepcopy(json))
        index = min(len(type(self).calls) - 1, len(type(self).responses) - 1)
        return _FakeStreamContext(type(self).responses[index])


def _tool_call_lines(name: str, arguments: dict[str, Any]) -> list[str]:
    return [
        json.dumps(
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": name, "arguments": arguments}}
                    ],
                },
                "done": False,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "prompt_eval_count": 10,
                "eval_count": 2,
            }
        ),
    ]


def _final_lines(text: str) -> list[str]:
    return [
        json.dumps(
            {"message": {"role": "assistant", "content": text}, "done": False},
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "prompt_eval_count": 20,
                "eval_count": 5,
            }
        ),
    ]


def _prepare(monkeypatch, responses: list[_FakeOllamaResponse]) -> type[_FakeHttpClient]:
    _FakeHttpClient.calls = []
    _FakeHttpClient.responses = responses
    monkeypatch.setattr(chat_router.httpx, "AsyncClient", _FakeHttpClient)
    return _FakeHttpClient


def _fake_adguard(monkeypatch) -> None:
    # Инструменты загружены загрузчиком модулей под пакетом home_modules,
    # поэтому патчить нужно именно этот экземпляр, а не backend.modules.
    from home_modules.adguard import tools as adguard_tools

    async def fake_stats(_self) -> dict[str, Any]:
        return {
            "num_dns_queries": 100,
            "num_blocked_filtering": 7,
            "top_blocked_domains": [
                {"ads.example": 5},
                {"tracker.example": 2},
            ],
        }

    async def fake_config(_session) -> object:
        return object()

    monkeypatch.setattr(adguard_tools.AdGuardClient, "stats", fake_stats)
    monkeypatch.setattr(adguard_tools, "load_config", fake_config)


def _new_chat(client, headers) -> str:
    created = client.post(
        "/api/chat/chats", json={"title": "Новый чат"}, headers=headers
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _send(client, headers, chat_id: str, content: str) -> str:
    with client.stream(
        "POST",
        f"/api/chat/chats/{chat_id}/messages",
        json={"content": content},
        headers=headers,
    ) as response:
        assert response.status_code == 200
        return "".join(response.iter_text())


def _delete_chat(client, headers, chat_id: str) -> None:
    deleted = client.delete(f"/api/chat/chats/{chat_id}", headers=headers)
    assert deleted.status_code == 202, deleted.text
    approved = client.post(
        f"/api/confirmations/{deleted.json()['id']}/approve",
        json={},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text


def test_chat_calls_adguard_tool_and_returns_live_answer(
    admin_client, monkeypatch
) -> None:
    client, headers = admin_client
    fake = _prepare(
        monkeypatch,
        [
            _FakeOllamaResponse(_tool_call_lines("adguard_top_blocked", {"limit": 2})),
            _FakeOllamaResponse(_final_lines("Чаще всего блокируется ads.example (5).")),
        ],
    )
    _fake_adguard(monkeypatch)

    chat_id = _new_chat(client, headers)
    try:
        body = _send(client, headers, chat_id, "Топ заблокированных доменов на моем DNS")

        assert "event: tool" in body
        assert '"status": "running"' in body
        assert '"status": "ok"' in body
        assert '"source_id": "S1"' in body
        assert "Чаще всего блокируется ads.example (5)." in body
        assert "Проверки и источники:" in body
        assert "[S1]" in body

        # Первый запрос содержит инструменты, второй — ответ инструмента.
        assert fake.calls[0]["tools"]
        tool_names = {
            item["function"]["name"] for item in fake.calls[0]["tools"]
        }
        assert "adguard_top_blocked" in tool_names
        second_messages = fake.calls[1]["messages"]
        assert second_messages[-1]["role"] == "tool"
        assert second_messages[-1]["tool_name"] == "adguard_top_blocked"
        assert "ads.example" in second_messages[-1]["content"]
        cited_result = json.loads(second_messages[-1]["content"])
        assert cited_result["source_id"] == "S1"
        assert cited_result["module_id"] == "adguard"
        assert cited_result["read_only"] is True
        assert second_messages[-2]["role"] == "assistant"
        assert second_messages[-2]["tool_calls"][0]["function"]["name"] == (
            "adguard_top_blocked"
        )

        history = client.get(f"/api/chat/chats/{chat_id}/messages").json()["messages"]
        assert [item["role"] for item in history] == ["user", "assistant"]
        assert history[-1]["content"].startswith(
            "Чаще всего блокируется ads.example (5).\n\nПроверки и источники:\n"
        )
        assert "[S1]" in history[-1]["content"]
        prompt = fake.calls[0]["messages"][0]["content"]
        assert "историю проверок именно этой цели" in prompt
        assert "неразрушающие следующие шаги" in prompt
        available_tools = {
            item["function"]["name"] for item in fake.calls[0]["tools"]
        }
        assert {"hosts_list", "uptime_status", "uptime_target_history"} <= available_tools
    finally:
        _delete_chat(client, headers, chat_id)


def test_chat_tools_can_be_disabled(admin_client, monkeypatch) -> None:
    client, headers = admin_client
    fake = _prepare(monkeypatch, [_FakeOllamaResponse(_final_lines("Ответ без данных."))])

    updated = client.put(
        "/api/modules/chat/settings",
        json={"values": {"use_module_tools": False}},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    chat_id = _new_chat(client, headers)
    try:
        info = client.get("/api/chat/info")
        assert info.status_code == 200, info.text
        assert info.json()["tools_enabled"] is False
        assert info.json()["tools"] == []

        body = _send(client, headers, chat_id, "Топ заблокированных доменов")
        assert "Ответ без данных." in body
        assert "tools" not in fake.calls[0]
    finally:
        client.put(
            "/api/modules/chat/settings",
            json={"values": {"use_module_tools": True}},
            headers=headers,
        )
        _delete_chat(client, headers, chat_id)


def test_chat_falls_back_when_model_does_not_support_tools(
    admin_client, monkeypatch
) -> None:
    client, headers = admin_client
    fake = _prepare(
        monkeypatch,
        [
            _FakeOllamaResponse(
                status_code=400,
                body=b'{"error":"model does not support tools"}',
            ),
            _FakeOllamaResponse(_final_lines("Отвечаю без инструментов.")),
        ],
    )

    chat_id = _new_chat(client, headers)
    try:
        body = _send(client, headers, chat_id, "Какие домены блокируются?")
        assert "event: notice" in body
        assert "Отвечаю без инструментов." in body
        assert "tools" in fake.calls[0]
        assert "tools" not in fake.calls[1]
    finally:
        _delete_chat(client, headers, chat_id)


def test_chat_tool_call_is_audited(admin_client, monkeypatch) -> None:
    client, headers = admin_client
    _prepare(
        monkeypatch,
        [
            _FakeOllamaResponse(_tool_call_lines("adguard_top_blocked", {"limit": 2})),
            _FakeOllamaResponse(_final_lines("Готово.")),
        ],
    )
    _fake_adguard(monkeypatch)

    chat_id = _new_chat(client, headers)
    try:
        _send(client, headers, chat_id, "Топ заблокированных доменов")

        audit = client.get(
            "/api/audit",
            params={
                "module_id": "adguard",
                "action": "tool:adguard_top_blocked",
                "result": "success",
            },
        )
        assert audit.status_code == 200, audit.text
        items = audit.json()["items"]
        assert items, "вызов инструмента должен попасть в аудит"
        assert items[0]["target"] == "adguard_top_blocked"
        assert items[0]["access_level"] == "read"
    finally:
        _delete_chat(client, headers, chat_id)
