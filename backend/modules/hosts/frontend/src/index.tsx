"use client";

/**
 * Интерфейс инвентаря хостов.
 *
 * Создание и удаление не выполняются напрямую: API возвращает запрос
 * подтверждения, который администратор одобряет в разделе «Подтверждения».
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";

interface HostInfo {
  id: string;
  name: string;
  address: string;
  kind: string;
  port: number | null;
  username: string | null;
  access_level: string;
  verify_tls: boolean;
  enabled: boolean;
  tags: string[];
  has_secret: boolean;
  last_seen_at: string | null;
}

interface HostsInfo {
  total: number;
  enabled: number;
  kinds: string[];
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

const EMPTY_FORM = {
  name: "",
  address: "",
  kind: "ssh",
  port: "",
  username: "",
  access_level: "read_only",
};

export default function HostsModule({ module }: Props) {
  const [info, setInfo] = useState<HostsInfo | null>(null);
  const [hosts, setHosts] = useState<HostInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [hostsData, infoData] = await Promise.all([
        request<{ hosts: HostInfo[] }>("/api/hosts"),
        request<HostsInfo>("/api/hosts/info"),
      ]);
      setHosts(hostsData.hosts);
      setInfo(infoData);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function createHost(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const port = form.port.trim() ? Number(form.port) : null;
      const confirmation = await request<{ id: string; status: string }>(
        "/api/hosts",
        {
          method: "POST",
          json: {
            name: form.name.trim(),
            address: form.address.trim(),
            kind: form.kind,
            port,
            username: form.username.trim() || null,
            access_level: form.access_level,
            verify_tls: true,
            enabled: true,
            tags: [],
          },
        },
      );
      setMessage(
        `Создан запрос ${confirmation.id}. Хост появится после подтверждения.`,
      );
      setForm(EMPTY_FORM);
      setShowForm(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  async function deleteHost(host: HostInfo) {
    if (!window.confirm(`Удалить хост «${host.name}»?`)) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string; status: string }>(
        `/api/hosts/${encodeURIComponent(host.id)}`,
        { method: "DELETE" },
      );
      setMessage(`Создан запрос на удаление ${confirmation.id}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  const field =
    "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Инвентарь управляемых устройств. Пароли и ключи в этот список не
            попадают.
          </p>
        </div>
        <div className="flex items-center gap-2">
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
            {showForm ? "Закрыть" : "Добавить хост"}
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
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs uppercase tracking-wide text-slate-400">Всего</div>
          <div className="mt-1 text-lg font-semibold">{info?.total ?? hosts.length}</div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs uppercase tracking-wide text-slate-400">Включено</div>
          <div className="mt-1 text-lg font-semibold">{info?.enabled ?? "…"}</div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs uppercase tracking-wide text-slate-400">Типы</div>
          <div className="mt-1 text-xs">{info?.kinds.join(", ") ?? "…"}</div>
        </div>
      </div>

      {showForm ? (
        <form
          onSubmit={createHost}
          className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"
        >
          <h2 className="font-semibold">Новый хост</h2>
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            <label className="text-sm">
              Имя
              <input
                required
                value={form.name}
                onChange={(event) =>
                  setForm({ ...form, name: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Адрес
              <input
                required
                placeholder="192.168.1.1"
                value={form.address}
                onChange={(event) =>
                  setForm({ ...form, address: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Тип
              <select
                value={form.kind}
                onChange={(event) =>
                  setForm({ ...form, kind: event.target.value })
                }
                className={field}
              >
                <option value="ssh">SSH</option>
                <option value="winrm">WinRM</option>
                <option value="routeros">RouterOS</option>
                <option value="adguard">AdGuard</option>
                <option value="http">HTTP</option>
              </select>
            </label>
            <label className="text-sm">
              Порт
              <input
                type="number"
                min={1}
                max={65535}
                value={form.port}
                onChange={(event) =>
                  setForm({ ...form, port: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Пользователь
              <input
                value={form.username}
                onChange={(event) =>
                  setForm({ ...form, username: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Уровень доступа
              <select
                value={form.access_level}
                onChange={(event) =>
                  setForm({ ...form, access_level: event.target.value })
                }
                className={field}
              >
                <option value="read_only">Только чтение</option>
                <option value="confirm">С подтверждением</option>
                <option value="danger">Опасный</option>
              </select>
            </label>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
          >
            {busy ? "Создание запроса…" : "Запросить создание"}
          </button>
        </form>
      ) : null}

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 dark:bg-slate-900">
            <tr>
              {["Имя", "Адрес", "Тип", "Доступ", "Статус", ""].map((title) => (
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
            {hosts.map((host) => (
              <tr key={host.id}>
                <td className="px-4 py-3">
                  <div className="font-medium">{host.name}</div>
                  {host.tags.length > 0 ? (
                    <div className="mt-1 text-[11px] text-slate-400">
                      {host.tags.join(", ")}
                    </div>
                  ) : null}
                </td>
                <td className="px-4 py-3 font-mono text-xs">
                  {host.address}
                  {host.port ? `:${host.port}` : ""}
                </td>
                <td className="px-4 py-3">{host.kind}</td>
                <td className="px-4 py-3 font-mono text-xs">{host.access_level}</td>
                <td className="px-4 py-3">
                  <span
                    className={
                      host.enabled
                        ? "rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
                        : "rounded-full border border-slate-300 bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                    }
                  >
                    {host.enabled ? "включён" : "выключен"}
                  </span>
                </td>
                <td className="px-4 py-3 text-right">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void deleteHost(host)}
                    className="rounded-lg border border-red-300 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
                  >
                    Удалить
                  </button>
                </td>
              </tr>
            ))}
            {!loading && hosts.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                  Хосты ещё не добавлены.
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
