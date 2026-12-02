"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  ListChecks,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  ShieldCheck,
  X,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { CommandPalette } from "@/components/CommandPalette";
import { ModuleIcon, useModuleRegistry } from "@/components/ModuleRegistry";
import { NotificationsBell } from "@/components/NotificationsBell";
import { usePendingConfirmations } from "@/components/PendingConfirmationsProvider";
import { ThemeToggle } from "@/components/ThemeToggle";
import { APP_NAV_ITEMS, type AppNavItem } from "@/lib/navigation";
import type { ModuleTab } from "@/lib/module-types";

const SIDEBAR_STORAGE_KEY = "home-ai-sidebar-collapsed";

function isSectionActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function NavLink({
  item,
  active,
  collapsed,
  badge,
  onNavigate,
}: {
  item: AppNavItem;
  active: boolean;
  collapsed: boolean;
  badge?: number;
  onNavigate: () => void;
}) {
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      title={item.label}
      aria-current={active ? "page" : undefined}
      className={[
        "group flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
        active
          ? "bg-slate-900 text-white shadow-sm dark:bg-slate-100 dark:text-slate-900"
          : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white",
        collapsed ? "lg:justify-center lg:px-0" : "",
      ].join(" ")}
    >
      <Icon size={17} className="shrink-0" aria-hidden="true" />
      <span className={collapsed ? "truncate lg:hidden" : "truncate"}>
        {item.label}
      </span>
      {badge && badge > 0 ? (
        <span
          className={[
            "ml-auto inline-flex min-w-[1.25rem] items-center justify-center rounded-full px-1.5 py-0.5 text-[10px] font-semibold",
            active
              ? "bg-white/20 text-white dark:bg-slate-900/10 dark:text-slate-900"
              : "bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-200",
            collapsed ? "lg:hidden" : "",
          ].join(" ")}
        >
          {badge > 99 ? "99+" : badge}
        </span>
      ) : null}
    </Link>
  );
}

function ModuleLink({
  tab,
  active,
  collapsed,
  onNavigate,
}: {
  tab: ModuleTab;
  active: boolean;
  collapsed: boolean;
  onNavigate: () => void;
}) {
  return (
    <Link
      href={tab.route}
      onClick={onNavigate}
      title={tab.title}
      aria-current={active ? "page" : undefined}
      className={[
        "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition-colors",
        active
          ? "bg-sky-50 font-medium text-sky-800 ring-1 ring-sky-200 dark:bg-sky-950/60 dark:text-sky-100 dark:ring-sky-900"
          : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white",
        collapsed ? "lg:justify-center lg:px-0" : "",
      ].join(" ")}
    >
      <ModuleIcon name={tab.icon} size={17} className="shrink-0" />
      <span className={collapsed ? "truncate lg:hidden" : "truncate"}>
        {tab.title}
      </span>
    </Link>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const auth = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const { tabs, loading: modulesLoading } = useModuleRegistry();
  const { count: pendingCount } = usePendingConfirmations();

  const [mobileOpen, setMobileOpen] = React.useState(false);
  const [collapsed, setCollapsed] = React.useState(false);
  const [paletteOpen, setPaletteOpen] = React.useState(false);

  const moduleMatch = /^\/m\/([^/]+)/.exec(pathname);
  const activeModuleId = moduleMatch?.[1];
  const activeTab = tabs.find(
    (tab) => tab.module_id === activeModuleId || tab.route === pathname,
  );
  const activeNav = APP_NAV_ITEMS.find((item) =>
    isSectionActive(pathname, item.href),
  );

  const pageTitle =
    activeTab?.title ??
    (activeModuleId ? "Модуль" : activeNav?.label ?? "Home AI Admin");
  const pageDescription =
    activeTab?.title && !activeNav
      ? "Модуль приложения"
      : activeNav?.description ?? "Локальное управление домашней сетью";

  const canReadConfirmations = auth.hasPermission("confirmations.read");
  const displayName =
    auth.user?.display_name?.trim() || auth.user?.username || "Пользователь";
  const initials = displayName
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");

  React.useEffect(() => {
    try {
      setCollapsed(
        window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "collapsed",
      );
    } catch {
      // Без localStorage панель просто останется развёрнутой.
    }
  }, []);

  React.useEffect(() => {
    setMobileOpen(false);
    setPaletteOpen(false);
  }, [pathname]);

  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  React.useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [mobileOpen]);

  function toggleCollapsed() {
    setCollapsed((current) => {
      const next = !current;
      try {
        window.localStorage.setItem(
          SIDEBAR_STORAGE_KEY,
          next ? "collapsed" : "expanded",
        );
      } catch {
        // Настройка не сохранится, но панель продолжит работать.
      }
      return next;
    });
  }

  function closeMobile() {
    setMobileOpen(false);
  }

  async function logout() {
    await auth.logout();
    router.replace("/login");
  }

  return (
    <div className="min-h-screen">
      {mobileOpen ? (
        <button
          type="button"
          aria-label="Закрыть меню"
          onClick={closeMobile}
          className="fixed inset-0 z-30 bg-slate-950/40 backdrop-blur-sm lg:hidden"
        />
      ) : null}

      <aside
        aria-label="Боковая навигация"
        className={[
          "fixed inset-y-0 left-0 z-40 flex w-72 flex-col border-r border-slate-200 bg-white shadow-xl transition-transform duration-200 dark:border-slate-800 dark:bg-slate-950 lg:visible lg:translate-x-0 lg:shadow-none",
          collapsed ? "lg:w-20" : "lg:w-64",
          mobileOpen ? "visible translate-x-0" : "invisible -translate-x-full",
        ].join(" ")}
      >
        <div className="flex h-14 shrink-0 items-center gap-2 border-b border-slate-200 px-3 dark:border-slate-800">
          <Link
            href="/dashboard"
            onClick={closeMobile}
            className="flex min-w-0 items-center gap-2"
          >
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-sky-600 text-white shadow-sm">
              <ShieldCheck size={18} aria-hidden="true" />
            </span>
            <span
              className={[
                "truncate text-sm font-semibold tracking-tight",
                collapsed ? "lg:hidden" : "",
              ].join(" ")}
            >
              Home AI Admin
            </span>
          </Link>
          <button
            type="button"
            onClick={closeMobile}
            aria-label="Закрыть меню"
            className="ml-auto rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white lg:hidden"
          >
            <X size={17} aria-hidden="true" />
          </button>
        </div>

        <nav aria-label="Разделы" className="space-y-1 px-2 py-3">
          {APP_NAV_ITEMS.filter(
            (item) => !item.permission || auth.hasPermission(item.permission),
          ).map((item) => (
            <NavLink
              key={item.href}
              item={item}
              active={isSectionActive(pathname, item.href)}
              collapsed={collapsed}
              badge={
                item.href === "/confirmations" ? pendingCount : undefined
              }
              onNavigate={closeMobile}
            />
          ))}
        </nav>

        <div className="flex min-h-0 flex-1 flex-col border-t border-slate-200 dark:border-slate-800">
          <div
            className={[
              "px-5 pb-1 pt-3 text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-400",
              collapsed ? "lg:hidden" : "",
            ].join(" ")}
          >
            Модули
          </div>
          <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3">
            {tabs.map((tab) => (
              <ModuleLink
                key={tab.id}
                tab={tab}
                active={
                  tab.module_id === activeModuleId || tab.route === pathname
                }
                collapsed={collapsed}
                onNavigate={closeMobile}
              />
            ))}
            {!modulesLoading && tabs.length === 0 ? (
              <div
                className={[
                  "px-3 py-2 text-xs text-slate-400",
                  collapsed ? "lg:hidden" : "",
                ].join(" ")}
              >
                Нет активных модулей
              </div>
            ) : null}
          </div>
        </div>

        <div className="space-y-1 border-t border-slate-200 p-2 dark:border-slate-800">
          <ThemeToggle compact={collapsed} />

          <div
            className={[
              "flex items-center gap-2 rounded-lg px-2 py-1.5",
              collapsed ? "lg:flex-col" : "",
            ].join(" ")}
          >
            <div
              title={displayName}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-200 text-xs font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-200"
            >
              {initials || "?"}
            </div>
            <div
              className={[
                "min-w-0 flex-1",
                collapsed ? "lg:hidden" : "",
              ].join(" ")}
            >
              <div className="truncate text-xs font-medium">{displayName}</div>
              <div className="truncate text-[11px] text-slate-500">
                {auth.user?.role}
              </div>
            </div>
            <button
              type="button"
              onClick={() => void logout()}
              title="Выйти"
              aria-label="Выйти"
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white"
            >
              <LogOut size={16} aria-hidden="true" />
            </button>
          </div>

          <button
            type="button"
            onClick={toggleCollapsed}
            title={collapsed ? "Развернуть панель" : "Свернуть панель"}
            aria-label={collapsed ? "Развернуть панель" : "Свернуть панель"}
            className={[
              "hidden w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-white lg:flex",
              collapsed ? "lg:justify-center lg:px-0" : "",
            ].join(" ")}
          >
            {collapsed ? (
              <PanelLeftOpen size={16} aria-hidden="true" />
            ) : (
              <PanelLeftClose size={16} aria-hidden="true" />
            )}
            <span className={collapsed ? "hidden" : ""}>Свернуть панель</span>
          </button>
        </div>
      </aside>

      <div
        className={[
          "flex min-h-screen flex-col transition-[padding-left] duration-200",
          collapsed ? "lg:pl-20" : "lg:pl-64",
        ].join(" ")}
      >
        <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/85 backdrop-blur dark:border-slate-800 dark:bg-slate-950/85">
          <div className="flex h-14 items-center gap-2 px-3 sm:px-5">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Открыть меню"
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white lg:hidden"
            >
              <Menu size={19} aria-hidden="true" />
            </button>

            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="truncate text-sm font-semibold">
                  {pageTitle}
                </span>
                {activeModuleId ? (
                  <span className="hidden rounded-full border border-slate-300 px-2 py-0.5 text-[10px] font-medium text-slate-500 dark:border-slate-700 dark:text-slate-400 sm:inline">
                    модуль
                  </span>
                ) : null}
              </div>
              <div className="hidden truncate text-[11px] text-slate-500 sm:block">
                {pageDescription}
              </div>
            </div>

            <div className="ml-auto flex items-center gap-1.5">
              <NotificationsBell />

              {canReadConfirmations ? (
                <Link
                  href="/confirmations"
                  aria-label={`Подтверждения: ${pendingCount} ожидают`}
                  title={`Ожидают решения: ${pendingCount}`}
                  className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white"
                >
                  <ListChecks size={17} aria-hidden="true" />
                  {pendingCount > 0 ? (
                    <span className="absolute -right-0.5 -top-0.5 inline-flex min-w-[1rem] items-center justify-center rounded-full bg-amber-500 px-1 text-[9px] font-bold text-white">
                      {pendingCount > 9 ? "9+" : pendingCount}
                    </span>
                  ) : null}
                </Link>
              ) : null}

              <button
                type="button"
                onClick={() => setPaletteOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white"
              >
                <Search size={14} aria-hidden="true" />
                <span className="hidden md:inline">Поиск</span>
                <kbd className="hidden rounded border border-slate-300 px-1 font-mono text-[10px] text-slate-400 dark:border-slate-700 lg:inline">
                  Ctrl K
                </kbd>
              </button>
            </div>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:py-8">
          {children}
        </main>

        <footer className="border-t border-slate-200 px-4 py-3 text-center text-xs text-slate-400 dark:border-slate-800">
          Локальный контур · без облачных сервисов
        </footer>
      </div>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        tabs={tabs}
      />
    </div>
  );
}
