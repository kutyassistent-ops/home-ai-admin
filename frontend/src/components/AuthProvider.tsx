"use client";

/**
 * Состояние аутентификации.
 *
 * CSRF-токен хранится в памяти и прокидывается в apiRequest. После
 * перезагрузки страницы его снова отдаёт /api/auth/status.
 */

import * as React from "react";

import { ApiError, apiRequest, setCsrfToken } from "@/lib/api";
import { notifyModulesChanged } from "@/lib/events";

export interface AuthUser {
  id: string;
  username: string;
  display_name: string;
  role: "admin" | "operator" | "viewer";
  must_change_password: boolean;
  last_login_at: string | null;
}

interface AuthStatusResponse {
  setup_required: boolean;
  authenticated: boolean;
  user: AuthUser | null;
  csrf_token: string | null;
  permissions: string[];
}

interface SessionResponse {
  setup_required?: boolean;
  authenticated: boolean;
  user: AuthUser;
  csrf_token: string;
  permissions: string[];
}

interface AuthContextValue {
  loading: boolean;
  error: string | null;
  setupRequired: boolean;
  user: AuthUser | null;
  permissions: string[];
  csrfToken: string | null;
  refresh: () => Promise<void>;
  login: (username: string, password: string) => Promise<void>;
  setup: (input: {
    setupToken: string;
    username: string;
    password: string;
    displayName?: string;
  }) => Promise<void>;
  logout: () => Promise<void>;
  hasPermission: (permission: string) => boolean;
}

const AuthContext = React.createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [setupRequired, setSetupRequired] = React.useState(false);
  const [user, setUser] = React.useState<AuthUser | null>(null);
  const [permissions, setPermissions] = React.useState<string[]>([]);
  const [csrfToken, setLocalCsrfToken] = React.useState<string | null>(null);

  const applySession = React.useCallback((data: SessionResponse) => {
    setUser(data.user);
    setPermissions(data.permissions);
    setLocalCsrfToken(data.csrf_token);
    setCsrfToken(data.csrf_token);
    setSetupRequired(false);
    setError(null);
    notifyModulesChanged();
  }, []);

  const clearSession = React.useCallback(() => {
    setUser(null);
    setPermissions([]);
    setLocalCsrfToken(null);
    setCsrfToken(null);
  }, []);

  const refresh = React.useCallback(async () => {
    try {
      const data = await apiRequest<AuthStatusResponse>("/api/auth/status");
      setSetupRequired(data.setup_required);
      if (data.authenticated && data.user) {
        setUser(data.user);
        setPermissions(data.permissions);
        setLocalCsrfToken(data.csrf_token);
        setCsrfToken(data.csrf_token);
      } else {
        clearSession();
      }
      setError(null);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Не удалось получить состояние авторизации",
      );
    } finally {
      setLoading(false);
    }
  }, [clearSession]);

  React.useEffect(() => {
    void refresh();
  }, [refresh]);

  const login = React.useCallback(
    async (username: string, password: string) => {
      const data = await apiRequest<SessionResponse>("/api/auth/login", {
        method: "POST",
        json: { username, password },
      });
      applySession(data);
    },
    [applySession],
  );

  const setup = React.useCallback(
    async (input: {
      setupToken: string;
      username: string;
      password: string;
      displayName?: string;
    }) => {
      const data = await apiRequest<SessionResponse>("/api/auth/setup", {
        method: "POST",
        json: {
          setup_token: input.setupToken,
          username: input.username,
          password: input.password,
          display_name: input.displayName || null,
        },
      });
      applySession(data);
    },
    [applySession],
  );

  const logout = React.useCallback(async () => {
    try {
      await apiRequest("/api/auth/logout", { method: "POST" });
    } catch (cause) {
      // Сессия могла уже истечь — локальное состояние всё равно чистим.
      if (!(cause instanceof ApiError) || cause.status !== 401) {
        console.error("Ошибка выхода", cause);
      }
    } finally {
      clearSession();
      notifyModulesChanged();
    }
  }, [clearSession]);

  const hasPermission = React.useCallback(
    (permission: string) => {
      if (permissions.includes("*") || permissions.includes(permission)) {
        return true;
      }
      return permissions.some(
        (item) => item.endsWith(".*") && permission.startsWith(item.slice(0, -1)),
      );
    },
    [permissions],
  );

  const value = React.useMemo<AuthContextValue>(
    () => ({
      loading,
      error,
      setupRequired,
      user,
      permissions,
      csrfToken,
      refresh,
      login,
      setup,
      logout,
      hasPermission,
    }),
    [
      loading,
      error,
      setupRequired,
      user,
      permissions,
      csrfToken,
      refresh,
      login,
      setup,
      logout,
      hasPermission,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = React.useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth должен использоваться внутри AuthProvider");
  }
  return context;
}