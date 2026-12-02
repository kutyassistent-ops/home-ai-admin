"use client";

/**
 * База знаний: загрузка документов и файлов, семантический поиск,
 * переиндексация и просмотр фрагментов. Индексация выполняется после
 * подтверждения: эмбеддинги считает локальная Ollama.
 */

import {
  Fragment,
  useCallback,
  useEffect,
  useState,
  type FormEvent,
} from "react";

interface Info {
  documents: number;
  chunks: number;
  embedding_model: string | null;
}

interface DocumentRow {
  id: string;
  title: string;
  source: string;
  created_at: string;
  chunks: number;
}

interface ChunkRow {
  chunk_index: number;
  content: string;
}

interface SearchResult {
  document_id: string;
  title: string;
  source: string;
  content: string;
  score: number;
}

interface Props {
  module: { id: string; name: string; version: string };
}

type RequestOptions = Omit<RequestInit, "body"> & {
  json?: unknown;
  body?: BodyInit | null;
};

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

const UPLOAD_ACCEPT = ".txt,.md,.markdown,.log,.json,.csv,.pdf";
const MAX_UPLOAD_MB = 2;

export default function RagModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [results, setResults] = useState<SearchResult[]>([]);
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [docBusy, setDocBusy] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [formMode, setFormMode] = useState<"text" | "file">("text");
  const [form, setForm] = useState({ title: "", source: "", content: "" });
  const [file, setFile] = useState<File | null>(null);
  const [fileTitle, setFileTitle] = useState("");
  const [chunksId, setChunksId] = useState<string | null>(null);
  const [chunks, setChunks] = useState<ChunkRow[]>([]);
  const [chunksTotal, setChunksTotal] = useState(0);
  const [chunksLoading, setChunksLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [infoData, docsData] = await Promise.all([
        request<Info>("/api/rag/info"),
        request<{ documents: DocumentRow[] }>("/api/rag/documents"),
      ]);
      setInfo(infoData);
      setDocuments(docsData.documents);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function resetForm() {
    setForm({ title: "", source: "", content: "" });
    setFile(null);
    setFileTitle("");
  }

  async function ingest(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>("/api/rag/documents", {
        method: "POST",
        json: {
          title: form.title.trim(),
          source: form.source.trim(),
          content: form.content,
        },
      });
      setMessage(
        `Запрос ${confirmation.id} создан. Индексация начнётся после подтверждения.`,
      );
      resetForm();
      setShowForm(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  async function upload(event: FormEvent) {
    event.preventDefault();
    if (!file) {
      setError("Выберите файл для загрузки");
      return;
    }
    if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
      setError(`Файл больше ${MAX_UPLOAD_MB} МБ. Разбейте его на части.`);
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const body = new FormData();
      body.append("file", file);
      if (fileTitle.trim()) body.append("title", fileTitle.trim());
      const confirmation = await request<{ id: string }>(
        "/api/rag/documents/upload",
        { method: "POST", body },
      );
      setMessage(
        `Файл «${file.name}» принят. Запрос ${confirmation.id} создан; индексация начнётся после подтверждения.`,
      );
      resetForm();
      setShowForm(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setBusy(false);
    }
  }

  async function reindex(document: DocumentRow) {
    if (
      !window.confirm(
        `Переиндексировать «${document.title}»? Старые фрагменты будут пересчитаны текущей моделью эмбеддингов.`,
      )
    ) {
      return;
    }
    setDocBusy(document.id);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/rag/documents/${encodeURIComponent(document.id)}/reindex`,
        { method: "POST" },
      );
      setMessage(
        `Запрос на переиндексацию ${confirmation.id} создан. Изменения — после подтверждения.`,
      );
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Ошибка переиндексации",
      );
    } finally {
      setDocBusy(null);
    }
  }

  async function remove(document: DocumentRow) {
    if (!window.confirm(`Удалить документ «${document.title}»?`)) return;
    setDocBusy(document.id);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/rag/documents/${encodeURIComponent(document.id)}`,
        { method: "DELETE" },
      );
      setMessage(`Запрос на удаление ${confirmation.id} создан.`);
      if (chunksId === document.id) {
        setChunksId(null);
        setChunks([]);
        setChunksTotal(0);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setDocBusy(null);
    }
  }

  async function toggleChunks(document: DocumentRow) {
    if (chunksId === document.id) {
      setChunksId(null);
      setChunks([]);
      setChunksTotal(0);
      return;
    }
    setChunksId(document.id);
    setChunks([]);
    setChunksTotal(0);
    setChunksLoading(true);
    setError(null);
    try {
      const data = await request<{ chunks: ChunkRow[]; total: number }>(
        `/api/rag/documents/${encodeURIComponent(document.id)}/chunks?limit=20`,
      );
      setChunks(data.chunks);
      setChunksTotal(data.total);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Ошибка загрузки фрагментов",
      );
    } finally {
      setChunksLoading(false);
    }
  }

  async function search(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    setError(null);
    try {
      const data = await request<{ results: SearchResult[] }>("/api/rag/search", {
        method: "POST",
        json: { query: query.trim() },
      });
      setResults(data.results);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка поиска");
    } finally {
      setSearching(false);
    }
  }

  const field =
    "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";
  const card =
    "rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900";
  const action =
    "rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
  const tab = (active: boolean) =>
    [
      "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
      active
        ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
        : "text-slate-500 hover:text-slate-900 dark:hover:text-white",
    ].join(" ");

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Локальные документы и поиск по смыслу. Эмбеддинги считает Ollama,
            данные остаются в SQLite.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            Обновить
          </button>
          <button
            type="button"
            onClick={() => setShowForm((value) => !value)}
            className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900"
          >
            {showForm ? "Закрыть" : "Добавить документ"}
          </button>
        </div>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}
      {message ? (
        <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
          {message}
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-3">
        <div className={card}>
          <div className="text-xs uppercase tracking-wide text-slate-400">Документы</div>
          <div className="mt-1 text-lg font-semibold">{info?.documents ?? "…"}</div>
        </div>
        <div className={card}>
          <div className="text-xs uppercase tracking-wide text-slate-400">Фрагменты</div>
          <div className="mt-1 text-lg font-semibold">{info?.chunks ?? "…"}</div>
        </div>
        <div className={card}>
          <div className="text-xs uppercase tracking-wide text-slate-400">
            Модель эмбеддингов
          </div>
          <div className="mt-1 font-mono text-sm">
            {info?.embedding_model ?? "…"}
          </div>
        </div>
      </div>

      <form onSubmit={search} className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-end gap-2">
          <label className="min-w-[240px] flex-1 text-sm">
            Поиск по базе знаний
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Например: как настроить гостевой Wi-Fi"
              className={field}
            />
          </label>
          <button
            type="submit"
            disabled={searching || !query.trim()}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
          >
            {searching ? "Поиск…" : "Найти"}
          </button>
        </div>
      </form>

      {results.length > 0 ? (
        <div className="space-y-3">
          <h2 className="text-sm font-semibold">Результаты</h2>
          {results.map((result, index) => (
            <article key={`${result.document_id}-${index}`} className={card}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-medium">{result.title}</h3>
                <span className="font-mono text-xs text-slate-400">
                  {result.score.toFixed(3)}
                </span>
              </div>
              <p className="mt-2 whitespace-pre-wrap text-sm text-slate-600 dark:text-slate-300">
                {result.content}
              </p>
            </article>
          ))}
        </div>
      ) : null}

      {showForm ? (
        <div className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-semibold">Новый документ</h2>
            <div
              role="tablist"
              aria-label="Способ добавления"
              className="flex gap-0.5 rounded-lg border border-slate-200 p-0.5 dark:border-slate-700"
            >
              <button
                type="button"
                role="tab"
                aria-selected={formMode === "text"}
                onClick={() => setFormMode("text")}
                className={tab(formMode === "text")}
              >
                Текст
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={formMode === "file"}
                onClick={() => setFormMode("file")}
                className={tab(formMode === "file")}
              >
                Файл
              </button>
            </div>
          </div>

          {formMode === "text" ? (
            <form onSubmit={ingest} className="mt-4">
              <div className="grid gap-4 md:grid-cols-2">
                <label className="text-sm">
                  Заголовок
                  <input
                    required
                    value={form.title}
                    onChange={(event) =>
                      setForm({ ...form, title: event.target.value })
                    }
                    className={field}
                  />
                </label>
                <label className="text-sm">
                  Источник
                  <input
                    placeholder="Заметка, инструкция, URL"
                    value={form.source}
                    onChange={(event) =>
                      setForm({ ...form, source: event.target.value })
                    }
                    className={field}
                  />
                </label>
              </div>
              <label className="mt-4 block text-sm">
                Текст (до 30 000 символов)
                <textarea
                  required
                  rows={8}
                  maxLength={30000}
                  value={form.content}
                  onChange={(event) =>
                    setForm({ ...form, content: event.target.value })
                  }
                  className={field}
                />
              </label>
              <button
                type="submit"
                disabled={busy}
                className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
              >
                {busy ? "Создание запроса…" : "Запросить индексацию"}
              </button>
            </form>
          ) : (
            <form onSubmit={upload} className="mt-4">
              <div className="grid gap-4 md:grid-cols-2">
                <label className="text-sm">
                  Файл
                  <input
                    type="file"
                    accept={UPLOAD_ACCEPT}
                    onChange={(event) =>
                      setFile(event.target.files?.[0] ?? null)
                    }
                    className={`${field} file:mr-3 file:rounded file:border-0 file:bg-slate-100 file:px-2 file:py-1 file:text-xs file:font-medium dark:file:bg-slate-800`}
                  />
                  <span className="mt-1 block text-xs text-slate-400">
                    TXT, MD, LOG, JSON, CSV или PDF, до {MAX_UPLOAD_MB} МБ.
                    Для PDF нужен pypdf на сервере.
                  </span>
                </label>
                <label className="text-sm">
                  Заголовок (необязательно)
                  <input
                    value={fileTitle}
                    maxLength={200}
                    placeholder="По умолчанию — имя файла"
                    onChange={(event) => setFileTitle(event.target.value)}
                    className={field}
                  />
                </label>
              </div>
              <button
                type="submit"
                disabled={busy || !file}
                className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
              >
                {busy ? "Загрузка…" : "Загрузить и запросить индексацию"}
              </button>
            </form>
          )}
        </div>
      ) : null}

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 dark:bg-slate-900">
            <tr>
              {["Заголовок", "Источник", "Фрагменты", "Создан", ""].map((title) => (
                <th
                  key={title || "actions"}
                  className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500"
                >
                  {title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {documents.map((document) => (
              <Fragment key={document.id}>
                <tr>
                  <td className="px-4 py-3 font-medium">{document.title}</td>
                  <td className="px-4 py-3 text-xs text-slate-500">
                    {document.source || "—"}
                  </td>
                  <td className="px-4 py-3">{document.chunks}</td>
                  <td className="px-4 py-3 text-xs text-slate-500">
                    {document.created_at.replace("T", " ").slice(0, 16)}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => void toggleChunks(document)}
                        className={action}
                      >
                        {chunksId === document.id ? "Скрыть" : "Фрагменты"}
                      </button>
                      <button
                        type="button"
                        disabled={docBusy === document.id}
                        onClick={() => void reindex(document)}
                        className={action}
                      >
                        {docBusy === document.id ? "…" : "Переиндексировать"}
                      </button>
                      <button
                        type="button"
                        disabled={docBusy === document.id}
                        onClick={() => void remove(document)}
                        className="rounded-lg border border-red-300 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
                      >
                        Удалить
                      </button>
                    </div>
                  </td>
                </tr>
                {chunksId === document.id ? (
                  <tr>
                    <td colSpan={5} className="bg-slate-50 px-4 py-3 dark:bg-slate-950/60">
                      {chunksLoading ? (
                        <p className="text-sm text-slate-500">Загрузка фрагментов…</p>
                      ) : chunks.length === 0 ? (
                        <p className="text-sm text-slate-500">
                          Фрагментов нет. Возможно, документ ещё не проиндексирован.
                        </p>
                      ) : (
                        <div className="space-y-2">
                          <p className="text-xs text-slate-500">
                            Показано {chunks.length} из {chunksTotal} фрагментов.
                          </p>
                          {chunks.map((chunk) => (
                            <div
                              key={chunk.chunk_index}
                              className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900"
                            >
                              <div className="text-[10px] uppercase tracking-wide text-slate-400">
                                Фрагмент #{chunk.chunk_index + 1}
                              </div>
                              <p className="mt-1 whitespace-pre-wrap text-xs text-slate-600 dark:text-slate-300">
                                {chunk.content}
                              </p>
                            </div>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            ))}
            {!loading && documents.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-8 text-center text-slate-500">
                  Документов пока нет.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}
    </section>
  );
}
