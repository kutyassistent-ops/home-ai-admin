"use client";

/** Управление пользователями и активными сессиями (только users.manage). */

import {
  CheckCircle2,
  KeyRound,
  Loader2,
  Monitor,
  RefreshCw,
  ShieldCheck,
  UserPlus,
  X,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { apiRequest } from "@/lib/api";

type Role = "admin" | "operator" | "viewer";

interface UserItem {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  must_change_password: boolean;
  created_at: string | null;
  updated_at: string | null;
  last_login_at: string | null;
  is_self: boolean;
  active_sessions: number;
}

interface RoleInfo {
  role: Role;
  label: string;
  permissions: string[];
}

interface SessionItem {
  id: string;
  user_id: string;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  idle_expires_at: string;
  ip_address: string | null;
  user_agent: string | null;
  is_current: boolean;
}

const PASSWORD_MIN = 12;

const inputClass =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";

const secondaryButton =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800";

const primaryButton =
  "inline-flex items-center justify-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200";

function formatDate(value: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  return parsed.toLocaleString("ru-RU");
}

function Modal({
  title,
  description,
  onClose,
  children,
}: {
  title: string;
  description?: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  React.useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-5 shadow-xl dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold">{title}</h2>
            {description ? (
              <p className="mt-1 text-xs text-slate-500">{description}</p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="rounded-lg p-1 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export default function UsersPage() {
  const auth = useAuth();
  const [users, setUsers] = React.useState<UserItem[]>([]);
  const [roles, setRoles] = React.useState<RoleInfo[]>([]);
  const [sessions, setSessions] = React.useState<SessionItem[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [newRole, setNewRole] = React.useState<Role>("viewer");
  const [resetUser, setResetUser] = React.useState<UserItem | null>(null);
  const [sessionsUser, setSessionsUser] = React.useState<UserItem | null>(null);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [usersData, rolesData, sessionsData] = await Promise.all([
        apiRequest<{ items: UserItem[] }>("/api/users"),
        apiRequest<{ roles: RoleInfo[] }>("/api/users/roles"),
        apiRequest<{ items: SessionItem[] }>("/api/sessions?limit=500"),
      ]);
      setUsers(usersData.items);
      setRoles(rolesData.roles);
      setSessions(sessionsData.items);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Не удалось загрузить пользователей",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  async function updateUser(
    user: UserItem,
    patch: Partial<Pick<UserItem, "display_name" | "role" | "is_active">>,
  ) {
    setBusyId(user.id);
    setError(null);
    setNotice(null);
    try {
      await apiRequest(`/api/users/${user.id}`, { method: "PATCH", json: patch });
      setNotice(`Пользователь ${user.username} обновлён`);
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось обновить пользователя",
      );
    } finally {
      setBusyId(null);
    }
  }

  async function revokeAllSessions(user: UserItem) {
    if (
      !window.confirm(
        `Завершить все сессии пользователя ${user.username}? Ему придётся войти заново.`,
      )
    ) {
      return;
    }
    setBusyId(user.id);
    setError(null);
    setNotice(null);
    try {
      const result = await apiRequest<{ revoked_sessions: number; self: boolean }>(
        `/api/users/${user.id}/sessions/revoke`,
        { method: "POST", json: {} },
      );
      setNotice(`Завершено сессий: ${result.revoked_sessions}`);
      if (result.self) {
        await auth.refresh();
        return;
      }
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось завершить сессии",
      );
    } finally {
      setBusyId(null);
    }
  }

  async function revokeSession(session: SessionItem) {
    if (
      !window.confirm(
        `Завершить сессию ${session.username} (${session.ip_address ?? "IP неизвестен"})?`,
      )
    ) {
      return;
    }
    setBusyId(session.id);
    setError(null);
    try {
      await apiRequest(`/api/sessions/${session.id}/revoke`, {
        method: "POST",
        json: {},
      });
      setSessions((current) => current.filter((row) => row.id !== session.id));
      if (session.is_current) {
        await auth.refresh();
        return;
      }
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось завершить сессию",
      );
    } finally {
      setBusyId(null);
    }
  }

  async function createUser(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const username = String(data.get("username") ?? "").trim();
    const displayName = String(data.get("display_name") ?? "").trim();
    const password = String(data.get("password") ?? "");
    const role = newRole;
    const mustChange = data.get("must_change_password") === "on";

    setError(null);
    setNotice(null);
    if (password.length < PASSWORD_MIN) {
      setError(`Пароль должен содержать не менее ${PASSWORD_MIN} символов`);
      return;
    }

    setBusyId("create");
    try {
      await apiRequest("/api/users", {
        method: "POST",
        json: {
          username,
          password,
          display_name: displayName || null,
          role,
          must_change_password: mustChange,
        },
      });
      form.reset();
      setNewRole("viewer");
      setNotice(`Пользователь ${username} создан`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось создать пользователя");
    } finally {
      setBusyId(null);
    }
  }

  async function saveRole(user: UserItem, role: Role) {
    if (role === user.role) return;
    await updateUser(user, { role });
  }

  async function toggleActive(user: UserItem) {
    if (user.is_active) {
      if (
        !window.confirm(
          `Отключить пользователя ${user.username}? Все его сессии будут завершены.`,
        )
      ) {
        return;
      }
    }
    await updateUser(user, { is_active: !user.is_active });
  }

  const activeSessions = sessions.length;
  const userSessions = sessionsUser
    ? sessions.filter((row) => row.user_id === sessionsUser.id)
    : [];

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Пользователи</h1>
          <p className="mt-1 text-sm text-slate-500">
            Учётные записи, роли и активные сессии. Все действия попадают в
            журнал аудита. Активных сессий: {activeSessions}.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-900"
        >
          <RefreshCw size={15} aria-hidden="true" />
          Обновить
        </button>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
          <CheckCircle2 size={16} aria-hidden="true" />
          {notice}
        </div>
      ) : null}

      <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold">
          <UserPlus size={16} aria-hidden="true" />
          Новый пользователь
        </h2>
        <form
          onSubmit={createUser}
          className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5"
        >
          <label className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Логин
            <input
              name="username"
              required
              minLength={3}
              maxLength={64}
              autoComplete="off"
              aria-label="Логин"
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Отображаемое имя
            <input
              name="display_name"
              maxLength={128}
              autoComplete="off"
              aria-label="Отображаемое имя"
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Пароль
            <input
              name="password"
              type="password"
              required
              minLength={PASSWORD_MIN}
              maxLength={256}
              autoComplete="new-password"
              aria-label="Пароль"
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Роль
            <select
              name="role"
              value={newRole}
              onChange={(event) => setNewRole(event.target.value as Role)}
              aria-label="Роль"
              className={`${inputClass} mt-1`}
            >
              {roles.map((role) => (
                <option key={role.role} value={role.role}>
                  {role.label}
                </option>
              ))}
            </select>
          </label>
          <div className="flex flex-col justify-end gap-2">
            <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                name="must_change_password"
                defaultChecked
                className="h-4 w-4"
              />
              Сменить пароль при входе
            </label>
            <button type="submit" disabled={busyId === "create"} className={primaryButton}>
              {busyId === "create" ? (
                <Loader2 className="animate-spin" size={15} aria-hidden="true" />
              ) : (
                <UserPlus size={15} aria-hidden="true" />
              )}
              Создать
            </button>
          </div>
        </form>
        <p className="mt-2 text-[11px] text-slate-500">
          Пароль не сохраняется в открытом виде и не попадает в аудит. Логин
          нельзя использовать как пароль.
        </p>
      </section>

      {loading && users.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <Loader2 className="animate-spin" size={16} aria-hidden="true" />
          Загрузка…
        </div>
      ) : null}

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-left text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500 dark:bg-slate-900">
            <tr>
              <th className="px-3 py-2">Пользователь</th>
              <th className="px-3 py-2">Роль</th>
              <th className="px-3 py-2">Статус</th>
              <th className="px-3 py-2">Сессии</th>
              <th className="px-3 py-2">Последний вход</th>
              <th className="px-3 py-2 text-right">Действия</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-950">
            {users.map((user) => (
              <tr key={user.id} className="align-top">
                <td className="px-3 py-2.5">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{user.display_name}</span>
                    {user.is_self ? (
                      <span className="whitespace-nowrap rounded-full border border-sky-300 bg-sky-50 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-200">
                        это вы
                      </span>
                    ) : null}
                  </div>
                  <div className="font-mono text-[11px] text-slate-500">
                    {user.username}
                  </div>
                </td>
                <td className="px-3 py-2.5">
                  <select
                    value={user.role}
                    disabled={user.is_self || busyId === user.id}
                    onChange={(event) =>
                      void saveRole(user, event.target.value as Role)
                    }
                    aria-label={`Роль ${user.username}`}
                    className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950"
                  >
                    {roles.map((role) => (
                      <option key={role.role} value={role.role}>
                        {role.label}
                      </option>
                    ))}
                  </select>
                  {user.must_change_password ? (
                    <div className="mt-1 text-[10px] text-amber-600 dark:text-amber-300">
                      ждёт смены пароля
                    </div>
                  ) : null}
                </td>
                <td className="px-3 py-2.5">
                  <span
                    className={[
                      "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium",
                      user.is_active
                        ? "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
                        : "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300",
                    ].join(" ")}
                  >
                    <ShieldCheck size={11} aria-hidden="true" />
                    {user.is_active ? "активен" : "отключён"}
                  </span>
                </td>
                <td className="px-3 py-2.5">
                  <button
                    type="button"
                    onClick={() => setSessionsUser(user)}
                    className="inline-flex items-center gap-1 text-xs text-slate-600 underline-offset-2 hover:underline dark:text-slate-300"
                  >
                    <Monitor size={13} aria-hidden="true" />
                    {user.active_sessions}
                  </button>
                </td>
                <td className="px-3 py-2.5 text-xs text-slate-500">
                  {formatDate(user.last_login_at)}
                </td>
                <td className="px-3 py-2.5">
                  <div className="flex flex-wrap justify-end gap-1.5">
                    <button
                      type="button"
                      onClick={() => setResetUser(user)}
                      disabled={user.is_self || !user.is_active}
                      className={secondaryButton}
                      title={
                        user.is_self
                          ? "Свой пароль меняется через смену пароля"
                          : undefined
                      }
                    >
                      <KeyRound size={13} aria-hidden="true" />
                      Сбросить пароль
                    </button>
                    <button
                      type="button"
                      onClick={() => void revokeAllSessions(user)}
                      disabled={busyId === user.id || user.active_sessions === 0}
                      className={secondaryButton}
                    >
                      Завершить сессии
                    </button>
                    <button
                      type="button"
                      onClick={() => void toggleActive(user)}
                      disabled={user.is_self || busyId === user.id}
                      className={[
                        secondaryButton,
                        user.is_active
                          ? "border-red-300 text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950"
                          : "",
                      ].join(" ")}
                    >
                      {busyId === user.id ? (
                        <Loader2 className="animate-spin" size={13} aria-hidden="true" />
                      ) : null}
                      {user.is_active ? "Отключить" : "Включить"}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {!loading && users.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500 dark:border-slate-700">
          Пользователей нет.
        </div>
      ) : null}

      {resetUser ? (
        <ResetPasswordDialog
          user={resetUser}
          onClose={() => setResetUser(null)}
          onDone={(message) => {
            setResetUser(null);
            setNotice(message);
            void load();
          }}
        />
      ) : null}

      {sessionsUser ? (
        <Modal
          title={`Сессии: ${sessionsUser.username}`}
          description="Токены не отображаются. Завершение сессии действует немедленно."
          onClose={() => setSessionsUser(null)}
        >
          {userSessions.length === 0 ? (
            <p className="text-sm text-slate-500">Активных сессий нет.</p>
          ) : (
            <ul className="space-y-2">
              {userSessions.map((session) => (
                <li
                  key={session.id}
                  className="rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-800"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="font-medium">
                        {session.ip_address ?? "IP неизвестен"}
                        {session.is_current ? (
                          <span className="ml-2 rounded-full border border-sky-300 px-1.5 py-0.5 text-[10px] text-sky-700 dark:border-sky-900 dark:text-sky-200">
                            текущая
                          </span>
                        ) : null}
                      </div>
                      <div className="mt-1 break-words text-slate-500">
                        {session.user_agent ?? "User-Agent не указан"}
                      </div>
                      <div className="mt-1 text-[10px] text-slate-400">
                        Вход: {formatDate(session.created_at)} · Активность:{" "}
                        {formatDate(session.last_seen_at)}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void revokeSession(session)}
                      disabled={busyId === session.id}
                      className={secondaryButton}
                    >
                      {busyId === session.id ? (
                        <Loader2 className="animate-spin" size={13} aria-hidden="true" />
                      ) : null}
                      Завершить
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Modal>
      ) : null}
    </div>
  );
}

function ResetPasswordDialog({
  user,
  onClose,
  onDone,
}: {
  user: UserItem;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const [password, setPassword] = React.useState("");
  const [repeat, setRepeat] = React.useState("");
  const [mustChange, setMustChange] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (password.length < PASSWORD_MIN) {
      setError(`Пароль должен содержать не менее ${PASSWORD_MIN} символов`);
      return;
    }
    if (password !== repeat) {
      setError("Пароли не совпадают");
      return;
    }
    setBusy(true);
    try {
      const result = await apiRequest<{ revoked_sessions: number }>(
        `/api/users/${user.id}/reset-password`,
        {
          method: "POST",
          json: {
            new_password: password,
            must_change_password: mustChange,
          },
        },
      );
      onDone(
        `Пароль ${user.username} изменён, завершено сессий: ${result.revoked_sessions}`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось сбросить пароль");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title={`Сбросить пароль: ${user.username}`}
      description="Все активные сессии пользователя будут завершены."
      onClose={onClose}
    >
      <form onSubmit={submit} className="space-y-3">
        <label className="block text-xs font-medium text-slate-600 dark:text-slate-300">
          Новый пароль
          <input
            type="password"
            required
            minLength={PASSWORD_MIN}
            maxLength={256}
            autoComplete="new-password"
            aria-label="Новый пароль"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className={`${inputClass} mt-1`}
          />
        </label>
        <label className="block text-xs font-medium text-slate-600 dark:text-slate-300">
          Повторите пароль
          <input
            type="password"
            required
            minLength={PASSWORD_MIN}
            maxLength={256}
            autoComplete="new-password"
            aria-label="Повторите пароль"
            value={repeat}
            onChange={(event) => setRepeat(event.target.value)}
            className={`${inputClass} mt-1`}
          />
        </label>
        <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
          <input
            type="checkbox"
            checked={mustChange}
            onChange={(event) => setMustChange(event.target.checked)}
            className="h-4 w-4"
          />
          Потребовать смену пароля при следующем входе
        </label>

        {error ? (
          <div
            role="alert"
            className="rounded-lg border border-red-300 bg-red-50 p-2.5 text-xs text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
          >
            {error}
          </div>
        ) : null}

        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className={secondaryButton}>
            Отмена
          </button>
          <button type="submit" disabled={busy} className={primaryButton}>
            {busy ? (
              <Loader2 className="animate-spin" size={15} aria-hidden="true" />
            ) : (
              <KeyRound size={15} aria-hidden="true" />
            )}
            Сбросить пароль
          </button>
        </div>
      </form>
    </Modal>
  );
}
