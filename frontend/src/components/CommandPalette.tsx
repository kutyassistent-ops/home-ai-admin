"use client";

/**
 * Глобальный поиск по разделам и модулям.
 * Открывается по Ctrl/Cmd+K из AppShell, навигация — стрелками и Enter.
 */

import { CornerDownLeft, Search, X } from "lucide-react";
import { useRouter } from "next/navigation";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";
import { ModuleIcon } from "@/components/ModuleRegistry";
import type { ModuleTab } from "@/lib/module-types";
import { APP_NAV_ITEMS } from "@/lib/navigation";

interface PaletteItem {
  id: string;
  label: string;
  description: string;
  group: string;
  href: string;
  icon: React.ReactNode;
  keywords: string[];
}

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  tabs: ModuleTab[];
}

export function CommandPalette({ open, onClose, tabs }: CommandPaletteProps) {
  const auth = useAuth();
  const router = useRouter();
  const inputRef = React.useRef<HTMLInputElement>(null);
  const listRef = React.useRef<HTMLDivElement>(null);
  const previousFocus = React.useRef<HTMLElement | null>(null);
  const [query, setQuery] = React.useState("");
  const [active, setActive] = React.useState(0);

  const items = React.useMemo<PaletteItem[]>(() => {
    const core = APP_NAV_ITEMS.filter(
      (item) => !item.permission || auth.hasPermission(item.permission),
    ).map((item) => {
      const Icon = item.icon;
      return {
        id: `nav:${item.href}`,
        label: item.label,
        description: item.description,
        group: "Разделы",
        href: item.href,
        icon: <Icon size={16} aria-hidden="true" />,
        keywords: [item.label, item.description, ...(item.keywords ?? [])],
      };
    });

    const modules = tabs.map((tab) => ({
      id: `module:${tab.module_id}`,
      label: tab.title,
      description: `Модуль · ${tab.module_id}`,
      group: "Модули",
      href: tab.route,
      icon: <ModuleIcon name={tab.icon} size={16} />,
      keywords: [tab.title, tab.module_id, "модуль", "module"],
    }));

    return [...core, ...modules];
  }, [auth, tabs]);

  const filtered = React.useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return items;
    return items.filter((item) =>
      [item.label, item.description, ...item.keywords]
        .join(" ")
        .toLowerCase()
        .includes(needle),
    );
  }, [items, query]);

  const grouped = React.useMemo(() => {
    const map = new Map<
      string,
      Array<{ item: PaletteItem; index: number }>
    >();
    filtered.forEach((item, index) => {
      const bucket = map.get(item.group) ?? [];
      bucket.push({ item, index });
      map.set(item.group, bucket);
    });
    return [...map.entries()];
  }, [filtered]);

  React.useEffect(() => {
    setActive(0);
  }, [query, open]);

  React.useEffect(() => {
    if (!open) {
      previousFocus.current?.focus?.();
      return;
    }
    previousFocus.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    setQuery("");
    setActive(0);
    const frame = requestAnimationFrame(() => inputRef.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const node = listRef.current?.querySelector<HTMLElement>(
      `[data-index="${active}"]`,
    );
    node?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  if (!open) return null;

  function go(item: PaletteItem | undefined) {
    if (!item) return;
    onClose();
    router.push(item.href);
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((current) =>
        filtered.length === 0 ? 0 : (current + 1) % filtered.length,
      );
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((current) =>
        filtered.length === 0
          ? 0
          : (current - 1 + filtered.length) % filtered.length,
      );
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      go(filtered[active]);
    }
  }

  const activeItem = filtered[active];

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/50 p-4 pt-[8vh] backdrop-blur-sm sm:pt-[12vh]"
      onMouseDown={onClose}
      onKeyDown={onKeyDown}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Поиск по приложению"
        className="w-full max-w-xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-slate-200 px-4 dark:border-slate-800">
          <Search
            size={17}
            className="shrink-0 text-slate-400"
            aria-hidden="true"
          />
          <input
            ref={inputRef}
            role="combobox"
            aria-expanded="true"
            aria-controls="command-palette-list"
            aria-autocomplete="list"
            aria-activedescendant={
              activeItem ? `command-item-${active}` : undefined
            }
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Раздел, модуль или действие…"
            className="h-12 min-w-0 flex-1 bg-transparent text-sm text-slate-900 outline-none placeholder:text-slate-400 dark:text-white"
          />
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть поиск"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <div
          ref={listRef}
          id="command-palette-list"
          role="listbox"
          aria-label="Результаты поиска"
          className="max-h-[55vh] overflow-y-auto p-2"
        >
          {filtered.length === 0 ? (
            <div className="px-3 py-8 text-center text-sm text-slate-500">
              Ничего не найдено. Попробуйте название модуля или раздела.
            </div>
          ) : (
            grouped.map(([group, entries]) => (
              <div key={group} className="mb-1 last:mb-0">
                <div className="px-3 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-400">
                  {group}
                </div>
                {entries.map(({ item, index }) => {
                  const selected = index === active;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      id={`command-item-${index}`}
                      data-index={index}
                      role="option"
                      aria-selected={selected}
                      onMouseEnter={() => setActive(index)}
                      onClick={() => go(item)}
                      className={[
                        "flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors",
                        selected
                          ? "bg-slate-100 text-slate-900 dark:bg-slate-800 dark:text-white"
                          : "text-slate-600 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800/60",
                      ].join(" ")}
                    >
                      <span
                        className={[
                          "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg",
                          selected
                            ? "bg-white text-slate-700 shadow-sm dark:bg-slate-900 dark:text-slate-200"
                            : "bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-300",
                        ].join(" ")}
                      >
                        {item.icon}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">
                          {item.label}
                        </span>
                        <span className="block truncate text-xs text-slate-500 dark:text-slate-400">
                          {item.description}
                        </span>
                      </span>
                      {selected ? (
                        <CornerDownLeft
                          size={14}
                          className="shrink-0 text-slate-400"
                          aria-hidden="true"
                        />
                      ) : null}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-slate-200 px-4 py-2 text-[11px] text-slate-500 dark:border-slate-800 dark:text-slate-400">
          <span className="inline-flex items-center gap-1">
            <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px] dark:border-slate-700">
              ↑
            </kbd>
            <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px] dark:border-slate-700">
              ↓
            </kbd>
            выбор
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px] dark:border-slate-700">
              Enter
            </kbd>
            перейти
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px] dark:border-slate-700">
              Esc
            </kbd>
            закрыть
          </span>
        </div>
      </div>
    </div>
  );
}
