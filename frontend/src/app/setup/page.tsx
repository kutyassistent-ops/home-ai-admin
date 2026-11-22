"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ApiError } from "@/lib/api";

const inputClass =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/30 dark:border-slate-700 dark:bg-slate-900 dark:text-white";

export default function SetupPage() {
  const auth = useAuth();
  const router = useRouter();
  const [token, setToken] = React.useState("");
  const [username, setUsername] = React.useState("admin");
  const [displayName, setDisplayName] = React.useState("Администратор");
  const [password, setPassword] = React.useState("");
  const [confirm, setConfirm] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (auth.loading) return;
    if (auth.user) router.replace("/dashboard");
    else if (!auth.setupRequired) router.replace("/login");
  }, [auth.loading, auth.user, auth.setupRequired, router]);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (password.length < 12) {
      setError("Пароль должен содержать не менее 12 символов");
      return;
    }
    if (password !== confirm) {
      setError("Пароли не совпадают");
      return;
    }
    setBusy(true);
    try {
      await auth.setup({
        setupToken: token,
        username,
        password,
        displayName: displayName || undefined,
      });
      router.replace("/dashboard");
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Не удалось завершить настройку",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-6 text-center">
          <div className="text-2xl font-semibold tracking-tight">
            Первичная настройка
          </div>
          <p className="mt-1 text-sm text-slate-500">
            Создайте администратора. Setup-токен выведен в консоль backend.
          </p>
        </div>

        <form
          onSubmit={onSubmit}
          className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900"
        >
          <div>
            <label htmlFor="token" className="mb-1 block text-sm font-medium">
              Setup-токен
            </label>
            <input
              id="token"
              name="token"
              required
              minLength={8}
              value={token}
              onChange={(event) => setToken(event.target.value)}
              className={`${inputClass} font-mono`}
              placeholder="Вставьте токен из логов"
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="username" className="mb-1 block text-sm font-medium">
                Логин
              </label>
              <input
                id="username"
                name="username"
                autoComplete="username"
                required
                minLength={3}
                maxLength={64}
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                className={inputClass}
              />
            </div>
            <div>
              <label
                htmlFor="display_name"
                className="mb-1 block text-sm font-medium"
              >
                Отображаемое имя
              </label>
              <input
                id="display_name"
                name="display_name"
                maxLength={128}
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                className={inputClass}
              />
            </div>
          </div>
          <div>
            <label htmlFor="password" className="mb-1 block text-sm font-medium">
              Пароль (минимум 12 символов)
            </label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className={inputClass}
            />
          </div>
          <div>
            <label htmlFor="confirm" className="mb-1 block text-sm font-medium">
              Повторите пароль
            </label>
            <input
              id="confirm"
              name="confirm"
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              value={confirm}
              onChange={(event) => setConfirm(event.target.value)}
              className={inputClass}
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
            disabled={busy || auth.loading}
            className="w-full rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
          >
            {busy ? "Создание…" : "Создать администратора"}
          </button>

          <p className="text-center text-xs text-slate-500">
            Уже настроено?{" "}
            <Link href="/login" className="font-medium text-sky-600 hover:underline">
              Войти
            </Link>
          </p>
        </form>
      </div>
    </main>
  );
}