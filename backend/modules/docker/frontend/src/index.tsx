"use client";

/**
 * Панель Docker: состояние демона, контейнеры, детали и последние логи.
 * Перезапуск создаёт подтверждение, а не выполняется сразу. Все
 * остальные операции только читают данные Docker API.
 */

import { useCallback, useEffect, useState } from "react";

interface Info {
  transport: string;
  docker_url: string;
  socket_path: string;
  ssh_host: string;
  ssh_port: number;
  ssh_username: string;
  verify_tls: boolean;
  allow_restart: boolean;
  log_lines: number;
  configured: boolean;
  configuration_error: string | null;
  can_restart: boolean;
}

interface DaemonInfo {
  name: string | null;
  server_version: string | null;
  operating_system: string | null;
  architecture: string | null;
  driver: string | null;
  containers: number;
  containers_running: number;
  containers_paused: number;
  containers_stopped: number;
  images: number;
  cpus: number;
  memory_total: number;
}

interface ContainerSummary {
  id: string | null;
  name: string;
  image: string | null;
  command: string;
  created: string | null;
  state: string;
  status: string | null;
  ports: string[];
  compose_project: string | null;
  compose_service: string | null;
}

interface ContainerDetails {
  id: string | null;
  name: string;
  image: string | null;
  created: string | null;
  state: string;
  running: boolean;
  paused: boolean;
  restarting: boolean;
  dead: boolean;
  exit_code: number | null;
  error: string;
  started_at: string | null;
  finished_at: string | null;
  health: string | null;
  restart_policy: string | null;
  network_mode: string | null;
  command: string[];
  ports: string[];
  networks: Array<{
    name: string;
    ip_address: string | null;
    gateway: string | null;
    mac_address: string | null;
  }>;
  mounts: Array<{
    type: string | null;
    source: string | null;
    destination: string | null;
    read_only: boolean;
  }>;
}

interface ContainerResponse {
  container: ContainerDetails;
  logs: string;
  log_truncated: boolean;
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

function IconRefresh({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M21 12a9 9 0 1 1-2.64-6.36" />
      <path d="M21 3v6h-6" />
    </svg>
  );
}

function IconContainer({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 8h16v11H4z" />
      <path d="M4 8l3-4h10l3 4" />
      <path d="M8 12h2M14 12h2M8 16h2M14 16h2" />
    </svg>
  );
}

function IconTerminal({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 5h16v14H4z" />
      <path d="M8 9l3 3-3 3M13 15h4" />
    </svg>
  );
}

function IconClose({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  );
}

const STATE_LABELS: Record<string, string> = {
  running: "работает",
  exited: "остановлен",
  paused: "пауза",
  restarting: "перезапуск",
  created: "создан",
  dead: "dead",
  removing: "удаляется",
};

function stateLabel(state: string | null | undefined): string {
  if (!state) return "—";
  return STATE_LABELS[state] ?? state;
}

function stateClass(state: string | null | undefined): string {
  switch (state) {
    case "running":
      return "text-emerald-600 dark:text-emerald-400";
    case "paused":
    case "restarting":
      return "text-amber-600 dark:text-amber-400";
    case "exited":
    case "dead":
      return "text-rose-600 dark:text-rose-400";
    default:
      return "text-slate-500 dark:text-slate-400";
  }
}

function formatBytes(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value) || value < 0) return "—";
  if (value < 1024) return `${Math.round(value)} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let amount = value / 1024;
  let unitIndex = 0;
  while (amount >= 1024 && unitIndex < units.length - 1) {
    amount /= 1024;
    unitIndex += 1;
  }
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(amount)} ${units[unitIndex]}`;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(date);
}

function transportLabel(info: Info): string {
  if (info.transport === "ssh") {
    return `SSH ${info.ssh_username ? `${info.ssh_username}@` : ""}${info.ssh_host || "…"}:${info.ssh_port}`;
  }
  if (info.transport === "unix") return `Unix-сокет ${info.socket_path || "…"}`;
  return info.docker_url || "Docker API";
}

export default function DockerModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [daemon, setDaemon] = useState<DaemonInfo | null>(null);
  const [containers, setContainers] = useState<ContainerSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [details, setDetails] = useState<ContainerDetails | null>(null);
  const [logs, setLogs] = useState("");
  const [logTruncated, setLogTruncated] = useState(false);
  const [tail, setTail] = useState(100);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const infoData = await request<Info>("/api/docker/info");
      setInfo(infoData);
      setTail(infoData.log_lines || 100);
      if (!infoData.configured) {
        setDaemon(null);
        setContainers([]);
        setSelectedId(null);
        return;
      }
      const [statusData, listData] = await Promise.all([
        request<{ daemon: DaemonInfo }>("/api/docker/status"),
        request<{ containers: ContainerSummary[] }>("/api/docker/containers"),
      ]);
      setDaemon(statusData.daemon);
      setContainers(listData.containers);
      setSelectedId((current) =>
        current && listData.containers.some((item) => item.id === current)
          ? current
          : null,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки Docker");
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshContainers = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const data = await request<{ containers: ContainerSummary[] }>(
        "/api/docker/containers",
      );
      setContainers(data.containers);
      setSelectedId((current) =>
        current && data.containers.some((item) => item.id === current)
          ? current
          : null,
      );
      if (!silent) setError(null);
    } catch (cause) {
      if (!silent) {
        setError(
          cause instanceof Error ? cause.message : "Не удалось обновить контейнеры",
        );
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!info?.configured) return;
    const timer = window.setInterval(() => void refreshContainers(true), 15_000);
    return () => window.clearInterval(timer);
  }, [info?.configured, refreshContainers]);

  useEffect(() => {
    if (!selectedId) {
      setDetails(null);
      setLogs("");
      setLogTruncated(false);
      return;
    }
    let active = true;
    setDetailLoading(true);
    setError(null);
    request<ContainerResponse>(
      `/api/docker/containers/${encodeURIComponent(selectedId)}?tail=${tail}`,
    )
      .then((data) => {
        if (!active) return;
        setDetails(data.container);
        setLogs(data.logs);
        setLogTruncated(data.log_truncated);
      })
      .catch((cause) => {
        if (!active) return;
        setError(
          cause instanceof Error ? cause.message : "Не удалось загрузить контейнер",
        );
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId, tail]);

  async function refreshLogs() {
    if (!details?.id) return;
    setDetailLoading(true);
    setError(null);
    try {
      const data = await request<{ logs: string; truncated: boolean }>(
        `/api/docker/containers/${encodeURIComponent(details.id)}/logs?tail=${tail}`,
      );
      setLogs(data.logs);
      setLogTruncated(data.truncated);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось обновить логи");
    } finally {
      setDetailLoading(false);
    }
  }

  async function restartSelected() {
    if (!details?.id) return;
    const name = details.name || details.id;
    if (
      !window.confirm(
        `Создать запрос на перезапуск контейнера «${name}»? Сервис кратковременно станет недоступен.`,
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/docker/containers/${encodeURIComponent(details.id)}/restart`,
        { method: "POST", json: {} },
      );
      setMessage(
        `Запрос ${confirmation.id} создан. Перезапуск начнётся после подтверждения на странице «Подтверждения».`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса перезапуска");
    } finally {
      setBusy(false);
    }
  }

  const card =
    "rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900";
  const label = "text-xs uppercase tracking-wide text-slate-400";
  const th =
    "px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500";
  const td = "px-4 py-3 align-top";

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold">
            <IconContainer className="h-5 w-5 text-sky-600 dark:text-sky-400" />
            {module.name}
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            Контейнеры, состояние и логи. Перезапуск выполняется только после
            подтверждения.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <IconRefresh className="h-4 w-4" />
            Обновить
          </button>
          <button
            type="button"
            disabled={
              busy ||
              !details?.id ||
              !info?.allow_restart ||
              !info?.can_restart
            }
            onClick={() => void restartSelected()}
            className="rounded-lg border border-red-300 px-3 py-2 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
          >
            Перезапустить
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
          <div className="font-medium">Docker не настроен</div>
          <p className="mt-1">
            {info.configuration_error ??
              "Укажите способ подключения и параметры Docker в настройках модуля."}
          </p>
          <p className="mt-2 text-xs">
            Настройки находятся на странице{" "}
            <a className="underline" href="/modules">
              «Модули»
            </a>
            . Для удалённого доступа используйте HTTPS с токеном или SSH;
            не открывайте Docker API в сеть без авторизации.
          </p>
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <div className={card}>
          <div className={label}>Docker</div>
          <div className="mt-1 font-medium">
            {daemon?.server_version ?? "…"}
          </div>
          <div className="mt-1 truncate text-[11px] text-slate-400">
            {daemon?.name ?? (info ? transportLabel(info) : "…")}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Контейнеры</div>
          <div className="mt-1 font-medium">
            {daemon
              ? `${daemon.containers_running} / ${daemon.containers}`
              : "…"}
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            {daemon
              ? `остановлено ${daemon.containers_stopped}, пауза ${daemon.containers_paused}`
              : ""}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Образы</div>
          <div className="mt-1 font-medium">{daemon?.images ?? "…"}</div>
          <div className="mt-1 text-[11px] text-slate-400">
            {daemon?.driver ? `драйвер ${daemon.driver}` : ""}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Хост</div>
          <div className="mt-1 font-medium">
            {daemon?.operating_system ?? "…"}
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            {daemon?.architecture ?? ""}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Ресурсы</div>
          <div className="mt-1 font-medium">
            {daemon ? `${daemon.cpus} CPU` : "…"}
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            {daemon ? formatBytes(daemon.memory_total) : ""}
          </div>
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 dark:bg-slate-900">
            <tr>
              {[
                "Контейнер",
                "Образ",
                "Состояние",
                "Статус",
                "Порты",
                "Создан",
              ].map((title) => (
                <th key={title} className={th}>
                  {title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {containers.map((item) => {
              const key = item.id ?? item.name;
              const selected = item.id != null && item.id === selectedId;
              return (
                <tr
                  key={key}
                  className={
                    selected
                      ? "bg-sky-50 dark:bg-sky-950/30"
                      : "hover:bg-slate-50 dark:hover:bg-slate-900/50"
                  }
                >
                  <td className={td}>
                    <button
                      type="button"
                      onClick={() => item.id && setSelectedId(item.id)}
                      className="text-left font-medium hover:text-sky-700 dark:hover:text-sky-300"
                    >
                      {item.name || "—"}
                    </button>
                    {item.compose_project ? (
                      <div className="text-[11px] text-slate-400">
                        {item.compose_project}
                        {item.compose_service ? ` / ${item.compose_service}` : ""}
                      </div>
                    ) : null}
                  </td>
                  <td className={`${td} max-w-xs break-all font-mono text-[11px]`}>
                    {item.image ?? "—"}
                  </td>
                  <td className={td}>
                    <span className={stateClass(item.state)}>
                      {stateLabel(item.state)}
                    </span>
                  </td>
                  <td className={`${td} text-xs text-slate-500`}>
                    {item.status ?? "—"}
                  </td>
                  <td className={`${td} font-mono text-[11px]`}>
                    {item.ports.length ? (
                      <div className="space-y-0.5">
                        {item.ports.slice(0, 4).map((port, index) => (
                          <div key={`${port}-${index}`}>{port}</div>
                        ))}
                        {item.ports.length > 4 ? (
                          <div className="text-slate-400">
                            +{item.ports.length - 4}
                          </div>
                        ) : null}
                      </div>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className={`${td} text-xs text-slate-500`}>
                    {formatDate(item.created)}
                  </td>
                </tr>
              );
            })}
            {!loading && containers.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                  {error
                    ? "Нет подключения к Docker."
                    : info?.configured
                      ? "Контейнеры не найдены."
                      : "Нет подключения к Docker."}
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>

      {selectedId ? (
        <div className="rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 p-4 dark:border-slate-800">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <IconContainer className="h-4 w-4 text-slate-400" />
                <h2 className="truncate text-lg font-semibold">
                  {details?.name || "Контейнер"}
                </h2>
                {details ? (
                  <span className={`text-xs font-medium ${stateClass(details.state)}`}>
                    {stateLabel(details.state)}
                  </span>
                ) : null}
              </div>
              <div className="mt-1 break-all font-mono text-[11px] text-slate-400">
                {details?.id ?? selectedId}
              </div>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void refreshLogs()}
                disabled={detailLoading || !details?.id}
                className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                <IconRefresh className="h-3.5 w-3.5" />
                Логи
              </button>
              <button
                type="button"
                onClick={() => setSelectedId(null)}
                className="rounded-lg border border-slate-300 p-1.5 text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                aria-label="Закрыть детали"
              >
                <IconClose className="h-4 w-4" />
              </button>
            </div>
          </div>

          {details ? (
            <div className="grid gap-4 p-4 lg:grid-cols-3">
              <div className="space-y-3 lg:col-span-1">
                <div>
                  <div className={label}>Образ</div>
                  <div className="break-all font-mono text-xs">
                    {details.image ?? "—"}
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <div className={label}>Создан</div>
                    <div>{formatDate(details.created)}</div>
                  </div>
                  <div>
                    <div className={label}>Запущен</div>
                    <div>{formatDate(details.started_at)}</div>
                  </div>
                  <div>
                    <div className={label}>Политика</div>
                    <div>{details.restart_policy || "—"}</div>
                  </div>
                  <div>
                    <div className={label}>Сеть</div>
                    <div>{details.network_mode || "—"}</div>
                  </div>
                  <div>
                    <div className={label}>Health</div>
                    <div>{details.health || "—"}</div>
                  </div>
                  <div>
                    <div className={label}>Код выхода</div>
                    <div>{details.exit_code ?? "—"}</div>
                  </div>
                </div>
                {details.command.length ? (
                  <div>
                    <div className={label}>Команда</div>
                    <div className="break-all font-mono text-[11px] text-slate-500">
                      {details.command.join(" ")}
                    </div>
                  </div>
                ) : null}
                {details.ports.length ? (
                  <div>
                    <div className={label}>Порты</div>
                    <div className="space-y-0.5 font-mono text-[11px]">
                      {details.ports.map((port) => (
                        <div key={port}>{port}</div>
                      ))}
                    </div>
                  </div>
                ) : null}
                {details.networks.length ? (
                  <div>
                    <div className={label}>Сети</div>
                    <div className="space-y-1 text-xs">
                      {details.networks.map((network) => (
                        <div key={network.name}>
                          <span className="font-medium">{network.name}</span>
                          {network.ip_address ? (
                            <span className="ml-2 font-mono text-[11px] text-slate-400">
                              {network.ip_address}
                            </span>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}
                {details.mounts.length ? (
                  <div>
                    <div className={label}>Монтирования</div>
                    <div className="space-y-1 text-[11px]">
                      {details.mounts.map((mount, index) => (
                        <div
                          key={`${mount.destination}-${index}`}
                          className="break-all font-mono text-slate-500"
                        >
                          {mount.source} → {mount.destination}
                          {mount.read_only ? " (ro)" : ""}
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>

              <div className="lg:col-span-2">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-sm font-medium">
                    <IconTerminal className="h-4 w-4 text-slate-400" />
                    Последние логи
                  </div>
                  <div className="flex items-center gap-2">
                    <label className="text-xs text-slate-500" htmlFor="docker-tail">
                      Строк
                    </label>
                    <select
                      id="docker-tail"
                      value={tail}
                      onChange={(event) => setTail(Number(event.target.value))}
                      className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-950"
                    >
                      {[50, 100, 200, 500, 1000].map((value) => (
                        <option key={value} value={value}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <pre className="max-h-[28rem] min-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
                  {logs || (detailLoading ? "Загрузка логов…" : "Логи пусты.")}
                </pre>
                {logTruncated ? (
                  <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">
                    Показаны последние строки: объём логов ограничен.
                  </p>
                ) : null}
              </div>
            </div>
          ) : (
            <p className="p-4 text-sm text-slate-500">
              {detailLoading ? "Загрузка…" : "Нет данных."}
            </p>
          )}
        </div>
      ) : null}

      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}
    </section>
  );
}
