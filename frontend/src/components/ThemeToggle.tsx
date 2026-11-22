"use client";

/**
 * Переключатель темы: светлая → тёмная → как в системе.
 *
 * Выбор хранится в localStorage. Класс на <html> выставляет ещё и
 * /theme-init.js до первой отрисовки, чтобы не было вспышки светлой темы.
 */

import { Monitor, Moon, Sun } from "lucide-react";
import * as React from "react";

export const THEME_STORAGE_KEY = "home-ai-theme";

type ThemeMode = "light" | "dark" | "system";

const LABELS: Record<ThemeMode, string> = {
  light: "Светлая тема",
  dark: "Тёмная тема",
  system: "Как в системе",
};

const NEXT: Record<ThemeMode, ThemeMode> = {
  light: "dark",
  dark: "system",
  system: "light",
};

const ICONS = {
  light: Sun,
  dark: Moon,
  system: Monitor,
} satisfies Record<ThemeMode, React.ComponentType<{ size?: number; "aria-hidden"?: React.AriaAttributes["aria-hidden"] }>>;

function readMode(): ThemeMode {
  if (typeof window === "undefined") return "system";
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (value === "light" || value === "dark" || value === "system") {
      return value;
    }
  } catch {
    // localStorage может быть недоступен в приватном режиме.
  }
  return "system";
}

function applyMode(mode: ThemeMode): void {
  if (typeof window === "undefined") return;
  const dark =
    mode === "dark" ||
    (mode === "system" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  const root = document.documentElement;
  root.classList.toggle("dark", dark);
  root.style.colorScheme = dark ? "dark" : "light";
}

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const [mode, setMode] = React.useState<ThemeMode>("system");

  React.useEffect(() => {
    const current = readMode();
    setMode(current);
    applyMode(current);

    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (readMode() === "system") applyMode("system");
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  function cycle() {
    const next = NEXT[mode];
    setMode(next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Без localStorage тема просто не запомнится.
    }
    applyMode(next);
  }

  const Icon = ICONS[mode];
  return (
    <button
      type="button"
      onClick={cycle}
      title={`${LABELS[mode]} — переключить`}
      aria-label={`Тема: ${LABELS[mode]}. Переключить`}
      className={[
        "flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white",
        compact ? "lg:justify-center lg:px-0" : "lg:justify-start",
      ].join(" ")}
    >
      <Icon size={16} aria-hidden="true" />
      <span className={compact ? "truncate lg:hidden" : "truncate"}>
        {LABELS[mode]}
      </span>
    </button>
  );
}
