"use client";

/**
 * Интерфейс чата с локальной Ollama.
 *
 * Ответ приходит потоком SSE. React-компонент не использует
 * EventSource: отправка сообщения — POST с CSRF-заголовком, поэтому
 * поток читается через fetch + ReadableStream.
 */

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";

/**
 * Модульные бандлы собираются без доступа к npm-пакетам (кроме React),
 * поэтому маленькие иконки объявлены локально.
 */
function ArchiveIcon({ size = 12 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="2" y="3" width="20" height="5" rx="1" />
      <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" />
      <path d="M10 12h4" />
    </svg>
  );
}

function ArchiveRestoreIcon({ size = 12 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="2" y="3" width="20" height="5" rx="1" />
      <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" />
      <path d="M12 18v-5" />
      <path d="m9 16 3-3 3 3" />
    </svg>
  );
}

function PencilIcon({ size = 12 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
    </svg>
  );
}

function StopIcon({ size = 13 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="5" y="5" width="14" height="14" rx="2" />
    </svg>
  );
}

interface ChatInfo {
  model: string | null;
  max_history: number;
  thinking: boolean;
  tools_enabled?: boolean;
  tools?: string[];
  user: string;
  status: string;
  available_models?: string[];
}

interface ChatRow {
  id: string;
  title: string;
  model: string;
  archived?: boolean;
  created_at: string;
  updated_at: string;
}

interface MessageRow {
  id: string;
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  created_at: string;
}

interface ToolActivity {
  call_id: string;
  name: string;
  source_id?: string;
  title: string;
  status: "running" | "ok" | "error";
  detail: string;
  arguments: string;
  result: string;
}

interface Props {
  module: {
    id: string;
    name: string;
    version: string;
  };
}

type RequestOptions = Omit<RequestInit, "body"> & { json?: unknown };

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

function localId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `local-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function readSse(
  response: Response,
  onEvent: (event: string, data: Record<string, unknown>) => void,
): Promise<void> {
  if (!response.body) {
    throw new Error("Сервер не вернул поток ответа");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(
      /\r\n/g,
      "\n",
    );

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");

      let event = "message";
      const dataLines: string[] = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) {
          event = line.slice("event:".length).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice("data:".length).trimStart());
        }
      }
      if (dataLines.length === 0) continue;
      try {
        const parsed = JSON.parse(dataLines.join("\n"));
        if (parsed && typeof parsed === "object") {
          onEvent(event, parsed as Record<string, unknown>);
        }
      } catch {
        // Некорректный фрагмент пропускаем: поток не должен ломать UI.
      }
    }
  }
}

export default function ChatModule({ module }: Props) {
  const [info, setInfo] = useState<ChatInfo | null>(null);
  const [chats, setChats] = useState<ChatRow[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [messages, setMessages] = useState<MessageRow[]>([]);
  const [draft, setDraft] = useState("");
  const [assistantDraft, setAssistantDraft] = useState("");
  const [thinkingDraft, setThinkingDraft] = useState("");
  const [toolActivity, setToolActivity] = useState<ToolActivity[]>([]);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadChats = useCallback(
    async (archived: boolean) => {
      const data = await request<{ chats: ChatRow[] }>(
        `/api/chat/chats?archived=${archived ? "true" : "false"}`,
      );
      setChats(data.chats);
      setCurrentId((previous) => {
        if (previous && data.chats.some((chat) => chat.id === previous)) {
          return previous;
        }
        return data.chats[0]?.id ?? null;
      });
    },
    [],
  );

  const loadMessages = useCallback(async (chatId: string) => {
    const data = await request<{ messages: MessageRow[] }>(
      `/api/chat/chats/${encodeURIComponent(chatId)}/messages`,
    );
    setMessages(data.messages);
  }, []);

  const refreshInfo = useCallback(async () => {
    const infoData = await request<ChatInfo>("/api/chat/info");
    setInfo(infoData);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    refreshInfo()
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshInfo]);

  useEffect(() => {
    let cancelled = false;
    setToolActivity([]);
    loadChats(showArchived).catch((cause: unknown) => {
      if (!cancelled) {
        setError(cause instanceof Error ? cause.message : "Ошибка загрузки чатов");
      }
    });
    return () => {
      cancelled = true;
    };
  }, [loadChats, showArchived]);

  useEffect(() => {
    if (!currentId) {
      setMessages([]);
      setToolActivity([]);
      return;
    }
    let cancelled = false;
    setToolActivity([]);
    loadMessages(currentId).catch((cause: unknown) => {
      if (!cancelled) {
        setError(cause instanceof Error ? cause.message : "Ошибка загрузки чата");
      }
    });
    return () => {
      cancelled = true;
    };
  }, [currentId, loadMessages]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages, assistantDraft, thinkingDraft, toolActivity]);

  async function createChat(): Promise<string> {
    const chat = await request<ChatRow>("/api/chat/chats", {
      method: "POST",
      json: { title: "Новый чат" },
    });
    setShowArchived(false);
    setChats((previous) => [chat, ...previous]);
    setCurrentId(chat.id);
    return chat.id;
  }

  async function renameChat(chat: ChatRow) {
    const title = window.prompt("Новое название чата", chat.title)?.trim();
    if (!title || title === chat.title) return;
    setError(null);
    try {
      const updated = await request<ChatRow>(
        `/api/chat/chats/${encodeURIComponent(chat.id)}`,
        { method: "PATCH", json: { title } },
      );
      setChats((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item)),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка переименования");
    }
  }

  async function toggleArchive(chat: ChatRow) {
    setError(null);
    setNotice(null);
    try {
      await request<ChatRow>(`/api/chat/chats/${encodeURIComponent(chat.id)}`, {
        method: "PATCH",
        json: { archived: !showArchived },
      });
      setChats((previous) => previous.filter((item) => item.id !== chat.id));
      if (currentId === chat.id) setCurrentId(null);
      setNotice(
        showArchived ? "Чат возвращён из архива." : "Чат перемещён в архив.",
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка архивации");
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if (!content || sending) return;

    setSending(true);
    setError(null);
    setNotice(null);
    setDraft("");
    setAssistantDraft("");
    setThinkingDraft("");
    setToolActivity([]);
    let activeChatId = currentId;
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const chatId = currentId ?? (await createChat());
      activeChatId = chatId;
      const optimistic: MessageRow = {
        id: localId(),
        role: "user",
        content,
        created_at: new Date().toISOString(),
      };
      setMessages((previous) => [...previous, optimistic]);

      const token = window.__HOME_AI_CSRF__ ?? "";
      const response = await fetch(
        `/api/chat/chats/${encodeURIComponent(chatId)}/messages`,
        {
          method: "POST",
          credentials: "include",
          cache: "no-store",
          signal: controller.signal,
          headers: {
            "Content-Type": "application/json",
            Accept: "text/event-stream",
            "X-CSRF-Token": token,
          },
          body: JSON.stringify({ content }),
        },
      );

      if (!response.ok) {
        let detail = `Ошибка запроса (${response.status})`;
        try {
          const problem = (await response.json()) as { detail?: string };
          if (problem.detail) detail = problem.detail;
        } catch {
          // Тело ошибки может быть не JSON.
        }
        throw new Error(detail);
      }

      let answer = "";
      const stream = { error: null as string | null };
      await readSse(response, (name, data) => {
        if (name === "token" && typeof data.content === "string") {
          answer += data.content;
          setAssistantDraft(answer);
        } else if (name === "thinking" && typeof data.content === "string") {
          setThinkingDraft((previous) => previous + data.content);
        } else if (name === "tool" && typeof data.name === "string") {
          const status: ToolActivity["status"] =
            data.status === "ok" || data.status === "error"
              ? data.status
              : "running";
          const callId =
            typeof data.call_id === "string" && data.call_id
              ? data.call_id
              : `${data.name}-${Date.now()}`;
          const entry: ToolActivity = {
            call_id: callId,
            name: data.name,
            source_id:
              typeof data.source_id === "string" ? data.source_id : undefined,
            title: typeof data.title === "string" ? data.title : data.name,
            status,
            detail: typeof data.detail === "string" ? data.detail : "",
            arguments:
              typeof data.arguments === "string" ? data.arguments : "",
            result: typeof data.result === "string" ? data.result : "",
          };
          setToolActivity((previous) => {
            const next = [...previous];
            const index = next.findIndex((item) => item.call_id === callId);
            if (index === -1) next.push(entry);
            else next[index] = entry;
            return next;
          });
        } else if (name === "notice" && typeof data.detail === "string") {
          setNotice(data.detail);
        } else if (name === "error") {
          stream.error =
            typeof data.detail === "string"
              ? data.detail
              : "Ollama вернула ошибку";
        }
      });

      if (answer.trim()) {
        setMessages((previous) => [
          ...previous,
          {
            id: localId(),
            role: "assistant",
            content: answer,
            created_at: new Date().toISOString(),
          },
        ]);
      }
      if (stream.error) setError(stream.error);

      // Перечитываем историю: сервер хранит канонические id и заголовок.
      await Promise.all([loadMessages(chatId), loadChats(showArchived)]);
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") {
        setNotice("Генерация остановлена.");
        // Сервер сохраняет уже полученную часть ответа в отдельной
        // транзакции — даём ему завершить запись и перечитываем историю.
        await new Promise((resolve) => window.setTimeout(resolve, 400));
        try {
          if (activeChatId) await loadMessages(activeChatId);
          await loadChats(showArchived);
        } catch {
          // Ошибка обновления не должна скрывать сообщение об остановке.
        }
      } else {
        setError(cause instanceof Error ? cause.message : "Ошибка отправки");
        try {
          await loadChats(showArchived);
          if (activeChatId) await loadMessages(activeChatId);
        } catch {
          // Ошибка обновления не должна скрывать исходную.
        }
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setAssistantDraft("");
      setThinkingDraft("");
      setSending(false);
    }
  }

  function stopGeneration() {
    abortRef.current?.abort();
  }

  async function deleteChat(chat: ChatRow) {
    if (!window.confirm(`Удалить чат «${chat.title}»?`)) return;
    setError(null);
    setNotice(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/chat/chats/${encodeURIComponent(chat.id)}`,
        { method: "DELETE" },
      );
      setNotice(
        `Создан запрос ${confirmation.id}. Чат удалится после подтверждения.`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    }
  }

  async function clearHistory() {
    if (!window.confirm("Удалить всю историю чата? Это действие необратимо.")) {
      return;
    }
    setError(null);
    setNotice(null);
    try {
      const confirmation = await request<{ id: string }>("/api/chat/clear", {
        method: "POST",
        json: {},
      });
      setNotice(
        `Создан запрос ${confirmation.id}. История удалится после подтверждения.`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    }
  }

  function onComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  const card =
    "rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900";
  const currentChat = chats.find((chat) => chat.id === currentId) ?? null;

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Локальная модель {info?.model ?? "…"} через Ollama. История хранится
            только в вашей SQLite.
            {info?.thinking
              ? " Включён режим размышлений: первый токен может появиться не сразу."
              : ""}
            {info?.tools_enabled
              ? ` Доступны данные модулей: ${info.tools?.length ?? 0} инструментов чтения.`
              : " Доступ к данным модулей отключён в настройках."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => {
              setError(null);
              setNotice(null);
              void createChat().catch((cause: unknown) =>
                setError(
                  cause instanceof Error ? cause.message : "Ошибка создания чата",
                ),
              );
            }}
            className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900"
          >
            Новый чат
          </button>
          <button
            type="button"
            onClick={() => void clearHistory()}
            className="rounded-lg border border-red-300 px-3 py-2 text-sm font-medium text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
          >
            Очистить историю
          </button>
        </div>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
          {notice}
        </div>
      ) : null}

      {info && info.status !== "ready" ? (
        <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          <div className="font-medium">
            {info.status === "ollama_unavailable"
              ? "Ollama недоступна"
              : info.status === "model_missing"
                ? "Модель не найдена"
                : "Модель не выбрана"}
          </div>
          <p className="mt-1">
            {info.status === "ollama_unavailable"
              ? "Запустите Ollama и обновите статус. Остальные модули работают."
              : info.status === "model_missing"
                ? "Загрузите модель командой:"
                : "Укажите модель Ollama в настройках модуля чата."}
          </p>
          {info.status === "model_missing" && info.model ? (
            <code className="mt-1 inline-block rounded bg-amber-100 px-2 py-1 font-mono text-xs dark:bg-amber-900/60">
              ollama pull {info.model}
            </code>
          ) : null}
          {info.available_models && info.available_models.length > 0 ? (
            <p className="mt-1 text-xs">
              Доступны: {info.available_models.slice(0, 8).join(", ")}
            </p>
          ) : null}
          <button
            type="button"
            onClick={() => {
              setError(null);
              void refreshInfo().catch((cause: unknown) =>
                setError(
                  cause instanceof Error ? cause.message : "Ошибка проверки",
                ),
              );
            }}
            className="mt-2 rounded-lg border border-amber-400 px-2.5 py-1 text-xs font-medium hover:bg-amber-100 dark:border-amber-800 dark:hover:bg-amber-900/60"
          >
            Проверить снова
          </button>
        </div>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className={`${card} p-3`}>
          <div className="flex items-center justify-between px-1 pb-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              {showArchived ? "Архив" : "Чаты"}
            </span>
            <button
              type="button"
              onClick={() => setShowArchived((value) => !value)}
              className="rounded px-1.5 py-0.5 text-[11px] font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white"
            >
              {showArchived ? "Активные" : "Архив"}
            </button>
          </div>
          <div className="max-h-[60vh] space-y-1 overflow-y-auto">
            {chats.map((chat) => (
              <div
                key={chat.id}
                className={[
                  "group flex items-center gap-1 rounded-lg",
                  chat.id === currentId
                    ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                    : "hover:bg-slate-100 dark:hover:bg-slate-800",
                ].join(" ")}
              >
                <button
                  type="button"
                  onClick={() => setCurrentId(chat.id)}
                  className="min-w-0 flex-1 truncate px-3 py-2 text-left text-sm"
                  title={chat.title}
                >
                  {chat.title}
                </button>
                <button
                  type="button"
                  onClick={() => void renameChat(chat)}
                  className="rounded p-1 text-slate-500 opacity-0 transition-opacity hover:bg-slate-200 hover:text-slate-900 group-hover:opacity-100 dark:hover:bg-slate-700 dark:hover:text-white"
                  aria-label={`Переименовать чат ${chat.title}`}
                  title="Переименовать"
                >
                  <PencilIcon />
                </button>
                <button
                  type="button"
                  onClick={() => void toggleArchive(chat)}
                  className="rounded p-1 text-slate-500 opacity-0 transition-opacity hover:bg-slate-200 hover:text-slate-900 group-hover:opacity-100 dark:hover:bg-slate-700 dark:hover:text-white"
                  aria-label={
                    showArchived
                      ? `Вернуть чат ${chat.title} из архива`
                      : `Архивировать чат ${chat.title}`
                  }
                  title={showArchived ? "Вернуть из архива" : "В архив"}
                >
                  {showArchived ? (
                    <ArchiveRestoreIcon />
                  ) : (
                    <ArchiveIcon />
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => void deleteChat(chat)}
                  className="mr-1 rounded px-2 py-1 text-xs opacity-0 transition-opacity hover:bg-red-100 hover:text-red-700 group-hover:opacity-100 dark:hover:bg-red-950 dark:hover:text-red-300"
                  aria-label={`Удалить чат ${chat.title}`}
                >
                  ×
                </button>
              </div>
            ))}
            {!loading && chats.length === 0 ? (
              <p className="px-2 py-6 text-center text-sm text-slate-500">
                Чатов пока нет.
              </p>
            ) : null}
          </div>
        </aside>

        <div className={`${card} flex min-h-[60vh] flex-col`}>
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-800">
            <div className="min-w-0 truncate text-sm font-medium">
              {currentChat?.title ?? "Новый диалог"}
            </div>
            <div className="text-xs text-slate-400">
              история: {info?.max_history ?? "…"} сообщений
            </div>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto p-4">
            {messages.length === 0 && !assistantDraft && toolActivity.length === 0 ? (
              <div className="flex h-full items-center justify-center text-center text-sm text-slate-500">
                <div>
                  <p>Задайте вопрос локальной модели.</p>
                  <p className="mt-1 text-xs">
                    Например: «Почему сервер стал недоступен?»
                  </p>
                </div>
              </div>
            ) : null}

            {messages.map((message) => (
              <div
                key={message.id}
                className={
                  message.role === "user"
                    ? "ml-auto max-w-[85%] rounded-2xl rounded-br-sm bg-slate-900 px-4 py-2 text-sm text-white dark:bg-slate-100 dark:text-slate-900"
                    : "mr-auto max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-2 text-sm text-slate-800 dark:bg-slate-800 dark:text-slate-100"
                }
              >
                {message.content}
              </div>
            ))}

            {toolActivity.length > 0 ? (
              <div className="mr-auto max-w-[85%] rounded-2xl rounded-bl-sm border border-slate-200 bg-slate-50 px-4 py-2 text-sm dark:border-slate-700 dark:bg-slate-900">
                <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
                  Данные модулей
                </div>
                <ul className="mt-1 space-y-1">
                  {toolActivity.map((item) => (
                    <li key={item.call_id} className="flex items-start gap-2">
                      <span
                        className={
                          item.status === "error"
                            ? "text-red-500"
                            : item.status === "ok"
                              ? "text-emerald-500"
                              : "animate-pulse text-slate-400"
                        }
                        aria-hidden="true"
                      >
                        {item.status === "error"
                          ? "✕"
                          : item.status === "ok"
                            ? "✓"
                            : "…"}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="font-medium">
                          {item.source_id ? `[${item.source_id}] ` : ""}
                          {item.title}
                        </span>
                        {item.detail ? (
                          <span className="text-slate-500"> — {item.detail}</span>
                        ) : null}
                        {item.arguments || item.result ? (
                          <details className="mt-1 text-xs">
                            <summary className="cursor-pointer text-slate-500 hover:text-slate-800 dark:hover:text-slate-200">
                              параметры и ответ
                            </summary>
                            {item.arguments ? (
                              <>
                                <div className="mt-1 text-[10px] uppercase tracking-wide text-slate-400">
                                  Аргументы
                                </div>
                                <pre className="max-h-40 overflow-auto rounded bg-slate-950 p-2 text-[10px] text-slate-200">
                                  {item.arguments}
                                </pre>
                              </>
                            ) : null}
                            {item.result ? (
                              <>
                                <div className="mt-1 text-[10px] uppercase tracking-wide text-slate-400">
                                  Результат
                                </div>
                                <pre className="max-h-52 overflow-auto rounded bg-slate-950 p-2 text-[10px] text-slate-200">
                                  {item.result}
                                </pre>
                              </>
                            ) : null}
                          </details>
                        ) : null}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {thinkingDraft ? (
              <details
                open
                className="mr-auto max-w-[85%] rounded-2xl rounded-bl-sm border border-dashed border-slate-300 px-4 py-2 text-sm text-slate-500 dark:border-slate-700"
              >
                <summary className="cursor-pointer select-none text-xs font-medium uppercase tracking-wide">
                  Размышления модели
                </summary>
                <p className="mt-2 whitespace-pre-wrap">{thinkingDraft}</p>
              </details>
            ) : null}

            {assistantDraft ? (
              <div className="mr-auto max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-2 text-sm text-slate-800 dark:bg-slate-800 dark:text-slate-100">
                {assistantDraft}
                <span className="ml-0.5 animate-pulse">▍</span>
              </div>
            ) : null}

            {sending && !assistantDraft && !thinkingDraft ? (
              <div className="mr-auto rounded-2xl bg-slate-100 px-4 py-2 text-sm text-slate-500 dark:bg-slate-800">
                {toolActivity.some((item) => item.status === "running")
                  ? "Модель запрашивает данные модулей…"
                  : info?.thinking
                    ? "Модель размышляет…"
                    : "Модель думает…"}
              </div>
            ) : null}
            <div ref={endRef} />
          </div>

          <form
            onSubmit={send}
            className="border-t border-slate-200 p-3 dark:border-slate-800"
          >
            <div className="flex items-end gap-2">
              <textarea
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={onComposerKeyDown}
                rows={2}
                maxLength={8000}
                placeholder="Сообщение… Enter — отправить, Shift+Enter — новая строка"
                className="min-h-[44px] flex-1 resize-y rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950"
              />
              {sending ? (
                <button
                  type="button"
                  onClick={stopGeneration}
                  className="inline-flex items-center gap-2 rounded-lg border border-red-300 px-3 py-2 text-sm font-medium text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
                >
                  <StopIcon />
                  Остановить
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!draft.trim()}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
                >
                  Отправить
                </button>
              )}
            </div>
          </form>
        </div>
      </div>

      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}
    </section>
  );
}
