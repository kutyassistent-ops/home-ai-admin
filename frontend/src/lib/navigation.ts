/** Единый список основных разделов приложения. */

import {
  Cpu,
  LayoutDashboard,
  ListChecks,
  ScrollText,
  type LucideIcon,
} from "lucide-react";

export interface AppNavItem {
  href: string;
  label: string;
  description: string;
  icon: LucideIcon;
  permission?: string;
  keywords?: string[];
}

export const APP_NAV_ITEMS: AppNavItem[] = [
  {
    href: "/dashboard",
    label: "Обзор",
    description: "Сводка состояния, модули и последние события",
    icon: LayoutDashboard,
    keywords: ["главная", "dashboard", "статус", "сводка"],
  },
  {
    href: "/modules",
    label: "Модули",
    description: "Управление, настройки и состояние модулей",
    icon: Cpu,
    keywords: ["modules", "настройки", "включить", "отключить"],
  },
  {
    href: "/confirmations",
    label: "Подтверждения",
    description: "Опасные действия, ожидающие решения",
    icon: ListChecks,
    permission: "confirmations.read",
    keywords: ["approvals", "approve", "запросы", "опасные"],
  },
  {
    href: "/audit",
    label: "Аудит",
    description: "Append-only журнал всех действий",
    icon: ScrollText,
    permission: "audit.read",
    keywords: ["audit", "журнал", "логи", "события"],
  },
];
