"use client";

import { usePathname, useRouter } from "next/navigation";
import { KeyRound, Loader2, LogOut } from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ApiError, apiRequest } from "@/lib/api";

function ForcedPasswordChange() {
  const auth = useAuth();
  const [currentPassword, setCurrentPassword] = React.useState("");
  const [newPassword, setNewPassword] = React.useState("");
  const [repeatPassword, setRepeatPassword] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (newPassword.length < 12) {
      setError("Новый пароль должен содержать не менее 12 символов");
      return;
    }
    if (newPassword !== repeatPassword) {
      setError("Пароли не совпадают");
      return;
    }
    if (newPassword === currentPassword) {
      setError("Новый пароль должен отличаться от временного");
      return;
    }

    setBusy(true);
    try {
      await apiRequest("/api/auth/password", {
        method: "POST",
        json: {
          current_password: currentPassword,
          new_password: newPassword,
        },
      });
      await auth.refresh();
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Не удалось изменить пароль",
      );
    } finally {
      setBusy(false);
    }
  }

  const field =
    "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-5 flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-200">
            <KeyRound size={19} aria-hidden="true" />
          </span>
          <div>
            <h1 className="text-lg font-semibold">Смена пароля</h1>
            <p className="text-sm text-slate-500">
              Администратор задал временный пароль. Задайте свой, чтобы
              продолжить.
            </p>
          </div>
        </div>
        <form
          onSubmit={submit}
          className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900"
        >
          <div className="text-xs text-slate-500">
            Пользователь:{" "}
            <span className="font-medium text-slate-700 dark:text-slate-200">
              {auth.user?.username}
            </span>
          </div>
          <div>
            <label className="block text-sm font-medium">Временный пароль</label>
            <input
              type="password"
              autoComplete="current-password"
              required
              aria-label="Временный пароль"
              value={currentPassword}
              onChange={(event) => setCurrentPassword(event.target.value)}
              className={field}
            />
          </div>
          <div>
            <label className="block text-sm font-medium">Новый пароль</label>
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              maxLength={256}
              aria-label="Новый пароль"
              value={newPassword}
              onChange={(event) => setNewPassword(event.target.value)}
              className={field}
            />
            <p className="mt-1 text-[11px] text-slate-500">
              Не менее 12 символов. Не используйте логин в качестве пароля.
            </p>
          </div>
          <div>
            <label className="block text-sm font-medium">Повторите пароль</label>
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              maxLength={256}
              aria-label="Повторите новый пароль"
              value={repeatPassword}
              onChange={(event) => setRepeatPassword(event.target.value)}
              className={field}
            />
          </div>

          {error ? (
            <div
              role="alert"
              className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
            >
              {error}
            </div>
          ) : null}

          <button
            type="submit"
            disabled={busy}
            className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
          >
            {busy ? (
              <Loader2 className="animate-spin" size={15} aria-hidden="true" />
            ) : null}
            {busy ? "Сохранение…" : "Сменить пароль"}
          </button>
        </form>
        <div className="mt-4 text-center">
          <button
            type="button"
            onClick={() => void auth.logout()}
            className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-800 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <LogOut size={13} aria-hidden="true" />
            Выйти из аккаунта
          </button>
        </div>
      </div>
    </main>
  );
}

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

  if (auth.user.must_change_password) {
    return <ForcedPasswordChange />;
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