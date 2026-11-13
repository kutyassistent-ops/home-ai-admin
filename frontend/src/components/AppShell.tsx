"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Cpu,
  ListChecks,
  LogOut,
  ScrollText,
  ShieldCheck,
} from "lucide-react";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ModuleTabs } from "@/components/ModuleRegistry";

interface NavItem {
  href: string;
  label: string;
  icon: React.ComponentType<{
    size?: number;
    "aria-hidden"?: React.AriaAttributes["aria-hidden"];
  }>;
  permission?: string;
}

const NAV_ITEMS: NavItem[] = [
  { href: "/modules", label: "Модули", icon: Cpu },
  { href: "/confirmations", label: "Подтверждения", icon: ListChecks },
  { href: "/audit", label: "Аудит", icon: ScrollText, permission: "audit.read" },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const auth = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  const moduleMatch = /^\/m\/([^/]+)/.exec(pathname);
  const activeModuleId = moduleMatch?.[1];

  async function logout() {
    await auth.logout();
    router.replace("/login");
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/90 backdrop-blur dark:border-slate-800 dark:bg-slate-950/90">
        <div className="mx-auto w-full max-w-7xl px-4">
          <div className="flex h-14 items-center justify-between gap-4">
            <Link href="/modules" className="flex items-center gap-2">
              <ShieldCheck className="text-sky-600" size={22} aria-hidden="true" />
              <span className="hidden text-sm font-semibold tracking-tight sm:inline">
                Home AI Admin
              </span>
            </Link>

            <nav aria-label="Разделы" className="flex items-center gap-1">
              {NAV_ITEMS.filter(
                (item) => !item.permission || auth.hasPermission(item.permission),
              ).map((item) => {
                const Icon = item.icon;
                const active = pathname === item.href;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={[
                      "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium sm:text-sm",
                      active
                        ? "bg-slate-100 text-slate-900 dark:bg-slate-800 dark:text-white"
                        : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white",
                    ].join(" ")}
                  >
                    <Icon size={15} aria-hidden="true" />
                    <span className="hidden sm:inline">{item.label}</span>
                  </Link>
                );
              })}
            </nav>

            <div className="flex items-center gap-2">
              <div className="hidden text-right sm:block">
                <div className="text-xs font-medium">{auth.user?.display_name}</div>
                <div className="text-[11px] text-slate-500">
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
                <LogOut size={17} aria-hidden="true" />
              </button>
            </div>
          </div>

          <div className="flex h-11 items-center overflow-x-auto">
            <ModuleTabs activeModuleId={activeModuleId} />
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6">{children}</main>

      <footer className="border-t border-slate-200 py-3 text-center text-xs text-slate-400 dark:border-slate-800">
        Локальный контур · без облачных сервисов
      </footer>
    </div>
  );
}