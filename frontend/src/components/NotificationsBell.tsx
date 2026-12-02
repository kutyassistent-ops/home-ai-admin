"use client";

/**
 * Колокольчик локальных уведомлений.
 *
 * Данные хранятся на backend в SQLite. Компонент опрашивает список раз
 * в 20 секунд — это дешевле SSE и переживает перезапуск страницы.
 */

import { Bell, CheckCheck, Trash2 } from "lucide-react";
import Link from "next/link";
import * as React from "react";

import { apiRequest } from "@/lib/api";

interface NotificationItem {
  id: number;
  created_at: string;
  level: "info" | "success" | "warning" | "error";
  module_id: string | null;
  title: string;
  body: string;
  read_at: string | null;
}

interface NotificationsResponse {
  items: NotificationItem[];
  unread: number;
}

const LEVEL_STYLES: Record<NotificationItem["level"], string> = {
  info: "border-sky-200 bg-sky-50 text-sky-800 dark:border-sky-900 dark:bg-sky-950/60 dark:text-sky-200",
  success:
    "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200",
  warning:
    "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/60 dark:text-amber-100",
  error:
    "border-red-200 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950/60 dark:text-red-200",
};

function formatTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function NotificationsBell() {
  const [items, setItems] = React.useState<NotificationItem[]>([]);
  const [unread, setUnread] = React.useState(0);
  const [open, setOpen] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const rootRef = React.useRef<HTMLDivElement | null>(null);

  const load = React.useCallback(async () => {
    const data = await apiRequest<NotificationsResponse>(
      "/api/notifications?limit=30",
    );
    setItems(data.items);
    setUnread(data.unread);
  }, []);

  React.useEffect(() => {
    void load().catch(() => {
      // Уведомления не должны ломать основную панель.
    });
    const timer = window.setInterval(() => {
      void load().catch(() => {
        // Тихо пропускаем сетевую ошибку до следующего опроса.
      });
    }, 20_000);
    return () => window.clearInterval(timer);
  }, [load]);

  React.useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  async function markAllRead() {
    setBusy(true);
    try {
      await apiRequest("/api/notifications/read-all", { method: "POST" });
      await load();
    } finally {
      setBusy(false);
    }
  }

  async function clearRead() {
    setBusy(true);
    try {
      await apiRequest("/api/notifications/clear-read", { method: "POST" });
      await load();
    } finally {
      setBusy(false);
    }
  }

  async function openItem(item: NotificationItem) {
    if (!item.read_at) {
      try {
        await apiRequest(`/api/notifications/${item.id}/read`, {
          method: "POST",
        });
        await load();
      } catch {
        // Отметка не критична: ссылка всё равно должна работать.
      }
    }
    setOpen(false);
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-label={`Уведомления: ${unread} непрочитанных`}
        title={`Уведомления: ${unread}`}
        className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white"
      >
        <Bell size={17} aria-hidden="true" />
        {unread > 0 ? (
          <span className="absolute -right-0.5 -top-0.5 inline-flex min-w-[1rem] items-center justify-center rounded-full bg-sky-600 px-1 text-[9px] font-bold text-white">
            {unread > 9 ? "9+" : unread}
          </span>
        ) : null}
      </button>

      {open ? (
        <div className="absolute right-0 top-full z-50 mt-2 w-80 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-900">
          <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-slate-800">
            <span className="text-sm font-semibold">Уведомления</span>
            <div className="flex gap-1">
              <button
                type="button"
                onClick={() => void markAllRead()}
                disabled={busy || unread === 0}
                title="Отметить все прочитанными"
                className="rounded p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 disabled:opacity-40 dark:hover:bg-slate-800 dark:hover:text-white"
              >
                <CheckCheck size={14} aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => void clearRead()}
                disabled={busy || items.every((item) => !item.read_at)}
                title="Скрыть прочитанные уведомления у меня"
                className="rounded p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 disabled:opacity-40 dark:hover:bg-slate-800 dark:hover:text-white"
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
            </div>
          </div>

          <div className="max-h-96 overflow-y-auto">
            {items.length === 0 ? (
              <p className="px-3 py-8 text-center text-sm text-slate-500">
                Пока нет событий.
              </p>
            ) : (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {items.map((item) => {
                  const content = (
                    <div className="min-w-0">
                      <div className="flex items-start justify-between gap-2">
                        <span className="text-sm font-medium">{item.title}</span>
                        <span className="shrink-0 text-[10px] text-slate-400">
                          {formatTime(item.created_at)}
                        </span>
                      </div>
                      {item.body ? (
                        <p className="mt-0.5 break-words text-xs text-slate-500">
                          {item.body}
                        </p>
                      ) : null}
                    </div>
                  );
                  return (
                    <li key={item.id}>
                      {item.module_id ? (
                        <Link
                          href={`/m/${item.module_id}`}
                          onClick={() => void openItem(item)}
                          className={`block border-l-2 px-3 py-2 hover:bg-slate-50 dark:hover:bg-slate-800/60 ${
                            item.read_at
                              ? "border-transparent opacity-70"
                              : "border-sky-400"
                          }`}
                        >
                          {content}
                        </Link>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void openItem(item)}
                          className={`block w-full border-l-2 px-3 py-2 text-left hover:bg-slate-50 dark:hover:bg-slate-800/60 ${
                            item.read_at
                              ? "border-transparent opacity-70"
                              : "border-sky-400"
                          }`}
                        >
                          {content}
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default NotificationsBell;
