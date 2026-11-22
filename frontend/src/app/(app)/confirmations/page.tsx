"use client";

import {
  AlertTriangle,
  Check,
  Clock,
  Loader2,
  RefreshCw,
  ShieldAlert,
  X,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import {
  notifyConfirmationsChanged,
  notifyModulesChanged,
} from "@/lib/events";
import { apiRequest } from "@/lib/api";

type Status =
  | "pending"
  | "approved"
  | "rejected"
  | "executing"
  | "executed"
  | "failed"
  | "expired"
  | "cancelled";

interface ConfirmationItem {
  id: string;
  module_id: string;
  action: string;
  title: string;
  description: string;
  payload: Record<string, unknown>;
  payload_hash: string;
  access_level: "confirm" | "danger";
  status: Status;
  requested_by_username: string | null;
  approved_by_username: string | null;
  decision_comment: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  executed_at: string | null;
}

const STATUS_STYLES: Record<Status, string> = {
  pending:
    "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100",
  approved:
    "border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-100",
  executing:
    "border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-100",
  executed:
    "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-100",
  rejected:
    "border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200",
  failed:
    "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-100",
  expired:
    "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300",
  cancelled:
    "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300",
};

const STATUS_LABELS: Record<Status, string> = {
  pending: "Ожидает",
  approved: "Одобрено",
  rejected: "Отклонено",
  executing: "Выполняется",
  executed: "Выполнено",
  failed: "Ошибка",
  expired: "Истекло",
  cancelled: "Отменено",
};

export default function ConfirmationsPage() {
  const auth = useAuth();
  const [items, setItems] = React.useState<ConfirmationItem[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [filter, setFilter] = React.useState<"pending" | "all">("pending");
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [comments, setComments] = React.useState<Record<string, string>>({});
  const canApprove = auth.hasPermission("confirmations.approve");

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const query = new URLSearchParams({ limit: "100" });
      if (filter === "pending") query.set("status", "pending");
      const data = await apiRequest<{ items: ConfirmationItem[] }>(
        `/api/confirmations?${query.toString()}`,
      );
      setItems(data.items);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось загрузить список",
      );
    } finally {
      setLoading(false);
    }
  }, [filter]);

  React.useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 20_000);
    return () => clearInterval(timer);
  }, [load]);

  async function decide(item: ConfirmationItem, approve: boolean) {
    setBusyId(item.id);
    setError(null);
    try {
      const updated = await apiRequest<ConfirmationItem>(
        `/api/confirmations/${item.id}/${approve ? "approve" : "reject"}`,
        {
          method: "POST",
          json: { comment: comments[item.id] || null },
        },
      );
      setItems((current) =>
        current.map((row) => (row.id === updated.id ? updated : row)),
      );
      notifyConfirmationsChanged();
      notifyModulesChanged();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось выполнить действие",
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Подтверждения</h1>
          <p className="mt-1 text-sm text-slate-500">
            Опасные действия выполняются только после явного решения. Payload
            защищён от изменения на уровне БД.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-300 p-0.5 dark:border-slate-700">
            <button
              type="button"
              onClick={() => setFilter("pending")}
              className={[
                "rounded-md px-3 py-1.5 text-xs font-medium",
                filter === "pending"
                  ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
                  : "text-slate-600 dark:text-slate-300",
              ].join(" ")}
            >
              Ожидают
            </button>
            <button
              type="button"
              onClick={() => setFilter("all")}
              className={[
                "rounded-md px-3 py-1.5 text-xs font-medium",
                filter === "all"
                  ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
                  : "text-slate-600 dark:text-slate-300",
              ].join(" ")}
            >
              Все
            </button>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-lg border border-slate-300 p-2 hover:bg-white dark:border-slate-700 dark:hover:bg-slate-900"
            aria-label="Обновить"
          >
            <RefreshCw size={15} aria-hidden="true" />
          </button>
        </div>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}

      {loading && items.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <Loader2 className="animate-spin" size={16} aria-hidden="true" />
          Загрузка…
        </div>
      ) : null}

      {!loading && items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500 dark:border-slate-700">
          {filter === "pending"
            ? "Нет запросов, ожидающих решения."
            : "Запросов пока нет."}
        </div>
      ) : null}

      <div className="space-y-3">
        {items.map((item) => {
          const pending = item.status === "pending";
          return (
            <article
              key={item.id}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${STATUS_STYLES[item.status]}`}
                    >
                      {item.status === "failed" || item.status === "expired" ? (
                        <AlertTriangle size={12} aria-hidden="true" />
                      ) : item.status === "pending" ? (
                        <Clock size={12} aria-hidden="true" />
                      ) : item.status === "executed" ? (
                        <Check size={12} aria-hidden="true" />
                      ) : (
                        <ShieldAlert size={12} aria-hidden="true" />
                      )}
                      {STATUS_LABELS[item.status]}
                    </span>
                    <span className="font-mono text-xs text-slate-400">
                      {item.action.startsWith(`${item.module_id}.`)
                        ? item.action
                        : `${item.module_id}.${item.action}`}
                    </span>
                    {item.access_level === "danger" ? (
                      <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-red-700 dark:bg-red-950 dark:text-red-200">
                        danger
                      </span>
                    ) : null}
                  </div>
                  <h2 className="mt-2 font-semibold">{item.title}</h2>
                  {item.description ? (
                    <p className="mt-1 text-sm text-slate-500">{item.description}</p>
                  ) : null}
                </div>
                <div className="text-right text-[11px] text-slate-400">
                  <div>Создано: {new Date(item.created_at).toLocaleString("ru-RU")}</div>
                  <div>До: {new Date(item.expires_at).toLocaleString("ru-RU")}</div>
                </div>
              </div>

              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <div>
                  <div className="mb-1 text-xs font-medium text-slate-500">
                    Payload
                  </div>
                  <pre className="max-h-40 overflow-auto rounded-lg bg-slate-950 p-3 text-[11px] leading-relaxed text-slate-200">
                    {JSON.stringify(item.payload, null, 2)}
                  </pre>
                </div>
                <div className="space-y-2 text-xs text-slate-500">
                  <div>
                    Запросил:{" "}
                    <span className="font-medium text-slate-700 dark:text-slate-200">
                      {item.requested_by_username ?? item.module_id}
                    </span>
                  </div>
                  {item.approved_by_username ? (
                    <div>
                      Решил:{" "}
                      <span className="font-medium text-slate-700 dark:text-slate-200">
                        {item.approved_by_username}
                      </span>
                    </div>
                  ) : null}
                  {item.error ? (
                    <div className="break-words rounded border border-red-300 bg-red-50 p-2 font-mono text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
                      {item.error}
                    </div>
                  ) : null}
                  {item.result ? (
                    <pre className="max-h-28 overflow-auto rounded border border-slate-200 bg-slate-50 p-2 font-mono text-[11px] dark:border-slate-700 dark:bg-slate-950">
                      {JSON.stringify(item.result, null, 2)}
                    </pre>
                  ) : null}
                </div>
              </div>

              {pending && canApprove ? (
                <div className="mt-4 space-y-2 border-t border-slate-200 pt-3 dark:border-slate-800">
                  <textarea
                    value={comments[item.id] ?? ""}
                    onChange={(event) =>
                      setComments((current) => ({
                        ...current,
                        [item.id]: event.target.value,
                      }))
                    }
                    placeholder="Комментарий к решению (необязательно)"
                    rows={2}
                    maxLength={4000}
                    className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950"
                  />
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void decide(item, true)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                    >
                      {busyId === item.id ? (
                        <Loader2 className="animate-spin" size={13} aria-hidden="true" />
                      ) : (
                        <Check size={13} aria-hidden="true" />
                      )}
                      Подтвердить и выполнить
                    </button>
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void decide(item, false)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      <X size={13} aria-hidden="true" />
                      Отклонить
                    </button>
                  </div>
                </div>
              ) : null}

              {pending && !canApprove ? (
                <p className="mt-3 text-xs text-slate-400">
                  Подтверждать действия может только администратор.
                </p>
              ) : null}
            </article>
          );
        })}
      </div>
    </div>
  );
}