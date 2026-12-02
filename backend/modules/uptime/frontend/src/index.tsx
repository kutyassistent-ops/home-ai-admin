"use client";

/**
 * Панель мониторинга доступности.
 *
 * Список целей и история только читаются. Ручная проверка выполняется
 * сразу и попадает в аудит. Создание, изменение и удаление цели создают
 * запрос подтверждения — до одобрения фоновые проверки не меняются.
 */

import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";

type Kind = "http" | "tcp" | "ping";
type TargetStatus = "up" | "warning" | "down" | "unknown" | "paused";

interface Target {
  id: string;
  name: string;
  kind: Kind;
  target: string;
  port: number | null;
  method: string;
  expected_status: string;
  interval_seconds: number;
  timeout_seconds: number;
  verify_tls: boolean;
  tls_warning_days: number;
  latency_warning_ms: number | null;
  maintenance_start_at: string | null;
  maintenance_end_at: string | null;
  notification_cooldown_seconds: number;
  enabled: boolean;
  created_at: string;
  updated_at: string;
  next_check_at: string;
  last_checked_at: string | null;
  last_status: string;
  effective_status: TargetStatus;
  last_latency_ms: number | null;
  last_status_code: number | null;
  last_error: string | null;
  last_warning: string | null;
  last_tls_expires_at: string | null;
  last_tls_days_remaining: number | null;
  consecutive_failures: number;
  checks_24h: number;
  up_24h: number;
  uptime_percent: number | null;
  recent_checks: RecentCheck[];
}

interface RecentCheck {
  checked_at: string;
  status: "up" | "down";
  latency_ms: number | null;
  warning: string | null;
  tls_expires_at: string | null;
  tls_days_remaining: number | null;
}

interface CheckRow {
  id: number;
  checked_at: string;
  status: "up" | "down";
  latency_ms: number | null;
  status_code: number | null;
  error: string | null;
  warning: string | null;
  tls_expires_at: string | null;
  tls_days_remaining: number | null;
}

interface Info {
  total: number;
  enabled: number;
  up: number;
  down: number;
  unknown: number;
  warnings: number;
  last_checked_at: string | null;
  next_check_at: string | null;
  can_check: boolean;
  can_create: boolean;
  can_update: boolean;
  can_delete: boolean;
  settings: {
    retention_days: number;
    max_concurrency: number;
    ping_enabled: boolean;
  };
  scheduler: {
    running: boolean;
    checking: number;
    last_tick_at: string | null;
    last_error: string | null;
  };
}

interface FormState {
  name: string;
  kind: Kind;
  target: string;
  port: string;
  method: "GET" | "HEAD";
  expected_status: string;
  interval_seconds: string;
  timeout_seconds: string;
  verify_tls: boolean;
  tls_warning_days: string;
  latency_warning_ms: string;
  maintenance_start_at: string;
  maintenance_end_at: string;
  notification_cooldown_seconds: string;
  enabled: boolean;
}

interface Props {
  module: { id: string; name: string; version: string };
}

type RequestOptions = Omit<RequestInit, "body"> & { json?: unknown };

const EMPTY_FORM: FormState = {
  name: "",
  kind: "http",
  target: "",
  port: "",
  method: "GET",
  expected_status: "200-399",
  interval_seconds: "60",
  timeout_seconds: "10",
  verify_tls: true,
  tls_warning_days: "30",
  latency_warning_ms: "",
  maintenance_start_at: "",
  maintenance_end_at: "",
  notification_cooldown_seconds: "300",
  enabled: true,
};

const KIND_LABELS: Record<Kind, string> = {
  http: "HTTP",
  tcp: "TCP",
  ping: "ICMP",
};

const STATUS_LABELS: Record<TargetStatus, string> = {
  up: "Доступна",
  warning: "Внимание",
  down: "Недоступна",
  unknown: "Нет данных",
  paused: "Пауза",
};

const STATUS_STYLES: Record<TargetStatus, string> = {
  up: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-950/50 dark:text-emerald-300",
  warning:
    "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-950/50 dark:text-amber-200",
  down: "bg-rose-50 text-rose-700 ring-rose-600/20 dark:bg-rose-950/50 dark:text-rose-300",
  unknown:
    "bg-amber-50 text-amber-700 ring-amber-600/20 dark:bg-amber-950/50 dark:text-amber-300",
  paused:
    "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-slate-800 dark:text-slate-300",
};

const CARD =
  "rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900";
const LABEL = "text-xs uppercase tracking-wide text-slate-400";
const INPUT =
  "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none transition focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950";
const PRIMARY =
  "rounded-lg bg-sky-600 px-3 py-2 text-sm font-medium text-white transition hover:bg-sky-500 disabled:opacity-60";
const SECONDARY =
  "rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:hover:bg-slate-800";
const DANGER =
  "rounded-lg border border-rose-300 px-3 py-2 text-sm font-medium text-rose-700 transition hover:bg-rose-50 disabled:opacity-60 dark:border-rose-900 dark:text-rose-300 dark:hover:bg-rose-950/40";

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

function formatTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function toLocalDateTimeInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}

function maintenanceLabel(target: Target): string | null {
  if (!target.maintenance_start_at || !target.maintenance_end_at) return null;
  const now = Date.now();
  const start = new Date(target.maintenance_start_at).getTime();
  const end = new Date(target.maintenance_end_at).getTime();
  if (now >= start && now < end) {
    return `Обслуживание до ${formatTime(target.maintenance_end_at)} · уведомления подавлены`;
  }
  if (now < start) {
    return `Обслуживание запланировано: ${formatTime(target.maintenance_start_at)} — ${formatTime(target.maintenance_end_at)}`;
  }
  return null;
}

function formatLatency(value: number | null): string {
  return value === null ? "—" : `${value} мс`;
}

function HealthStrip({ checks }: { checks: RecentCheck[] }) {
  if (checks.length === 0) {
    return (
      <p className="mt-3 text-xs text-slate-400">
        Нет проверок за последние 24 часа.
      </p>
    );
  }
  return (
    <div
      role="img"
      aria-label={`История последних проверок: ${checks.length}`}
      className="mt-3 flex h-5 items-end gap-[2px]"
    >
      {checks.map((row, index) => {
        const height =
          row.latency_ms === null
            ? 8
            : Math.max(6, Math.min(20, 6 + row.latency_ms / 50));
        return (
          <span
            key={`${row.checked_at}-${index}`}
            title={`${formatTime(row.checked_at)} · ${
              row.status === "up" ? "доступна" : "недоступна"
            } · ${formatLatency(row.latency_ms)}${row.warning ? ` · ${row.warning}` : ""}`}
            style={{ height }}
            className={
              row.warning
                ? "w-1.5 shrink-0 rounded-sm bg-amber-500/80"
                : row.status === "up"
                ? "w-1.5 shrink-0 rounded-sm bg-emerald-500/80"
                : "w-1.5 shrink-0 rounded-sm bg-rose-500/80"
            }
          />
        );
      })}
    </div>
  );
}

function targetToForm(target: Target): FormState {
  return {
    name: target.name,
    kind: target.kind,
    target: target.target,
    port: target.port === null ? "" : String(target.port),
    method: target.method === "HEAD" ? "HEAD" : "GET",
    expected_status: target.expected_status,
    interval_seconds: String(target.interval_seconds),
    timeout_seconds: String(target.timeout_seconds),
    verify_tls: target.verify_tls,
    tls_warning_days: String(target.tls_warning_days),
    latency_warning_ms:
      target.latency_warning_ms === null ? "" : String(target.latency_warning_ms),
    maintenance_start_at: toLocalDateTimeInput(target.maintenance_start_at),
    maintenance_end_at: toLocalDateTimeInput(target.maintenance_end_at),
    notification_cooldown_seconds: String(
      target.notification_cooldown_seconds,
    ),
    enabled: target.enabled,
  };
}

function buildPayload(form: FormState): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    name: form.name.trim(),
    kind: form.kind,
    target: form.target.trim(),
    interval_seconds: Number(form.interval_seconds),
    timeout_seconds: Number(form.timeout_seconds),
    tls_warning_days: Number(form.tls_warning_days),
    latency_warning_ms: form.latency_warning_ms
      ? Number(form.latency_warning_ms)
      : null,
    maintenance_start_at: form.maintenance_start_at
      ? new Date(form.maintenance_start_at).toISOString()
      : null,
    maintenance_end_at: form.maintenance_end_at
      ? new Date(form.maintenance_end_at).toISOString()
      : null,
    notification_cooldown_seconds: Number(
      form.notification_cooldown_seconds,
    ),
    enabled: form.enabled,
  };
  if (form.kind === "http") {
    payload.method = form.method;
    payload.expected_status = form.expected_status.trim();
    payload.verify_tls = form.verify_tls;
  }
  if (form.kind === "tcp") {
    payload.port = Number(form.port);
  }
  return payload;
}

function targetPlaceholder(kind: Kind): string {
  if (kind === "http") return "https://example.com/health";
  if (kind === "tcp") return "192.168.1.10";
  return "192.168.1.1";
}

function Summary({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone: "slate" | "emerald" | "rose" | "amber";
}) {
  const tones: Record<string, string> = {
    slate: "text-slate-900 dark:text-slate-100",
    emerald: "text-emerald-600 dark:text-emerald-400",
    rose: "text-rose-600 dark:text-rose-400",
    amber: "text-amber-600 dark:text-amber-400",
  };
  return (
    <div className={CARD}>
      <p className={LABEL}>{label}</p>
      <p className={`mt-2 text-2xl font-semibold ${tones[tone]}`}>{value}</p>
    </div>
  );
}

function Field({
  label,
  htmlFor,
  hint,
  children,
}: {
  label: string;
  htmlFor: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={htmlFor} className="text-sm font-medium">
        {label}
      </label>
      {children}
      {hint ? <p className="mt-1 text-xs text-slate-400">{hint}</p> : null}
    </div>
  );
}

export default function UptimeModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [targets, setTargets] = useState<Target[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [historyId, setHistoryId] = useState<string | null>(null);
  const [history, setHistory] = useState<CheckRow[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [infoData, targetsData] = await Promise.all([
        request<Info>("/api/uptime/info"),
        request<{ targets: Target[] }>("/api/uptime/targets"),
      ]);
      setInfo(infoData);
      setTargets(targetsData.targets);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(true), 15_000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function loadHistory(targetId: string) {
    setHistoryLoading(true);
    try {
      const data = await request<{ checks: CheckRow[] }>(
        `/api/uptime/targets/${targetId}/checks?limit=30`,
      );
      setHistory(data.checks);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка истории");
      setHistory([]);
    } finally {
      setHistoryLoading(false);
    }
  }

  function toggleHistory(targetId: string) {
    if (historyId === targetId) {
      setHistoryId(null);
      setHistory([]);
      return;
    }
    setHistoryId(targetId);
    setHistory([]);
    void loadHistory(targetId);
  }

  function beginCreate() {
    setEditingId(null);
    setForm({ ...EMPTY_FORM });
    setError(null);
    setMessage(null);
  }

  function beginEdit(target: Target) {
    setEditingId(target.id);
    setForm(targetToForm(target));
    setError(null);
    setMessage(null);
  }

  function closeForm() {
    setForm(null);
    setEditingId(null);
  }

  async function submitForm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const payload = buildPayload(form);
      const confirmation = editingId
        ? await request<{ id: string }>(`/api/uptime/targets/${editingId}`, {
            method: "PATCH",
            json: payload,
          })
        : await request<{ id: string }>("/api/uptime/targets", {
            method: "POST",
            json: payload,
          });
      setMessage(
        `Запрос ${confirmation.id} создан. Цель изменится только после подтверждения.`,
      );
      closeForm();
      await load(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка сохранения");
    } finally {
      setSaving(false);
    }
  }

  async function checkNow(target: Target) {
    setBusyId(target.id);
    setError(null);
    setMessage(null);
    try {
      const result = await request<{
        check: {
          status: string;
          latency_ms: number | null;
          error: string | null;
          warnings: string[];
          tls_days_remaining: number | null;
        };
      }>(`/api/uptime/targets/${target.id}/check`, { method: "POST" });
      const latency =
        result.check.latency_ms === null ? "" : `, ${result.check.latency_ms} мс`;
      const warning = result.check.warnings.length
        ? ` ${result.check.warnings.join(" ")}`
        : "";
      setMessage(
        result.check.status === "up"
          ? `«${target.name}» доступна${latency}.${warning}`
          : `«${target.name}» недоступна${latency}. ${
              result.check.error ?? ""
            }${warning}`.trim(),
      );
      await load(true);
      if (historyId === target.id) await loadHistory(target.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка проверки");
    } finally {
      setBusyId(null);
    }
  }

  async function toggleTarget(target: Target) {
    const next = !target.enabled;
    if (
      !window.confirm(
        next
          ? `Создать запрос на включение цели «${target.name}»?`
          : `Создать запрос на паузу цели «${target.name}»? Проверки прекратятся.`,
      )
    ) {
      return;
    }
    setBusyId(target.id);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/uptime/targets/${target.id}`,
        { method: "PATCH", json: { enabled: next } },
      );
      setMessage(`Запрос ${confirmation.id} создан.`);
      await load(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка изменения");
    } finally {
      setBusyId(null);
    }
  }

  async function removeTarget(target: Target) {
    if (
      !window.confirm(
        `Удалить цель «${target.name}» вместе со всей историей проверок?`,
      )
    ) {
      return;
    }
    setBusyId(target.id);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/uptime/targets/${target.id}`,
        { method: "DELETE" },
      );
      setMessage(
        `Запрос ${confirmation.id} создан. Цель удалится после подтверждения.`,
      );
      if (historyId === target.id) {
        setHistoryId(null);
        setHistory([]);
      }
      await load(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка удаления");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 max-w-2xl text-sm text-slate-500">
            Периодические HTTP, TCP и ICMP-проверки. Ручная проверка выполняется
            сразу; TLS-сроки, задержка, окна обслуживания и параметры целей
            настраиваются отдельно. Изменения целей применяются после
            подтверждения.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={SECONDARY}
            onClick={() => void load()}
            disabled={loading}
          >
            Обновить
          </button>
          {info?.can_create && form === null ? (
            <button type="button" className={PRIMARY} onClick={beginCreate}>
              Добавить цель
            </button>
          ) : null}
        </div>
      </header>

      {info ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <Summary label="Всего целей" value={info.total} tone="slate" />
            <Summary label="Доступны" value={info.up} tone="emerald" />
            <Summary label="Недоступны" value={info.down} tone="rose" />
            <Summary label="Предупреждения" value={info.warnings} tone="amber" />
            <Summary label="Нет данных" value={info.unknown} tone="amber" />
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
            <span>
              Планировщик:{" "}
              <strong className="font-medium text-slate-600 dark:text-slate-300">
                {info.scheduler.running ? "работает" : "остановлен"}
              </strong>
            </span>
            <span>Последний тик: {formatTime(info.scheduler.last_tick_at)}</span>
            <span>История: {info.settings.retention_days} дн.</span>
            <span>Параллельно: {info.settings.max_concurrency}</span>
            <span>
              ICMP: {info.settings.ping_enabled ? "включён" : "отключён"}
            </span>
            {info.scheduler.last_error ? (
              <span className="text-rose-600 dark:text-rose-400">
                Ошибка планировщика: {info.scheduler.last_error}
              </span>
            ) : null}
          </div>
        </>
      ) : null}

      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300"
        >
          {error}
        </p>
      ) : null}
      {message ? (
        <p
          role="status"
          className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-700 dark:border-sky-900 dark:bg-sky-950/40 dark:text-sky-300"
        >
          {message}
        </p>
      ) : null}

      {form ? (
        <form className={CARD} onSubmit={submitForm}>
          <h2 className="text-base font-semibold">
            {editingId ? "Изменение цели" : "Новая цель"}
          </h2>
          <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            <Field label="Название" htmlFor="uptime-name">
              <input
                id="uptime-name"
                className={INPUT}
                value={form.name}
                maxLength={80}
                required
                onChange={(event) =>
                  setForm({ ...form, name: event.target.value })
                }
              />
            </Field>

            <Field label="Тип проверки" htmlFor="uptime-kind">
              <select
                id="uptime-kind"
                className={INPUT}
                value={form.kind}
                onChange={(event) => {
                  const kind = event.target.value as Kind;
                  setForm({
                    ...form,
                    kind,
                    port: kind === "tcp" ? form.port : "",
                  });
                }}
              >
                <option value="http">HTTP(S)</option>
                <option value="tcp">TCP-порт</option>
                <option value="ping">ICMP ping</option>
              </select>
            </Field>

            <Field
              label={form.kind === "http" ? "URL" : "Адрес"}
              htmlFor="uptime-target"
              hint={
                form.kind === "http"
                  ? "Только http:// или https://, без учётных данных."
                  : "IP-адрес или DNS-имя без схемы и пути."
              }
            >
              <input
                id="uptime-target"
                className={INPUT}
                value={form.target}
                maxLength={2048}
                required
                placeholder={targetPlaceholder(form.kind)}
                onChange={(event) =>
                  setForm({ ...form, target: event.target.value })
                }
              />
            </Field>

            {form.kind === "tcp" ? (
              <Field label="Порт" htmlFor="uptime-port">
                <input
                  id="uptime-port"
                  className={INPUT}
                  type="number"
                  min={1}
                  max={65535}
                  value={form.port}
                  required
                  onChange={(event) =>
                    setForm({ ...form, port: event.target.value })
                  }
                />
              </Field>
            ) : null}

            {form.kind === "http" ? (
              <>
                <Field label="Метод" htmlFor="uptime-method">
                  <select
                    id="uptime-method"
                    className={INPUT}
                    value={form.method}
                    onChange={(event) =>
                      setForm({
                        ...form,
                        method: event.target.value === "HEAD" ? "HEAD" : "GET",
                      })
                    }
                  >
                    <option value="GET">GET</option>
                    <option value="HEAD">HEAD</option>
                  </select>
                </Field>
                <Field
                  label="Ожидаемый статус"
                  htmlFor="uptime-status"
                  hint="Диапазон, например 200-399, или один код."
                >
                  <input
                    id="uptime-status"
                    className={INPUT}
                    value={form.expected_status}
                    required
                    onChange={(event) =>
                      setForm({ ...form, expected_status: event.target.value })
                    }
                  />
                </Field>
              </>
            ) : null}

            <Field
              label="Интервал, секунд"
              htmlFor="uptime-interval"
              hint="От 15 до 86400."
            >
              <input
                id="uptime-interval"
                className={INPUT}
                type="number"
                min={15}
                max={86400}
                value={form.interval_seconds}
                required
                onChange={(event) =>
                  setForm({ ...form, interval_seconds: event.target.value })
                }
              />
            </Field>

            <Field
              label="Таймаут, секунд"
              htmlFor="uptime-timeout"
              hint="Меньше интервала, от 1 до 60."
            >
              <input
                id="uptime-timeout"
                className={INPUT}
                type="number"
                min={1}
                max={60}
                value={form.timeout_seconds}
                required
                onChange={(event) =>
                  setForm({ ...form, timeout_seconds: event.target.value })
                }
              />
            </Field>

            {form.kind === "http" && /^https:\/\//i.test(form.target.trim()) ? (
              <Field
                label="Предупреждать об истечении TLS, дней"
                htmlFor="uptime-tls-warning-days"
                hint="0 отключает проверку срока действия сертификата. Диапазон: 0–365."
              >
                <input
                  id="uptime-tls-warning-days"
                  className={INPUT}
                  type="number"
                  min={0}
                  max={365}
                  value={form.tls_warning_days}
                  required
                  onChange={(event) =>
                    setForm({ ...form, tls_warning_days: event.target.value })
                  }
                />
              </Field>
            ) : null}

            <Field
              label="Порог задержки, мс"
              htmlFor="uptime-latency-warning"
              hint="Оставьте пустым, чтобы не предупреждать о высокой задержке."
            >
              <input
                id="uptime-latency-warning"
                className={INPUT}
                type="number"
                min={1}
                max={60000}
                value={form.latency_warning_ms}
                onChange={(event) =>
                  setForm({ ...form, latency_warning_ms: event.target.value })
                }
              />
            </Field>

            <Field
              label="Подавление повторных уведомлений, секунд"
              htmlFor="uptime-notification-cooldown"
              hint="После паузы актуальное состояние отправится, если оно всё ещё изменилось. 0 отключает подавление."
            >
              <input
                id="uptime-notification-cooldown"
                className={INPUT}
                type="number"
                min={0}
                max={86400}
                value={form.notification_cooldown_seconds}
                required
                onChange={(event) =>
                  setForm({
                    ...form,
                    notification_cooldown_seconds: event.target.value,
                  })
                }
              />
            </Field>

            <Field
              label="Начало окна обслуживания"
              htmlFor="uptime-maintenance-start"
              hint="Локальное время браузера. Проверки продолжаются, уведомления подавляются."
            >
              <input
                id="uptime-maintenance-start"
                className={INPUT}
                type="datetime-local"
                value={form.maintenance_start_at}
                required={Boolean(form.maintenance_start_at || form.maintenance_end_at)}
                onChange={(event) =>
                  setForm({ ...form, maintenance_start_at: event.target.value })
                }
              />
            </Field>

            <Field
              label="Окончание окна обслуживания"
              htmlFor="uptime-maintenance-end"
              hint="После окончания проверки продолжаются, уведомления возобновляются."
            >
              <input
                id="uptime-maintenance-end"
                className={INPUT}
                type="datetime-local"
                value={form.maintenance_end_at}
                required={Boolean(form.maintenance_start_at || form.maintenance_end_at)}
                onChange={(event) =>
                  setForm({ ...form, maintenance_end_at: event.target.value })
                }
              />
            </Field>

            <div className="flex flex-col gap-2 pt-1 md:col-span-2 xl:col-span-3">
              {form.kind === "http" ? (
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={form.verify_tls}
                    onChange={(event) =>
                      setForm({ ...form, verify_tls: event.target.checked })
                    }
                  />
                  Проверять доверие TLS-сертификату
                </label>
              ) : null}
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={form.enabled}
                  onChange={(event) =>
                    setForm({ ...form, enabled: event.target.checked })
                  }
                />
                Проверка включена
              </label>
            </div>
          </div>

          <p className="mt-3 text-xs text-slate-500">
            Изменения вступят в силу после подтверждения. До этого активные
            проверки продолжают работать по прежним параметрам.
          </p>

          <div className="mt-4 flex flex-wrap gap-2">
            <button type="submit" className={PRIMARY} disabled={saving}>
              {saving
                ? "Отправка…"
                : editingId
                  ? "Сохранить запрос"
                  : "Создать запрос"}
            </button>
            <button
              type="button"
              className={SECONDARY}
              onClick={closeForm}
              disabled={saving}
            >
              Отмена
            </button>
          </div>
        </form>
      ) : null}

      {loading && targets.length === 0 ? (
        <p className="text-sm text-slate-500">Загрузка целей…</p>
      ) : null}

      {!loading && targets.length === 0 && form === null ? (
        <div className={`${CARD} text-sm text-slate-500`}>
          Целей пока нет. Добавьте HTTP-адрес, TCP-порт или хост для ICMP, чтобы
          начать наблюдение.
        </div>
      ) : null}

      <div className="space-y-3">
        {targets.map((target) => {
          const status = target.effective_status;
          const maintenance = maintenanceLabel(target);
          return (
            <article key={target.id} className={CARD}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="truncate text-base font-semibold">
                      {target.name}
                    </h2>
                    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                      {KIND_LABELS[target.kind]}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_STYLES[status]}`}
                    >
                      {STATUS_LABELS[status]}
                    </span>
                  </div>
                  <p className="mt-1 break-all font-mono text-sm text-slate-500">
                    {target.target}
                    {target.kind === "tcp" ? `:${target.port}` : ""}
                  </p>
                  {maintenance ? (
                    <p className="mt-2 rounded-lg bg-sky-50 px-3 py-2 text-xs text-sky-800 dark:bg-sky-950/50 dark:text-sky-200">
                      {maintenance}
                    </p>
                  ) : null}
                  <HealthStrip checks={target.recent_checks ?? []} />
                </div>
                <div className="flex flex-wrap gap-2">
                  {info?.can_check ? (
                    <button
                      type="button"
                      className={SECONDARY}
                      onClick={() => void checkNow(target)}
                      disabled={busyId === target.id}
                    >
                      {busyId === target.id ? "Проверка…" : "Проверить"}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className={SECONDARY}
                    onClick={() => toggleHistory(target.id)}
                  >
                    {historyId === target.id ? "Скрыть историю" : "История"}
                  </button>
                  {info?.can_update ? (
                    <button
                      type="button"
                      className={SECONDARY}
                      onClick={() => beginEdit(target)}
                      disabled={busyId === target.id}
                    >
                      Изменить
                    </button>
                  ) : null}
                  {info?.can_update ? (
                    <button
                      type="button"
                      className={SECONDARY}
                      onClick={() => void toggleTarget(target)}
                      disabled={busyId === target.id}
                    >
                      {target.enabled ? "Пауза" : "Включить"}
                    </button>
                  ) : null}
                  {info?.can_delete ? (
                    <button
                      type="button"
                      className={DANGER}
                      onClick={() => void removeTarget(target)}
                      disabled={busyId === target.id}
                    >
                      Удалить
                    </button>
                  ) : null}
                </div>
              </div>

              <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
                <div>
                  <dt className={LABEL}>Задержка</dt>
                  <dd className="mt-1">{formatLatency(target.last_latency_ms)}</dd>
                </div>
                <div>
                  <dt className={LABEL}>Доступность 24 ч</dt>
                  <dd className="mt-1">
                    {target.uptime_percent === null
                      ? "—"
                      : `${target.uptime_percent}%`}
                    <span className="ml-1 text-xs text-slate-400">
                      ({target.up_24h}/{target.checks_24h})
                    </span>
                  </dd>
                </div>
                <div>
                  <dt className={LABEL}>Последняя проверка</dt>
                  <dd className="mt-1">{formatTime(target.last_checked_at)}</dd>
                </div>
                <div>
                  <dt className={LABEL}>Следующая проверка</dt>
                  <dd className="mt-1">
                    {target.enabled ? formatTime(target.next_check_at) : "на паузе"}
                  </dd>
                </div>
                <div>
                  <dt className={LABEL}>Порог задержки</dt>
                  <dd className="mt-1">
                    {target.latency_warning_ms === null
                      ? "не задан"
                      : `${target.latency_warning_ms} мс`}
                  </dd>
                </div>
                {target.last_tls_expires_at ? (
                  <div>
                    <dt className={LABEL}>TLS-сертификат истекает</dt>
                    <dd className="mt-1">
                      {formatTime(target.last_tls_expires_at)}
                      {target.last_tls_days_remaining !== null ? (
                        <span className="ml-1 text-xs text-slate-400">
                          ({target.last_tls_days_remaining < 0
                            ? `просрочен ${Math.abs(target.last_tls_days_remaining)} дн.`
                            : `${target.last_tls_days_remaining} дн.`})
                        </span>
                      ) : null}
                    </dd>
                  </div>
                ) : null}
                <div>
                  <dt className={LABEL}>Подавление уведомлений</dt>
                  <dd className="mt-1">
                    {target.notification_cooldown_seconds === 0
                      ? "выключено"
                      : `${target.notification_cooldown_seconds} с`}
                  </dd>
                </div>
              </dl>

              {target.last_error ? (
                <p className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:bg-rose-950/40 dark:text-rose-300">
                  {target.last_error}
                </p>
              ) : null}
              {target.last_warning ? (
                <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                  {target.last_warning}
                </p>
              ) : null}
              {target.consecutive_failures > 0 ? (
                <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">
                  Неудачных проверок подряд: {target.consecutive_failures}
                </p>
              ) : null}

              {historyId === target.id ? (
                <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  {historyLoading ? (
                    <p className="p-3 text-sm text-slate-500">
                      Загрузка истории…
                    </p>
                  ) : history.length === 0 ? (
                    <p className="p-3 text-sm text-slate-500">
                      История пуста. Выполните проверку вручную.
                    </p>
                  ) : (
                    <table className="min-w-full text-left text-xs">
                      <thead className="bg-slate-50 text-slate-500 dark:bg-slate-950/60">
                        <tr>
                          <th className="px-3 py-2 font-medium">Время</th>
                          <th className="px-3 py-2 font-medium">Статус</th>
                          <th className="px-3 py-2 font-medium">Задержка</th>
                          <th className="px-3 py-2 font-medium">Предупреждение</th>
                          <th className="px-3 py-2 font-medium">Код</th>
                          <th className="px-3 py-2 font-medium">Ошибка</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                        {history.map((row) => (
                          <tr key={row.id}>
                            <td className="whitespace-nowrap px-3 py-2">
                              {formatTime(row.checked_at)}
                            </td>
                            <td className="px-3 py-2">
                              <span
                                className={
                                  row.status === "up"
                                    ? "text-emerald-600 dark:text-emerald-400"
                                    : "text-rose-600 dark:text-rose-400"
                                }
                              >
                                {row.status === "up" ? "Доступна" : "Недоступна"}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-3 py-2">
                              {formatLatency(row.latency_ms)}
                            </td>
                            <td className="px-3 py-2 text-amber-700 dark:text-amber-300">
                              {row.warning ?? "—"}
                            </td>
                            <td className="px-3 py-2">{row.status_code ?? "—"}</td>
                            <td className="px-3 py-2 text-slate-500">
                              {row.error ?? "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              ) : null}
            </article>
          );
        })}
      </div>
    </section>
  );
}
