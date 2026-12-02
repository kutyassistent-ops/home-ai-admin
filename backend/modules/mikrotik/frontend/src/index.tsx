"use client";

/**
 * Панель MikroTik: состояние RouterOS, интерфейсы, DHCP-аренды,
 * firewall и WireGuard. Перезагрузка создаёт подтверждение,
 * а не выполняется сразу. Все данные только читаются.
 */

import { useCallback, useEffect, useRef, useState } from "react";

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
  free_memory: string | number | null;
  total_memory: string | number | null;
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

interface DhcpLease {
  address: string | null;
  mac_address: string | null;
  host_name: string;
  server: string | null;
  status: string | null;
  comment: string;
  disabled: boolean;
  dynamic: boolean;
  last_seen: string | null;
}

interface FirewallRule {
  chain: string | null;
  action: string | null;
  protocol: string | null;
  src_address: string | null;
  dst_address: string | null;
  dst_port: string | null;
  in_interface: string | null;
  comment: string;
  disabled: boolean;
  bytes: string | null;
  packets: string | null;
}

interface WireguardInterface {
  name: string | null;
  listen_port: string | null;
  public_key: string | null;
  running: boolean;
  disabled: boolean;
  comment: string;
}

interface Props {
  module: { id: string; name: string; version: string };
}

type Tab = "interfaces" | "dhcp" | "firewall" | "wireguard";
type InterfaceRate = { rx: number | null; tx: number | null };

type RequestOptions = Omit<RequestInit, "body"> & { json?: unknown };

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

const TABS: { id: Tab; label: string }[] = [
  { id: "interfaces", label: "Интерфейсы" },
  { id: "dhcp", label: "DHCP-аренды" },
  { id: "firewall", label: "Firewall" },
  { id: "wireguard", label: "WireGuard" },
];

function parseCounter(value: string | null): bigint | null {
  if (value == null || !/^\d+$/.test(value)) return null;
  try {
    return BigInt(value);
  } catch {
    return null;
  }
}

function formatBytes(value: number | bigint | null): string {
  const bytes = typeof value === "bigint" ? Number(value) : value;
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let amount = bytes / 1024;
  let unitIndex = 0;
  while (amount >= 1024 && unitIndex < units.length - 1) {
    amount /= 1024;
    unitIndex += 1;
  }
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(amount)} ${units[unitIndex]}`;
}

function formatRate(value: number | null): string {
  return value == null ? "сбор…" : `${formatBytes(value)}/с`;
}

export default function MikrotikModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [interfaces, setInterfaces] = useState<InterfaceRow[]>([]);
  const [interfaceRates, setInterfaceRates] = useState<Record<string, InterfaceRate>>({});
  const [leases, setLeases] = useState<DhcpLease[]>([]);
  const [rules, setRules] = useState<FirewallRule[]>([]);
  const [wireguard, setWireguard] = useState<WireguardInterface[]>([]);
  const [tab, setTab] = useState<Tab>("interfaces");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const previousInterfaceSample = useRef<{
    at: number;
    counters: Record<string, { rx: bigint | null; tx: bigint | null }>;
  } | null>(null);

  const applyInterfaceSample = useCallback((rows: InterfaceRow[]) => {
    const now = Date.now();
    const previous = previousInterfaceSample.current;
    const elapsedSeconds = previous ? (now - previous.at) / 1000 : 0;
    const nextCounters: Record<string, { rx: bigint | null; tx: bigint | null }> = {};
    const nextRates: Record<string, InterfaceRate> = {};
    for (const row of rows) {
      const old = previous?.counters[row.name];
      const rx = parseCounter(row.rx_byte);
      const tx = parseCounter(row.tx_byte);
      nextCounters[row.name] = { rx, tx };
      const rxDelta = rx != null && old?.rx != null && rx >= old.rx ? rx - old.rx : null;
      const txDelta = tx != null && old?.tx != null && tx >= old.tx ? tx - old.tx : null;
      nextRates[row.name] = {
        rx: elapsedSeconds > 0 && rxDelta != null ? Number(rxDelta) / elapsedSeconds : null,
        tx: elapsedSeconds > 0 && txDelta != null ? Number(txDelta) / elapsedSeconds : null,
      };
    }
    previousInterfaceSample.current = { at: now, counters: nextCounters };
    setInterfaceRates(nextRates);
    setInterfaces(rows);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const moduleInfo = await request<Info>("/api/mikrotik/info");
      setInfo(moduleInfo);
      if (!moduleInfo.configured) {
        setStatus(null);
        setInterfaces([]);
        setInterfaceRates({});
        previousInterfaceSample.current = null;
        setLeases([]);
        setRules([]);
        setWireguard([]);
        return;
      }
      const [statusData, interfaceData, dhcpData, firewallData, wgData] =
        await Promise.all([
          request<Status>("/api/mikrotik/status"),
          request<{ interfaces: InterfaceRow[] }>("/api/mikrotik/interfaces"),
          request<{ leases: DhcpLease[] }>("/api/mikrotik/dhcp/leases"),
          request<{ rules: FirewallRule[] }>("/api/mikrotik/firewall"),
          request<{ interfaces: WireguardInterface[] }>(
            "/api/mikrotik/wireguard",
          ),
        ]);
      setStatus(statusData);
      applyInterfaceSample(interfaceData.interfaces);
      setLeases(dhcpData.leases);
      setRules(firewallData.rules);
      setWireguard(wgData.interfaces);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, [applyInterfaceSample]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!info?.configured || tab !== "interfaces") return;
    let active = true;
    const refresh = async () => {
      try {
        const data = await request<{ interfaces: InterfaceRow[] }>(
          "/api/mikrotik/interfaces",
        );
        if (active) applyInterfaceSample(data.interfaces);
      } catch (cause) {
        if (active) {
          setError(cause instanceof Error ? cause.message : "Не удалось обновить интерфейсы");
        }
      }
    };
    const timer = window.setInterval(() => void refresh(), 10_000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [applyInterfaceSample, info?.configured, tab]);

  const memoryTotal = status?.total_memory == null ? null : Number(status.total_memory);
  const memoryFree = status?.free_memory == null ? null : Number(status.free_memory);
  const memoryUsed =
    memoryTotal != null && memoryFree != null && Number.isFinite(memoryTotal - memoryFree)
      ? Math.max(0, memoryTotal - memoryFree)
      : null;
  const memoryPercent =
    memoryTotal && memoryUsed != null ? Math.round((memoryUsed / memoryTotal) * 100) : null;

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
  const th =
    "px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500";
  const td = "px-4 py-3 align-top";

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

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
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
          <div className="mt-1">
            {status?.cpu_load != null ? `${status.cpu_load}%` : "…"}
          </div>
        </div>
        <div className={card}>
          <div className={label}>Память</div>
          <div className="mt-1 font-medium">
            {memoryPercent != null ? `${memoryPercent}% занято` : "…"}
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            {memoryUsed != null && memoryTotal != null
              ? `${formatBytes(memoryUsed)} из ${formatBytes(memoryTotal)}`
              : ""}
          </div>
        </div>
      </div>

      <div
        role="tablist"
        aria-label="Разделы MikroTik"
        className="flex flex-wrap gap-1 border-b border-slate-200 dark:border-slate-800"
      >
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            onClick={() => setTab(item.id)}
            className={[
              "-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors",
              tab === item.id
                ? "border-sky-600 text-sky-700 dark:border-sky-400 dark:text-sky-300"
                : "border-transparent text-slate-500 hover:text-slate-900 dark:hover:text-white",
            ].join(" ")}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "interfaces" ? (
        <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 dark:bg-slate-900">
              <tr>
                {["Интерфейс", "Тип", "Состояние", "MAC", "MTU", "RX · приём", "TX · передача"].map(
                  (title) => (
                    <th key={title} className={th}>
                      {title}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {interfaces.map((item) => (
                <tr key={item.name}>
                  <td className={td}>
                    <div className="font-medium">{item.name}</div>
                    {item.comment ? (
                      <div className="text-[11px] text-slate-400">{item.comment}</div>
                    ) : null}
                  </td>
                  <td className={td}>{item.type}</td>
                  <td className={td}>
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
                  <td className={`${td} font-mono text-[11px]`}>
                    {item.mac_address ?? "—"}
                  </td>
                  <td className={td}>{item.mtu ?? "—"}</td>
                  <td className={`${td} font-mono text-[11px]`}>
                    <div>{formatRate(interfaceRates[item.name]?.rx ?? null)}</div>
                    <div className="text-[10px] text-slate-400">
                      всего {formatBytes(parseCounter(item.rx_byte))}
                    </div>
                  </td>
                  <td className={`${td} font-mono text-[11px]`}>
                    <div>{formatRate(interfaceRates[item.name]?.tx ?? null)}</div>
                    <div className="text-[10px] text-slate-400">
                      всего {formatBytes(parseCounter(item.tx_byte))}
                    </div>
                  </td>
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
      ) : null}

      {tab === "dhcp" ? (
        <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 dark:bg-slate-900">
              <tr>
                {["IP-адрес", "MAC", "Устройство", "Сервер", "Статус", "Последняя активность", "Комментарий"].map(
                  (title) => (
                    <th key={title} className={th}>
                      {title}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {leases.map((lease, index) => (
                <tr key={`${lease.address}-${lease.mac_address}-${index}`}>
                  <td className={`${td} font-mono text-xs`}>{lease.address ?? "—"}</td>
                  <td className={`${td} font-mono text-[11px]`}>
                    {lease.mac_address ?? "—"}
                  </td>
                  <td className={td}>
                    <div>{lease.host_name || "—"}</div>
                    {lease.dynamic ? (
                      <div className="text-[10px] text-slate-400">динамическая</div>
                    ) : null}
                  </td>
                  <td className={`${td} text-xs text-slate-500`}>{lease.server ?? "—"}</td>
                  <td className={td}>
                    <span
                      className={
                        lease.status === "bound"
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-slate-400"
                      }
                    >
                      {lease.status ?? "—"}
                    </span>
                  </td>
                  <td className={`${td} text-xs text-slate-500`}>
                    {lease.last_seen ?? "—"}
                  </td>
                  <td className={`${td} text-xs text-slate-500`}>{lease.comment || "—"}</td>
                </tr>
              ))}
              {!loading && leases.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-slate-500">
                    DHCP-аренды не найдены.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      ) : null}

      {tab === "firewall" ? (
        <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 dark:bg-slate-900">
              <tr>
                {["Цепочка", "Действие", "Протокол", "Источник", "Назначение", "Порт", "In", "Байты", "Комментарий"].map(
                  (title) => (
                    <th key={title} className={th}>
                      {title}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {rules.map((rule, index) => (
                <tr
                  key={`${rule.chain}-${rule.action}-${index}`}
                  className={rule.disabled ? "opacity-50" : undefined}
                >
                  <td className={`${td} font-mono text-xs`}>{rule.chain ?? "—"}</td>
                  <td className={td}>
                    <span
                      className={
                        rule.action === "drop"
                          ? "text-rose-600 dark:text-rose-400"
                          : rule.action === "accept"
                            ? "text-emerald-600 dark:text-emerald-400"
                            : ""
                      }
                    >
                      {rule.action ?? "—"}
                    </span>
                  </td>
                  <td className={`${td} text-xs`}>{rule.protocol ?? "—"}</td>
                  <td className={`${td} font-mono text-[11px]`}>
                    {rule.src_address ?? "—"}
                  </td>
                  <td className={`${td} font-mono text-[11px]`}>
                    {rule.dst_address ?? "—"}
                  </td>
                  <td className={`${td} font-mono text-[11px]`}>
                    {rule.dst_port ?? "—"}
                  </td>
                  <td className={`${td} font-mono text-[11px]`}>
                    {rule.in_interface ?? "—"}
                  </td>
                  <td className={`${td} font-mono text-[11px]`}>{rule.bytes ?? "—"}</td>
                  <td className={`${td} text-xs text-slate-500`}>
                    {rule.comment || "—"}
                  </td>
                </tr>
              ))}
              {!loading && rules.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-8 text-center text-slate-500">
                    Правила firewall не найдены.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      ) : null}

      {tab === "wireguard" ? (
        <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 dark:bg-slate-900">
              <tr>
                {["Интерфейс", "Порт", "Публичный ключ", "Состояние", "Комментарий"].map(
                  (title) => (
                    <th key={title} className={th}>
                      {title}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {wireguard.map((item, index) => (
                <tr key={`${item.name}-${index}`}>
                  <td className={`${td} font-medium`}>{item.name ?? "—"}</td>
                  <td className={`${td} font-mono text-xs`}>
                    {item.listen_port ?? "—"}
                  </td>
                  <td className={`${td} max-w-xs break-all font-mono text-[10px] text-slate-500`}>
                    {item.public_key ?? "—"}
                  </td>
                  <td className={td}>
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
                  <td className={`${td} text-xs text-slate-500`}>
                    {item.comment || "—"}
                  </td>
                </tr>
              ))}
              {!loading && wireguard.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-slate-500">
                    WireGuard-интерфейсы не найдены.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      ) : null}

      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}
    </section>
  );
}
