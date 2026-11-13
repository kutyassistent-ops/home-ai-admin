"use client";

import { usePathname, useRouter } from "next/navigation";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ApiError } from "@/lib/api";

export function AuthGuard({ children }: { children: React.ReactNode }) {
  const auth = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  React.useEffect(() => {
    if (auth.loading) return;
    if (auth.setupRequired) {
      router.replace("/setup");
    } else if (!auth.user) {
      router.replace("/login");
    }
  }, [auth.loading, auth.setupRequired, auth.user, router, pathname]);

  if (auth.loading) {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <div className="text-sm text-slate-500">Проверка сессии…</div>
      </main>
    );
  }

  if (!auth.user) {
    return (
      <main className="flex min-h-screen items-center justify-center px-4">
        <div className="max-w-md rounded-xl border border-red-300 bg-red-50 p-5 text-sm text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-100">
          <div className="font-semibold">
            {auth.error ?? "Требуется авторизация"}
          </div>
          <button
            type="button"
            className="mt-3 rounded-lg border border-red-300 px-3 py-1.5 text-xs font-medium hover:bg-red-100 dark:border-red-800 dark:hover:bg-red-900"
            onClick={() => void auth.refresh()}
          >
            Повторить
          </button>
        </div>
      </main>
    );
  }

  return <>{children}</>;
}

export function useApiErrorMessage(cause: unknown): string {
  if (cause instanceof ApiError) {
    if (cause.status === 401) return "Сессия истекла, войдите заново";
    if (cause.status === 403) return cause.message || "Недостаточно прав";
    return cause.message;
  }
  if (cause instanceof Error) return cause.message;
  return "Неизвестная ошибка";
}