"use client";

/**
 * Реестр модулей и хост для их ESM-бандлов.
 *
 * Контракт с модулем:
 * - бандл лежит по /module-assets/<id>/<entry>.js;
 * - экспортирует default React-компонент;
 * - получает props { module: ModuleInfo };
 * - использует React из window.__APP_REACT__ (см. build-modules.mjs);
 * - ходит в API через window.__HOME_AI__.request.
 *
 * Реестр не доверяет бандлу: URL проверяется по строгому шаблону,
 * ошибки загрузки и рендера локализуются, приложение не падает.
 */

import * as React from "react";
import * as ReactDOM from "react-dom";
import * as ReactJSXRuntime from "react/jsx-runtime";
import {
  Activity,
  AlertTriangle,
  Box,
  Container,
  Cpu,
  Database,
  Loader2,
  MessageSquare,
  Network,
  RefreshCw,
  Router,
  ScrollText,
  Server,
  Shield,
  SquareKanban,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { ApiError, apiRequest, installModuleRuntime } from "../lib/api";
import { MODULES_CHANGED_EVENT, notifyModulesChanged } from "../lib/events";
import type {
  ModuleComponent,
  ModuleComponentProps,
  ModuleInfo,
  ModulesResponse,
  ModuleTab,
  PendingRestart,
} from "../lib/module-types";

const MODULE_ASSET_RE =
  /^\/module-assets\/[a-z][a-z0-9_]{2,31}\/[A-Za-z0-9_-]+\.js$/;
const POLL_INTERVAL_MS = 30_000;

if (typeof window !== "undefined") {
  window.__APP_REACT__ = React;
  window.__APP_REACT_DOM__ = ReactDOM;
  window.__APP_REACT_JSX__ = ReactJSXRuntime;
}
installModuleRuntime();

const ICONS: Record<string, LucideIcon> = {
  activity: Activity,
  box: Box,
  container: Container,
  cpu: Cpu,
  database: Database,
  "message-square": MessageSquare,
  network: Network,
  kanban: SquareKanban,
  router: Router,
  "scroll-text": ScrollText,
  server: Server,
  shield: Shield,
  wrench: Wrench,
};

export function ModuleIcon({
  name,
  size = 18,
  className,
}: {
  name: string;
  size?: number;
  className?: string;
}) {
  const Icon = ICONS[name] ?? Box;
  return <Icon size={size} className={className} aria-hidden="true" />;
}

// ---------------------------------------------------------------------------
// Контекст
// ---------------------------------------------------------------------------

export interface ModuleRegistryState {
  modules: ModuleInfo[];
  tabs: ModuleTab[];
  discoveryErrors: Array<{ id: string; error: string }>;
  restartRequired: boolean;
  pendingRestart: PendingRestart | null;
  loading: boolean;
  error: string | null;
  lastLoadedAt: number | null;
  refresh: (options?: { silent?: boolean }) => Promise<void>;
  getModule: (moduleId: string) => ModuleInfo | undefined;
}

const ModuleRegistryContext = React.createContext<ModuleRegistryState | null>(
  null,
);

export interface ModuleRegistryProviderProps {
  children: React.ReactNode;
  initialModules?: ModuleInfo[];
  pollIntervalMs?: number;
}

export function ModuleRegistryProvider({
  children,
  initialModules,
  pollIntervalMs = POLL_INTERVAL_MS,
}: ModuleRegistryProviderProps) {
  const [modules, setModules] = React.useState<ModuleInfo[]>(
    initialModules ?? [],
  );
  const [discoveryErrors, setDiscoveryErrors] = React.useState<
    Array<{ id: string; error: string }>
  >([]);
  const [restartRequired, setRestartRequired] = React.useState(false);
  const [pendingRestart, setPendingRestart] =
    React.useState<PendingRestart | null>(null);
  const [loading, setLoading] = React.useState(initialModules === undefined);
  const [error, setError] = React.useState<string | null>(null);
  const [lastLoadedAt, setLastLoadedAt] = React.useState<number | null>(null);
  const requestSeq = React.useRef(0);

  const refresh = React.useCallback(
    async (options: { silent?: boolean } = {}) => {
      const seq = ++requestSeq.current;
      if (!options.silent) setLoading(true);
      try {
        const data = await apiRequest<ModulesResponse>("/api/modules");
        if (seq !== requestSeq.current) return;
        setModules(data.modules);
        setDiscoveryErrors(data.discovery_errors ?? []);
        setRestartRequired(data.restart_required ?? false);
        setPendingRestart(data.pending_restart ?? null);
        setError(null);
        setLastLoadedAt(Date.now());
      } catch (cause) {
        if (seq !== requestSeq.current) return;
        if (cause instanceof ApiError && cause.status === 401) {
          setError("Требуется вход в систему");
        } else {
          setError(
            cause instanceof Error ? cause.message : "Не удалось загрузить модули",
          );
        }
      } finally {
        if (seq === requestSeq.current) setLoading(false);
      }
    },
    [],
  );

  React.useEffect(() => {
    void refresh();

    const onFocus = () => void refresh({ silent: true });
    const onChanged = () => void refresh({ silent: true });
    window.addEventListener("focus", onFocus);
    window.addEventListener(MODULES_CHANGED_EVENT, onChanged);

    let timer: ReturnType<typeof setInterval> | null = null;
    if (pollIntervalMs > 0) {
      timer = setInterval(() => {
        if (document.visibilityState === "visible") {
          void refresh({ silent: true });
        }
      }, pollIntervalMs);
    }

    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener(MODULES_CHANGED_EVENT, onChanged);
      if (timer) clearInterval(timer);
    };
  }, [pollIntervalMs, refresh]);

  const tabs = React.useMemo(
    () =>
      modules
        .filter((item) => item.available && item.tab !== null)
        .map((item) => item.tab as ModuleTab)
        .sort((a, b) => a.order - b.order || a.title.localeCompare(b.title)),
    [modules],
  );

  const getModule = React.useCallback(
    (moduleId: string) => modules.find((item) => item.id === moduleId),
    [modules],
  );

  const value = React.useMemo<ModuleRegistryState>(
    () => ({
      modules,
      tabs,
      discoveryErrors,
      restartRequired,
      pendingRestart,
      loading,
      error,
      lastLoadedAt,
      refresh,
      getModule,
    }),
    [
      modules,
      tabs,
      discoveryErrors,
      restartRequired,
      pendingRestart,
      loading,
      error,
      lastLoadedAt,
      refresh,
      getModule,
    ],
  );

  return (
    <ModuleRegistryContext.Provider value={value}>
      {children}
    </ModuleRegistryContext.Provider>
  );
}

export function useModuleRegistry(): ModuleRegistryState {
  const context = React.useContext(ModuleRegistryContext);
  if (!context) {
    throw new Error(
      "useModuleRegistry должен использоваться внутри ModuleRegistryProvider",
    );
  }
  return context;
}

export function useModuleTabs(): ModuleTab[] {
  return useModuleRegistry().tabs;
}

export { notifyModulesChanged, MODULES_CHANGED_EVENT };

// ---------------------------------------------------------------------------
// Загрузка ESM-бандлов
// ---------------------------------------------------------------------------

const bundleCache = new Map<string, Promise<ModuleComponent>>();

function loadBundle(url: string): Promise<ModuleComponent> {
  const cached = bundleCache.get(url);
  if (cached) return cached;

  const promise = import(/* webpackIgnore: true */ url)
    .then((namespace: Record<string, unknown>) => {
      const component = namespace.default;
      if (typeof component !== "function") {
        throw new Error("Бандл модуля не экспортирует default-компонент");
      }
      return component as ModuleComponent;
    })
    .catch((cause) => {
      bundleCache.delete(url);
      throw cause;
    });

  bundleCache.set(url, promise);
  return promise;
}

function assetUrl(module: ModuleInfo): string | null {
  const path = module.tab?.asset_url;
  if (!path || !MODULE_ASSET_RE.test(path)) return null;
  // Версия сбрасывает кеш динамического импорта после пересборки.
  return `${path}?v=${encodeURIComponent(module.version)}`;
}

// ---------------------------------------------------------------------------
// UI
// ---------------------------------------------------------------------------

export function ModulePanel({
  tone = "neutral",
  title,
  children,
  action,
}: {
  tone?: "neutral" | "danger";
  title: string;
  children?: React.ReactNode;
  action?: React.ReactNode;
}) {
  const danger = tone === "danger";
  return (
    <div
      className={[
        "rounded-xl border p-5",
        danger
          ? "border-red-300 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-100"
          : "border-slate-200 bg-white text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200",
      ].join(" ")}
      role={danger ? "alert" : undefined}
    >
      <div className="flex items-start gap-3">
        <AlertTriangle
          className={danger ? "mt-0.5 text-red-500" : "mt-0.5 text-slate-400"}
          size={20}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">{title}</h2>
          {children ? <div className="mt-2 text-sm">{children}</div> : null}
          {action ? <div className="mt-4">{action}</div> : null}
        </div>
      </div>
    </div>
  );
}

class ModuleErrorBoundary extends React.Component<
  { moduleId: string; children: React.ReactNode },
  { error: Error | null }
> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    console.error(`Ошибка рендера модуля ${this.props.moduleId}`, error, info);
  }

  render() {
    if (this.state.error) {
      return (
        <ModulePanel tone="danger" title="Модуль упал при отрисовке">
          <p className="break-words font-mono text-xs">{this.state.error.message}</p>
          <button
            type="button"
            className="mt-3 rounded-lg border border-red-300 px-3 py-1.5 text-xs font-medium hover:bg-red-100 dark:border-red-800 dark:hover:bg-red-900"
            onClick={() => this.setState({ error: null })}
          >
            Попробовать снова
          </button>
        </ModulePanel>
      );
    }
    return this.props.children;
  }
}

export interface ModuleHostProps {
  moduleId: string;
  fallback?: React.ReactNode;
}

export function ModuleHost({ moduleId, fallback }: ModuleHostProps) {
  const { getModule, loading } = useModuleRegistry();
  const module = getModule(moduleId);

  const [Component, setComponent] = React.useState<ModuleComponent | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [attempt, setAttempt] = React.useState(0);

  const available = module?.available ?? false;
  const moduleVersion = module?.version ?? "";
  const url = module ? assetUrl(module) : null;

  React.useEffect(() => {
    let cancelled = false;
    setComponent(null);
    setError(null);

    if (!module || !available) return;
    if (!url) {
      setError("Не найден корректный URL бандла модуля");
      return;
    }

    loadBundle(url)
      .then((loaded) => {
        if (!cancelled) setComponent(() => loaded);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : "Не удалось загрузить бандл модуля",
          );
        }
      });

    return () => {
      cancelled = true;
    };
    // module пересоздаётся при каждом опросе; перезагружаем бандл только
    // при смене версии/доступности/URL.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [moduleId, available, moduleVersion, url, attempt]);

  if (!module) {
    if (loading) {
      return (
        <div className="flex items-center gap-2 p-6 text-sm text-slate-500">
          <Loader2 className="animate-spin" size={18} aria-hidden="true" />
          Загрузка модуля…
        </div>
      );
    }
    return (
      <ModulePanel tone="danger" title="Модуль не найден">
        Модуль <code>{moduleId}</code> не зарегистрирован.
      </ModulePanel>
    );
  }

  if (!module.available) {
    return (
      <ModulePanel title="Модуль недоступен">
        {module.state === "error"
          ? "Модуль загрузился с ошибкой. Проверьте журнал приложения."
          : "Модуль отключён. Включите его в разделе «Модули»."}
        {module.error ? (
          <p className="mt-2 break-words font-mono text-xs opacity-70">
            {module.error}
          </p>
        ) : null}
      </ModulePanel>
    );
  }

  if (error) {
    return (
      <ModulePanel
        tone="danger"
        title="Не удалось загрузить интерфейс модуля"
        action={
          <button
            type="button"
            className="inline-flex items-center gap-2 rounded-lg border border-red-300 px-3 py-1.5 text-xs font-medium hover:bg-red-100 dark:border-red-800 dark:hover:bg-red-900"
            onClick={() => setAttempt((value) => value + 1)}
          >
            <RefreshCw size={14} aria-hidden="true" />
            Повторить
          </button>
        }
      >
        <p className="break-words font-mono text-xs">{error}</p>
        <p className="mt-2 text-xs opacity-80">
          Проверьте, что бандл собран: <code>npm run build:modules</code>.
        </p>
      </ModulePanel>
    );
  }

  if (!Component) {
    return (
      <div className="flex items-center gap-2 p-6 text-sm text-slate-500">
        <Loader2 className="animate-spin" size={18} aria-hidden="true" />
        Загрузка интерфейса «{module.name}»…
      </div>
    );
  }

  return (
    <ModuleErrorBoundary
      key={`${module.id}:${module.version}`}
      moduleId={module.id}
    >
      {React.createElement(Component, {
        module,
      } satisfies ModuleComponentProps)}
    </ModuleErrorBoundary>
  );
}

export interface ModuleTabsProps {
  activeModuleId?: string;
  className?: string;
}

export function ModuleTabs({ activeModuleId, className }: ModuleTabsProps) {
  const tabs = useModuleTabs();
  if (tabs.length === 0) return null;

  return (
    <nav
      aria-label="Модули"
      className={["flex flex-wrap items-center gap-1", className ?? ""].join(" ")}
    >
      {tabs.map((tab) => {
        const active = tab.module_id === activeModuleId;
        return (
          <a
            key={tab.id}
            href={tab.route}
            aria-current={active ? "page" : undefined}
            className={[
              "inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
              active
                ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white",
            ].join(" ")}
          >
            <ModuleIcon name={tab.icon} size={16} />
            {tab.title}
          </a>
        );
      })}
    </nav>
  );
}

