"use client";

/**
 * Панель AdGuard Home: статистика DNS и управление защитой.
 * Переключение защиты создаёт подтверждение.
 */

import { useCallback, useEffect, useState } from "react";

interface Info {
  base_url: string;
  configured: boolean;
  has_password: boolean;
}

interface TopEntry {
  name: string;
  count: number;
}

interface Status {
  running: boolean;
  protection_enabled: boolean;
  version: string | null;
  dns_port: number | null;
  http_port: number | null;
  stats: {
    dns_queries: number | null;
    blocked: number | null;
    blocked_percent: number;
    avg_processing_time: number | null;
    top_blocked: TopEntry[];
    top_clients: TopEntry[];
  };
}

interface FilterRow {
  id: number | null;
  name: string;
  enabled: boolean;
  rules_count: number | null;
  last_updated: string | null;
}

interface QueryLogItem {
  domain: string;
  query_type: string;
  client: string;
  status: string;
  reason: string;
  blocked: boolean;
  rule: string;
  time: string;
  duration_ms: number | null;
}

interface Props {
  module: { id: string; name: string; version: string };
}

type RequestOptions = Omit<RequestInit, "body"> & { json?: unknown };

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

function displayReason(reason: string): string {
  const labels: Record<string, string> = {
    FilteredBlackList: "Заблокировано фильтром",
    FilteredSafeBrowsing: "Safe Browsing",
    FilteredParental: "Родительский контроль",
    FilteredBlockedService: "Заблокированный сервис",
    FilteredInvalid: "Некорректный запрос",
    NotFilteredWhiteList: "Разрешено списком",
    NotFilteredNotFound: "Передано upstream",
    Rewrite: "Перезапись DNS",
    RewriteEtcHosts: "Запись hosts",
    RewriteRule: "Правило DNS",
    FilteredSafeSearch: "Безопасный поиск",
  };
  return labels[reason] ?? (reason || "Обработан");
}

function displayTime(value: string): string {
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp)
    ? new Intl.DateTimeFormat("ru-RU", {
        dateStyle: "short",
        timeStyle: "medium",
      }).format(timestamp)
    : value || "—";
}

export default function AdGuardModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [filters, setFilters] = useState<FilterRow[]>([]);
  const [queryLog, setQueryLog] = useState<QueryLogItem[]>([]);
  const [querySearch, setQuerySearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [queryLogError, setQueryLogError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setQueryLogError(null);
    try {
      const moduleInfo = await request<Info>("/api/adguard/info");
      setInfo(moduleInfo);
      if (!moduleInfo.configured) {
        setStatus(null);
        setFilters([]);
        setQueryLog([]);
        return;
      }
      const [statusData, filtersData] = await Promise.all([
        request<Status>("/api/adguard/status"),
        request<{ filters: FilterRow[] }>("/api/adguard/filters"),
      ]);
      setStatus(statusData);
      setFilters(filtersData.filters);
      const queryParams = new URLSearchParams({ limit: "50" });
      if (appliedSearch) queryParams.set("search", appliedSearch);
      try {
        const queryLogData = await request<{ items: QueryLogItem[] }>(
          `/api/adguard/querylog?${queryParams.toString()}`,
        );
        setQueryLog(queryLogData.items);
      } catch (cause) {
        setQueryLog([]);
        setQueryLogError(
          cause instanceof Error ? cause.message : "Не удалось загрузить DNS-журнал",
        );
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, [appliedSearch]);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggleProtection() {
    if (!status) return;
    const next = !status.protection_enabled;
    if (
      !window.confirm(
        next
          ? "Создать запрос на включение защиты AdGuard Home?"
          : "Создать запрос на выключение защиты? Вся сеть останется без DNS-фильтра.",
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        "/api/adguard/protection",
        { method: "POST", json: { enabled: next } },
      );
      setMessage(
        `Запрос ${confirmation.id} создан. Изменение применится после подтверждения.`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  const card =
    "rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900";
  const label = "text-xs uppercase tracking-wide text-slate-400";

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Локальный DNS-фильтр. Статистика только читается; изменение защиты
            требует подтверждения.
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
            disabled={busy || !info?.configured || !status}
            onClick={() => void toggleProtection()}
            className="rounded-lg border border-amber-300 px-3 py-2 text-sm font-medium text-amber-800 hover:bg-amber-50 disabled:opacity-50 dark:border-amber-900 dark:text-amber-200 dark:hover:bg-amber-950"
          >
            {status?.protection_enabled ? "Выключить защиту" : "Включить защиту"}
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

      {info && !info.configured ? (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          Укажите адрес AdGuard Home в настройках модуля на странице «Модули».
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className={card}>
          <div className={label}>Защита</div>
          <div className="mt-1 flex items-center gap-2">
            <span
              className={
                status?.protection_enabled
                  ? "h-2.5 w-2.5 rounded-full bg-emerald-500"
                  : "h-2.5 w-2.5 rounded-full bg-red-500"
              }
            />
            <span className="font-medium">
              {status ? (status.protection_enabled ? "включена" : "выключена") : "…"}
            </span>
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            {status?.version ?? info?.base_url ?? ""}
          </div>
        </div>
        <div className={card}>
          <div className={label}>DNS-запросы</div>
          <div className="mt-1 text-lg font-semibold">
            {status?.stats.dns_queries ?? "…"}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Заблокировано</div>
          <div className="mt-1 text-lg font-semibold">
            {status?.stats.blocked ?? "…"}{" "}
            <span className="text-xs font-normal text-slate-400">
              {status ? `${status.stats.blocked_percent}%` : ""}
            </span>
          </div>
        </div>
        <div className={card}>
          <div className={label}>Среднее время</div>
          <div className="mt-1 text-lg font-semibold">
            {status?.stats.avg_processing_time != null
              ? `${status.stats.avg_processing_time} с`
              : "…"}
          </div>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className={card}>
          <h2 className="text-sm font-semibold">Топ заблокированных</h2>
          <ul className="mt-3 space-y-1 text-sm">
            {(status?.stats.top_blocked ?? []).map((entry, index) => (
              <li key={`${entry.name}-${index}`} className="flex justify-between gap-3">
                <span className="truncate font-mono text-xs">{entry.name}</span>
                <span className="text-slate-400">{entry.count}</span>
              </li>
            ))}
            {status && status.stats.top_blocked.length === 0 ? (
              <li className="text-slate-400">Нет данных.</li>
            ) : null}
          </ul>
        </div>
        <div className={card}>
          <h2 className="text-sm font-semibold">Активные клиенты</h2>
          <p className="mt-1 text-xs text-slate-400">
            Больше всего DNS-запросов за период статистики.
          </p>
          <ul className="mt-3 space-y-1 text-sm">
            {(status?.stats.top_clients ?? []).map((entry, index) => (
              <li key={`${entry.name}-${index}`} className="flex justify-between gap-3">
                <span className="truncate font-mono text-xs">{entry.name}</span>
                <span className="text-slate-400">{entry.count}</span>
              </li>
            ))}
            {status && status.stats.top_clients.length === 0 ? (
              <li className="text-slate-400">Нет данных.</li>
            ) : null}
          </ul>
        </div>
        <div className={card}>
          <h2 className="text-sm font-semibold">Фильтры</h2>
          <ul className="mt-3 space-y-2 text-sm">
            {filters.map((filter) => (
              <li key={`${filter.id}-${filter.name}`} className="flex justify-between gap-3">
                <span className="truncate">
                  {filter.name}
                  {!filter.enabled ? (
                    <span className="ml-2 text-xs text-slate-400">выкл.</span>
                  ) : null}
                </span>
                <span className="shrink-0 text-xs text-slate-400">
                  {filter.rules_count ?? 0} правил
                </span>
              </li>
            ))}
            {!loading && filters.length === 0 ? (
              <li className="text-slate-400">Нет фильтров или нет подключения.</li>
            ) : null}
          </ul>
        </div>
      </div>

      <section className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold">Последние DNS-запросы</h2>
            <p className="mt-1 text-xs text-slate-400">
              До 50 записей. Журнал может содержать домены и IP-адреса клиентов.
            </p>
          </div>
          <form
            className="flex w-full max-w-md gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              const nextSearch = querySearch.trim();
              if (nextSearch === appliedSearch) void load();
              else setAppliedSearch(nextSearch);
            }}
          >
            <input
              type="search"
              value={querySearch}
              maxLength={253}
              onChange={(event) => setQuerySearch(event.target.value)}
              placeholder="Домен или IP клиента"
              aria-label="Поиск по DNS-журналу"
              className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
            />
            <button
              type="submit"
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              Найти
            </button>
          </form>
        </div>
        <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 dark:bg-slate-900">
              <tr>
                {["Время", "Клиент", "DNS-запрос", "Результат"].map((title) => (
                  <th
                    key={title}
                    className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500"
                  >
                    {title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {queryLog.map((item, index) => (
                <tr key={`${item.time}-${item.client}-${item.domain}-${index}`}>
                  <td className="whitespace-nowrap px-4 py-3 align-top text-xs text-slate-500">
                    {displayTime(item.time)}
                  </td>
                  <td className="px-4 py-3 align-top font-mono text-xs">
                    {item.client || "—"}
                  </td>
                  <td className="px-4 py-3 align-top">
                    <div className="break-all font-mono text-xs">{item.domain}</div>
                    <div className="mt-1 text-[10px] text-slate-400">
                      {item.query_type || "DNS"}
                      {item.duration_ms != null
                        ? ` · ${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(item.duration_ms)} мс`
                        : ""}
                    </div>
                  </td>
                  <td className="px-4 py-3 align-top">
                    <div
                      className={
                        item.blocked
                          ? "text-rose-600 dark:text-rose-400"
                          : "text-emerald-600 dark:text-emerald-400"
                      }
                    >
                      {displayReason(item.reason)}
                    </div>
                    {item.rule ? (
                      <div className="mt-1 break-all font-mono text-[10px] text-slate-400">
                        {item.rule}
                      </div>
                    ) : item.status ? (
                      <div className="mt-1 text-[10px] text-slate-400">{item.status}</div>
                    ) : null}
                  </td>
                </tr>
              ))}
              {!loading && queryLog.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-4 py-8 text-center text-slate-500">
                    {queryLogError ??
                      "Записей не найдено. Проверьте поисковый запрос или настройки журнала AdGuard."}
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </section>
      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}
    </section>
  );
}
