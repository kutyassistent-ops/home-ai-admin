"use client";

/**
 * Панель MikroTik: состояние RouterOS и интерфейсы.
 * Перезагрузка создаёт подтверждение, а не выполняется сразу.
 */

import { useCallback, useEffect, useState } from "react";

interface Info {
  base_url: string;
  username: string;
  verify_tls: boolean;
  configured: boolean;
}

interface Status {
  identity: string | null;
  version: string | null;
  uptime: string | null;
  cpu_load: string | null;
  free_memory: number | null;
  total_memory: number | null;
  architecture: string | null;
}

interface InterfaceRow {
  name: string;
  type: string;
  running: boolean;
  disabled: boolean;
  comment: string;
  mac_address: string | null;
  mtu: string | null;
  rx_byte: string | null;
  tx_byte: string | null;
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

export default function MikrotikModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [interfaces, setInterfaces] = useState<InterfaceRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const moduleInfo = await request<Info>("/api/mikrotik/info");
      setInfo(moduleInfo);
      if (!moduleInfo.configured) {
        setStatus(null);
        setInterfaces([]);
        return;
      }
      const [statusData, interfaceData] = await Promise.all([
        request<Status>("/api/mikrotik/status"),
        request<{ interfaces: InterfaceRow[] }>("/api/mikrotik/interfaces"),
      ]);
      setStatus(statusData);
      setInterfaces(interfaceData.interfaces);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function reboot() {
    if (
      !window.confirm(
        "Создать запрос на перезагрузку MikroTik? Связь с роутером прервётся.",
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>("/api/mikrotik/reboot", {
        method: "POST",
        json: {},
      });
      setMessage(
        `Запрос ${confirmation.id} создан. Перезагрузка начнётся после подтверждения.`,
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
            RouterOS 7 REST. Пароль задаётся в настройках модуля и хранится
            зашифрованным.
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
            disabled={busy || !info?.configured}
            onClick={() => void reboot()}
            className="rounded-lg border border-red-300 px-3 py-2 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
          >
            Перезагрузить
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
          Укажите адрес, пользователя и пароль в настройках модуля на странице
          «Модули».
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className={card}>
          <div className={label}>Устройство</div>
          <div className="mt-1 font-medium">{status?.identity ?? "…"}</div>
          <div className="mt-1 font-mono text-[11px] text-slate-400">
            {info?.base_url}
          </div>
        </div>
        <div className={card}>
          <div className={label}>RouterOS</div>
          <div className="mt-1 font-medium">{status?.version ?? "…"}</div>
          <div className="mt-1 text-[11px] text-slate-400">
            {status?.architecture ?? ""}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Uptime</div>
          <div className="mt-1">{status?.uptime ?? "…"}</div>
        </div>
        <div className={card}>
          <div className={label}>CPU</div>
          <div className="mt-1">{status?.cpu_load != null ? `${status.cpu_load}%` : "…"}</div>
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 dark:bg-slate-900">
            <tr>
              {["Интерфейс", "Тип", "Состояние", "MAC", "MTU", "RX", "TX"].map(
                (title) => (
                  <th
                    key={title}
                    className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500"
                  >
                    {title}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {interfaces.map((item) => (
              <tr key={item.name}>
                <td className="px-4 py-3">
                  <div className="font-medium">{item.name}</div>
                  {item.comment ? (
                    <div className="text-[11px] text-slate-400">{item.comment}</div>
                  ) : null}
                </td>
                <td className="px-4 py-3">{item.type}</td>
                <td className="px-4 py-3">
                  <span
                    className={
                      item.disabled
                        ? "text-slate-400"
                        : item.running
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-amber-600 dark:text-amber-400"
                    }
                  >
                    {item.disabled ? "выключен" : item.running ? "up" : "down"}
                  </span>
                </td>
                <td className="px-4 py-3 font-mono text-[11px]">
                  {item.mac_address ?? "—"}
                </td>
                <td className="px-4 py-3">{item.mtu ?? "—"}</td>
                <td className="px-4 py-3 font-mono text-[11px]">{item.rx_byte ?? "—"}</td>
                <td className="px-4 py-3 font-mono text-[11px]">{item.tx_byte ?? "—"}</td>
              </tr>
            ))}
            {!loading && interfaces.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-slate-500">
                  {info?.configured ? "Интерфейсы не найдены." : "Нет подключения."}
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
