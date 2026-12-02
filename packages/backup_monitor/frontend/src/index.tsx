"use client";

import { useCallback, useEffect, useState } from "react";

interface BackupItem {
  name: string;
  created_at: string;
  created_at_source: "sidecar" | "file";
  age_hours: number;
  stale: boolean;
  size: number;
  reason: string;
  metadata_status: "ok" | "missing" | "invalid" | "size_mismatch";
}

interface MonitorStatus {
  state: "missing" | "fresh" | "stale";
  threshold_hours: number;
  count: number;
  listed_count: number;
  total_bytes: number;
  retention: number;
  latest: BackupItem | null;
  items: BackupItem[];
}

interface Verification {
  name: string;
  checked_at: string;
  state: "ok" | "checksum_missing" | "checksum_mismatch" | "sqlite_failed";
  ok: boolean;
  sqlite_valid: boolean;
  checksum_status: "match" | "mismatch" | "missing" | "error";
  metadata_status: BackupItem["metadata_status"];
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

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} Б`;
  const units = ["КиБ", "МиБ", "ГиБ", "ТиБ"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value)} ${units[unit]}`;
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : new Intl.DateTimeFormat("ru-RU", {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
}

function formatAge(hours: number): string {
  if (hours < 24) return `${Math.max(0, Math.floor(hours))} ч.`;
  const days = hours / 24;
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(days)} дн.`;
}

function reasonLabel(reason: string): string {
  const labels: Record<string, string> = {
    manual: "Создана вручную",
    import: "Импортирована",
    "pre-restore": "Страховочная перед восстановлением",
    legacy: "Старая страховочная копия",
    unknown: "Причина неизвестна",
  };
  return labels[reason] ?? reason;
}

function metadataLabel(value: BackupItem["metadata_status"]): string {
  const labels: Record<BackupItem["metadata_status"], string> = {
    ok: "Метаданные в порядке",
    missing: "Нет sidecar JSON",
    invalid: "Метаданные повреждены",
    size_mismatch: "Размер не совпадает с метаданными",
  };
  return labels[value];
}

function verificationLabel(result: Verification): string {
  if (result.state === "ok") return "SQLite и SHA-256 в порядке";
  if (result.state === "checksum_missing") return "SQLite в порядке, SHA-256 отсутствует";
  if (result.state === "checksum_mismatch") return "SHA-256 не совпадает";
  return "SQLite не прошла проверку";
}

export default function BackupMonitorModule({ module }: Props) {
  const [status, setStatus] = useState<MonitorStatus | null>(null);
  const [checks, setChecks] = useState<Record<string, Verification>>({});
  const [checking, setChecking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setStatus(await request<MonitorStatus>("/api/backup_monitor/status"));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось загрузить список копий");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function verify(item: BackupItem) {
    setChecking(item.name);
    setError(null);
    try {
      const result = await request<Verification>(
        `/api/backup_monitor/verify/${encodeURIComponent(item.name)}`,
      );
      setChecks((current) => ({ ...current, [item.name]: result }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось проверить копию");
    } finally {
      setChecking(null);
    }
  }

  const card =
    "rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900";
  const label = "text-xs uppercase tracking-wide text-slate-400";
  const th =
    "px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500";
  const td = "px-4 py-3 align-top";
  const freshness = {
    missing: { text: "Копий нет", tone: "text-rose-700 dark:text-rose-300" },
    stale: { text: "Последняя копия устарела", tone: "text-amber-700 dark:text-amber-300" },
    fresh: { text: "Последняя копия свежая", tone: "text-emerald-700 dark:text-emerald-300" },
  } as const;

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Только чтение: модуль не создаёт, не удаляет и не восстанавливает копии.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          Обновить
        </button>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}

      {status ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className={card}>
              <div className={label}>Свежесть</div>
              <div className={`mt-1 font-semibold ${freshness[status.state].tone}`}>
                {freshness[status.state].text}
              </div>
              <div className="mt-1 text-xs text-slate-400">
                Порог: {status.threshold_hours} ч.
              </div>
            </div>
            <div className={card}>
              <div className={label}>Последняя копия</div>
              <div className="mt-1 font-medium">
                {status.latest ? formatAge(status.latest.age_hours) + " назад" : "—"}
              </div>
              <div className="mt-1 text-xs text-slate-400">
                {status.latest ? formatDate(status.latest.created_at) : "Нет данных"}
              </div>
            </div>
            <div className={card}>
              <div className={label}>Копии</div>
              <div className="mt-1 text-lg font-semibold">{status.count}</div>
              <div className="mt-1 text-xs text-slate-400">
                После создания новой копии оставляется до {status.retention}
              </div>
            </div>
            <div className={card}>
              <div className={label}>Общий размер</div>
              <div className="mt-1 text-lg font-semibold">
                {formatBytes(status.total_bytes)}
              </div>
              <div className="mt-1 text-xs text-slate-400">В каталоге резервных копий</div>
            </div>
          </div>

          {status.state !== "fresh" ? (
            <div
              className={
                status.state === "missing"
                  ? "rounded-xl border border-rose-300 bg-rose-50 p-4 text-sm text-rose-900 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-100"
                  : "rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100"
              }
            >
              {status.state === "missing"
                ? "Создайте первую резервную копию в «Настройки» → «Резервные копии»."
                : "Создайте новую копию в «Настройки» → «Резервные копии»."}
            </div>
          ) : null}

          <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
            <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
              <thead className="bg-slate-50 dark:bg-slate-900">
                <tr>
                  {["Копия", "Создана", "Размер", "Причина", "Метаданные", "Проверка"].map(
                    (title) => (
                      <th key={title} className={th}>
                        {title}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {status.items.map((item) => {
                  const check = checks[item.name];
                  return (
                    <tr key={item.name}>
                      <td className={`${td} min-w-56`}>
                        <div className="break-all font-mono text-xs">{item.name}</div>
                        <div className="mt-1 text-[11px] text-slate-400">
                          {formatAge(item.age_hours)} назад
                          {item.stale ? " · устарела" : ""}
                        </div>
                      </td>
                      <td className={td}>
                        {formatDate(item.created_at)}
                        {item.created_at_source === "file" ? (
                          <div className="mt-1 text-[10px] text-amber-600 dark:text-amber-400">
                            Время файла, sidecar недоступен
                          </div>
                        ) : null}
                      </td>
                      <td className={`${td} whitespace-nowrap`}>{formatBytes(item.size)}</td>
                      <td className={td}>{reasonLabel(item.reason)}</td>
                      <td className={td}>
                        <span
                          className={
                            item.metadata_status === "ok"
                              ? "text-emerald-700 dark:text-emerald-300"
                              : "text-amber-700 dark:text-amber-300"
                          }
                        >
                          {metadataLabel(item.metadata_status)}
                        </span>
                      </td>
                      <td className={`${td} min-w-56`}>
                        <button
                          type="button"
                          onClick={() => void verify(item)}
                          disabled={checking !== null}
                          className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                        >
                          {checking === item.name ? "Проверка…" : "Проверить"}
                        </button>
                        {check ? (
                          <div
                            className={`mt-2 text-xs ${check.ok ? "text-emerald-700 dark:text-emerald-300" : "text-amber-700 dark:text-amber-300"}`}
                          >
                            {verificationLabel(check)}
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
                {!loading && status.items.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                      Резервных копий пока нет.
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
          {status.count > status.listed_count ? (
            <p className="text-xs text-slate-500">
              Показаны последние {status.listed_count} из {status.count} копий.
            </p>
          ) : null}
        </>
      ) : null}

      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}
    </section>
  );
}
