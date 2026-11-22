"use client";

/**
 * Ожидающие подтверждения — общий источник для бейджа в сайдбаре и дашборда.
 * Опрашивает API раз в 20 секунд; при отсутствии прав просто ничего не делает.
 */

import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ApiError, apiRequest } from "@/lib/api";
import { CONFIRMATIONS_CHANGED_EVENT } from "@/lib/events";

export interface PendingConfirmationSummary {
  id: string;
  module_id: string;
  action: string;
  title: string;
  description: string;
  access_level: "confirm" | "danger";
  status: "pending";
  requested_by_username: string | null;
  created_at: string;
  expires_at: string;
}

interface PendingConfirmationsState {
  items: PendingConfirmationSummary[];
  count: number;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

const PendingConfirmationsContext =
  React.createContext<PendingConfirmationsState | null>(null);

const POLL_INTERVAL_MS = 20_000;

export function PendingConfirmationsProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const auth = useAuth();
  const enabled =
    Boolean(auth.user) && auth.hasPermission("confirmations.read");

  const [items, setItems] = React.useState<PendingConfirmationSummary[]>([]);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const requestSeq = React.useRef(0);
  const loadedRef = React.useRef(false);

  const refresh = React.useCallback(async () => {
    if (!enabled) {
      setItems([]);
      setError(null);
      setLoading(false);
      loadedRef.current = false;
      return;
    }
    const seq = ++requestSeq.current;
    if (!loadedRef.current) setLoading(true);
    try {
      const data = await apiRequest<{ items: PendingConfirmationSummary[] }>(
        "/api/confirmations?status=pending&limit=100",
      );
      if (seq !== requestSeq.current) return;
      setItems(data.items);
      setError(null);
    } catch (cause) {
      if (seq !== requestSeq.current) return;
      if (cause instanceof ApiError && [401, 403].includes(cause.status)) {
        setItems([]);
        setError(null);
      } else {
        setError(
          cause instanceof Error
            ? cause.message
            : "Не удалось загрузить подтверждения",
        );
      }
    } finally {
      if (seq === requestSeq.current) {
        loadedRef.current = true;
        setLoading(false);
      }
    }
  }, [enabled]);

  React.useEffect(() => {
    if (!enabled) {
      setItems([]);
      setError(null);
      setLoading(false);
      loadedRef.current = false;
      return;
    }

    void refresh();
    const onFocus = () => void refresh();
    const onChanged = () => void refresh();
    window.addEventListener("focus", onFocus);
    window.addEventListener(CONFIRMATIONS_CHANGED_EVENT, onChanged);

    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
    }, POLL_INTERVAL_MS);

    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener(CONFIRMATIONS_CHANGED_EVENT, onChanged);
      clearInterval(timer);
    };
  }, [enabled, refresh]);

  const value = React.useMemo<PendingConfirmationsState>(
    () => ({
      items,
      count: items.length,
      loading,
      error,
      refresh,
    }),
    [items, loading, error, refresh],
  );

  return (
    <PendingConfirmationsContext.Provider value={value}>
      {children}
    </PendingConfirmationsContext.Provider>
  );
}

export function usePendingConfirmations(): PendingConfirmationsState {
  const context = React.useContext(PendingConfirmationsContext);
  if (!context) {
    throw new Error(
      "usePendingConfirmations должен использоваться внутри PendingConfirmationsProvider",
    );
  }
  return context;
}
