"use client";

import Link from "next/link";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Loader2,
  Lock,
  Play,
  Plus,
  Power,
  RefreshCw,
  Settings2,
  Trash2,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ModuleInstallDialog } from "@/components/ModuleInstallDialog";
import { ModuleIcon, useModuleRegistry } from "@/components/ModuleRegistry";
import { ModuleSettingsDialog } from "@/components/ModuleSettingsDialog";
import { apiRequest } from "@/lib/api";
import { notifyConfirmationsChanged } from "@/lib/events";
import type { ModuleInfo } from "@/lib/module-types";

function StateBadge({ module }: { module: ModuleInfo }) {
  if (module.state === "error") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-red-300 bg-red-50 px-2 py-0.5 text-[11px] font-medium text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
        <AlertTriangle size={12} aria-hidden="true" /> Ошибка
      </span>
    );
  }
  if (!module.enabled) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-slate-300 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
        <Power size={12} aria-hidden="true" /> Выключен
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
      <CheckCircle2 size={12} aria-hidden="true" /> Активен
    </span>
  );
}

export default function ModulesPage() {
  const auth = useAuth();
  const {
    modules,
    discoveryErrors,
    restartRequired,
    pendingRestart,
    loading,
    error,
    refresh,
  } = useModuleRegistry();
  const canManage = auth.hasPermission("modules.manage");

  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [actionError, setActionError] = React.useState<string | null>(null);
  const [requests, setRequests] = React.useState<Record<string, string>>({});
  const [settingsModule, setSettingsModule] =
    React.useState<ModuleInfo | null>(null);
  const [installOpen, setInstallOpen] = React.useState(false);

  async function toggle(module: ModuleInfo) {
    if (!canManage) return;
    const enable = !module.enabled;
    if (
      !enable &&
      !window.confirm(
        `Отключить модуль «${module.name}»? Его вкладка и API перестанут работать.`,
      )
    ) {
      return;
    }
    setBusyId(module.id);
    setActionError(null);
    try {
      const confirmation = await apiRequest<{ id: string; status: string }>(
        `/api/modules/${module.id}/${enable ? "enable" : "disable"}`,
        { method: "POST", json: {} },
      );
      setRequests((current) => ({ ...current, [module.id]: confirmation.id }));
      notifyConfirmationsChanged();
    } catch (cause) {
      setActionError(
        cause instanceof Error ? cause.message : "Не удалось создать запрос",
      );
    } finally {
      setBusyId(null);
    }
  }

  async function uninstall(module: ModuleInfo) {
    if (!canManage) return;
    if (
      !window.confirm(
        `Удалить модуль «${module.name}»? Каталог будет перемещён в ` +
          `data/modules/.trash, API модуля сразу закроется. Для полной ` +
          `выгрузки кода перезапустите backend.`,
      )
    ) {
      return;
    }
    setBusyId(module.id);
    setActionError(null);
    try {
      const confirmation = await apiRequest<{ id: string; status: string }>(
        `/api/modules/${module.id}/uninstall`,
        { method: "POST", json: {} },
      );
      setRequests((current) => ({ ...current, [module.id]: confirmation.id }));
      notifyConfirmationsChanged();
    } catch (cause) {
      setActionError(
        cause instanceof Error ? cause.message : "Не удалось создать запрос",
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Модули</h1>
          <p className="mt-1 text-sm text-slate-500">
            Включение и выключение выполняются после подтверждения. Код модулей
            загружается при старте приложения.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canManage ? (
            <button
              type="button"
              onClick={() => setInstallOpen(true)}
              className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
            >
              <Plus size={15} aria-hidden="true" />
              Добавить модуль
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => void refresh()}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white dark:border-slate-700 dark:hover:bg-slate-900"
          >
            <RefreshCw size={15} aria-hidden="true" />
            Обновить
          </button>
        </div>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}
      {actionError ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {actionError}
        </div>
      ) : null}

      {restartRequired ? (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          <div className="font-semibold">Требуется перезапуск backend</div>
          <p className="mt-1">
            Изменения в каталоге модулей вступят в силу только после
            перезапуска. Включение и выключение уже загруженных модулей
            работает без рестарта.
          </p>
          {pendingRestart?.module_id ? (
            <p className="mt-2 font-mono text-xs">
              {pendingRestart.action}: {pendingRestart.module_id}
            </p>
          ) : null}
        </div>
      ) : null}

      {discoveryErrors.length > 0 ? (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          <div className="font-semibold">Модули с ошибками манифеста</div>
          <ul className="mt-2 list-disc space-y-1 pl-5 font-mono text-xs">
            {discoveryErrors.map((item) => (
              <li key={item.id}>
                <strong>{item.id}</strong>: {item.error}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {loading && modules.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <Loader2 className="animate-spin" size={16} aria-hidden="true" />
          Загрузка модулей…
        </div>
      ) : null}

      <div className="grid gap-4 md:grid-cols-2">
        {modules.map((module) => {
          const requestId = requests[module.id];
          return (
            <article
              key={module.id}
              className="flex flex-col rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex min-w-0 items-start gap-3">
                  <div className="rounded-xl bg-slate-100 p-2.5 text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                    <ModuleIcon name={module.icon} size={20} />
                  </div>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="truncate font-semibold">{module.name}</h2>
                      <span className="text-xs text-slate-400">
                        v{module.version}
                      </span>
                      {module.is_core ? (
                        <span className="inline-flex items-center gap-1 rounded-full border border-sky-300 bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-200">
                          <Lock size={11} aria-hidden="true" /> Ядро
                        </span>
                      ) : null}
                      {module.source === "installed" ? (
                        <span className="rounded-full border border-violet-300 bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-700 dark:border-violet-900 dark:bg-violet-950 dark:text-violet-200">
                          Установлен
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-1 line-clamp-3 text-sm text-slate-500">
                      {module.description || "Без описания"}
                    </p>
                  </div>
                </div>
                <StateBadge module={module} />
              </div>

              {module.error ? (
                <p className="mt-3 break-words rounded-lg bg-red-50 p-2 font-mono text-xs text-red-800 dark:bg-red-950 dark:text-red-200">
                  {module.error}
                </p>
              ) : null}

              {module.permissions.length > 0 ? (
                <div className="mt-3 flex flex-wrap gap-1">
                  {module.permissions.slice(0, 8).map((permission) => (
                    <span
                      key={permission}
                      className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                    >
                      {permission}
                    </span>
                  ))}
                </div>
              ) : null}

              {requestId ? (
                <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
                  Создан запрос <code>{requestId}</code>.{" "}
                  <Link
                    href="/confirmations"
                    className="font-medium underline underline-offset-2"
                  >
                    Перейти к подтверждению
                  </Link>
                </div>
              ) : null}

              <div className="mt-auto flex flex-wrap items-center gap-2 pt-4">
                {module.tab && module.available ? (
                  <Link
                    href={module.tab.route}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <ExternalLink size={13} aria-hidden="true" />
                    Открыть
                  </Link>
                ) : null}

                {module.settings.length > 0 && canManage ? (
                  <button
                    type="button"
                    onClick={() => setSettingsModule(module)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <Settings2 size={13} aria-hidden="true" />
                    Настроить ({module.settings.length})
                  </button>
                ) : null}

                {canManage && !module.is_core ? (
                  <button
                    type="button"
                    disabled={busyId === module.id || module.state === "error"}
                    onClick={() => void toggle(module)}
                    className={[
                      "ml-auto inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium disabled:opacity-50",
                      module.enabled
                        ? "border border-red-300 text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
                        : "bg-slate-900 text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200",
                    ].join(" ")}
                  >
                    {busyId === module.id ? (
                      <Loader2 className="animate-spin" size={13} aria-hidden="true" />
                    ) : module.enabled ? (
                      <Power size={13} aria-hidden="true" />
                    ) : (
                      <Play size={13} aria-hidden="true" />
                    )}
                    {module.enabled ? "Отключить" : "Включить"}
                  </button>
                ) : null}

                {canManage && module.source === "installed" ? (
                  <button
                    type="button"
                    disabled={busyId === module.id}
                    onClick={() => void uninstall(module)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-red-300 px-3 py-1.5 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
                  >
                    <Trash2 size={13} aria-hidden="true" />
                    Удалить
                  </button>
                ) : null}
              </div>
            </article>
          );
        })}
      </div>

      {!loading && modules.length === 0 && !error ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500 dark:border-slate-700">
          Модули не найдены. Нажмите «Добавить модуль», чтобы установить ZIP
          или создать шаблон.
        </div>
      ) : null}

      {settingsModule ? (
        <ModuleSettingsDialog
          module={settingsModule}
          onClose={() => setSettingsModule(null)}
          onSaved={() => void refresh({ silent: true })}
        />
      ) : null}

      {installOpen ? (
        <ModuleInstallDialog
          onClose={() => setInstallOpen(false)}
          onChanged={() => void refresh({ silent: true })}
        />
      ) : null}
    </div>
  );
}