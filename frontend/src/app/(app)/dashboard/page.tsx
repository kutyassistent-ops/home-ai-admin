"use client";

import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock3,
  Cpu,
  Database,
  Loader2,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import {
  ModuleIcon,
  useModuleRegistry,
} from "@/components/ModuleRegistry";
import { usePendingConfirmations } from "@/components/PendingConfirmationsProvider";
import { apiRequest } from "@/lib/api";

interface HealthResponse {
  status: string;
  version: string;
  database: string;
  uptime_seconds: number;
  modules: {
    total: number;
    enabled: number;
    errors: number;
  };
}

interface AuditItem {
  id: number;
  created_at: string;
  username: string | null;
  module_id: string | null;
  action: string;
  result: "success" | "denied" | "error";
  ip_address: string | null;
}

interface AuditResponse {
  items: AuditItem[];
  total: number;
  limit: number;
  offset: number;
}

type Tone = "ok" | "warn" | "danger" | "neutral";

const TONE_ICON: Record<Tone, string> = {
  ok: "bg-emerald-50 text-emerald-600 dark:bg-emerald-950 dark:text-emerald-300",
  warn: "bg-amber-50 text-amber-600 dark:bg-amber-950 dark:text-amber-300",
  danger: "bg-red-50 text-red-600 dark:bg-red-950 dark:text-red-300",
  neutral: "bg-sky-50 text-sky-600 dark:bg-sky-950 dark:text-sky-300",
};

const TONE_DOT: Record<Tone, string> = {
  ok: "bg-emerald-500",
  warn: "bg-amber-500",
  danger: "bg-red-500",
  neutral: "bg-slate-400",
};

const RESULT_STYLES: Record<AuditItem["result"], string> = {
  success:
    "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  denied:
    "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200",
  error:
    "border-red-300 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-200",
};

function formatRelativeTime(value: string): string {
  const then = new Date(value).getTime();
  if (!Number.isFinite(then)) return "—";
  const diff = Math.max(0, Date.now() - then);
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return "только что";
  if (minutes < 60) return `${minutes} мин назад`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} ч назад`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} дн назад`;
  return new Date(value).toLocaleDateString("ru-RU");
}

function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const days = Math.floor(seconds / 86_400);
  const hours = Math.floor((seconds % 86_400) / 3_600);
  const minutes = Math.floor((seconds % 3_600) / 60);
  if (days > 0) return `${days} д ${hours} ч`;
  if (hours > 0) return `${hours} ч ${minutes} мин`;
  return `${Math.max(1, minutes)} мин`;
}

function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  tone,
  href,
}: {
  label: string;
  value: string;
  hint: string;
  icon: LucideIcon;
  tone: Tone;
  href?: string;
}) {
  const content = (
    <div className="flex items-start gap-3">
      <span
        className={[
          "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl",
          TONE_ICON[tone],
        ].join(" ")}
      >
        <Icon size={18} aria-hidden="true" />
      </span>
      <div className="min-w-0">
        <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
          {label}
        </div>
        <div className="mt-0.5 text-2xl font-semibold tracking-tight">
          {value}
        </div>
        <div className="mt-0.5 truncate text-xs text-slate-500">{hint}</div>
      </div>
    </div>
  );

  const className =
    "rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900";

  if (href) {
    return (
      <Link
        href={href}
        className={`${className} transition-colors hover:border-sky-300 hover:bg-sky-50/40 dark:hover:border-sky-800 dark:hover:bg-sky-950/20`}
      >
        {content}
      </Link>
    );
  }

  return <div className={className}>{content}</div>;
}

function PanelHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 px-4 py-3 dark:border-slate-800">
      <div>
        <h2 className="text-sm font-semibold">{title}</h2>
        {description ? (
          <p className="mt-0.5 text-xs text-slate-500">{description}</p>
        ) : null}
      </div>
      {action}
    </div>
  );
}

function InfoRow({
  label,
  value,
  tone,
  mono = false,
}: {
  label: string;
  value: string;
  tone?: Tone;
  mono?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-3 px-4 py-2.5 text-sm">
      <span className="text-slate-500">{label}</span>
      <span className="flex min-w-0 items-center gap-1.5 text-right font-medium">
        {tone ? (
          <span
            className={["h-2 w-2 shrink-0 rounded-full", TONE_DOT[tone]].join(
              " ",
            )}
            aria-hidden="true"
          />
        ) : null}
        <span className={mono ? "truncate font-mono text-xs" : "truncate"}>
          {value}
        </span>
      </span>
    </div>
  );
}

export default function DashboardPage() {
  const auth = useAuth();
  const {
    modules,
    tabs,
    loading: modulesLoading,
    getModule,
    refresh: refreshModules,
  } = useModuleRegistry();
  const pending = usePendingConfirmations();

  const [health, setHealth] = React.useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = React.useState<string | null>(null);
  const [audit, setAudit] = React.useState<AuditItem[]>([]);
  const [auditTotal, setAuditTotal] = React.useState<number | null>(null);
  const [auditError, setAuditError] = React.useState<string | null>(null);
  const [refreshing, setRefreshing] = React.useState(false);

  const canViewAudit = auth.hasPermission("audit.read");
  const canViewConfirmations = auth.hasPermission("confirmations.read");

  const loadHealth = React.useCallback(async () => {
    try {
      const data = await apiRequest<HealthResponse>("/api/health");
      setHealth(data);
      setHealthError(null);
    } catch (cause) {
      setHealthError(
        cause instanceof Error ? cause.message : "Нет связи с сервером",
      );
    }
  }, []);

  const loadAudit = React.useCallback(async () => {
    if (!canViewAudit) return;
    try {
      const data = await apiRequest<AuditResponse>("/api/audit?limit=6");
      setAudit(data.items);
      setAuditTotal(data.total);
      setAuditError(null);
    } catch (cause) {
      setAuditError(
        cause instanceof Error
          ? cause.message
          : "Не удалось загрузить журнал",
      );
    }
  }, [canViewAudit]);

  React.useEffect(() => {
    void loadHealth();
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void loadHealth();
    }, 15_000);
    return () => clearInterval(timer);
  }, [loadHealth]);

  React.useEffect(() => {
    if (!canViewAudit) return;
    void loadAudit();
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void loadAudit();
    }, 30_000);
    return () => clearInterval(timer);
  }, [canViewAudit, loadAudit]);

  const refreshAll = React.useCallback(async () => {
    setRefreshing(true);
    await Promise.allSettled([
      loadHealth(),
      loadAudit(),
      refreshModules({ silent: true }),
      pending.refresh(),
    ]);
    setRefreshing(false);
  }, [loadAudit, loadHealth, pending, refreshModules]);

  const displayName =
    auth.user?.display_name?.trim() || auth.user?.username || "Администратор";
  const chatTab = tabs.find((tab) => tab.module_id === "chat");

  const modulesTotal = modules.length;
  const modulesEnabled = modules.filter((module) => module.enabled).length;
  const moduleErrors = modules.filter(
    (module) => module.state === "error",
  ).length;

  const systemOk =
    Boolean(health) && health?.status === "ok" && health?.database === "ok";
  const systemTone: Tone = !health ? "neutral" : systemOk ? "ok" : "danger";
  const systemLabel = !health
    ? "Нет данных"
    : systemOk
      ? "В норме"
      : "Есть проблемы";

  return (
    <div className="space-y-5">
      <header className="relative overflow-hidden rounded-2xl border border-slate-800 bg-slate-900 p-6 text-white shadow-sm sm:p-8">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -right-24 -top-24 h-64 w-64 rounded-full bg-sky-500/20 blur-3xl"
        />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -bottom-32 right-16 h-64 w-64 rounded-full bg-emerald-400/10 blur-3xl"
        />

        <button
          type="button"
          onClick={() => void refreshAll()}
          disabled={refreshing}
          className="absolute right-4 top-4 inline-flex items-center gap-1.5 rounded-lg border border-white/20 bg-white/10 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-white/20 disabled:opacity-60"
        >
          <RefreshCw
            size={13}
            className={refreshing ? "animate-spin" : ""}
            aria-hidden="true"
          />
          <span className="hidden sm:inline">Обновить</span>
        </button>

        <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-sky-300">
          Обзор
        </p>
        <h1 className="mt-2 pr-24 text-2xl font-semibold tracking-tight sm:text-3xl">
          Здравствуйте, {displayName}
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-slate-300">
          Всё работает локально: состояние модулей, подтверждения и журнал
          действий собраны на одной странице.
        </p>

        <div className="mt-5 flex flex-wrap items-center gap-2">
          <Link
            href="/modules"
            className="inline-flex items-center gap-1.5 rounded-lg bg-white px-3 py-2 text-xs font-semibold text-slate-900 hover:bg-slate-100"
          >
            Управление модулями
            <ArrowRight size={14} aria-hidden="true" />
          </Link>
          {canViewConfirmations ? (
            <Link
              href="/confirmations"
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/20 bg-white/10 px-3 py-2 text-xs font-medium text-white hover:bg-white/20"
            >
              <ShieldCheck size={14} aria-hidden="true" />
              Подтверждения
              {pending.count > 0 ? (
                <span className="inline-flex min-w-[1.1rem] items-center justify-center rounded-full bg-amber-400 px-1 text-[10px] font-bold text-slate-900">
                  {pending.count > 99 ? "99+" : pending.count}
                </span>
              ) : null}
            </Link>
          ) : null}
          {chatTab ? (
            <Link
              href={chatTab.route}
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/20 bg-white/10 px-3 py-2 text-xs font-medium text-white hover:bg-white/20"
            >
              Открыть чат
              <ArrowRight size={14} aria-hidden="true" />
            </Link>
          ) : null}
        </div>
      </header>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Система"
          value={systemLabel}
          hint={
            health
              ? `API · БД ${health.database === "ok" ? "OK" : "ошибка"}`
              : "Проверяем API…"
          }
          icon={Activity}
          tone={systemTone}
        />
        <StatCard
          label="Модули"
          value={
            modulesLoading && modules.length === 0
              ? "… / …"
              : `${modulesEnabled} / ${modulesTotal}`
          }
          hint={
            modulesLoading && modules.length === 0
              ? "Загрузка списка модулей…"
              : moduleErrors > 0
                ? `${moduleErrors} с ошибкой`
                : "Все доступные модули"
          }
          icon={Cpu}
          tone={
            modulesLoading && modules.length === 0
              ? "neutral"
              : moduleErrors > 0
                ? "warn"
                : "ok"
          }
          href="/modules"
        />
        {canViewConfirmations ? (
          <StatCard
            label="Ожидают решения"
            value={String(pending.count)}
            hint={
              pending.count > 0
                ? "Требуется подтверждение"
                : "Очередь пуста"
            }
            icon={ShieldCheck}
            tone={pending.count > 0 ? "warn" : "ok"}
            href="/confirmations"
          />
        ) : null}
        {canViewAudit ? (
          <StatCard
            label="События аудита"
            value={auditTotal !== null ? String(auditTotal) : "—"}
            hint="Append-only журнал"
            icon={ScrollText}
            tone="neutral"
            href="/audit"
          />
        ) : null}
      </div>

      <div className="grid gap-5 xl:grid-cols-3">
        <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900 xl:col-span-2">
          <PanelHeader
            title="Быстрый доступ"
            description="Активные модули приложения"
            action={
              <Link
                href="/modules"
                className="inline-flex items-center gap-1 text-xs font-medium text-sky-700 hover:underline dark:text-sky-300"
              >
                Все модули
                <ArrowRight size={12} aria-hidden="true" />
              </Link>
            }
          />

          {modulesLoading && tabs.length === 0 ? (
            <div className="flex items-center gap-2 p-4 text-sm text-slate-500">
              <Loader2 className="animate-spin" size={16} aria-hidden="true" />
              Загрузка модулей…
            </div>
          ) : tabs.length === 0 ? (
            <div className="p-6 text-center text-sm text-slate-500">
              Нет активных модулей. Включите их в разделе «Модули».
            </div>
          ) : (
            <div className="grid gap-2 p-3 sm:grid-cols-2">
              {tabs.map((tab) => {
                const module = getModule(tab.module_id);
                return (
                  <Link
                    key={tab.id}
                    href={tab.route}
                    className="group flex items-start gap-3 rounded-lg border border-slate-200 p-3 transition-colors hover:border-sky-300 hover:bg-sky-50/50 dark:border-slate-800 dark:hover:border-sky-800 dark:hover:bg-sky-950/30"
                  >
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                      <ModuleIcon name={tab.icon} size={18} />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5 text-sm font-medium">
                        {tab.title}
                        <ArrowRight
                          size={12}
                          className="opacity-0 transition-opacity group-hover:opacity-100"
                          aria-hidden="true"
                        />
                      </span>
                      <span className="mt-0.5 line-clamp-2 block text-xs text-slate-500">
                        {module?.description || "Открыть модуль"}
                      </span>
                    </span>
                  </Link>
                );
              })}
            </div>
          )}
        </section>

        <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <PanelHeader
            title="Состояние системы"
            description="Обновляется каждые 15 секунд"
          />
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            <InfoRow label="API" value={systemLabel} tone={systemTone} />
            <InfoRow
              label="База данных"
              value={
                health
                  ? health.database === "ok"
                    ? "SQLite доступна"
                    : "Ошибка"
                  : "—"
              }
              tone={health ? (health.database === "ok" ? "ok" : "danger") : "neutral"}
            />
            <InfoRow label="Версия" value={health?.version ?? "—"} mono />
            <InfoRow
              label="Аптайм"
              value={health ? formatUptime(health.uptime_seconds) : "—"}
            />
            <InfoRow
              label="Модули"
              value={
                health
                  ? `${health.modules.enabled} из ${health.modules.total}`
                  : `${modulesEnabled} из ${modulesTotal}`
              }
              tone={moduleErrors > 0 ? "warn" : "ok"}
            />
            <InfoRow
              label="Ошибки модулей"
              value={String(moduleErrors)}
              tone={moduleErrors > 0 ? "danger" : "ok"}
            />
          </div>
          {healthError ? (
            <div className="border-t border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
              <span className="inline-flex items-center gap-1.5">
                <AlertTriangle size={13} aria-hidden="true" />
                {healthError}
              </span>
            </div>
          ) : null}
        </section>
      </div>

      {canViewConfirmations || canViewAudit ? (
        <div className="grid gap-5 xl:grid-cols-2">
          {canViewConfirmations ? (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <PanelHeader
                title="Требуют решения"
                description={
                  pending.count > 0
                    ? `${pending.count} запрос(ов) ожидают подтверждения`
                    : "Очередь пуста"
                }
                action={
                  <Link
                    href="/confirmations"
                    className="inline-flex items-center gap-1 text-xs font-medium text-sky-700 hover:underline dark:text-sky-300"
                  >
                    Все
                    <ArrowRight size={12} aria-hidden="true" />
                  </Link>
                }
              />

              {pending.loading && pending.items.length === 0 ? (
                <div className="flex items-center gap-2 p-4 text-sm text-slate-500">
                  <Loader2
                    className="animate-spin"
                    size={16}
                    aria-hidden="true"
                  />
                  Загрузка…
                </div>
              ) : pending.items.length === 0 ? (
                <div className="p-6 text-center text-sm text-slate-500">
                  Нет запросов, ожидающих решения.
                </div>
              ) : (
                <div className="divide-y divide-slate-100 dark:divide-slate-800">
                  {pending.items.slice(0, 4).map((item) => (
                    <Link
                      key={item.id}
                      href="/confirmations"
                      className="flex items-start gap-3 px-4 py-3 transition-colors hover:bg-slate-50 dark:hover:bg-slate-800/50"
                    >
                      <span
                        className={[
                          "mt-1.5 h-2 w-2 shrink-0 rounded-full",
                          item.access_level === "danger"
                            ? "bg-red-500"
                            : "bg-amber-500",
                        ].join(" ")}
                        aria-hidden="true"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">
                          {item.title}
                        </span>
                        <span className="block truncate text-xs text-slate-500">
                          {item.module_id}.{item.action} ·{" "}
                          {formatRelativeTime(item.created_at)}
                        </span>
                      </span>
                      <span
                        className={[
                          "shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium",
                          item.access_level === "danger"
                            ? "border-red-300 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
                            : "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200",
                        ].join(" ")}
                      >
                        {item.access_level === "danger" ? "опасное" : "confirm"}
                      </span>
                    </Link>
                  ))}
                </div>
              )}

              {pending.error ? (
                <div className="border-t border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
                  <span className="inline-flex items-center gap-1.5">
                    <AlertTriangle size={13} aria-hidden="true" />
                    {pending.error}
                  </span>
                </div>
              ) : null}
            </section>
          ) : null}

          {canViewAudit ? (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <PanelHeader
                title="Последние события"
                description={
                  auditTotal !== null
                    ? `Всего записей: ${auditTotal}`
                    : "Append-only журнал"
                }
                action={
                  <Link
                    href="/audit"
                    className="inline-flex items-center gap-1 text-xs font-medium text-sky-700 hover:underline dark:text-sky-300"
                  >
                    Весь журнал
                    <ArrowRight size={12} aria-hidden="true" />
                  </Link>
                }
              />

              {auditError ? (
                <div className="flex items-center gap-1.5 p-4 text-sm text-red-700 dark:text-red-300">
                  <AlertTriangle size={14} aria-hidden="true" />
                  {auditError}
                </div>
              ) : audit.length === 0 ? (
                <div className="p-6 text-center text-sm text-slate-500">
                  Записей пока нет.
                </div>
              ) : (
                <div className="divide-y divide-slate-100 dark:divide-slate-800">
                  {audit.map((item) => {
                    const Icon =
                      item.result === "success"
                        ? CheckCircle2
                        : item.result === "denied"
                          ? Clock3
                          : XCircle;
                    return (
                      <div
                        key={item.id}
                        className="flex items-start gap-3 px-4 py-2.5"
                      >
                        <Icon
                          size={15}
                          className={[
                            "mt-0.5 shrink-0",
                            item.result === "success"
                              ? "text-emerald-500"
                              : item.result === "denied"
                                ? "text-amber-500"
                                : "text-red-500",
                          ].join(" ")}
                          aria-hidden="true"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-sm font-medium">
                            {item.action}
                          </div>
                          <div className="truncate text-xs text-slate-500">
                            {item.username ?? "system"} ·{" "}
                            {item.module_id ?? "core"} ·{" "}
                            <span
                              suppressHydrationWarning
                              title={new Date(item.created_at).toLocaleString(
                                "ru-RU",
                              )}
                            >
                              {formatRelativeTime(item.created_at)}
                            </span>
                          </div>
                        </div>
                        <span
                          className={[
                            "shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium",
                            RESULT_STYLES[item.result],
                          ].join(" ")}
                        >
                          {item.result}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          ) : null}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-dashed border-slate-300 p-4 text-xs text-slate-500 dark:border-slate-700">
        <Database size={14} aria-hidden="true" />
        Данные хранятся только в локальной SQLite.
        <span className="text-slate-300 dark:text-slate-700">·</span>
        <span className="inline-flex items-center gap-1">
          <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px] dark:border-slate-700">
            Ctrl K
          </kbd>
          быстрый поиск по приложению
        </span>
      </div>
    </div>
  );
}
