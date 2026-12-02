"use client";

import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  Loader2,
  Network,
  RefreshCw,
  Router,
  Server,
  ShieldAlert,
  Wifi,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { useModuleRegistry } from "@/components/ModuleRegistry";
import { apiRequest } from "@/lib/api";
import {
  buildNetworkDevices,
  type DhcpLease,
  type NetworkDevice,
  type ServerHost,
  type UptimeTarget,
} from "@/lib/network-overview";

type SourceId = "mikrotik" | "hosts" | "uptime";
type SourceState = "loading" | "ready" | "error" | "unavailable" | "forbidden";
type Filter = "all" | "unknown" | "problems";

interface SourceStatus {
  state: SourceState;
  message?: string;
}

const SOURCE_LABELS: Record<SourceId, string> = {
  mikrotik: "DHCP MikroTik",
  hosts: "Серверы",
  uptime: "Мониторинг",
};

const INITIAL_SOURCE_STATUS: Record<SourceId, SourceStatus> = {
  mikrotik: { state: "loading" },
  hosts: { state: "loading" },
  uptime: { state: "loading" },
};

function SourceBadge({ source, status }: { source: SourceId; status: SourceStatus }) {
  const label = SOURCE_LABELS[source];
  const tone = status.state === "ready"
    ? "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
    : status.state === "error" || status.state === "forbidden"
      ? "border-red-300 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
      : "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300";
  const stateLabel = status.state === "ready"
    ? "подключён"
    : status.state === "loading"
      ? "загрузка"
      : status.state === "forbidden"
        ? "нет доступа"
        : status.state === "unavailable"
          ? "отключён"
          : "ошибка";

  return (
    <span title={status.message} className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-[11px] font-medium ${tone}`}>
      {status.state === "loading" ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : null}
      {label}: {stateLabel}
    </span>
  );
}

function StatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase();
  const good = normalized === "up" || normalized === "bound";
  const paused = normalized === "paused" || normalized === "disabled";
  const tone = good
    ? "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
    : normalized === "warning"
      ? "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
    : paused
      ? "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
      : "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200";
  const label = normalized === "up" ? "Доступен"
    : normalized === "down" ? "Недоступен"
      : normalized === "bound" ? "В сети"
        : normalized === "paused" ? "Пауза"
          : normalized === "unknown" ? "Нет данных"
              : normalized === "warning" ? "Внимание"
            : status || "Неизвестно";
  return <span className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${tone}`}>{label}</span>;
}

function StatCard({
  label,
  value,
  hint,
  icon: Icon,
}: {
  label: string;
  value: number;
  hint: string;
  icon: typeof Network;
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="flex items-start gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-sky-50 text-sky-700 dark:bg-sky-950 dark:text-sky-200">
          <Icon size={18} aria-hidden="true" />
        </span>
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</div>
          <div className="mt-0.5 text-2xl font-semibold tracking-tight">{value}</div>
          <div className="mt-0.5 text-xs text-slate-500">{hint}</div>
        </div>
      </div>
    </div>
  );
}

function sourceState(
  source: SourceId,
  permission: string,
  getModule: (id: string) => { available: boolean; enabled: boolean } | undefined,
  hasPermission: (permission: string) => boolean,
  registryLoading: boolean,
): SourceStatus | null {
  if (registryLoading) return { state: "loading" };
  const module = getModule(source);
  if (!module?.available || !module.enabled) {
    return { state: "unavailable", message: "Модуль отсутствует или выключен" };
  }
  if (!hasPermission(permission)) {
    return { state: "forbidden", message: "Для чтения источника нужно разрешение " + permission };
  }
  return null;
}

function isProblem(device: NetworkDevice): boolean {
  return device.uptimeTargets.some((target) =>
    ["down", "error", "warning", "unknown"].includes(target.effective_status.toLowerCase()),
  );
}

export default function NetworkPage() {
  const auth = useAuth();
  const { getModule, loading: modulesLoading } = useModuleRegistry();
  const [leases, setLeases] = React.useState<DhcpLease[]>([]);
  const [hosts, setHosts] = React.useState<ServerHost[]>([]);
  const [targets, setTargets] = React.useState<UptimeTarget[]>([]);
  const [statuses, setStatuses] = React.useState<Record<SourceId, SourceStatus>>(INITIAL_SOURCE_STATUS);
  const [query, setQuery] = React.useState("");
  const [filter, setFilter] = React.useState<Filter>("all");
  const [refreshedAt, setRefreshedAt] = React.useState<Date | null>(null);
  const requestId = React.useRef(0);

  const loadData = React.useCallback(async () => {
    const currentRequest = ++requestId.current;

    const loadSource = async <T,>(
      source: SourceId,
      permission: string,
      endpoint: string,
      key: string,
      setValue: (value: T[]) => void,
    ) => {
      const blocked = sourceState(source, permission, getModule, auth.hasPermission, modulesLoading);
      if (blocked) {
        setStatuses((current) => ({ ...current, [source]: blocked }));
        setValue([]);
        return;
      }

      setStatuses((current) => ({ ...current, [source]: { state: "loading" } }));
      try {
        const response = await apiRequest<Record<string, T[]>>(endpoint);
        if (currentRequest !== requestId.current) return;
        const values = Array.isArray(response[key]) ? response[key] : [];
        setValue(values);
        setStatuses((current) => ({ ...current, [source]: { state: "ready" } }));
      } catch (cause) {
        if (currentRequest !== requestId.current) return;
        setValue([]);
        setStatuses((current) => ({
          ...current,
          [source]: {
            state: "error",
            message: cause instanceof Error ? cause.message : "Не удалось загрузить источник",
          },
        }));
      }
    };

    if (modulesLoading) {
      setStatuses(INITIAL_SOURCE_STATUS);
      return;
    }

    await Promise.all([
      loadSource<DhcpLease>(
        "mikrotik",
        "mikrotik.read",
        "/api/mikrotik/dhcp/leases",
        "leases",
        setLeases,
      ),
      loadSource<ServerHost>(
        "hosts",
        "hosts.read",
        "/api/hosts",
        "hosts",
        setHosts,
      ),
      loadSource<UptimeTarget>(
        "uptime",
        "uptime.read",
        "/api/uptime/targets",
        "targets",
        setTargets,
      ),
    ]);
    if (currentRequest === requestId.current) setRefreshedAt(new Date());
  }, [auth.hasPermission, getModule, modulesLoading]);

  React.useEffect(() => {
    void loadData();
    return () => { requestId.current += 1; };
  }, [loadData]);

  const devices = React.useMemo(() => buildNetworkDevices(leases, hosts, targets), [leases, hosts, targets]);
  const downCount = targets.filter((target) => ["down", "error", "warning"].includes(target.effective_status)).length;
  const boundCount = leases.filter((lease) => lease.status === "bound" && !lease.disabled).length;
  const unknownCount = devices.filter((device) => device.unknown).length;
  const normalizedQuery = query.trim().toLocaleLowerCase("ru-RU");
  const visibleDevices = devices.filter((device) => {
    if (filter === "unknown" && !device.unknown) return false;
    if (filter === "problems" && !isProblem(device)) return false;
    if (!normalizedQuery) return true;
    const searchable = [
      device.name,
      device.address,
      device.macAddress,
      ...device.identities,
      ...device.hosts.map((host) => `${host.name} ${host.kind}`),
      ...device.uptimeTargets.map((target) => `${target.name} ${target.target} ${target.kind}`),
    ].filter(Boolean).join(" ").toLocaleLowerCase("ru-RU");
    return searchable.includes(normalizedQuery);
  });

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Сеть</h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-500">
            Общий список DHCP-устройств, серверов и целей мониторинга. Записи сопоставляются по IP-адресу, MAC и имени хоста.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadData()}
          disabled={Object.values(statuses).some((status) => status.state === "loading") || modulesLoading}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white disabled:cursor-wait disabled:opacity-60 dark:border-slate-700 dark:hover:bg-slate-900"
        >
          <RefreshCw size={15} aria-hidden="true" /> Обновить
        </button>
      </header>

      <div className="flex flex-wrap items-center gap-2" aria-label="Состояние источников">
        <SourceBadge source="mikrotik" status={statuses.mikrotik} />
        <SourceBadge source="hosts" status={statuses.hosts} />
        <SourceBadge source="uptime" status={statuses.uptime} />
        {refreshedAt ? <span className="text-xs text-slate-500">Обновлено: {refreshedAt.toLocaleTimeString("ru-RU")}</span> : null}
      </div>

      {Object.entries(statuses).some(([, status]) => status.state === "error" || status.state === "forbidden") ? (
        <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
          <div>
            Некоторые источники не загрузились. Остальные данные доступны независимо.
            <ul className="mt-1 list-inside list-disc text-xs">
              {(Object.entries(statuses) as Array<[SourceId, SourceStatus]>)
                .filter(([, status]) => status.state === "error" || status.state === "forbidden")
                .map(([source, status]) => <li key={source}>{SOURCE_LABELS[source]}: {status.message}</li>)}
            </ul>
          </div>
        </div>
      ) : null}

      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="Сводка сети">
        <StatCard label="Устройства DHCP" value={boundCount} hint="активные аренды" icon={Wifi} />
        <StatCard label="Не в инвентаре" value={unknownCount} hint="есть аренда DHCP без записи сервера" icon={CircleHelp} />
        <StatCard label="Серверы" value={hosts.length} hint="записей в инвентаре" icon={Server} />
        <StatCard label="Проблемные цели" value={downCount} hint="down или ошибка проверки" icon={ShieldAlert} />
      </section>

      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold">Устройства и цели</h2>
            <p className="mt-0.5 text-xs text-slate-500">{visibleDevices.length} из {devices.length}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Поиск по имени, IP или MAC"
              aria-label="Поиск по устройствам и целям"
              className="w-56 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-950"
            />
            <select
              value={filter}
              onChange={(event) => setFilter(event.target.value as Filter)}
              aria-label="Фильтр устройств"
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950"
            >
              <option value="all">Все записи</option>
              <option value="unknown">Не в инвентаре</option>
              <option value="problems">Проблемные цели</option>
            </select>
          </div>
        </div>

        {modulesLoading || Object.values(statuses).some((status) => status.state === "loading") ? (
          <div className="flex items-center justify-center gap-2 p-10 text-sm text-slate-500">
            <Loader2 size={18} className="animate-spin" aria-hidden="true" /> Загружаем данные сети…
          </div>
        ) : visibleDevices.length === 0 ? (
          <div className="p-10 text-center">
            <Network size={24} className="mx-auto text-slate-400" aria-hidden="true" />
            <p className="mt-2 text-sm font-medium">Записей нет</p>
            <p className="mt-1 text-xs text-slate-500">Проверьте подключение источников или измените фильтр.</p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-[760px] w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
              <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-950">
                <tr>
                  <th scope="col" className="px-4 py-3 font-medium">Устройство</th>
                  <th scope="col" className="px-4 py-3 font-medium">IP / цель</th>
                  <th scope="col" className="px-4 py-3 font-medium">DHCP и инвентарь</th>
                  <th scope="col" className="px-4 py-3 font-medium">Мониторинг</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {visibleDevices.map((device) => (
                  <tr key={device.id} className="align-top hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="px-4 py-3">
                      <div className="font-medium">{device.name}</div>
                      {device.macAddress ? <div className="mt-1 font-mono text-[11px] text-slate-500">{device.macAddress}</div> : null}
                      <div className="mt-1 flex flex-wrap gap-1">
                        {device.unknown ? <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-200">Не в инвентаре</span> : null}
                        {device.hosts.map((host) => <span key={host.id} className="rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-medium text-sky-800 dark:bg-sky-950 dark:text-sky-200">{host.kind}{host.enabled ? "" : " · выкл."}</span>)}
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-600 dark:text-slate-300">{device.address ?? "—"}</td>
                    <td className="px-4 py-3">
                      <div className="space-y-1.5">
                        {device.leases.map((lease, index) => (
                          <div key={`${lease.address}-${lease.mac_address}-${index}`} className="flex flex-wrap items-center gap-1.5">
                            <StatusBadge status={lease.disabled ? "disabled" : lease.status ?? "unknown"} />
                            {lease.server ? <span className="text-xs text-slate-500">{lease.server}</span> : null}
                            {lease.dynamic ? <span className="text-[10px] text-slate-400">динамическая</span> : null}
                          </div>
                        ))}
                        {device.leases.length === 0 && device.hosts.length > 0 ? (
                          <span className="text-xs text-slate-500">DHCP-аренда не найдена</span>
                        ) : null}
                        {device.hosts.map((host) => <div key={`host-${host.id}`} className="text-xs text-slate-600 dark:text-slate-300">{host.name}</div>)}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      {device.uptimeTargets.length ? (
                        <div className="space-y-1.5">
                          {device.uptimeTargets.map((target) => (
                            <div key={target.id} className="flex flex-wrap items-center gap-1.5">
                              <StatusBadge status={target.enabled ? target.effective_status : "paused"} />
                              <span className="text-xs text-slate-600 dark:text-slate-300">{target.name}</span>
                              {target.last_latency_ms !== null ? <span className="font-mono text-[10px] text-slate-500">{target.last_latency_ms} мс</span> : null}
                            </div>
                          ))}
                        </div>
                      ) : <span className="text-xs text-slate-500">Нет целей</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <Activity size={14} aria-hidden="true" />
        Сведения приходят из отдельных модулей и обновляются по кнопке.
        <Link href="/m/mikrotik" className="inline-flex items-center gap-1 font-medium text-sky-700 hover:underline dark:text-sky-300"><Router size={13} aria-hidden="true" /> MikroTik</Link>
        <Link href="/m/hosts" className="inline-flex items-center gap-1 font-medium text-sky-700 hover:underline dark:text-sky-300"><Server size={13} aria-hidden="true" /> Серверы</Link>
        <Link href="/m/uptime" className="inline-flex items-center gap-1 font-medium text-sky-700 hover:underline dark:text-sky-300"><CheckCircle2 size={13} aria-hidden="true" /> Мониторинг</Link>
      </div>
    </div>
  );
}
