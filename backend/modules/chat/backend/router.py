"""API модуля чата.

Диалог с локальной Ollama: обычные сообщения сохраняются в SQLite,
ответ модели передаётся через SSE. Удаление истории — опасное действие,
поэтому выполняется только через общий шлюз подтверждений.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.confirmations import ActionContext, create_confirmation, register_action
from backend.core.db import get_session, session_scope
from backend.core.errors import AppError
from backend.core.models import Chat, Message, new_id, utcnow
from backend.core.module_settings import get_setting
from backend.core.runtime_settings import get_str as get_runtime_str
from backend.core.security import AuthContext, require_permission

router = APIRouter()
logger = logging.getLogger(__name__)

DEFAULT_TITLE = "Новый чат"
MAX_MESSAGE_LENGTH = 8000
MAX_HISTORY_LIMIT = 100
DEFAULT_MAX_HISTORY = 20
# По умолчанию размышления выключены: qwen3 тратит на них больше минуты,
# из-за чего интерфейс выглядит зависшим до первого видимого токена.
DEFAULT_THINKING = False


class ChatCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default=DEFAULT_TITLE, min_length=1, max_length=200)


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)


def _sse(event: str, data: dict[str, Any]) -> str:
    """Форматирует одно SSE-событие.

    json.dumps экранирует переводы строк, поэтому данные не могут
    «разорвать» протокол и добавить лишние события.
    """
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _chat_view(chat: Chat) -> dict[str, Any]:
    return {
        "id": chat.id,
        "title": chat.title,
        "model": chat.model,
        "archived": chat.archived,
        "created_at": chat.created_at.isoformat(),
        "updated_at": chat.updated_at.isoformat(),
    }


def _message_view(message: Message) -> dict[str, Any]:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "module_id": message.module_id,
        "created_at": message.created_at.isoformat(),
    }


async def _get_owned_chat(
    session: AsyncSession, chat_id: str, user_id: str
) -> Chat:
    chat = await session.get(Chat, chat_id)
    # Не раскрываем существование чужого чата.
    if chat is None or chat.user_id != user_id:
        raise AppError("CHAT_NOT_FOUND", "Чат не найден", 404)
    return chat


async def _clear_history(context: ActionContext) -> dict[str, Any]:
    """Удаляет все чаты пользователя, создавшего подтверждение.

    Сообщения удаляются каскадом. Обработчик идемпотентен: повторное
    выполнение просто вернёт 0.
    """
    user_id = context.confirmation.requested_by
    if not user_id:
        return {"cleared": 0, "scope": "all"}
    result = await context.session.execute(delete(Chat).where(Chat.user_id == user_id))
    return {"cleared": int(result.rowcount or 0), "scope": "all"}


async def _delete_chat(context: ActionContext) -> dict[str, Any]:
    chat_id = str(context.payload.get("chat_id", ""))
    chat = await context.session.get(Chat, chat_id)
    owner_id = context.confirmation.requested_by
    # Чужой чат не удаляем даже при одобренном подтверждении.
    if chat is None or chat.user_id != owner_id:
        return {"chat_id": chat_id, "deleted": False}
    await context.session.delete(chat)
    await context.session.flush()
    return {"chat_id": chat_id, "deleted": True}


register_action(
    module_id="chat",
    action="chat.clear",
    permission="chat.clear",
    handler=_clear_history,
    title="Очистить историю чата",
    description="Удаляет все чаты и сообщения текущего пользователя.",
    access_level="danger",
)

register_action(
    module_id="chat",
    action="chat.delete",
    permission="chat.delete",
    handler=_delete_chat,
    title="Удалить чат",
    description="Удаляет один чат и все его сообщения.",
    access_level="danger",
)


async def _history_limit(session: AsyncSession) -> int:
    raw = await get_setting(session, "chat", "max_history") or DEFAULT_MAX_HISTORY
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_HISTORY
    return max(1, min(value, MAX_HISTORY_LIMIT))


async def _thinking_enabled(session: AsyncSession) -> bool:
    """Возвращает флаг размышлений; любое небулево значение — выключено."""
    value = await get_setting(session, "chat", "thinking")
    if isinstance(value, bool):
        return value
    return DEFAULT_THINKING


def _title_from(content: str) -> str:
    title = " ".join(content.split())
    return title[:80] or DEFAULT_TITLE


async def _save_assistant(
    *,
    chat_id: str,
    content: str,
    tokens_in: int | None,
    tokens_out: int | None,
) -> str | None:
    """Сохраняет ответ ассистента отдельной транзакцией.

    Вызывается после завершения потока, чтобы обрыв SSE не откатывал
    уже показанный пользователю ответ.
    """
    content = content.strip()
    if not content:
        return None
    async with session_scope() as session:
        message = Message(
            id=new_id(),
            chat_id=chat_id,
            role="assistant",
            content=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out or None,
        )
        session.add(message)
        chat = await session.get(Chat, chat_id)
        if chat is not None:
            chat.updated_at = utcnow()
        await session.flush()
        return message.id


async def _stream_reply(
    *,
    chat_id: str,
    model: str,
    base_url: str,
    system_prompt: str,
    history: list[dict[str, str]],
    thinking: bool = DEFAULT_THINKING,
) -> AsyncIterator[str]:
    """Передаёт ответ Ollama через SSE и сохраняет его в БД.

    При включённых размышлениях отдельные фрагменты рассуждений уходят
    клиенту событием thinking, чтобы интерфейс не выглядел зависшим.
    """
    parts: list[str] = []
    tokens_in: int | None = None
    tokens_out: int | None = None
    payload: dict[str, Any] = {
        "model": model,
        "messages": ([{"role": "system", "content": system_prompt}] if system_prompt else [])
        + history,
        "stream": True,
        "think": thinking,
    }

    try:
        async with httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(300.0, connect=5.0),
            follow_redirects=False,
        ) as client, client.stream("POST", "/api/chat", json=payload) as response:
            if response.status_code == 404:
                yield _sse(
                    "error",
                    {
                        "code": "CHAT_MODEL_NOT_FOUND",
                        "detail": (
                            f"Модель {model!r} не найдена в Ollama. "
                            f"Выполните: ollama pull {model}"
                        ),
                    },
                )
                return
            if response.status_code >= 400:
                yield _sse(
                    "error",
                    {
                        "code": "CHAT_OLLAMA_ERROR",
                        "detail": f"Ollama вернула HTTP {response.status_code}",
                    },
                )
                return

            async for line in response.aiter_lines():
                line = line.strip()
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    logger.warning("Ollama вернула некорректную строку SSE")
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    yield _sse(
                        "error",
                        {
                            "code": "CHAT_OLLAMA_ERROR",
                            "detail": str(chunk["error"]),
                        },
                    )
                    return
                message = chunk.get("message")
                if isinstance(message, dict):
                    token = message.get("content")
                    if isinstance(token, str) and token:
                        parts.append(token)
                        yield _sse("token", {"content": token})
                    thought = message.get("thinking")
                    if thinking and isinstance(thought, str) and thought:
                        yield _sse("thinking", {"content": thought})
                if chunk.get("done"):
                    tokens_in = chunk.get("prompt_eval_count") or None
                    tokens_out = chunk.get("eval_count") or None
                    break
    except asyncio.CancelledError:
        # Клиент закрыл соединение: сохраняем уже полученную часть,
        # чтобы не потерять ответ целиком.
        if parts:
            await asyncio.shield(
                _save_assistant(
                    chat_id=chat_id,
                    content="".join(parts),
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                )
            )
        raise
    except httpx.TimeoutException:
        yield _sse(
            "error",
            {"code": "CHAT_OLLAMA_TIMEOUT", "detail": "Ollama не ответила вовремя"},
        )
        return
    except httpx.HTTPError as exc:
        yield _sse(
            "error",
            {
                "code": "CHAT_OLLAMA_UNAVAILABLE",
                "detail": f"Нет связи с Ollama: {exc}",
            },
        )
        return

    try:
        message_id = await _save_assistant(
            chat_id=chat_id,
            content="".join(parts),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
    except Exception:
        logger.exception("Не удалось сохранить ответ чата %s", chat_id)
        yield _sse(
            "error",
            {
                "code": "CHAT_SAVE_FAILED",
                "detail": "Ответ получен, но не сохранился в истории",
            },
        )
        return

    yield _sse(
        "done",
        {
            "chat_id": chat_id,
            "message_id": message_id,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
        },
    )


@router.get("/info")
async def chat_info(
    auth: AuthContext = Depends(require_permission("chat.read", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {
        "module": "chat",
        "user": auth.user.username,
        "model": await get_setting(session, "chat", "model"),
        "max_history": await _history_limit(session),
        "thinking": await _thinking_enabled(session),
        "status": "ready",
    }


@router.get("/chats")
async def list_chats(
    auth: AuthContext = Depends(require_permission("chat.read", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    rows = (
        await session.execute(
            select(Chat)
            .where(Chat.user_id == auth.user.id, Chat.archived.is_(False))
            .order_by(Chat.updated_at.desc())
            .limit(100)
        )
    ).scalars()
    return {"chats": [_chat_view(chat) for chat in rows]}


@router.post("/chats", status_code=201)
async def create_chat(
    body: ChatCreate,
    auth: AuthContext = Depends(require_permission("chat.use", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    title = body.title.strip() or DEFAULT_TITLE
    chat = Chat(
        id=new_id(),
        user_id=auth.user.id,
        title=title,
        model=str(await get_setting(session, "chat", "model") or ""),
    )
    session.add(chat)
    await session.commit()
    return _chat_view(chat)


@router.get("/chats/{chat_id}/messages")
async def list_messages(
    chat_id: str,
    auth: AuthContext = Depends(require_permission("chat.read", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    chat = await _get_owned_chat(session, chat_id, auth.user.id)
    rows = (
        await session.execute(
            select(Message)
            .where(Message.chat_id == chat_id)
            .order_by(Message.created_at.asc())
            .limit(500)
        )
    ).scalars()
    return {
        "chat": _chat_view(chat),
        "messages": [_message_view(message) for message in rows],
    }


@router.post("/chats/{chat_id}/messages")
async def send_message(
    chat_id: str,
    body: MessageCreate,
    auth: AuthContext = Depends(require_permission("chat.use", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    chat = await _get_owned_chat(session, chat_id, auth.user.id)
    model = str(await get_setting(session, "chat", "model") or "")
    system_prompt = str(await get_setting(session, "chat", "system_prompt") or "")
    base_url = await get_runtime_str(session, "ollama.base_url")
    limit = await _history_limit(session)
    thinking = await _thinking_enabled(session)

    rows = (
        await session.execute(
            select(Message)
            .where(Message.chat_id == chat_id)
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    history = [
        {"role": message.role, "content": message.content}
        for message in reversed(list(rows))
        if message.role in ("user", "assistant") and message.content
    ]

    user_message = Message(
        id=new_id(),
        chat_id=chat_id,
        role="user",
        content=body.content,
    )
    session.add(user_message)
    if chat.title == DEFAULT_TITLE:
        chat.title = _title_from(body.content)
    if model:
        chat.model = model
    chat.updated_at = utcnow()
    await session.commit()

    history.append({"role": "user", "content": body.content})
    return StreamingResponse(
        _stream_reply(
            chat_id=chat_id,
            model=model,
            base_url=base_url,
            system_prompt=system_prompt,
            history=history,
            thinking=thinking,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/chats/{chat_id}", status_code=202)
async def delete_chat(
    chat_id: str,
    request: Request,
    auth: AuthContext = Depends(require_permission("chat.delete", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    chat = await _get_owned_chat(session, chat_id, auth.user.id)
    row = await create_confirmation(
        session,
        auth=auth,
        module_id="chat",
        action="chat.delete",
        payload={"chat_id": chat_id},
        request=request,
        title=f"Удалить чат: {chat.title}",
        description="Чат и все его сообщения будут удалены безвозвратно.",
    )
    return await service.serialize(session, row)


@router.post("/clear", status_code=202)
async def clear_chat(
    request: Request,
    auth: AuthContext = Depends(require_permission("chat.clear", module_id="chat")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from backend.core import confirmations as service

    row = await create_confirmation(
        session,
        auth=auth,
        module_id="chat",
        action="chat.clear",
        payload={"scope": "all"},
        request=request,
        title="Очистить всю историю чата",
        description="Все чаты и сообщения текущего пользователя будут удалены.",
    )
    return await service.serialize(session, row)


__all__ = ["router"]
