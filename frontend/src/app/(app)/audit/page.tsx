"use client";

import { Download, Loader2, RefreshCw } from "lucide-react";
import * as React from "react";

import { apiRequest } from "@/lib/api";

interface AuditItem {
  id: number;
  created_at: string;
  correlation_id: string | null;
  user_id: string | null;
  username: string | null;
  module_id: string | null;
  action: string;
  target: string | null;
  access_level: string | null;
  result: "success" | "denied" | "error";
  status_code: number | null;
  request: Record<string, unknown> | null;
  details: Record<string, unknown> | null;
  error: string | null;
  duration_ms: number | null;
  confirmation_id: string | null;
  ip_address: string | null;
  user_agent: string | null;
}

interface AuditResponse {
  items: AuditItem[];
  total: number;
  limit: number;
  offset: number;
}

const RESULT_STYLES: Record<string, string> = {
  success:
    "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  denied:
    "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100",
  error:
    "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200",
};

const PAGE_SIZE = 50;

function dateBoundary(value: string, endOfDay: boolean): string {
  if (!value) return "";
  return endOfDay ? `${value}T23:59:59Z` : `${value}T00:00:00Z`;
}

export default function AuditPage() {
  const [items, setItems] = React.useState<AuditItem[]>([]);
  const [total, setTotal] = React.useState(0);
  const [offset, setOffset] = React.useState(0);
  const [result, setResult] = React.useState("");
  const [moduleId, setModuleId] = React.useState("");
  const [action, setAction] = React.useState("");
  const [username, setUsername] = React.useState("");
  const [dateFrom, setDateFrom] = React.useState("");
  const [dateTo, setDateTo] = React.useState("");
  const [loading, setLoading] = React.useState(true);
  const [exporting, setExporting] = React.useState<"csv" | "json" | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const filterQuery = React.useCallback(() => {
    const query = new URLSearchParams();
    if (result) query.set("result", result);
    if (moduleId.trim()) query.set("module_id", moduleId.trim());
    if (action.trim()) query.set("action", action.trim());
    if (username.trim()) query.set("username", username.trim());
    if (dateFrom) query.set("from", dateBoundary(dateFrom, false));
    if (dateTo) query.set("to", dateBoundary(dateTo, true));
    return query;
  }, [result, moduleId, action, username, dateFrom, dateTo]);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const query = filterQuery();
      query.set("limit", String(PAGE_SIZE));
      query.set("offset", String(offset));
      const data = await apiRequest<AuditResponse>(`/api/audit?${query.toString()}`);
      setItems(data.items);
      setTotal(data.total);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось загрузить аудит",
      );
    } finally {
      setLoading(false);
    }
  }, [filterQuery, offset]);

  React.useEffect(() => {
    void load();
  }, [load]);

  function applyFilters(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setOffset(0);
    void load();
  }

  function applyUserFilter(value: string | null) {
    setUsername(value ?? "");
    setOffset(0);
  }

  async function exportAudit(format: "csv" | "json") {
    setExporting(format);
    setError(null);
    try {
      const query = filterQuery();
      query.set("format", format);
      query.set("limit", "50000");
      const response = await fetch(`/api/audit/export?${query.toString()}`, {
        credentials: "include",
        cache: "no-store",
      });
      if (!response.ok) {
        let detail = `Ошибка экспорта (${response.status})`;
        try {
          const problem = (await response.json()) as { detail?: string };
          if (problem.detail) detail = problem.detail;
        } catch {
          // Тело ошибки может быть не JSON.
        }
        throw new Error(detail);
      }
      const blob = await response.blob();
      const stamp = new Date().toISOString().replace(/[:T]/g, "-").slice(0, 19);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `audit-${stamp}.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка экспорта");
    } finally {
      setExporting(null);
    }
  }

  const input =
    "rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950";

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Журнал аудита</h1>
          <p className="mt-1 text-sm text-slate-500">
            Append-only: записи нельзя изменить или удалить. Всего: {total}.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void exportAudit("csv")}
            disabled={exporting !== null}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-900"
          >
            <Download size={15} aria-hidden="true" />
            {exporting === "csv" ? "Экспорт…" : "CSV"}
          </button>
          <button
            type="button"
            onClick={() => void exportAudit("json")}
            disabled={exporting !== null}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-900"
          >
            <Download size={15} aria-hidden="true" />
            {exporting === "json" ? "Экспорт…" : "JSON"}
          </button>
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white dark:border-slate-700 dark:hover:bg-slate-900"
          >
            <RefreshCw size={15} aria-hidden="true" />
            Обновить
          </button>
        </div>
      </header>

      <form
        onSubmit={applyFilters}
        className="grid gap-2 rounded-xl border border-slate-200 bg-white p-3 sm:grid-cols-2 lg:grid-cols-4 dark:border-slate-800 dark:bg-slate-900"
      >
        <input
          value={moduleId}
          onChange={(event) => setModuleId(event.target.value)}
          placeholder="Модуль"
          maxLength={32}
          className={input}
        />
        <input
          value={action}
          onChange={(event) => setAction(event.target.value)}
          placeholder="Действие"
          maxLength={128}
          className={input}
        />
        <input
          value={username}
          onChange={(event) => setUsername(event.target.value)}
          placeholder="Пользователь"
          maxLength={64}
          className={input}
        />
        <select
          value={result}
          onChange={(event) => setResult(event.target.value)}
          className={input}
        >
          <option value="">Любой результат</option>
          <option value="success">success</option>
          <option value="denied">denied</option>
          <option value="error">error</option>
        </select>
        <label className="flex items-center gap-2 text-xs text-slate-500">
          С
          <input
            type="date"
            value={dateFrom}
            onChange={(event) => setDateFrom(event.target.value)}
            className={`${input} flex-1`}
          />
        </label>
        <label className="flex items-center gap-2 text-xs text-slate-500">
          По
          <input
            type="date"
            value={dateTo}
            onChange={(event) => setDateTo(event.target.value)}
            className={`${input} flex-1`}
          />
        </label>
        <button
          type="submit"
          className="rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-semibold text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
        >
          Применить
        </button>
        <button
          type="button"
          onClick={() => {
            setModuleId("");
            setAction("");
            setUsername("");
            setResult("");
            setDateFrom("");
            setDateTo("");
            setOffset(0);
          }}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          Сбросить
        </button>
      </form>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}

      {loading && items.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <Loader2 className="animate-spin" size={16} aria-hidden="true" />
          Загрузка…
        </div>
      ) : null}

      {!loading && items.length === 0 && !error ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500 dark:border-slate-700">
          Записей нет.
        </div>
      ) : null}

      <div className="overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-left text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500 dark:bg-slate-900">
            <tr>
              <th className="px-3 py-2">Время</th>
              <th className="px-3 py-2">Пользователь</th>
              <th className="px-3 py-2">Модуль / действие</th>
              <th className="px-3 py-2">Результат</th>
              <th className="px-3 py-2">Детали</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-950">
            {items.map((item) => (
              <tr key={item.id} className="align-top">
                <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">
                  {new Date(item.created_at).toLocaleString("ru-RU")}
                  <div className="font-mono text-[10px] text-slate-400">
                    #{item.id}
                  </div>
                </td>
                <td className="px-3 py-2 text-xs">
                  {item.username ? (
                    <button
                      type="button"
                      onClick={() => applyUserFilter(item.username)}
                      title="Показать только действия этого пользователя"
                      className="hover:text-sky-700 hover:underline dark:hover:text-sky-300"
                    >
                      {item.username}
                    </button>
                  ) : (
                    "—"
                  )}
                  {item.ip_address ? (
                    <div className="font-mono text-[10px] text-slate-400">
                      {item.ip_address}
                    </div>
                  ) : null}
                </td>
                <td className="px-3 py-2 text-xs">
                  <div className="font-medium">{item.action}</div>
                  <div className="font-mono text-[10px] text-slate-400">
                    {item.module_id ?? "core"}
                    {item.target ? ` · ${item.target}` : ""}
                  </div>
                </td>
                <td className="px-3 py-2">
                  <span
                    className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${RESULT_STYLES[item.result]}`}
                  >
                    {item.result}
                  </span>
                  {item.status_code ? (
                    <div className="mt-1 text-[10px] text-slate-400">
                      HTTP {item.status_code}
                    </div>
                  ) : null}
                </td>
                <td className="max-w-md px-3 py-2 text-xs">
                  {item.error ? (
                    <div className="break-words text-red-700 dark:text-red-300">
                      {item.error}
                    </div>
                  ) : null}
                  {item.details ? (
                    <details>
                      <summary className="cursor-pointer text-slate-500 hover:text-slate-800 dark:hover:text-slate-200">
                        details
                      </summary>
                      <pre className="mt-1 max-h-52 overflow-auto rounded bg-slate-950 p-2 text-[10px] text-slate-200">
                        {JSON.stringify(item.details, null, 2)}
                      </pre>
                    </details>
                  ) : null}
                  {item.request ? (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-slate-500 hover:text-slate-800 dark:hover:text-slate-200">
                        request
                      </summary>
                      <pre className="mt-1 max-h-52 overflow-auto rounded bg-slate-950 p-2 text-[10px] text-slate-200">
                        {JSON.stringify(item.request, null, 2)}
                      </pre>
                    </details>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex items-center justify-between text-xs text-slate-500">
        <span>
          Показано {items.length} из {total}
        </span>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            className="rounded-lg border border-slate-300 px-3 py-1.5 disabled:opacity-40 dark:border-slate-700"
          >
            Назад
          </button>
          <button
            type="button"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 disabled:opacity-40 dark:border-slate-700"
          >
            Вперёд
          </button>
        </div>
      </div>
    </div>
  );
}
